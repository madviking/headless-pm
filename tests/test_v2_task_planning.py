"""Exercise credential-checked planning and the shared legacy write boundary."""

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine, select

from src.main import app
from src.models.database import get_session
from src.models.enums import AgentRole, DifficultyLevel, TaskStatus
from src.models.identity import Responsibility
from src.models.models import Agent, Changelog, Epic, Feature, Task
from src.services import task_service
from src.services.assignment_context import ContextPolicyInput, publish_instructions, set_task_context
from src.services.identity_service import issue_credential


@pytest.fixture
def board(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'planning.db'}")
    SQLModel.metadata.create_all(engine, tables=[
        table for table in SQLModel.metadata.sorted_tables if not table.name.startswith("v2_")
    ])

    def sessions():
        with Session(engine) as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_session, sessions)
    monkeypatch.setattr(task_service, "engine", engine)

    with Session(engine) as session:
        worker = Agent(agent_id="legacy-dev", role=AgentRole.BACKEND_DEV, level=DifficultyLevel.SENIOR)
        pm = Agent(agent_id="legacy-pm", role=AgentRole.PM, level=DifficultyLevel.SENIOR)
        feature = Feature(name="Feature", description="Feature", epic=Epic(name="Epic", description="Epic"))

        def task(title, status=TaskStatus.PENDING):
            return Task(title=title, description="Scope", branch="v2", feature=feature,
                        creator=worker, difficulty=DifficultyLevel.SENIOR,
                        target_role=AgentRole.BACKEND_DEV, status=status)

        tasks = [task("Managed"), task("Legacy"), task("Prerequisite", TaskStatus.QA_DONE)]
        session.add_all([pm, *tasks])
        session.commit()
        target, legacy, verified = [item.id for item in tasks]
        feature_id, epic_id = feature.id, feature.epic_id
    SQLModel.metadata.create_all(engine)
    SQLModel.metadata.create_all(engine)

    with Session(engine) as session:
        tokens = {role.value: issue_credential(session, role.value, [role])[1]
                  for role in (Responsibility.PM, Responsibility.DEVELOPER)}
    try:
        # Keep the application lifespan out of these tests so no services start.
        yield engine, tokens, target, legacy, verified, feature_id, epic_id
    finally:
        engine.dispose()


