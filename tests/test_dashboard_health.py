"""Replay workflow diagnostics against the disposable v2 REST project."""

from contextlib import closing
from datetime import timedelta
import json
import os
from pathlib import Path
import socket
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import event
from sqlmodel import Session, select

from src.main import app
from src.models.assignment import AssignmentLease
from src.models.document_enums import ServiceStatus
from src.models.enums import AgentRole, DifficultyLevel
from src.models.identity import Credential, Responsibility
from src.models.models import Agent, Service
from src.services import assignment, orchestrator_inventory
from src.services.identity_service import issue_credential, revoke_credential
from tests.test_v2_assignment_dispatch import INVENTORY, INVENTORY_URL, dispatch_board, release, reserve
from tests.test_v2_assignment_recovery import RESTARTED, assignment_url, clock
from tests.test_v2_task_planning import board


HEALTH = "/api/v2/dashboard/health"
PRIVATE = "fixture-private-data"


@pytest.fixture
def observe(dispatch_board, request):
    engine, clients, *_ = dispatch_board
    samples = {}

    def read(label, *, client=clients["pm"], status=200):
        statements = []

        def sql(_conn, _cursor, statement, _params, _context, _many):
            statements.append(statement.strip().split()[0].upper())

        event.listen(engine, "before_cursor_execute", sql)
        try:
            with patch.object(socket.socket, "connect", side_effect=AssertionError("Unexpected outbound connection")), \
                    patch.object(socket, "getaddrinfo", side_effect=AssertionError("Unexpected URL resolution")):
                response = client.get(HEALTH)
        finally:
            event.remove(engine, "before_cursor_execute", sql)
        assert set(statements) <= {"SELECT", "BEGIN"}
        assert response.status_code == status, response.text
        assert PRIVATE not in response.text
        assert all(scoped.headers["X-API-Key"] not in response.text for scoped in clients.values())
        if status == 200:
            assert response.headers["Cache-Control"] == "private, no-store"
        samples[label] = {"http_status": status, "sql_operations": sorted(set(statements)), "body": response.json()}
        return response.json()

    yield read
    evidence = os.environ.get("HEADLESS_PM_HEALTH_PROOF")
    if evidence:
        Path(evidence, f"{request.node.name}.json").write_text(json.dumps(samples, indent=2) + "\n")


def test_quiet_board_and_inventory_recovery(dispatch_board, clock, observe):
    engine, clients, _, task, second, _ = dispatch_board
    pm, owner = clients["pm"], clients["first"]
    now = orchestrator_inventory._utcnow()
    with Session(engine) as session:
        session.add(Agent(agent_id="long-quiet-worker", role=AgentRole.BACKEND_DEV,
                          level=DifficultyLevel.SENIOR, last_seen=now - timedelta(days=30)))
        session.commit()
    assert observe("quiet-before-release")["workflow"]["state"] == "idle"
    assert owner.put(INVENTORY_URL, json=INVENTORY).is_success
    clock(orchestrator_inventory.INVENTORY_TTL)
    idle = observe("quiet-with-old-agent-and-inventory")["workflow"]
    assert idle["state"] == "idle" and idle["issues"] == [] and idle["released"] == 0

    release(pm, task, priority=60)
    release(pm, second)
    stale = observe("released-at-exact-inventory-expiry")["workflow"]
    issue, = stale["issues"]
    assert issue["code"] == "stale_inventory" and issue["task_ids"] == [task, second]
    assert issue["evidence_at"] == "2026-12-17T12:00:00Z"
    assert [row["session_id"] for row in issue["sessions"]] == ["example"]
    assert owner.put(INVENTORY_URL, json={**INVENTORY, "models": []}).is_success
    assert observe("refreshed-but-no-models")["workflow"]["issues"][0]["code"] == "no_launchable_models"
    assert owner.put(INVENTORY_URL, json={**INVENTORY, "models": [
        {"model_id": "missing-capability", "capability": "standard", "reasoning_efforts": ["high"]},
        {"model_id": "missing-effort", "capability": "advanced", "reasoning_efforts": ["medium"]},
    ]}).is_success
    incompatible = observe("fresh-but-incompatible")["workflow"]
    issue, = incompatible["issues"]
    assert issue["code"] == "incompatible_model" and issue["task_ids"] == [task, second]
    assert issue["model_requirement"] == {"minimum_capability": "advanced", "reasoning_effort": "high"}
    assert owner.put(INVENTORY_URL, json={**INVENTORY, "available_concurrency": 0}).is_success
    assert observe("compatible-with-no-advertised-capacity")["workflow"]["issues"][0]["code"] == "no_advertised_capacity"
    assert owner.put(INVENTORY_URL, json=INVENTORY).is_success
    ready = observe("inventory-restored")["workflow"]
    assert ready["state"] == "ready" and ready["ready"] == 2 and ready["issues"] == []


