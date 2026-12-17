"""Verify stage model matching through the credential-scoped v2 REST endpoints."""

from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable
from sqlmodel import Session, SQLModel, select

from src.main import app
from src.models.assignment_context import IdentitySkills, TaskContextPolicy
from src.models.enums import AgentRole, DifficultyLevel, TaskStatus
from src.models.identity import IdentityResponsibility, Responsibility
from src.models.models import Agent, Changelog, Task
from src.models.task_planning import TaskModelRequirements, TaskPlan
from src.services import orchestrator_inventory
from src.services.assignment_context import ContextPolicyInput, publish_instructions, set_task_context
from src.services.identity_service import authenticate_credential, issue_credential
from tests.test_v2_task_planning import board


REQUIREMENTS = {
    "developer": {"minimum_capability": "advanced", "reasoning_effort": "high"},
    "qa": {"minimum_capability": "standard", "reasoning_effort": "medium"},
}
SESSIONS = "/api/v2/orchestrator/sessions"
INVENTORY = {
    "host": "Test host",
    "provider": "Test provider",
    "available_concurrency": 1,
    "models": [
        {"model_id": "operator-mapped-advanced", "capability": "advanced", "reasoning_efforts": ["high", "medium"]},
        {"model_id": "name-says-advanced", "capability": "standard", "reasoning_efforts": ["high", "medium"]},
        {"model_id": "effort-unavailable", "capability": "advanced", "reasoning_efforts": ["medium"]},
        {"model_id": "effort-absent", "capability": "advanced", "reasoning_efforts": []},
        {"model_id": "unranked", "capability": "custom", "reasoning_efforts": ["high"]},
    ],
}


def _prepare_context_and_credentials(engine, tokens, target):
    with Session(engine) as session:
        tokens.update({
            grant.value: issue_credential(session, grant.value, [grant])[1]
            for grant in (IdentityResponsibility.QA, IdentityResponsibility.ORCHESTRATOR)
        })
        tokens["other"] = issue_credential(session, "other orchestrator", [IdentityResponsibility.ORCHESTRATOR])[1]
        for responsibility in (Responsibility.DEVELOPER, Responsibility.QA):
            publish_instructions(session, responsibility, 1, "Stage instructions")
            set_task_context(session, target, responsibility, ContextPolicyInput(
                instruction_version=1, acceptance_criteria=["Reproduce the example"],
            ))
    return {role: {"X-API-Key": token} for role, token in tokens.items()}


