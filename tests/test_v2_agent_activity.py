"""Verify the scoped dashboard projection with disposable v2 assignments."""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient
from sqlmodel import Session

from src.main import app
from src.models.assignment import AssignmentLease
from src.models.enums import AgentRole, DifficultyLevel
from src.models.models import Agent
from src.models.orchestrator import OrchestratorSession
from src.services import assignment
from tests.test_v2_assignment_dispatch import INVENTORY, INVENTORY_URL, dispatch_board, release, reserve
from tests.test_v2_assignment_recovery import clock
from tests.test_v2_task_planning import board


ACTIVITY = "/api/v2/dashboard/agent-activity"
PRIVATE_MARKER = "activity-fixture-private-marker"


def test_activity_tracks_holds_at_expiry_and_retains_successful_retry(dispatch_board, clock, tmp_path):
    engine, clients, ids, task, second_task, _ = dispatch_board
    pm, owner, worker = (clients[key] for key in ("pm", "first", "developer"))
    samples = {}

    def observe(label, client=pm, path=ACTIVITY, status=200):
        response = client.get(path)
        assert response.status_code == status, response.text
        assert PRIVATE_MARKER not in response.text
        for scoped in clients.values():
            assert scoped.headers["X-API-Key"] not in response.text
        if status == 200:
            assert response.headers["Cache-Control"] == "private, no-store"
        samples[label] = {"request": path, "status": status, "response": response.json()}
        return response.json()

    with Session(engine) as session:
        start = assignment._utcnow()
        for index in range(120):
            session.add(Agent(
                agent_id=f"old-registration-{index}", role=AgentRole.BACKEND_DEV,
                level=DifficultyLevel.SENIOR, last_seen=start - timedelta(days=2),
            ))
            session.add(OrchestratorSession(
                identity_id=ids["second"], session_id=f"old-inventory-{index}", session_key=f"{index:064x}",
                host=PRIVATE_MARKER, provider="fixture", available_concurrency=20, models=[],
                refreshed_at=start - timedelta(days=2),
            ))
        session.commit()

    empty = observe("stale-only")
    assert empty["capacity_state"] == "unknown"
    assert empty["sessions"] == empty["holds"] == empty["recent_attempts"] == []
    assert empty["counts"] == {
        "live_sessions": 0, "expired_sessions": 120, "reservations": 0, "active_claims": 0,
        "expired_holds": 0, "unknown_holds": 0, "finished_attempts": 0, "unknown_attempts": 0,
    }

    release(pm, task, priority=80)
    release(pm, second_task, priority=60)
    inventory = {**INVENTORY, "available_concurrency": 3, "host": PRIVATE_MARKER}
    assert owner.put(INVENTORY_URL, json=inventory).status_code == 200
    first = reserve(owner, "first-claim", ids["developer"])
    claim_path = f'/api/v2/assignments/{first["assignment_id"]}'
    claim = worker.post(f"{claim_path}/claim")
    assert claim.status_code == 200
    token = claim.headers["X-Assignment-Token"]
    progress = worker.post(f"{claim_path}/actions/progress", headers={"X-Assignment-Token": token},
                           json={"request_id": "private-progress", "notes": PRIVATE_MARKER})
    assert progress.status_code == 200
    assert reserve(owner, "first-claim", ids["developer"]) == first
    clock(timedelta(minutes=1))
    reserved = reserve(owner, "unclaimed", ids["alternative"])
    assert owner.put(INVENTORY_URL, json=inventory).status_code == 200
    clock(assignment.CLAIM_TTL - timedelta(minutes=1, microseconds=1))

    live = observe("pm-before-expiry")
    assert live["counts"] == {
        "live_sessions": 1, "expired_sessions": 120, "reservations": 1, "active_claims": 1,
        "expired_holds": 0, "unknown_holds": 0, "finished_attempts": 0, "unknown_attempts": 0,
    }
    session, = live["sessions"]
    assert session["orchestrator_id"] == ids["first"] and session["session_id"] == "example"
    assert session["advertised_slots"] == 3 and session["available_slots"] == 1
    assert session["models"][0]["reasoning_efforts"] == ["high"]
    claimed, = [hold for hold in live["holds"] if hold["state"] == "claimed"]
    assert claimed["assignment_id"] == first["assignment_id"] and claimed["run_id"] == "first-claim"
    assert claimed["task_id"] == task and claimed["actor_id"] == ids["developer"]
    assert claimed["responsibility"] == "developer" and claimed["attempt"] == 1
    assert claimed["session_id"] == "example" and claimed["orchestrator_id"] == ids["first"]
    assert claimed["session_state"] == "live" and claimed["execution_id"] is not None
    assert claimed["reserved_at"] == claimed["claimed_at"] and claimed["expires_at"] == claim.json()["expires_at"]
    assert claimed["submission_id"] is None
    assert claimed["selected_model"] == inventory["models"][0]["model_id"]
    assert claimed["last_progress_kind"] == "progress"
    assert claimed["last_progress_at"] == progress.json()["recorded_at"]
    assert claimed["observations"] == []
    reservation, = [hold for hold in live["holds"] if hold["state"] == "reserved"]
    assert reservation["assignment_id"] == reserved["assignment_id"] and reservation["task_id"] == second_task
    assert reservation["claimed_at"] is None and reservation["actor_id"] == ids["alternative"]
    assert token not in json.dumps(live)
    assert observe("limited-pm", path=f"{ACTIVITY}?limit=1")["counts"] == live["counts"]
    assert len(samples["limited-pm"]["response"]["holds"]) == 1
    assert observe("owner", owner)["holds"] == live["holds"]
    peer = observe("other-orchestrator", clients["second"])
    assert peer["sessions"] == peer["holds"] == peer["recent_attempts"] == []
    assert peer["counts"]["expired_sessions"] == 120
    assert owner.get("/api/v2/orchestrator/sessions").json()[0]["host"] == PRIVATE_MARKER
    assert pm.get("/api/v2/orchestrator/sessions").status_code == 403
    for role in ("developer", "reviewer", "mixed"):
        observe(f"denied-{role}", clients[role], status=403)
    with TestClient(app) as anonymous:
        observe("denied-missing", anonymous, status=401)

    clock(timedelta(microseconds=1))
    expired = observe("pm-at-claim-expiry")
    assert expired["observed_at"] == claimed["expires_at"]
    assert expired["counts"]["active_claims"] == 0 and expired["counts"]["expired_holds"] == 1
    assert expired["counts"]["reservations"] == 1
    stale, = [hold for hold in expired["holds"] if hold["state"] == "expired"]
    assert stale["execution_id"] == claimed["execution_id"]
    assert owner.post(f'{INVENTORY_URL}/recovery/{first["assignment_id"]}',
                      json={"state": "lost_child"}).json()["outcome"] == "released"

    retry = reserve(owner, "retry", ids["developer"])
    assert retry["assignment_id"] != first["assignment_id"]
    assert reserve(owner, "retry", ids["developer"]) == retry
    retry_path = f'/api/v2/assignments/{retry["assignment_id"]}'
    second_claim = worker.post(f"{retry_path}/claim")
    assert second_claim.status_code == 200
    proof = tmp_path / "private-proof.md"
    proof.write_text("Synthetic proof.\n")
    handoff = {
        "request_id": "submit", "contribution": PRIVATE_MARKER, "base": "fixture",
        "revision": "fixture-retry", "proof_ref": str(proof), "test_results": [], "gaps": [],
    }
    headers = {"X-Assignment-Token": second_claim.headers["X-Assignment-Token"]}
    submitted = worker.post(f"{retry_path}/complete", headers=headers, json=handoff)
    assert submitted.status_code == 200, submitted.text
    assert submitted.json() == worker.post(f"{retry_path}/complete", headers=headers, json=handoff).json()
    history = observe("pm-after-retry")
    assert history["counts"]["finished_attempts"] == 2 and history["counts"]["expired_holds"] == 0
    assert history["counts"]["active_claims"] == 0 and history["counts"]["reservations"] == 1
    newest, oldest = history["recent_attempts"]
    assert newest["attempt"] == 2 and newest["assignment_id"] == retry["assignment_id"]
    assert newest["submission_id"] == newest["execution_id"] == submitted.json()["execution_id"]
    assert newest["state"] == "finished" and newest["execution_state"] == "submitted"
    assert newest["task_id"] == oldest["task_id"] == task
    assert oldest["attempt"] == 1 and oldest["execution_id"] == claimed["execution_id"]
    assert oldest["execution_state"] == "lost_child" and oldest["submission_id"] is None
    assert str(proof) not in json.dumps(history)

    clock(timedelta(minutes=1))
    stale_capacity = observe("pm-at-inventory-expiry")
    assert stale_capacity["observed_at"] == session["expires_at"]
    assert stale_capacity["capacity_state"] == "unknown" and stale_capacity["sessions"] == []
    assert stale_capacity["counts"]["expired_sessions"] == 121
    assert stale_capacity["counts"]["expired_holds"] == 1
    assert all(attempt["session_state"] == "expired" for attempt in stale_capacity["recent_attempts"])
    assert pm.get(f"{ACTIVITY}?limit=0").status_code == 422
    assert pm.get(f"{ACTIVITY}?limit=101").status_code == 422
    assert token not in json.dumps(samples)
    assert second_claim.headers["X-Assignment-Token"] not in json.dumps(samples)
    if path := os.environ.get("HEADLESS_PM_ACTIVITY_PROOF"):
        Path(path).write_text(json.dumps(samples, indent=2) + "\n")