def test_missing_inventory_mixed_work_and_expired_ownership(dispatch_board, clock, observe):
    _, clients, ids, task, second, _ = dispatch_board
    pm, owner, worker = (clients[key] for key in ("pm", "first", "developer"))
    release(pm, task, priority=60)
    release(pm, second)
    missing = observe("released-without-inventory")["workflow"]
    assert missing["state"] == "blocked" and missing["blocked"] == 2
    issue, = missing["issues"]
    assert issue["code"] == "missing_inventory" and issue["evidence_at"] is None
    assert owner.put(INVENTORY_URL, json=INVENTORY).is_success
    task_url = f"/api/v2/tasks/{second}"
    assert pm.post(f"{task_url}/actions/block", json={"revision": 2, "notes": PRIVATE}).is_success
    mixed = observe("pm-blocker-beside-eligible-work")["workflow"]
    assert mixed["state"] == "ready" and mixed["ready"] == mixed["blocked"] == 1
    assert mixed["issues"][0]["code"] == "plan_blocked" and mixed["issues"][0]["task_ids"] == [second]
    assert pm.post(f"{task_url}/actions/unblock", json={"revision": 3, "notes": "Fixture unblocked"}).is_success
    reservation = reserve(owner, "sample-launch", ids["developer"])
    assert reservation["status"] == "reserved"
    reserved = observe("healthy-busy-reserved")["workflow"]
    assert reserved["state"] == "active" and reserved["issues"] == [] and reserved["waiting"] == 1
    assert reserved["assignments"][0]["state"] == "reserved"
    claim = worker.post(f"{assignment_url(reservation)}/claim")
    assert claim.is_success
    clock(assignment.CLAIM_TTL - timedelta(microseconds=1))
    assert owner.put(INVENTORY_URL, json=INVENTORY).is_success
    live = observe("healthy-busy-claimed-before-expiry")["workflow"]
    live_assignment, = live["assignments"]
    assert live["state"] == "active" and live["active"] == 1 and live["waiting"] == 1
    assert live_assignment["state"] == "claimed" and live_assignment["expires_at"] == claim.json()["expires_at"]
    assert live_assignment["execution_id"] is not None
    clock(timedelta(microseconds=1))
    expired = observe("at-worker-lease-expiry")["workflow"]
    assert expired["state"] == "blocked" and expired["active"] == 0 and expired["waiting"] == 1
    assert expired["assignments"][0]["state"] == "lost_child"
    issue, = expired["issues"]
    assert issue["code"] == "expired_ownership" and issue["task_ids"] == [task]
    assert issue["evidence_at"] == claim.json()["expires_at"]
    assert observe("same-expiry-on-repeat-read")["workflow"] == expired
    recover = f'{INVENTORY_URL}/recovery/{reservation["assignment_id"]}'
    assert owner.post(recover, json={"state": "lost_child"}).json()["outcome"] == "released"
    recovered = observe("after-explicit-reconciliation")["workflow"]
    assert recovered["ready"] == 2 and recovered["issues"] == recovered["assignments"] == []