def test_models_match_rank_and_exact_effort_for_each_stage(board, monkeypatch):
    engine, tokens, target, *_ = board
    headers = _prepare_context_and_credentials(engine, tokens, target)
    monkeypatch.delenv("MODEL_CAPABILITY_ENABLED", raising=False)
    client = TestClient(app)
    task = f"/api/v2/tasks/{target}"
    plan = f"{task}/plan"
    inventory = f"{SESSIONS}/current"
    candidates = f"{inventory}/tasks/{target}/models"

    body = {"revision": 0, "priority": 50, "model_requirements": REQUIREMENTS,
            "proof_request": "Show each stage's compatible model list."}
    for role in ("developer", "qa", "orchestrator"):
        assert client.put(plan, json=body, headers=headers[role]).status_code == 403
    for invalid in (
        {"required_skills": ["sqlite"]},
        {"level": "principal"},
        {"model_requirements": {"developer": {"minimum_capability": "advanced"}}},
        {"model_requirements": {"qa": {**REQUIREMENTS["qa"], "seniority": "principal"}}},
        {"model_requirements": {"developer": {**REQUIREMENTS["developer"], "minimum_capability": "principal"}}},
    ):
        assert client.put(plan, json={**body, **invalid}, headers=headers["pm"]).status_code == 422

    response = client.put(plan, json=body, headers=headers["pm"])
    assert response.status_code == 200, response.text
    assert response.json()["model_requirements"] == REQUIREMENTS
    revised = client.put(plan, headers=headers["pm"], json={"revision": 1, "priority": 51})
    assert revised.json()["model_requirements"] == REQUIREMENTS
    assert client.get(plan, headers=headers["pm"]).json()["model_requirements"] == REQUIREMENTS

    def match(role="orchestrator", stage="developer", **params):
        return client.get(candidates, headers=headers[role], params={"responsibility": stage, **params})

    assert client.put(inventory, headers=headers["orchestrator"], json=INVENTORY).status_code == 200
    assert match().status_code == 404
    release = client.post(f"{task}/actions/release", headers=headers["pm"],
                          json={"revision": 2, "notes": "Release known task"})
    assert release.status_code == 200, release.text
    for role in ("developer", "qa", "pm"):
        assert match(role, level="principal").status_code == 403
    assert match("other").json()["reason"] == "inventory_unavailable"
    assert match(stage="qa").status_code == 404
    assert match().json() == {
        "task_id": target, "responsibility": "developer", "session_id": "current", "status": "matched",
        "model_requirement": REQUIREMENTS["developer"], "models": [INVENTORY["models"][0]],
    }
    context = client.get(f"{task}/context", headers=headers["developer"], params={"responsibility": "developer"})
    assert context.json()["model_requirement"] == REQUIREMENTS["developer"]
    assert client.put(plan, headers=headers["pm"], json={
        "revision": 3, "priority": 52, "model_requirements": {},
    }).status_code == 409

    blocked = client.post(f"{task}/actions/block", headers=headers["pm"],
                          json={"revision": 3, "notes": "Review scope"})
    assert blocked.status_code == 200, blocked.text
    assert match().status_code == 404
    unblocked = client.post(f"{task}/actions/unblock", headers=headers["pm"],
                            json={"revision": 4, "notes": "Scope confirmed"})
    assert unblocked.status_code == 200, unblocked.text
    with Session(engine) as session:
        task_row = session.get(Task, target)
        assert task_row.status == TaskStatus.CREATED and task_row.locked_by_id is None
        changes = session.exec(select(Changelog).where(Changelog.task_id == target)).all()
        assert {change.changed_by for change in changes} == {"v2:1"}
        assert "model requirements" in changes[0].notes
        # The assignment submission path is a later milestone.
        task_row.status = TaskStatus.DEV_DONE
        session.commit()
    assert match().status_code == 404
    assert match(stage="qa").json()["models"] == INVENTORY["models"][:3]


def test_empty_stale_and_unavailable_inventories_never_downgrade(board, monkeypatch):
    engine, tokens, target, *_ = board
    headers = _prepare_context_and_credentials(engine, tokens, target)
    monkeypatch.setenv("MODEL_CAPABILITY_ENABLED", "true")
    now = datetime(2026, 12, 17, 12, 0)
    monkeypatch.setattr(orchestrator_inventory, "_utcnow", lambda: now)
    client = TestClient(app)
    task = f"/api/v2/tasks/{target}"
    persistent_requirements = {"developer": REQUIREMENTS["developer"]}
    assert client.put(f"{task}/plan", headers=headers["pm"], json={
        "revision": 0, "priority": 50, "model_requirements": persistent_requirements,
        "proof_request": "Show the response for stale and unavailable inventory.",
    }).status_code == 200
    assert client.post(f"{task}/actions/release", headers=headers["pm"], json={
        "revision": 1, "notes": "Release known task",
    }).status_code == 200

    inventory = f"{SESSIONS}/current"
    orchestrator = headers["orchestrator"]

    def refresh(**fields):
        response = client.put(inventory, headers=orchestrator, json={**INVENTORY, **fields})
        assert response.status_code == 200, response.text

    def match():
        response = client.get(f"{inventory}/tasks/{target}/models", headers=orchestrator,
                              params={"responsibility": "developer"})
        assert response.status_code == 200, response.text
        return response.json()

    def no_match(reason, requirement=True):
        result = match()
        assert result["status"] == "no_match"
        assert result["reason"] == reason
        assert result["models"] == []
        if requirement:
            assert result["model_requirement"] == REQUIREMENTS["developer"]
        else:
            assert "model_requirement" not in result

    no_match("inventory_unavailable")
    refresh(available_concurrency=0)
    no_match("no_available_slots")
    refresh(models=[])
    no_match("no_models")
    refresh(models=INVENTORY["models"][1:])
    no_match("requirements_unmet")

    monkeypatch.setenv("MODEL_CAPABILITY_ENABLED", "flase")
    no_match("requirements_unmet")
    monkeypatch.setenv("MODEL_CAPABILITY_ENABLED", "false")
    disabled = match()
    assert disabled["models"] == INVENTORY["models"][1:]
    assert disabled["status"] == "matched"
    assert "model_requirement" not in disabled
    assert client.get(f"{task}/plan", headers=headers["pm"]).json()["model_requirements"] == persistent_requirements
    context = f"{task}/context?responsibility=developer"
    assert "model_requirement" not in client.get(context, headers=headers["developer"]).json()
    assert client.get(context, headers=headers["qa"]).status_code == 404
    assert client.get(f"{inventory}/tasks/{target}/models", headers=headers["pm"],
                      params={"responsibility": "developer"}).status_code == 403

    now += timedelta(minutes=5)
    no_match("inventory_unavailable", requirement=False)
    assert client.get(SESSIONS, headers=orchestrator).json() == []
    monkeypatch.setenv("MODEL_CAPABILITY_ENABLED", "true")
    no_match("inventory_unavailable")
    refresh(models=INVENTORY["models"][1:])
    no_match("requirements_unmet")


