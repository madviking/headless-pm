"""Verify that v2 proof requests and model matching can be set independently."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable
from sqlmodel import Session, SQLModel

from src.main import app
from src.models.enums import TaskStatus
from src.models.identity import Responsibility
from src.models.models import Task
from src.models.task_planning import TaskPlan, TaskProofRequest
from src.services.assignment_context import ContextPolicyInput, set_task_context
from tests.test_v2_model_requirements import (
    INVENTORY, REQUIREMENTS, SESSIONS, _prepare_context_and_credentials,
)
from tests.test_v2_task_planning import board


PROOF_REQUEST = (
    "Show the JSON response for the agreed fixture.\n"
    "Explain why the archived customer is absent."
)


@pytest.mark.parametrize(
    ("model_capability", "proofs"),
    [(None, None), ("true", "false"), ("false", "true"), ("false", "false")],
    ids=["both-defaults", "model-only", "proof-only", "both-disabled"],
)
def test_proof_release_and_model_matching_are_independent(board, monkeypatch, model_capability, proofs):
    for setting, value in (("MODEL_CAPABILITY_ENABLED", model_capability), ("PROOFS_ENABLED", proofs)):
        if value is None:
            monkeypatch.delenv(setting, raising=False)
        else:
            monkeypatch.setenv(setting, value)

    engine, tokens, target, legacy, *_ = board
    headers = _prepare_context_and_credentials(engine, tokens, target)
    with Session(engine) as session:
        # Both drafts are equally ready apart from their proof request.
        set_task_context(session, legacy, Responsibility.DEVELOPER, ContextPolicyInput(
            instruction_version=1, acceptance_criteria=["Reproduce the example"],
        ))

    client = TestClient(app)
    pm, developer, orchestrator = (headers[role] for role in ("pm", "developer", "orchestrator"))
    plan = f"/api/v2/tasks/{target}/plan"
    body = {"revision": 0, "priority": 50, "model_requirements": REQUIREMENTS}
    inventory = f"{SESSIONS}/current"
    available = INVENTORY["models"][1:]
    registered = client.put(inventory, headers=orchestrator, json={**INVENTORY, "models": available})
    assert registered.status_code == 200, registered.text

    absent = client.put(f"/api/v2/tasks/{legacy}/plan", json=body, headers=pm)
    assert absent.json()["proof_request"] is None

    def release(task_id, revision):
        return client.post(f"/api/v2/tasks/{task_id}/actions/release", headers=pm,
                           json={"revision": revision, "notes": "Release the fixture task"})

    absent_release = release(legacy, 1)
    if proofs == "false":
        assert absent_release.status_code == 200, absent_release.text
        absent_context = client.get(f"/api/v2/tasks/{legacy}/context?responsibility=developer", headers=developer)
        assert absent_context.status_code == 200
        assert "proof_request" not in absent_context.json()
    else:
        assert absent_release.status_code == 409
        assert absent_release.json()["detail"] == "Release requires a nonblank proof request"
        assert client.get(f"/api/v2/tasks/{legacy}/plan", headers=pm).json() == absent.json()

    assert client.put(plan, json={**body, "proof_request": PROOF_REQUEST}, headers=developer).status_code == 403
    assert client.put(plan, json={**body, "proof_request": {"url": "not plain text"}}, headers=pm).status_code == 422
    blank = client.put(plan, json={**body, "proof_request": " \n\t "}, headers=pm)
    assert blank.json()["proof_request"] is None
    if proofs != "false":
        assert release(target, 1).status_code == 409

    update = {"revision": 1, "priority": 50, "proof_request": PROOF_REQUEST}
    recorded = client.put(plan, json=update, headers=pm)
    assert recorded.json()["proof_request"] == PROOF_REQUEST
    assert client.put(plan, json={**update, "proof_request": None}, headers=pm).status_code == 409
    cleared = client.put(plan, json={"revision": 2, "priority": 50, "proof_request": None}, headers=pm)
    assert cleared.json()["proof_request"] is None
    if proofs != "false":
        assert release(target, 3).status_code == 409
    restored = client.put(plan, json={**update, "revision": 3}, headers=pm)
    assert restored.json()["proof_request"] == PROOF_REQUEST
    retained = client.put(plan, json={"revision": 4, "priority": 51}, headers=pm)
    assert retained.json()["proof_request"] == PROOF_REQUEST
    ready = release(target, 5)
    assert ready.status_code == 200, ready.text
    assert ready.json()["proof_request"] == PROOF_REQUEST
    assert client.put(plan, json={**update, "revision": 6, "proof_request": None}, headers=pm).status_code == 409

    context_path = f"/api/v2/tasks/{target}/context"
    context = client.get(context_path, params={"responsibility": "developer"}, headers=developer)
    assert context.status_code == 200
    assert context.json()["proof_request"] == PROOF_REQUEST
    assert client.get(context_path, params={"responsibility": "developer"}, headers=orchestrator).status_code == 404
    matched = client.get(f"{inventory}/tasks/{target}/models", params={"responsibility": "developer"},
                         headers=orchestrator)
    assert matched.status_code == 200, matched.text
    if model_capability == "false":
        assert "model_requirement" not in context.json()
        assert matched.json()["models"] == available
    else:
        assert context.json()["model_requirement"] == REQUIREMENTS["developer"]
        assert matched.json()["reason"] == "requirements_unmet"
        assert matched.json()["models"] == []

    with Session(engine) as session:
        # The submission route will supply this transition in a later milestone.
        session.get(Task, target).status = TaskStatus.DEV_DONE
        session.commit()
    qa = client.get(context_path, params={"responsibility": "qa"}, headers=headers["qa"])
    assert qa.status_code == 200
    assert qa.json()["proof_request"] == PROOF_REQUEST


def test_additive_proof_upgrade_preserves_released_task_without_request(board):
    engine, tokens, target, *_ = board
    headers = _prepare_context_and_credentials(engine, tokens, target)
    table = TaskProofRequest.__table__
    table.drop(engine)
    with Session(engine) as session:
        session.add(TaskPlan(task_id=target, priority=50))
        session.get(Task, target).status = TaskStatus.CREATED
        session.commit()

    prior_tables = set(inspect(engine).get_table_names())
    SQLModel.metadata.create_all(engine)
    SQLModel.metadata.create_all(engine)
    assert set(inspect(engine).get_table_names()) == prior_tables | {table.name}
    assert "ON DELETE CASCADE" in str(CreateTable(table).compile(dialect=mysql.dialect()))

    client = TestClient(app)
    task = f"/api/v2/tasks/{target}"
    plan = client.get(f"{task}/plan", headers=headers["pm"])
    assert plan.status_code == 200
    assert plan.json()["revision"] == 1
    assert plan.json()["proof_request"] is None
    context = client.get(f"{task}/context?responsibility=developer", headers=headers["developer"])
    assert context.status_code == 200
    assert context.json()["status"] == "created"
    assert "proof_request" not in context.json()