def test_missing_worker_lease_preserves_hold_and_dispatch_readiness(dispatch_board, clock, observe):
    engine, clients, ids, task, second, _ = dispatch_board
    pm, owner, worker = (clients[key] for key in ("pm", "first", "developer"))
    inventory = {**INVENTORY, "available_concurrency": 2}
    release(pm, task, priority=60)
    release(pm, second)
    assert owner.put(INVENTORY_URL, json=inventory).is_success
    reservation = reserve(owner, "sample-missing-lease", ids["developer"])
    clock(timedelta(minutes=2))
    claim = worker.post(f"{assignment_url(reservation)}/claim")
    assert claim.is_success
    assignment_id = reservation["assignment_id"]
    claim_expiry = claim.json()["expires_at"]
    intact = observe("claimed-with-worker-lease")["workflow"]
    assert intact["active"] == intact["ready"] == 1
    claimed, = intact["assignments"]
    assert claimed["state"] == "claimed" and claimed["expires_at"] == claim_expiry

    with Session(engine) as session:
        lease = session.get(AssignmentLease, assignment_id)
        assert lease is not None
        lease_fields = lease.model_dump()
        session.delete(lease)
        session.commit()

    before = observe("missing-lease-before-reservation-expiry")["workflow"]
    assert before["state"] == "ready" and before["ready"] == 1 and before["waiting"] == 0
    clock(assignment.RESERVATION_TTL - timedelta(minutes=2))
    assert owner.put(INVENTORY_URL, json=inventory).is_success
    at_deadline = observe("missing-lease-at-reservation-expiry")["workflow"]
    assert at_deadline["state"] == "blocked" and at_deadline["ready"] == 0 and at_deadline["waiting"] == 1
    assert reserve(owner, "sample-dispatch-gate", ids["alternative"]) == {
        "status": "idle", "reason": "recovery_required",
    }
    for workflow in (before, at_deadline):
        assert workflow["active"] == 0 and workflow["blocked"] == 1 and workflow["released"] == 2
        hold, = workflow["assignments"]
        assert hold == {**claimed, "state": "unknown", "expires_at": None}
        issue, = workflow["issues"]
        assert issue["code"] == "missing_worker_lease" and issue["task_ids"] == [task]
        assert issue["assignment_id"] == assignment_id
        assert issue["evidence_at"] == "2026-12-17T12:02:00Z"
        assert issue["responsible_role"] == "orchestrator"
        assert "worker lease is missing" in issue["reason"] and "Check the worker session" in issue["next_step"]

    with Session(engine) as session:
        session.add(AssignmentLease(**lease_fields))
        session.commit()
    restored = observe("same-claim-with-restored-worker-lease")["workflow"]
    assert restored["active"] == restored["ready"] == 1 and restored["blocked"] == 0
    assert restored["assignments"] == [claimed] and restored["issues"] == []


def test_no_independent_reviewer_until_credentialed_outsider(dispatch_board, clock, observe, tmp_path):
    engine, clients, ids, task, second, _ = dispatch_board
    pm, owner, contributor = (clients[key] for key in ("pm", "first", "mixed"))
    release(pm, task, priority=60)
    release(pm, second)
    assert owner.put(INVENTORY_URL, json=INVENTORY).is_success
    reservation = reserve(owner, "development", ids["mixed"])
    url = assignment_url(reservation)
    claim = contributor.post(f"{url}/claim")
    assert claim.is_success, claim.text
    proof = tmp_path / "sample.md"
    proof.write_text("Synthetic sample for the disposable task.\n")
    complete = contributor.post(f"{url}/complete", headers={"X-Assignment-Token": claim.headers["X-Assignment-Token"]}, json={
        "request_id": "submit", "contribution": PRIVATE, "base": "fixture", "revision": "fixture-review",
        "proof_ref": str(proof), "test_results": [], "gaps": [],
    })
    assert complete.is_success, complete.text
    assert observe("eligible-reviewer-before-revocation")["workflow"]["ready"] == 2
    with Session(engine) as session:
        credential = session.exec(select(Credential).where(Credential.identity_id == ids["reviewer"])).one()
        revoke_credential(session, credential.id)
    result = observe("contributor-is-only-remaining-qa-identity")["workflow"]
    assert result["state"] == "ready" and result["blocked"] == result["ready"] == 1
    issue, = result["issues"]
    assert issue["code"] == "no_independent_reviewer" and issue["task_ids"] == [task]
    observe("revoked-reviewer-denied", client=clients["reviewer"], status=401)
    with Session(engine) as session:
        issue_credential(session, "independent outsider", [Responsibility.QA])
    result = observe("after-independent-reviewer-provisioning")["workflow"]
    assert result["ready"] == 2 and result["blocked"] == 0 and result["issues"] == []


