"""Exercise restart and recovery through isolated, credential-scoped REST clients."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from src.main import app
from src.models.assignment import AssignmentHold, AssignmentProgress
from src.models.enums import TaskStatus
from src.models.models import Changelog, Task
from src.services import assignment, orchestrator_inventory
from tests.test_v2_assignment_dispatch import INVENTORY, INVENTORY_URL, dispatch_board, release, reserve
from tests.test_v2_task_planning import board


RESTARTED = "/api/v2/orchestrator/sessions/restarted"
TOKEN_HEADER = "X-Assignment-Token"


@pytest.fixture
def clock(monkeypatch):
    now = datetime(2026, 12, 17, 12)

    def advance(delta):
        nonlocal now
        now += delta

    monkeypatch.setattr(assignment, "_utcnow", lambda: now)
    monkeypatch.setattr(orchestrator_inventory, "_utcnow", lambda: now)
    return advance


def assignment_url(result):
    return f"/api/v2/assignments/{result['assignment_id']}"


def restart_dispatch(client, run, worker, *, session_url=RESTARTED):
    response = client.post(f"{session_url}/assignments", json={"run_id": run, "worker_identity_id": worker})
    assert response.status_code == 200, response.text
    return response.json()


def test_restart_transcript(dispatch_board, clock, tmp_path):
    engine, clients, ids, task_id, *_ = dispatch_board
    worker = clients["developer"]
    release(clients["pm"], task_id)
    assert clients["first"].put(INVENTORY_URL, json=INVENTORY).status_code == 200
    lost_launch = reserve(clients["first"], "lost-launch", ids["developer"])
    assert lost_launch["status"] == "reserved"
    clock(assignment.RESERVATION_TTL)
    late_claim = worker.post(f"{assignment_url(lost_launch)}/claim")
    assert late_claim.status_code == 409
    print(f"Lost launch · late claim HTTP {late_claim.status_code}")

    # Use a new client and session with the same provisioned orchestrator identity.
    with closing(TestClient(app, headers=clients["first"].headers)) as restarted:
        assert restarted.put(RESTARTED, json=INVENTORY).status_code == 200
        waiting = restart_dispatch(restarted, "before-recovery", ids["developer"])
        assert waiting == {"status": "idle", "reason": "recovery_required"}
        replay = restart_dispatch(restarted, "lost-launch", ids["developer"])
        assert replay == lost_launch
        recovery_url = f"{RESTARTED}/recovery"
        outstanding = restarted.get(recovery_url).json()
        assert len(outstanding) == 1 and outstanding[0]["state"] == "lost_launch"
        assert outstanding[0]["needs_reconciliation"] and not outstanding[0]["has_checkpoint"]
        finish_launch = f"{recovery_url}/{lost_launch['assignment_id']}"
        assert restarted.post(finish_launch, json={"state": "lost_launch"}).json()["outcome"] == "released"
        assert restarted.post(finish_launch, json={"state": "lost_launch"}).json()["outcome"] == "released"
        print(f"Restart · new dispatch {waiting['reason']} · reconciled failed launch")

        original = restart_dispatch(restarted, "lost-child", ids["developer"])
        url = assignment_url(original)
        claim = worker.post(f"{url}/claim")
        assert claim.status_code == 200
        old_token = claim.headers[TOKEN_HEADER]
        artifact = tmp_path / "saved-work.diff"
        artifact.write_text("disposable checkpoint contribution\n")
        assert artifact.is_file()
        progress = {"request_id": "save-one", "notes": "Checkpoint with a recoverable change", "artifact": str(artifact)}
        headers = {TOKEN_HEADER: old_token}
        clock(assignment.CLAIM_TTL / 2)
        first = worker.post(f"{url}/actions/progress", headers=headers, json=progress)
        assert first.status_code == 200, first.text
        receipt = first.json()
        assert receipt["expires_at"] > claim.json()["expires_at"]
        clock(assignment.CLAIM_TTL / 2)
        assert worker.post(f"{url}/actions/progress", headers=headers, json=progress).json() == receipt
        assert worker.post(f"{url}/actions/progress", headers=headers, json={
            **progress, "notes": "different request",
        }).status_code == 409
        assert clients["alternative"].post(f"{url}/actions/progress", headers=headers, json=progress).status_code == 404
        assert worker.get(f"{url}/context").json()["expires_at"] == receipt["expires_at"]
        assert restart_dispatch(restarted, "lost-child", ids["developer"]) == original
        print(f"Checkpoint · lease renewed to {receipt['expires_at']} · exact replay preserved expiry")
        notes = "Retesting the saved change"
        renewal = worker.post(f"{url}/actions/progress", headers=headers, json={"request_id": "renew", "notes": notes})
        assert renewal.status_code == 200 and renewal.json()["expires_at"] > receipt["expires_at"]
        current = worker.get(f"{url}/context").json()["checkpoint"]
        assert current["notes"] == notes and current["artifact"] == str(artifact)
        assert current["recorded_at"] == renewal.json()["recorded_at"]
        assert current["artifact_source"] == {
            "assignment_id": original["assignment_id"], "run_id": "lost-child", "recorded_at": receipt["recorded_at"],
        }
        print("Notes-only renewal · latest notes and original artifact provenance retained")

    artifact.unlink()
    clock(assignment.CLAIM_TTL)
    second_restart = RESTARTED + "-again"
    with closing(TestClient(app, headers=clients["second"].headers)) as replacement:
        assert replacement.put(second_restart, json=INVENTORY).status_code == 200
        assert worker.post(f"{url}/actions/progress", headers=headers, json=progress).status_code == 409
        entry, = replacement.get(f"{second_restart}/recovery").json()
        assert entry["state"] == "lost_child" and entry["has_checkpoint"] and entry["has_artifact"]
        assert entry["needs_reconciliation"] and "artifact" not in entry and "notes" not in entry
        recovery_url = f"{second_restart}/recovery/{original['assignment_id']}"
        assert replacement.post(recovery_url, json={"state": "lost_child"}).status_code == 422
        assert replacement.get(f"{second_restart}/recovery").json() == [entry]
        pending = restart_dispatch(
            replacement, "artifact-check-required", ids["developer"], session_url=second_restart,
        )
        assert pending["reason"] == "recovery_required"
        assert not artifact.exists()
        recovered = replacement.post(recovery_url, json={"state": "lost_child", "artifact_access": "missing"})
        assert recovered.json()["outcome"] == "referred_to_pm"
        print("Lost child · expired writes rejected · missing artifact referred to PM")

    task_url = f"/api/v2/tasks/{task_id}"
    plan = clients["pm"].get(f"{task_url}/plan").json()
    assert plan["status"] == "created" and "inaccessible" in plan["blocker"]
    saved = clients["pm"].get(f"{task_url}/recovery?responsibility=developer").json()
    assert saved["assignment_id"] == original["assignment_id"] and saved["run_id"] == "lost-child"
    assert saved == {**current, "artifact_missing": True}
    assert clients["first"].get(f"{task_url}/recovery?responsibility=developer").status_code == 403
    assert clients["first"].put(INVENTORY_URL, json=INVENTORY).status_code == 200
    assert reserve(clients["first"], "still-blocked", ids["developer"])["reason"] == "no_eligible_stage"
    assert clients["pm"].post(f"{task_url}/actions/unblock", json={
        "revision": plan["revision"], "notes": "Resume from retained notes using a new artifact",
    }).status_code == 200

    new_assignment = reserve(clients["first"], "resumed-work", ids["developer"])
    new_url = assignment_url(new_assignment)
    new_claim = worker.post(f"{new_url}/claim")
    assert new_claim.status_code == 200 and new_claim.json()["checkpoint"] == saved
    current_token = new_claim.headers[TOKEN_HEADER]
    assert current_token != old_token
    assert worker.post(f"{new_url}/actions/progress", headers=headers, json=progress).status_code == 409
    assert worker.post(f"{url}/actions/progress", headers={TOKEN_HEADER: current_token}, json=progress).status_code == 409
    assert worker.post(f"{new_url}/actions/progress", headers={TOKEN_HEADER: current_token}, json={
        "request_id": "save-one", "notes": "Resumed from the previous checkpoint",
    }).status_code == 200
    latest = worker.get(f"{new_url}/context").json()["checkpoint"]
    assert latest["run_id"] == "resumed-work" and latest["notes"] == "Resumed from the previous checkpoint"
    assert latest["artifact"] == saved["artifact"] and latest["artifact_source"] == saved["artifact_source"]
    assert latest["artifact_missing"]
    assert clients["pm"].get(f"{task_url}/recovery?responsibility=developer").json() == latest
    with Session(engine) as session:
        hold = session.exec(select(AssignmentHold)).one()
        assert hold.dispatch_id == new_assignment["assignment_id"] and hold.worker_identity_id == ids["developer"]
        assert len(session.exec(select(AssignmentProgress)).all()) == 3
        assert session.get(Task, task_id).status == TaskStatus.CREATED
    print("PM unblock · retained created stage and checkpoint · stale same-identity token HTTP 409 · one valid owner")

    artifact.write_text("restored checkpoint contribution\n")
    clock(assignment.CLAIM_TTL)
    resumed = clients["first"]
    assert resumed.put(RESTARTED, json=INVENTORY).status_code == 200
    recovered = resumed.post(f"{RESTARTED}/recovery/{new_assignment['assignment_id']}", json={
        "state": "lost_child", "artifact_access": "available",
    })
    assert recovered.status_code == 200 and recovered.json()["outcome"] == "released"
    assert clients["pm"].get(f"{task_url}/recovery?responsibility=developer").json() == {
        **latest, "artifact_missing": False,
    }
    print("Restored artifact · available check clears the missing flag and retains original provenance")


def test_restart_reconciles_live_child_without_freeing_its_owner_or_slot(dispatch_board, clock, tmp_path):
    _, clients, ids, first, second, _ = dispatch_board
    release(clients["pm"], first)
    release(clients["pm"], second)
    controller = clients["first"]
    assert controller.put(INVENTORY_URL, json=INVENTORY).status_code == 200
    original = reserve(controller, "running", ids["developer"])
    url = assignment_url(original)
    claim = clients["developer"].post(f"{url}/claim")
    assert claim.status_code == 200
    artifact = tmp_path / "intact.patch"
    artifact.write_text("recoverable contribution\n")
    worker_headers = {TOKEN_HEADER: claim.headers[TOKEN_HEADER]}
    saved = clients["developer"].post(f"{url}/actions/progress", headers=worker_headers, json={
        "request_id": "intact", "notes": "Intact", "artifact": str(artifact),
    })
    assert saved.status_code == 200
    clock(assignment.CLAIM_TTL / 2)
    assert clients["developer"].post(f"{url}/actions/progress", headers=worker_headers, json={
        "request_id": "review-intact", "notes": "Ready to review saved work",
    }).status_code == 200
    assert controller.put(RESTARTED, json=INVENTORY).status_code == 200
    assert restart_dispatch(controller, "must-reconcile", ids["alternative"])["reason"] == "recovery_required"
    candidate, = controller.get(f"{RESTARTED}/recovery").json()
    assert candidate["state"] == "claimed" and candidate["needs_reconciliation"]
    assert clients["second"].get(f"{RESTARTED}/recovery").json() == []
    assert controller.post(f"{RESTARTED}/recovery/{original['assignment_id']}", json={
        "state": "claimed",
    }).json()["outcome"] == "observed"
    assert restart_dispatch(controller, "slot-still-in-use", ids["alternative"])["reason"] == "no_available_slots"
    clock(assignment.CLAIM_TTL)
    assert controller.put(RESTARTED, json=INVENTORY).status_code == 200
    assert restart_dispatch(controller, "previous-observation-expired", ids["alternative"])["reason"] == "recovery_required"
    assert controller.get(f"{RESTARTED}/recovery").json()[0]["has_artifact"]
    assert artifact.read_text() == "recoverable contribution\n"
    assert controller.post(f"{RESTARTED}/recovery/{original['assignment_id']}", json={
        "state": "lost_child", "artifact_access": "available",
    }).json()["outcome"] == "released"
    reassigned = restart_dispatch(controller, "slot-returned", ids["alternative"])
    assert reassigned["status"] == "reserved"
    successor = clients["alternative"].post(f"{assignment_url(reassigned)}/claim").json()
    assert successor["task_id"] == first and successor["checkpoint"]["artifact"] == str(artifact)
    assert successor["checkpoint"]["notes"] == "Ready to review saved work"
    assert successor["checkpoint"]["artifact_source"] == {
        "assignment_id": original["assignment_id"], "run_id": "running", "recorded_at": saved.json()["recorded_at"],
    }
    assert not successor["checkpoint"]["artifact_missing"]
    print("Available artifact · successor recovered latest notes and original reference")


def test_concurrent_duplicate_checkpoints_and_review_blocker_replay(dispatch_board):
    engine, clients, ids, task_id, *_ = dispatch_board
    release(clients["pm"], task_id)
    with Session(engine) as session:
        # Seed the review stage until the contribution and handoff APIs land.
        session.get(Task, task_id).status = TaskStatus.DEV_DONE
        session.add(Changelog(task_id=task_id, old_status=TaskStatus.UNDER_WORK, new_status=TaskStatus.DEV_DONE,
                              changed_by="legacy-dev"))
        session.commit()
    assert clients["first"].put(INVENTORY_URL, json=INVENTORY).status_code == 200
    reserved = reserve(clients["first"], "review", ids["reviewer"])
    url = assignment_url(reserved)
    reviewer = clients["reviewer"]
    claim = reviewer.post(f"{url}/claim")
    assert claim.status_code == 200
    headers = {TOKEN_HEADER: claim.headers[TOKEN_HEADER]}
    barrier = Barrier(2)

    def post_checkpoint():
        barrier.wait(timeout=5)
        response = reviewer.post(f"{url}/actions/progress", headers=headers,
                                 json={"request_id": "one", "notes": "Verified null case"})
        assert response.status_code == 200, response.text
        return response.json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [pool.submit(post_checkpoint) for _ in range(2)]
        first, second = [call.result(timeout=10) for call in calls]
    assert first == second
    block = {"request_id": "blocked", "notes": "Cannot access the test fixture"}
    blocked = reviewer.post(f"{url}/actions/blocker", headers=headers, json=block)
    assert blocked.status_code == 200 and blocked.json()["outcome"] == "blocked"
    assert reviewer.post(f"{url}/actions/blocker", headers=headers, json=block).json() == blocked.json()
    with Session(engine) as session:
        assert session.get(AssignmentHold, task_id) is None
        assert len(session.exec(select(AssignmentProgress)).all()) == 2
    assert reviewer.post(f"{url}/actions/progress", headers=headers, json={
        "request_id": "too-late", "notes": "late review",
    }).status_code == 409
    task_url = f"/api/v2/tasks/{task_id}"
    plan = clients["pm"].get(f"{task_url}/plan").json()
    assert plan["status"] == "dev_done" and plan["blocker"] == block["notes"]
    assert clients["pm"].post(f"{task_url}/actions/unblock", json={
        "revision": plan["revision"], "notes": "Fixture restored",
    }).status_code == 200
    next_review = reserve(clients["first"], "review-retry", ids["reviewer"])
    assert reviewer.post(f"{assignment_url(next_review)}/claim").json()["checkpoint"]["notes"] == "Verified null case"
    assert reviewer.post(f"{url}/actions/blocker", headers=headers, json=block).json() == blocked.json()
    assert clients["pm"].get(f"{task_url}/plan").json()["blocker"] is None
