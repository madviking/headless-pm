"""Verify v2 context provisioning and matching on an isolated SQLite file."""

import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
from typer.testing import CliRunner

from src.cli import main as operator_cli
from src.main import app
from src.models.database import get_session
from src.models.assignment_context import IdentitySkills, TaskContextPolicy
from src.models.enums import AgentRole, DifficultyLevel, TaskStatus
from src.models.identity import Responsibility
from src.models.models import Agent, Epic, Feature, Task
from src.services.identity_service import authenticate_credential, issue_credential


@pytest.fixture
def board(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'context.db'}"
    engine = create_engine(url)

    def sessions():
        with Session(engine) as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_session, sessions)
    monkeypatch.setattr(operator_cli, "engine", engine)
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("PROJECT_NAME", "Isolated project")
    legacy_tables = [table for table in SQLModel.metadata.sorted_tables if not table.name.startswith("v2_")]
    SQLModel.metadata.create_all(engine, tables=legacy_tables)
    with Session(engine) as session:
        agent = Agent(agent_id="legacy", role=AgentRole.FRONTEND_DEV, level=DifficultyLevel.PRINCIPAL)
        epic = Epic(name="Project", description="Test project")
        feature = Feature(name="Feature", description="Test feature", epic=epic)
        task = Task(
            title="Example", description="Example task", feature=feature, creator=agent,
            target_role=AgentRole.FRONTEND_DEV, difficulty=DifficultyLevel.PRINCIPAL,
            branch="v2", status=TaskStatus.PENDING,
        )
        session.add(task)
        session.commit()
        task_id = task.id
    SQLModel.metadata.create_all(engine)
    SQLModel.metadata.create_all(engine)
    try:
        # Keep the application lifespan out of these tests so no services start.
        yield engine, task_id
    finally:
        engine.dispose()


def test_configure_and_match_task_context(board, tmp_path):
    engine, task_id = board
    runner = CliRunner()

    def cli(*args, expected_exit=0):
        result = runner.invoke(operator_cli.app, list(args))
        assert result.exit_code == expected_exit, result.output
        return result

    with Session(engine) as session:
        _, developer = issue_credential(session, "developer", [Responsibility.DEVELOPER])
        principal = authenticate_credential(session, developer)
        _, pm = issue_credential(session, "pm", [Responsibility.PM])
        _, qa = issue_credential(session, "qa", [Responsibility.QA])

    markdown = tmp_path / "role.md"
    policy = tmp_path / "policy.json"
    criteria = ["Reproduce with a fixture", "Verify the result"]
    references = ["docs/guide.md", "document:42"]

    for responsibility in ("pm", "developer", "qa"):
        markdown.write_text(f"{responsibility} instructions", encoding="utf-8")
        cli("publish-instructions", responsibility, "1", str(markdown))
        policy.write_text(json.dumps({
            "instruction_version": 1,
            "acceptance_criteria": criteria,
            "references": references,
        }))
        cli("set-task-context", str(task_id), responsibility, str(policy))

    markdown.write_text("New developer instructions", encoding="utf-8")
    cli("publish-instructions", "developer", "2", str(markdown))
    cli("publish-instructions", "developer", "1", str(markdown), expected_exit=2)
    assert "set-identity-skills" not in cli("--help").output

    with Session(engine) as session:
        assert session.get(Task, task_id).status == TaskStatus.PENDING
        # These values may exist on databases initialized with the experimental contract.
        session.add(IdentitySkills(identity_id=principal.identity_id, skills=["backend"]))
        session.get(TaskContextPolicy, (task_id, Responsibility.DEVELOPER)).required_skills = ["backend", "sqlite"]
        session.commit()

    cli("set-task-context", str(task_id), "developer", str(policy))
    with Session(engine) as session:
        assert session.get(IdentitySkills, principal.identity_id).skills == ["backend"]
        assert session.get(TaskContextPolicy, (task_id, Responsibility.DEVELOPER)).required_skills == ["backend", "sqlite"]

    client = TestClient(app)
    try:
        def context(token, responsibility, **params):
            return client.get(
                f"/api/v2/tasks/{task_id}/context",
                headers={"X-API-Key": token},
                params={"responsibility": responsibility, **params},
            )

        assert context("legacy-key", "pm").status_code == 401
        assert context(developer, "pm", agent_id="pm", role="pm").status_code == 404
        assert context(pm, "pm").json()["instructions"] == "pm instructions"
        assert context(developer, "developer").status_code == 404

        with Session(engine) as session:
            task = session.get(Task, task_id)
            task.status = TaskStatus.CREATED
            session.commit()
        assert context(qa, "developer", skill="sqlite", level="principal", role="backend_dev").status_code == 404

        result = context(developer, "developer")
        assert result.status_code == 200
        assert result.json() == {
            "task_id": task_id, "title": "Example", "description": "Example task", "branch": "v2",
            "status": "created",
            "responsibility": "developer", "instruction_version": 1, "instructions": "developer instructions",
            "acceptance_criteria": criteria,
            "references": references, "allowed_actions": ["get_context"],
            "project": client.get("/api/v1/context").json(),
        }
        assert result.json()["project"]["project_name"] == "Isolated project"
        assert context(qa, "qa").status_code == 404

        with Session(engine) as session:
            task = session.get(Task, task_id)
            task.locked_by_id = task.created_by_id
            session.commit()
        assert context(developer, "developer").status_code == 404

        with Session(engine) as session:
            task = session.get(Task, task_id)
            task.locked_by_id = None
            task.status = TaskStatus.DEV_DONE
            session.commit()
        assert context(qa, "qa").json()["instructions"] == "qa instructions"
        assert context(developer, "developer").status_code == 404

        with Session(engine) as session:
            session.delete(session.get(Task, task_id))
            session.commit()
            for responsibility in Responsibility:
                assert session.get(TaskContextPolicy, (task_id, responsibility)) is None
    finally:
        client.close()


def test_context_requires_explicit_policies_and_valid_versions(board, tmp_path):
    engine, task_id = board
    with Session(engine) as session:
        _, pm = issue_credential(session, "pm", [Responsibility.PM])

    client = TestClient(app)
    try:
        response = client.get(
            f"/api/v2/tasks/{task_id}/context?responsibility=pm", headers={"X-API-Key": pm}
        )
        assert response.status_code == 404
    finally:
        client.close()

    runner = CliRunner()
    policy = tmp_path / "policy.json"
    policy.write_text('{"instruction_version": 1, "acceptance_criteria": ["Review evidence"]}')
    error = runner.invoke(operator_cli.app, ["set-task-context", str(task_id), "pm", str(policy)])
    assert error.exit_code == 2
    assert "Publish that instruction version" in error.output

    policy.write_text('{"instruction_version": 1, "acceptance_criteria": ["  "]}')
    error = runner.invoke(operator_cli.app, ["set-task-context", str(task_id), "pm", str(policy)])
    assert error.exit_code == 2
    assert "acceptance_criteria" in error.output

    policy.write_text(json.dumps({
        "instruction_version": 1, "acceptance_criteria": ["Review evidence"],
        "required_skills": ["sqlite"], "skill_level": "principal", "seniority": "principal",
    }))
    error = runner.invoke(operator_cli.app, ["set-task-context", str(task_id), "pm", str(policy)])
    assert error.exit_code == 2
    for rejected_field in ("required_skills", "skill_level", "seniority"):
        assert rejected_field in error.output