def test_session_ownership_and_model_bounds(dispatch_board, clock):
    _, clients, ids, *_ = dispatch_board
    first, second = clients["first"], clients["second"]
    many_efforts = [str(index) for index in range(30)]
    many_models = [
        {"model_id": f"model-{index}", "capability": "advanced", "reasoning_efforts": many_efforts}
        for index in range(30)
    ]
    assert first.put(INVENTORY_URL, json={**INVENTORY, "models": many_models}).status_code == 200
    clock(timedelta(seconds=1))
    assert second.put(INVENTORY_URL, json={**INVENTORY, "provider": "second-only"}).status_code == 200
    owner = first.get(ACTIVITY).json()
    assert owner["counts"]["live_sessions"] == 1 and owner["sessions"][0]["orchestrator_id"] == ids["first"]
    assert "second-only" not in json.dumps(owner)
    session, = owner["sessions"]
    assert len(session["models"]) == 25 and session["models_truncated"]
    assert all(len(model["reasoning_efforts"]) == 16 and model["efforts_truncated"] for model in session["models"])
    limited = clients["pm"].get(f"{ACTIVITY}?limit=1").json()
    assert limited["counts"]["live_sessions"] == 2 and len(limited["sessions"]) == 1
    assert limited["sessions"][0]["orchestrator_id"] == ids["second"]
    assert datetime.fromisoformat(limited["observed_at"]).tzinfo == timezone.utc