def test_partial_sources_and_access_boundary(dispatch_board, clock, observe):
    engine, clients, *_ = dispatch_board
    now = orchestrator_inventory._utcnow()
    with Session(engine) as session:
        session.add(Service(service_name="fixture runner", owner_agent_id=PRIVATE,
                            ping_url=f"https://{PRIVATE}.invalid/probe", meta_data={"key": PRIVATE},
                            status=ServiceStatus.DOWN, last_ping_at=now - timedelta(minutes=5),
                            last_ping_success=False, last_heartbeat=now - timedelta(minutes=6)))
        session.commit()
    registered = observe("recorded-service-failure-and-idle-workflow")
    assert registered["workflow"]["state"] == "idle"
    assert registered["api"]["status"] == registered["service_registry"]["status"] == "available"
    assert registered["services"] == [dict(name="fixture runner", status="down", observed_at="2026-12-17T11:55:00Z", source="ping")]
    for table, field, section in (("service", "services", "service_registry"),
                                  ("v2_task_plan", "workflow", "workflow_data")):
        with engine.begin() as connection:
            connection.exec_driver_sql(f"ALTER TABLE {table} RENAME TO isolated_unavailable_{table}")
        missing = observe(f"unavailable-{section}")
        assert missing[field] is None and missing[section]["status"] == "unavailable"
        assert missing["workflow" if field == "services" else "services"] == registered[
            "workflow" if field == "services" else "services"]
        with engine.begin() as connection:
            connection.exec_driver_sql(f"ALTER TABLE isolated_unavailable_{table} RENAME TO {table}")
    assert observe("both-sources-restored") == registered
    for role in ("developer", "reviewer", "mixed", "first", "second"):
        observe(f"forbidden-{role}", client=clients[role], status=403)
    with Session(engine) as session:
        combined = issue_credential(session, "combined caller", [Responsibility.PM, Responsibility.QA])[1]
    with closing(TestClient(app, headers={"X-API-Key": combined})) as broad_grant:
        assert observe("forbidden-combined-pm", client=broad_grant, status=403) == {"detail": "PM responsibility required"}
    with closing(TestClient(app)) as anonymous:
        observe("missing-credential", client=anonymous, status=401)
    assert clients["pm"].post(HEALTH).status_code == 405


def test_live_hold_for_adopted_session_and_expired_launch(dispatch_board, clock, observe):
    _, clients, ids, task, second, _ = dispatch_board
    pm, owner = clients["pm"], clients["first"]
    release(pm, task, priority=60)
    release(pm, second)
    clock(-timedelta(minutes=1))
    assert owner.put(INVENTORY_URL, json=INVENTORY).is_success
    clock(timedelta(minutes=1))
    reservation = reserve(owner, "original", ids["developer"])
    clock(timedelta(minutes=4))
    assert owner.put(RESTARTED, json=INVENTORY).is_success
    new_session = observe("live-hold-needs-reconciliation-in-new-session")["workflow"]
    assert new_session["issues"][0]["code"] == "session_reconciliation_required"
    recovery = f'{RESTARTED}/recovery/{reservation["assignment_id"]}'
    assert owner.post(recovery, json={"state": "reserved"}).json()["outcome"] == "observed"
    adopted = observe("adopted-hold-consumes-slot")["workflow"]
    assert adopted["state"] == "active" and adopted["waiting"] == 1 and not adopted["issues"]
    clock(timedelta(minutes=1))
    lost = observe("at-unclaimed-reservation-expiry")["workflow"]
    assert lost["assignments"][0]["state"] == "lost_launch" and lost["issues"][0]["code"] == "expired_ownership"
    assert owner.post(recovery, json={"state": "lost_launch"}).json()["outcome"] == "released"
    assert observe("lost-launch-recovered")["workflow"]["ready"] == 2
