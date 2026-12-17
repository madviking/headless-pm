"""Verify reservation and claim behavior against disposable SQLite."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable
from sqlmodel import Session, SQLModel, select

from src.main import app
from src.models.assignment import (
    AssignmentDispatch, AssignmentHold, AssignmentLease, AssignmentProgress, AssignmentQueue,
    AssignmentReconciliation,
)
from src.models.enums import TaskStatus
from src.models.identity import IdentityResponsibility, Responsibility
from src.models.models import Changelog, Task
from src.services import assignment, orchestrator_inventory
from src.services.assignment_context import ContextPolicyInput, publish_instructions, set_task_context
from src.services.identity_service import authenticate_credential, issue_credential
from tests.test_v2_task_planning import board


INVENTORY_URL = "/api/v2/orchestrator/sessions/example"
RESERVATION_URL = f"{INVENTORY_URL}/assignments"
INVENTORY = {
    "host": "isolated",
    "provider": "example",
    "available_concurrency": 1,
    "models": [{"model_id": "example-model", "capability": "advanced", "reasoning_efforts": ["high"]}],
}
REQUIREMENT = {"minimum_capability": "advanced", "reasoning_effort": "high"}
PROOF = "Demonstrate the reserved stage with isolated clients."


@pytest.fixture
def dispatch_board(board, monkeypatch):
    engine, initial, target, legacy, verified, *_ = board
    tokens = dict(initial)
    with Session(engine) as session:
        for name, roles, legacy_id in (
            ("alternative", (Responsibility.DEVELOPER,), None),
            ("mixed", (Responsibility.DEVELOPER, Responsibility.QA), "legacy-dev"),
            ("reviewer", (Responsibility.QA,), None),
            ("first", (IdentityResponsibility.ORCHESTRATOR,), None),
            ("second", (IdentityResponsibility.ORCHESTRATOR,), None),
        ):
            tokens[name] = issue_credential(session, name, roles, legacy_id)[1]
        identities = {name: authenticate_credential(session, token).identity_id for name, token in tokens.items()}
        for role in (Responsibility.DEVELOPER, Responsibility.QA):
            publish_instructions(session, role, 1, f"Scoped {role.value} instructions")
            for task_id in (target, legacy):
                set_task_context(session, task_id, role, ContextPolicyInput(
                    instruction_version=1, acceptance_criteria=[f"Verify {role.value}"],
                    references=[f"docs/{role.value}.md"],
                ))
    monkeypatch.setenv("MODEL_CAPABILITY_ENABLED", "true")
    monkeypatch.setenv("PROOFS_ENABLED", "true")
    clients = {name: TestClient(app, headers={"X-API-Key": token}) for name, token in tokens.items()}
    yield engine, clients, identities, target, legacy, verified
    for client in clients.values():
        client.close()


def release(pm, task_id, priority=50, prerequisites=(), requirement=REQUIREMENT):
    task_url = f"/api/v2/tasks/{task_id}"
    plan = pm.put(f"{task_url}/plan", json={
        "revision": 0, "priority": priority, "prerequisites": list(prerequisites),
        "model_requirements": {"developer": requirement, "qa": requirement}, "proof_request": PROOF,
    })
    assert plan.status_code == 200, plan.text
    result = pm.post(f"{task_url}/actions/release", json={"revision": 1, "notes": "Release fixture"})
    assert result.status_code == 200, result.text


def reserve(orchestrator, run_id, worker, **fields):
    response = orchestrator.post(RESERVATION_URL, json={
        "run_id": run_id, "worker_identity_id": worker, **fields,
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_two_orchestrators_race_and_only_intended_worker_claims_once(dispatch_board):
    engine, clients, ids, task_id, *_ = dispatch_board
    release(clients["pm"], task_id)
    for actor in ("first", "second"):
        assert clients[actor].put(INVENTORY_URL, json=INVENTORY).status_code == 200
    barrier = Barrier(2)

    def race(actor, worker):
        barrier.wait(timeout=5)
        return actor, worker, reserve(clients[actor], "race", ids[worker])

    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [pool.submit(race, "first", "developer"), pool.submit(race, "second", "alternative")]
        outcomes = [call.result(timeout=10) for call in calls]
    assert sorted(result["status"] for _, _, result in outcomes) == ["idle", "reserved"]
    winner, worker, reserved = next(outcome for outcome in outcomes if outcome[2]["status"] == "reserved")
    _, outsider, denied = next(outcome for outcome in outcomes if outcome[2]["status"] == "idle")
    assert denied == {"status": "idle", "reason": "no_eligible_stage"}
    assert set(reserved) == {
        "status", "assignment_id", "responsibility", "provider", "model_id", "reasoning_effort",
        "model_requirement", "expires_at",
    }
    assert reserved["model_requirement"] == REQUIREMENT
    assert reserved["reasoning_effort"] == "high"
    assert reserve(clients[winner], "race", ids[worker]) == reserved
    assignment_url = f"/api/v2/assignments/{reserved['assignment_id']}"
    task_url = f"/api/v2/tasks/{task_id}"
    for actor in (winner, outsider, "pm"):
        assert clients[actor].get(f"{assignment_url}/context").status_code == 404
        assert clients[actor].post(f"{assignment_url}/claim").status_code == 404
    for actor in (worker, outsider):
        assert clients[actor].get(f"{task_url}/context?responsibility=developer").status_code == 404
    assert clients["pm"].post(f"{task_url}/actions/block", json={
        "revision": 2, "notes": "Active reservation blocks plan changes.",
    }).status_code == 409
    assert clients[worker].get(f"{assignment_url}/context").status_code == 409
    assert TestClient(app).post(f"{assignment_url}/claim").status_code == 401
    assert clients[outsider].get("/api/v1/tasks").status_code == 401

    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(lambda _: clients[worker].post(f"{assignment_url}/claim"), range(2)))
    assert sorted(claim.status_code for claim in claims) == [200, 409]
    context = next(claim.json() for claim in claims if claim.status_code == 200)
    assert context["task_id"] == task_id
    assert context["instructions"] == "Scoped developer instructions"
    assert context["acceptance_criteria"] == ["Verify developer"]
    assert context["proof_request"] == PROOF
    assert context["references"] == ["docs/developer.md"]
    assert context["allowed_actions"] == ["get_context", "report_progress", "report_blocker", "complete_assignment"]
    assert context["project"]["database_type"] == "sqlite"
    assert clients[worker].get(f"{assignment_url}/context").json() == context
    assert clients[outsider].get(f"{assignment_url}/context").status_code == 404
    with Session(engine) as session:
        hold = session.get(AssignmentHold, task_id)
        assert hold.worker_identity_id == ids[worker]
        assert session.get(AssignmentDispatch, hold.dispatch_id).claimed_at is not None
        assert session.get(Task, task_id).status == TaskStatus.CREATED


def test_lost_launch_expires_without_silently_releasing_the_stage(dispatch_board, monkeypatch):
    engine, clients, ids, task_id, *_ = dispatch_board
    now = datetime(2026, 12, 17)
    monkeypatch.setattr(assignment, "_utcnow", lambda: now)
    monkeypatch.setattr(orchestrator_inventory, "_utcnow", lambda: now)
    orchestrator = clients["first"]
    assert orchestrator.put(INVENTORY_URL, json=INVENTORY).status_code == 200
    initial_idle = reserve(orchestrator, "idle", ids["developer"])
    assert initial_idle == {"status": "idle", "reason": "no_eligible_stage"}
    release(clients["pm"], task_id)
    assert reserve(orchestrator, "idle", ids["developer"]) == initial_idle
    result = reserve(orchestrator, "lost", ids["developer"])

    now += assignment.RESERVATION_TTL
    assert reserve(orchestrator, "lost", ids["developer"]) == result
    assert reserve(orchestrator, "stale", ids["developer"]) == {
        "status": "idle", "reason": "inventory_unavailable",
    }
    assert clients["second"].put(INVENTORY_URL, json=INVENTORY).status_code == 200
    assert reserve(clients["second"], "another", ids["alternative"]) == {
        "status": "idle", "reason": "recovery_required",
    }
    assert clients["developer"].post(f"/api/v2/assignments/{result['assignment_id']}/claim").status_code == 409
    with Session(engine) as session:
        hold = session.get(AssignmentHold, task_id)
        assert hold.dispatch_id == result["assignment_id"]
        assert session.get(AssignmentDispatch, hold.dispatch_id).claimed_at is None


def test_duplicate_run_is_atomic_even_when_a_second_stage_could_be_reserved(dispatch_board):
    engine, clients, ids, first, second, _ = dispatch_board
    release(clients["pm"], first)
    release(clients["pm"], second)
    orchestrator = clients["first"]
    assert orchestrator.put(INVENTORY_URL, json={**INVENTORY, "available_concurrency": 2}).status_code == 200
    barrier = Barrier(2)

    def reserve_run(worker):
        barrier.wait(timeout=5)
        return reserve(orchestrator, "duplicate-run", ids[worker])

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reserve_run, ("developer", "alternative")))
    assert results[0] == results[1]
    with Session(engine) as session:
        assert len(session.exec(select(AssignmentDispatch)).all()) == 1
        hold = session.exec(select(AssignmentHold)).one()
        assert hold.task_id == first
        assert hold.dispatch_id == results[0]["assignment_id"]


def test_model_matching_idle_and_capability_switch(dispatch_board, monkeypatch):
    _, clients, ids, task_id, *_ = dispatch_board
    release(clients["pm"], task_id)
    orchestrator = clients["first"]
    inventory = {**INVENTORY, "models": [{**INVENTORY["models"][0], "reasoning_efforts": ["xhigh"]}]}
    assert orchestrator.put(INVENTORY_URL, json=inventory).status_code == 200
    mismatch = reserve(orchestrator, "unsupported", ids["developer"])
    assert mismatch == {"status": "idle", "reason": "requirements_unmet"}
    assert clients["developer"].post(RESERVATION_URL, json={
        "run_id": "denied", "worker_identity_id": ids["developer"],
    }).status_code == 403
    assert reserve(orchestrator, "wrong-grant", ids["pm"]) == {"status": "idle", "reason": "worker_unavailable"}
    monkeypatch.setenv("MODEL_CAPABILITY_ENABLED", "false")
    assert reserve(orchestrator, "unsupported", ids["developer"]) == mismatch
    result = reserve(orchestrator, "disabled", ids["developer"], model_id="example-model", reasoning_effort="xhigh")
    assert result["status"] == "reserved"
    assert result["reasoning_effort"] == "xhigh"
    assert "model_requirement" not in result
    payload = clients["developer"].post(f"/api/v2/assignments/{result['assignment_id']}/claim").json()
    assert payload["proof_request"] == PROOF
    assert "model_requirement" not in payload


def test_priority_prerequisites_and_separate_workload_limits(dispatch_board):
    engine, clients, ids, high, low, verified = dispatch_board
    release(clients["pm"], high, priority=90, prerequisites=[verified])
    release(clients["pm"], low, priority=30)
    with Session(engine) as session:
        prerequisite = session.get(Task, verified)
        prerequisite.status = TaskStatus.DEV_DONE
        session.commit()
    first, second = clients["first"], clients["second"]
    assert first.put(INVENTORY_URL, json=INVENTORY).status_code == 200
    assert second.put(INVENTORY_URL, json=INVENTORY).status_code == 200
    low_result = reserve(first, "one", ids["developer"])
    assert clients["developer"].post(
        f"/api/v2/assignments/{low_result['assignment_id']}/claim",
    ).json()["task_id"] == low
    with Session(engine) as session:
        prerequisite = session.get(Task, verified)
        prerequisite.status = TaskStatus.QA_DONE
        session.commit()
    assert reserve(first, "two", ids["alternative"]) == {"status": "idle", "reason": "no_available_slots"}
    assert reserve(second, "three", ids["developer"]) == {"status": "idle", "reason": "worker_unavailable"}
    high_result = reserve(second, "four", ids["alternative"])
    assert clients["alternative"].post(f"/api/v2/assignments/{high_result['assignment_id']}/claim").json()[
        "task_id"
    ] == high


def test_orders_multiple_eligible_stages_by_descending_priority(dispatch_board):
    _, clients, ids, low, high, _ = dispatch_board
    release(clients["pm"], low, priority=10)
    release(clients["pm"], high, priority=90)
    assert clients["first"].put(INVENTORY_URL, json=INVENTORY).status_code == 200
    result = reserve(clients["first"], "priority", ids["developer"])
    assert clients["developer"].post(f"/api/v2/assignments/{result['assignment_id']}/claim").json()[
        "task_id"
    ] == high


def test_qa_excludes_contributors_and_requires_attribution(dispatch_board):
    engine, clients, ids, task_id, *_ = dispatch_board
    release(clients["pm"], task_id)
    with Session(engine) as session:
        # Supply a submitted-stage fixture. The gated submission API belongs to #9.
        session.get(Task, task_id).status = TaskStatus.DEV_DONE
        session.commit()
    assert clients["first"].put(INVENTORY_URL, json=INVENTORY).status_code == 200
    assert reserve(clients["first"], "unknown", ids["reviewer"])["reason"] == "no_eligible_stage"
    with Session(engine) as session:
        session.add(Changelog(task_id=task_id, old_status=TaskStatus.UNDER_WORK, new_status=TaskStatus.DEV_DONE,
                              changed_by="legacy-dev"))
        session.commit()
    assert reserve(clients["first"], "contributor", ids["mixed"])["reason"] == "no_eligible_stage"
    result = reserve(clients["first"], "independent", ids["reviewer"])
    assert result["responsibility"] == "qa"
    url = f"/api/v2/assignments/{result['assignment_id']}/claim"
    assert clients["mixed"].post(url).status_code == 404
    assert clients["reviewer"].post(url).json()["references"] == ["docs/qa.md"]


def test_qa_excludes_a_v2_worker_from_a_previous_developer_attempt(dispatch_board):
    engine, clients, ids, task_id, *_ = dispatch_board
    release(clients["pm"], task_id)
    orchestrator = clients["first"]
    assert orchestrator.put(INVENTORY_URL, json=INVENTORY).status_code == 200
    result = reserve(orchestrator, "development", ids["mixed"])
    url = f"/api/v2/assignments/{result['assignment_id']}/claim"
    assert clients["mixed"].post(url).status_code == 200
    with Session(engine) as session:
        # Model a retired hold and subsequent submission for this eligibility check.
        session.delete(session.get(AssignmentHold, task_id))
        session.get(Task, task_id).status = TaskStatus.DEV_DONE
        session.commit()
    assert reserve(orchestrator, "contributor", ids["mixed"])["reason"] == "no_eligible_stage"
    assert reserve(orchestrator, "independent", ids["reviewer"])["responsibility"] == "qa"


def test_assignment_tables_are_additive(dispatch_board):
    engine, _, _, task_id, *_ = dispatch_board
    tables = [model.__table__ for model in (
        AssignmentQueue, AssignmentDispatch, AssignmentHold, AssignmentLease, AssignmentProgress, AssignmentReconciliation,
    )]
    for table in reversed(tables):
        table.drop(engine)
    before = set(inspect(engine).get_table_names())
    SQLModel.metadata.create_all(engine)
    SQLModel.metadata.create_all(engine)
    assert set(inspect(engine).get_table_names()) == before | {table.name for table in tables}
    with Session(engine) as session:
        assert session.exec(select(AssignmentQueue.id)).all() == [1]
        assert session.get(Task, task_id).status == TaskStatus.PENDING
    for table in tables:
        assert f"CREATE TABLE {table.name}" in str(CreateTable(table).compile(dialect=mysql.dialect()))