def test_missing_claim_signal_is_unknown(dispatch_board, clock):
    engine, clients, ids, task, *_ = dispatch_board
    release(clients["pm"], task)
    owner = clients["first"]
    assert owner.put(INVENTORY_URL, json=INVENTORY).status_code == 200
    dispatched = reserve(owner, "missing-lease", ids["developer"])
    assignment_id = dispatched["assignment_id"]
    assert clients["developer"].post(f"/api/v2/assignments/{assignment_id}/claim").status_code == 200
    with Session(engine) as session:
        # Simulate incomplete historical storage for a held claim.
        session.delete(session.get(AssignmentLease, assignment_id))
        session.commit()
    view = clients["pm"].get(ACTIVITY).json()
    assert view["counts"]["unknown_holds"] == 1
    assert view["counts"]["active_claims"] == view["counts"]["reservations"] == 0
    hold, = view["holds"]
    assert hold["assignment_id"] == assignment_id and hold["state"] == "unknown"
    assert hold["expires_at"] is None


def test_review_outcome_stays_with_its_orchestrator(dispatch_board, clock):
    _, clients, ids, task, *_ = dispatch_board
    pm, first, second = (clients[key] for key in ("pm", "first", "second"))
    assert first.put(INVENTORY_URL, json=INVENTORY).status_code == 200
    assert second.put(INVENTORY_URL, json=INVENTORY).status_code == 200
    release(pm, task)

    def claim(orchestrator, role, run):
        worker = clients[role]
        hold = reserve(orchestrator, run, ids[role])
        path = f'/api/v2/assignments/{hold["assignment_id"]}'
        response = worker.post(f"{path}/claim")
        assert response.status_code == 200
        return worker, path, {"X-Assignment-Token": response.headers["X-Assignment-Token"]}

    developer, path, token = claim(first, "developer", "first-contribution")
    observation = developer.post(f"{path}/execution", headers=token, json={
        "request_id": "observed", "phase": "started", "observed_model": "runtime-model",
        "observed_effort": "low", "contribution": PRIVATE_MARKER,
    })
    assert observation.status_code == 200
    submission = developer.post(f"{path}/complete", headers=token, json={
        "request_id": "submit", "contribution": PRIVATE_MARKER, "base": "fixture",
        "revision": "fixture-revision", "proof_ref": "https://example.test/fixture", "test_results": [], "gaps": [],
    })
    assert submission.status_code == 200
    submission_id = submission.json()["execution_id"]
    reviewer, path, token = claim(second, "reviewer", "second-review")
    review = reviewer.post(f"{path}/review", headers=token, json={
        "request_id": "verdict", "submission_id": submission_id, "verdict": "approved",
        "findings": PRIVATE_MARKER, "proof_access": "verified", "developer_rating": 5,
    })
    assert review.status_code == 200
    review_id = review.json()["execution_id"]
    pm_result = pm.get(ACTIVITY)
    assert PRIVATE_MARKER not in pm_result.text and "https://example.test/fixture" not in pm_result.text
    pm_attempts = pm_result.json()["recent_attempts"]
    contribution = next(attempt for attempt in pm_attempts if attempt["execution_id"] == submission_id)
    assert contribution["independent_review_id"] == review_id and contribution["verdict"] == "approved"
    assert contribution["observations"] == [{
        "phase": "started", "observed_provider": None, "observed_model": "runtime-model", "observed_effort": "low",
    }]
    own_contribution, = first.get(ACTIVITY).json()["recent_attempts"]
    assert own_contribution["execution_id"] == submission_id
    assert own_contribution["independent_review_id"] is None and own_contribution["verdict"] is None
    own_review, = second.get(ACTIVITY).json()["recent_attempts"]
    assert own_review["execution_id"] == review_id and own_review["verdict"] == "approved"