def test_additive_upgrade_retains_historical_context_and_legacy_fields(board, monkeypatch):
    engine, tokens, target, *_ = board
    headers = _prepare_context_and_credentials(engine, tokens, target)
    monkeypatch.setenv("MODEL_CAPABILITY_ENABLED", "true")
    table = TaskModelRequirements.__table__
    table.drop(engine)
    with Session(engine) as session:
        developer = authenticate_credential(session, tokens["developer"])
        session.add(IdentitySkills(identity_id=developer.identity_id, skills=["python"]))
        session.get(TaskContextPolicy, (target, Responsibility.DEVELOPER)).required_skills = ["archived"]
        session.add(TaskPlan(task_id=target, priority=50))
        task = session.get(Task, target)
        creator_id = task.created_by_id
        task.status = TaskStatus.CREATED
        session.commit()

    prior_tables = set(inspect(engine).get_table_names())
    SQLModel.metadata.create_all(engine)
    SQLModel.metadata.create_all(engine)
    assert set(inspect(engine).get_table_names()) == prior_tables | {table.name}
    assert "CREATE TABLE v2_task_model_requirements" in str(CreateTable(table).compile(dialect=mysql.dialect()))

    client = TestClient(app)
    assert client.get(f"/api/v2/tasks/{target}/plan", headers=headers["pm"]).json()["model_requirements"] == {}
    context = client.get(f"/api/v2/tasks/{target}/context", headers=headers["developer"],
                         params={"responsibility": "developer"})
    assert context.status_code == 200
    for retired in ("required_skills", "legacy_target_role", "legacy_difficulty", "model_requirement"):
        assert retired not in context.json()
    inventory = f"{SESSIONS}/current"
    assert client.put(inventory, headers=headers["orchestrator"], json=INVENTORY).status_code == 200
    result = client.get(f"{inventory}/tasks/{target}/models", headers=headers["orchestrator"],
                        params={"responsibility": "developer"}).json()
    assert result["status"] == "matched"
    assert result["models"] == INVENTORY["models"]
    assert "model_requirement" not in result
    with Session(engine) as session:
        assert session.get(TaskContextPolicy, (target, Responsibility.DEVELOPER)).required_skills == ["archived"]
        assert session.get(IdentitySkills, developer.identity_id).skills == ["python"]
        assert session.get(Task, target).target_role == AgentRole.BACKEND_DEV
        assert session.get(Task, target).difficulty == DifficultyLevel.SENIOR
        assert session.get(Agent, creator_id).role == AgentRole.BACKEND_DEV
        assert session.get(Agent, creator_id).level == DifficultyLevel.SENIOR
