"""Replay credential-scoped attribution on a disposable board across a restart."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
import json
from threading import Barrier

from fastapi.testclient import TestClient
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable
from sqlmodel import Session, select

from src.main import app
from src.models.assignment import AssignmentHold
from src.models.enums import TaskStatus
from src.models.execution import ExecutionAttempt, ExecutionReport
from src.models.models import Changelog, Task
from src.services import assignment, orchestrator_inventory
from tests.test_v2_assignment_dispatch import INVENTORY, INVENTORY_URL, REQUIREMENT, dispatch_board, reserve
from tests.test_v2_assignment_recovery import RESTARTED, TOKEN_HEADER, assignment_url, restart_dispatch
from tests.test_v2_task_planning import board


def accepted(response):
    assert response.status_code == 200, response.text
    return response.json()


def fixture_handoff(engine, task_id, actor, from_status, to_status):
    # The next milestone owns submission and review transitions. Seed the
    # resulting stages here without granting a reporter authority to change them.
    with Session(engine) as session:
        task = session.get(Task, task_id)
        assert task.status == from_status
        session.delete(session.get(AssignmentHold, task_id))
        task.status = to_status
        session.add(Changelog(task_id=task_id, old_status=from_status, new_status=to_status,
                              changed_by=f"v2:{actor}"))
        session.commit()


def test_redacted_execution_history(dispatch_board, monkeypatch):
    engine, clients, ids, task_id, *_ = dispatch_board
    pm, first, developer = (clients[name] for name in ("pm", "first", "developer"))
    task_url = f"/api/v2/tasks/{task_id}"
    history_url = f"{task_url}/executions"
    planning = {"revision": 0, "priority": 50, "proof_request": "Check both cost rounding cases",
                "model_requirements": {"developer": REQUIREMENT, "qa": REQUIREMENT},
                "execution": {"run_id": "planning-1", "task_part": "rounding policy",
                              "observed_provider": "planning-host", "observed_model": "planner"}}
    assert accepted(pm.put(f"{task_url}/plan", json=planning))["revision"] == 1
    assert pm.put(f"{task_url}/plan", json=planning).status_code == 409
    release = {"revision": 1, "notes": "Implement rounding policy"}
    accepted(pm.post(f"{task_url}/actions/release", json=release))
    assert pm.post(f"{task_url}/actions/release", json=release).status_code == 409
    assert len(accepted(pm.get(history_url))) == 2
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    monkeypatch.setattr(assignment, "_utcnow", lambda: now)
    monkeypatch.setattr(orchestrator_inventory, "_utcnow", lambda: now)

    inventory = {**INVENTORY, "models": [*INVENTORY["models"],
        {"model_id": "correction-option", "capability": "advanced", "reasoning_efforts": ["high"]}]}
    accepted(first.put(INVENTORY_URL, json=inventory))
    original = reserve(first, "first-developer", ids["developer"])
    assert reserve(first, "first-developer", ids["developer"]) == original
    dispatch_report = {"request_id": "launch", "phase": "started",
                       "observed_provider": "runtime-host", "observed_model": "runtime-a", "observed_effort": "medium"}
    launch_url = f"{INVENTORY_URL}/runs/first-developer/execution"
    assert clients["second"].post(launch_url, json=dispatch_report).status_code == 404
    assert pm.post(launch_url, json=dispatch_report).status_code == 403
    launch = accepted(first.post(launch_url, json=dispatch_report))
    assert accepted(first.post(launch_url, json=dispatch_report)) == launch

    original_url = assignment_url(original)
    claim = developer.post(f"{original_url}/claim")
    assert claim.status_code == 200, claim.text
    token = {TOKEN_HEADER: claim.headers[TOKEN_HEADER]}
    started = {"request_id": "started", "phase": "started", "task_part": "rounding implementation",
               "contribution": "Saved the initial rounding change", "proof_ref": "artifacts/initial.diff",
               "observed_provider": "runtime-host", "observed_model": "runtime-a", "observed_effort": "medium"}
    report_url = f"{original_url}/execution"
    assert clients["alternative"].post(report_url, json=started, headers=token).status_code == 404
    assert clients["first"].post(report_url, json=started, headers=token).status_code == 404
    assert developer.post(report_url, json=started, headers={TOKEN_HEADER: "0" * 64}).status_code == 409

    barrier = Barrier(2)

    def repeat(_):
        barrier.wait(timeout=5)
        return accepted(developer.post(report_url, json=started, headers=token))

    with ThreadPoolExecutor(max_workers=2) as pool:
        first_report, second_report = pool.map(repeat, range(2))
    assert first_report == second_report
    assert developer.post(report_url, json={**started, "observed_model": "mutated"}, headers=token).status_code == 409
    assert len(accepted(pm.get(history_url))) == 4
    assert first.get(history_url).status_code == 403 and developer.get(history_url).status_code == 403

    now += assignment.CLAIM_TTL
    engine.dispose()
    with closing(TestClient(app, headers=first.headers)) as restarted:
        accepted(restarted.put(RESTARTED, json=inventory))
        assert restart_dispatch(restarted, "first-developer", ids["developer"]) == original
        assert restarted.post(f"{RESTARTED}/runs/first-developer/execution", json=dispatch_report).status_code == 404
        assert accepted(restarted.post(launch_url, json={
            "request_id": "lost", "phase": "finished", "outcome": "interrupted",
        }))["outcome"] == "interrupted"
        late = developer.post(report_url, json=started, headers=token)
        assert late.status_code == 409
        recovery = f"{RESTARTED}/recovery/{original['assignment_id']}"
        assert accepted(restarted.post(recovery, json={"state": "lost_child"}))["outcome"] == "released"
        assert accepted(restarted.post(recovery, json={"state": "lost_child"}))["outcome"] == "released"

        def run(worker_name, run_id, details, *, model_id, responsibility):
            worker = clients[worker_name]
            reservation = restart_dispatch_with_model(restarted, run_id, ids[worker_name], model_id)
            assert reservation["responsibility"] == responsibility
            url = assignment_url(reservation)
            pickup = worker.post(f"{url}/claim")
            assert pickup.status_code == 200, pickup.text
            headers = {TOKEN_HEADER: pickup.headers[TOKEN_HEADER]}
            report = {"request_id": "finish", "phase": "finished", "outcome": "completed", **details}
            receipt = accepted(worker.post(f"{url}/execution", json=report, headers=headers))
            assert accepted(worker.post(f"{url}/execution", json=report, headers=headers)) == receipt
            return receipt

        submitted = run("developer", "resumed-developer", {
            "task_part": "rounding implementation", "contribution": "Finished the initial change",
            "observed_model": "runtime-a", "submission_ref": "submission-a", "proof_ref": "artifacts/a.diff",
            "usage": {"input_tokens": 33, "output_tokens": 12},
            "cost": {"amount_microunits": 0, "currency": "USD"},
        }, model_id="example-model", responsibility="developer")
        assert accepted(pm.get(f"{task_url}/plan"))["status"] == "created"
        fixture_handoff(engine, task_id, ids["developer"], TaskStatus.CREATED, TaskStatus.DEV_DONE)

        review = run("reviewer", "independent-review", {
            "task_part": "negative rounding", "contribution": "Found the negative rounding case",
            "submission_ref": "submission-a", "proof_ref": "artifacts/review.txt",
        }, model_id="example-model", responsibility="qa")
        fixture_handoff(engine, task_id, ids["reviewer"], TaskStatus.DEV_DONE, TaskStatus.CREATED)

        correction = run("alternative", "corrected-developer", {
            "task_part": "negative rounding", "contribution": "Corrected the negative rounding case",
            "observed_provider": "second-host", "observed_model": "runtime-b", "observed_effort": "high",
            "submission_ref": "submission-b", "proof_ref": "artifacts/b.diff",
        }, model_id="correction-option", responsibility="developer")

    with closing(TestClient(app, headers=pm.headers)) as fresh_pm:
        history = accepted(fresh_pm.get(history_url))
    assert len(history) == 10
    plan, release, launch, interrupted, resumed_launch, resumed, review_launch, qa, correction_launch, rework = history
    assert {attempt["task_id"] for attempt in history} == {task_id}
    assert (plan["actor_id"], plan["stage"], plan["run_id"], plan["attempt"]) == (ids["pm"], "planning", "planning-1", 1)
    assert plan["reports"][0]["observed_model"] == "planner" and release["reports"] == []
    assert (launch["actor_id"], launch["session_id"], launch["state"]) == (ids["first"], "example", "reserved")
    assert launch["reports"][1]["outcome"] == "interrupted"
    assert interrupted["state"] == "lost_child" and interrupted["started_at"] < interrupted["finished_at"]
    assert interrupted["reports"] == [first_report]
    assert [item["attempt"] for item in (interrupted, resumed, qa, rework)] == [1, 2, 1, 3]
    assert [item["stage"] for item in (interrupted, resumed, qa, rework)] == ["developer", "developer", "qa", "rework"]
    assert [item["actor_id"] for item in (interrupted, resumed, qa, rework)] == [
        ids["developer"], ids["developer"], ids["reviewer"], ids["alternative"],
    ]
    assert [item["selected_model"] for item in (resumed, qa, rework)] == [
        "example-model", "example-model", "correction-option",
    ]
    assert interrupted["assignment_id"] == launch["assignment_id"] == original["assignment_id"]
    assert rework["assignment_id"] == correction_launch["assignment_id"]
    assert [item["reports"][0] for item in (resumed, qa, rework)] == [submitted, review, correction]
    assert [item["finished_at"] for item in (resumed, qa, rework)] == [
        item["recorded_at"] for item in (submitted, review, correction)
    ]
    assert review["observed_provider"] is None and review["observed_model"] is None and review["cost"] is None
    assert submitted["cost"]["amount_microunits"] == 0 and submitted["usage"]["output_tokens"] == 12
    assert all(item["requested_effort"] == "high" for item in (interrupted, resumed, qa, rework))
    assert first_report["observed_effort"] == "medium"
    with Session(engine) as session:
        assert len(session.exec(select(ExecutionAttempt)).all()) == 10
        assert len(session.exec(select(ExecutionReport)).all()) == 7
    redacted = json.dumps(history, indent=2)
    assert TOKEN_HEADER not in redacted and "X-API-Key" not in redacted and token[TOKEN_HEADER] not in redacted
    print(f"Unauthorized reporter HTTP 404. Same-identity stale token HTTP {late.status_code}. "
          "Planning, dispatch, recovery and report retries preserved 10 attempts and 7 reports.")
    print(redacted)


def restart_dispatch_with_model(orchestrator, run, worker, model):
    return accepted(orchestrator.post(f"{RESTARTED}/assignments", json={
        "run_id": run, "worker_identity_id": worker, "model_id": model,
    }))


def test_execution_mysql_schema_compiles():
    for model in (ExecutionAttempt, ExecutionReport):
        ddl = str(CreateTable(model.__table__).compile(dialect=mysql.dialect()))
        assert "DATETIME(6)" in ddl and "FOREIGN KEY" in ddl


def test_idle_dispatch_reports_keep_original_run_and_session(dispatch_board):
    engine, clients, ids, *_ = dispatch_board
    first = clients["first"]
    response = reserve(first, "inventory-missing", ids["developer"])
    assert response == {"status": "idle", "reason": "inventory_unavailable"}
    accepted(first.put(INVENTORY_URL, json=INVENTORY))
    assert reserve(first, "inventory-missing", ids["developer"]) == response
    report = {"request_id": "idle", "phase": "finished", "outcome": "completed"}
    url = f"{INVENTORY_URL}/runs/inventory-missing/execution"
    receipt = accepted(first.post(url, json=report))
    assert accepted(first.post(url, json=report)) == receipt
    assert receipt["observed_model"] is None
    with Session(engine) as session:
        attempt = session.exec(select(ExecutionAttempt)).one()
        assert attempt.actor_id == ids["first"] and attempt.session_id == "example"
        assert attempt.task_id is None and attempt.state == "inventory_unavailable"
        assert session.exec(select(ExecutionReport)).one().execution_id == attempt.id