def test_planning_actions_and_legacy_write_boundary(board):
    engine, tokens, target, legacy, verified, feature_id, epic_id = board
    headers = {role: {"X-API-Key": token} for role, token in tokens.items()}
    v1 = {"X-API-Key": "development-key"}
    task_url = f"/api/v2/tasks/{target}"
    proof_request = "Show the release and the updated task context."
    body = {"revision": 0, "priority": 90, "prerequisites": [verified], "proof_request": proof_request}
    client = TestClient(app)

    def plan(payload=body, role="pm"):
        return client.put(f"{task_url}/plan", json=payload, headers=headers[role])

    def action(name, revision, role="pm"):
        return client.post(f"{task_url}/actions/{name}", json={
            "revision": revision, "notes": f"PM decision to {name}",
        }, headers=headers[role])

    assert plan(role="developer").status_code == 403
    assert client.put(f"{task_url}/plan", json=body, headers=v1).status_code == 401
    assert plan({**body, "priority": 101}).status_code == 422
    assert plan({**body, "prerequisites": [target]}).status_code == 422
    assert plan({**body, "prerequisites": [legacy]}).status_code == 422
    assert plan({**body, "prerequisites": [verified, verified]}).status_code == 422
    assert plan().json()["revision"] == 1
    assert plan().status_code == 409
    assert action("release", 1, role="developer").status_code == 403
    assert action("release", 1).status_code == 409

    with Session(engine) as session:
        publish_instructions(session, Responsibility.DEVELOPER, 1, "Implement and test")
        set_task_context(session, target, Responsibility.DEVELOPER, ContextPolicyInput(
            instruction_version=1, acceptance_criteria=["Exercise the transition"],
        ))

    # Dashboard, CLI and v1 MCP share the v1 route/service boundary.
    for path, method, kwargs in [
        (f"/tasks/{target}/status", "PUT", {"json": {"status": "created"}}),
        (f"/tasks/{target}/lock", "POST", {}),
        (f"/tasks/{target}/comment", "POST", {"json": {"comment": "Overwrite plan"}}),
        (f"/tasks/{target}", "DELETE", {}),
        (f"/features/{feature_id}", "DELETE", {}),
        (f"/epics/{epic_id}", "DELETE", {}),
        (f"/tasks/{verified}/status", "PUT", {"json": {"status": "pending"}}),
        (f"/tasks/{verified}", "DELETE", {}),
    ]:
        response = client.request(method, f"/api/v1{path}", headers=v1,
                                  params={"agent_id": "legacy-pm"}, **kwargs)
        assert response.status_code == 409, response.text

    assert action("block", 1).json()["status"] == "pending"
    assert action("release", 2).status_code == 409
    assert action("unblock", 2).json()["blocker"] is None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: action("release", 3), range(2)))
    assert sorted(result.status_code for result in results) == [200, 409]
    view = client.get(f"{task_url}/plan", headers=headers["pm"]).json()
    assert view == {"task_id": target, "status": "created", "priority": 90,
                    "prerequisites": [verified], "revision": 4, "blocker": None, "model_requirements": {},
                    "proof_request": proof_request}

    context = f"{task_url}/context?responsibility=developer"
    assert client.get(context, headers=headers["developer"]).status_code == 200
    assert action("block", 4).json()["status"] == "created"
    assert client.get(context, headers=headers["developer"]).status_code == 404
    assert action("unblock", 5).json()["status"] == "created"
    assert client.get(context, headers=headers["developer"]).status_code == 200

    next_url = "/api/v1/tasks/next?role=backend_dev&level=senior&timeout=0"
    assert client.get(next_url, headers=v1).json() is None
    response = client.put(f"/api/v1/tasks/{legacy}/status", headers=v1,
                          params={"agent_id": "legacy-pm"}, json={"status": "created"})
    assert response.status_code == 200
    assert client.get(next_url, headers=v1).json()["id"] == legacy
    with Session(engine) as session:
        changes = session.exec(select(Changelog).where(Changelog.task_id == target)).all()
        assert len(changes) == 6
        assert {change.changed_by for change in changes} == {"v2:1"}
        assert sum(change.old_status != change.new_status for change in changes) == 1


def test_cycle_and_unverified_dependency_prevent_release(board):
    engine, tokens, target, legacy, *_ = board
    pm = {"X-API-Key": tokens["pm"]}
    client = TestClient(app)

    def save(task_id, revision, prerequisites):
        return client.put(f"/api/v2/tasks/{task_id}/plan", headers=pm,
                          json={"revision": revision, "priority": 1, "prerequisites": prerequisites})

    assert save(target, 0, []).status_code == 200
    assert save(legacy, 0, [target]).status_code == 200
    assert save(target, 1, [legacy]).status_code == 422
    with Session(engine) as session:
        publish_instructions(session, Responsibility.DEVELOPER, 1, "Implement and test")
        set_task_context(session, legacy, Responsibility.DEVELOPER, ContextPolicyInput(
            instruction_version=1, acceptance_criteria=["Check result"],
        ))
    result = client.post(f"/api/v2/tasks/{legacy}/actions/release", headers=pm,
                         json={"revision": 1, "notes": "Release requested"})
    assert result.status_code == 409
    assert result.json()["detail"] == "Release requires verified prerequisites"


def test_adoption_and_legacy_release_cannot_both_succeed(board):
    _, tokens, target, *_ = board
    client = TestClient(app)

    def plan():
        return client.put(f"/api/v2/tasks/{target}/plan", headers={"X-API-Key": tokens["pm"]},
                          json={"revision": 0, "priority": 50})

    def legacy_release():
        return client.put(f"/api/v1/tasks/{target}/status", headers={"X-API-Key": "development-key"},
                          params={"agent_id": "legacy-pm"}, json={"status": "created"})

    with ThreadPoolExecutor(max_workers=2) as pool:
        planning, legacy = (pool.submit(plan), pool.submit(legacy_release))
        assert sorted((planning.result().status_code, legacy.result().status_code)) == [200, 409]
