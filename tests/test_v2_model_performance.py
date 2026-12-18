"""Reconcile dashboard attribution against isolated v2 assignments and reports."""

import json
import os
from datetime import timedelta
from pathlib import Path

from fastapi.testclient import TestClient
from sqlmodel import Session

from src.main import app
from src.models.enums import TaskComplexity, TaskStatus
from src.models.identity import Responsibility
from src.models.models import Task
from src.models.submission import SubmissionReview
from src.services import assignment
from src.services.assignment_context import ContextPolicyInput, set_task_context
from tests.test_v2_assignment_dispatch import INVENTORY, INVENTORY_URL, PROOF, REQUIREMENT, dispatch_board, reserve
from tests.test_v2_assignment_recovery import TOKEN_HEADER, assignment_url, clock
from tests.test_v2_execution_history import accepted
from tests.test_v2_task_planning import board


PERFORMANCE = "/api/v2/dashboard/model-performance"
PRIVATE_MARKER = "fixture-only-worker-note"


def spend(amount, currency):
    return {"currency": currency, "amount_microunits": amount}


def test_model_performance_reconciles_exact_attempts(dispatch_board, clock, tmp_path):
    engine, clients, identities, first, second, _ = dispatch_board
    pm, controller = clients["pm"], clients["first"]
    with Session(engine) as session:
        template = session.get(Task, first)
        session.get(Task, second).complexity = TaskComplexity.MINOR
        extra = [
            Task(title=title, description="Synthetic", branch=template.branch, creator=template.creator,
                 feature=template.feature, difficulty=template.difficulty, target_role=template.target_role,
                 status=TaskStatus.PENDING)
            for title in ("Partially measured", "Awaiting QA")
        ]
        session.add_all(extra)
        session.commit()
        partial, pending = [row.id for row in extra]
        for task_id in (partial, pending):
            for role in (Responsibility.DEVELOPER, Responsibility.QA):
                set_task_context(session, task_id, role, ContextPolicyInput(
                    instruction_version=1, acceptance_criteria=["Reconcile fixture arithmetic"],
                ))

    inputs = []
    secret_tokens = [client.headers["X-API-Key"] for client in clients.values()]

    def post(client, route, payload, headers=None):
        inputs.append({"request": route, "method": "POST", "body": payload})
        return accepted(client.post(route, json=payload, headers=headers))

    def publish(task_id, cost, currency):
        plan = {"revision": 0, "priority": 50, "proof_request": PROOF,
                "model_requirements": {"developer": REQUIREMENT, "qa": REQUIREMENT}}
        release = {"revision": 1, "notes": PRIVATE_MARKER}
        if cost is not None:
            plan["execution"] = {"cost": spend(cost, currency)}
            release["execution"] = {"cost": spend(0, currency)}
        route = f"/api/v2/tasks/{task_id}"
        inputs.append({"request": f"{route}/plan", "method": "PUT", "body": plan})
        accepted(pm.put(f"{route}/plan", json=plan))
        post(pm, f"{route}/actions/release", release)

    def launch(task, actor, run, observations, *, currency, dispatch_cost=1):
        inputs.append({"request": INVENTORY_URL, "method": "PUT", "body": INVENTORY})
        accepted(controller.put(INVENTORY_URL, json=INVENTORY))
        inputs.append({"request": f"{INVENTORY_URL}/assignments", "method": "POST",
                       "body": {"run_id": run, "worker_identity_id": identities[actor]}})
        reservation = reserve(controller, run, identities[actor])
        assert reservation["status"] == "reserved"
        dispatch_route = f"{INVENTORY_URL}/runs/{run}/execution"
        post(controller, dispatch_route, {"request_id": "dispatch-start", "phase": "started"})
        dispatch = post(controller, dispatch_route, {"request_id": "dispatch-finished", "phase": "finished",
                                                    "outcome": "completed", "cost": spend(dispatch_cost, currency)})
        worker = clients[actor]
        route = assignment_url(reservation)
        inputs.append({"request": f"{route}/claim", "method": "POST", "actor_id": identities[actor]})
        pickup = worker.post(f"{route}/claim")
        assert accepted(pickup)["task_id"] == task
        token = {TOKEN_HEADER: pickup.headers[TOKEN_HEADER]}
        secret_tokens.extend(token.values())
        for observation in observations:
            clock(timedelta(seconds=10))
            report = post(worker, f"{route}/execution", observation, token)
            # The same report can be sent again without counting more spend or another attempt.
            assert post(worker, f"{route}/execution", observation, token) == report
        return worker, route, token, dispatch["execution_id"]

    def submit(worker_session, name):
        worker, route, token, _ = worker_session
        proof = tmp_path / f"{name}.md"
        proof.write_text(f"# Fixture proof for {name}\n")
        return post(worker, f"{route}/complete", {
            "request_id": "submit", "contribution": PRIVATE_MARKER, "base": "fixture-base",
            "revision": name, "proof_ref": str(proof), "test_results": [], "gaps": [],
        }, token)["execution_id"]

    def review(worker_session, submission, verdict, score):
        worker, route, token, _ = worker_session
        return post(worker, f"{route}/review", {
            "request_id": "verdict", "submission_id": submission, "verdict": verdict,
            "findings": PRIVATE_MARKER, "proof_access": "verified", "developer_rating": score,
        }, token)["execution_id"]

    def finish(currency=None, amount=None, model=None, *, outcome="completed", **fields):
        return {"request_id": "finish", "phase": "finished", "outcome": outcome,
                **({"cost": spend(amount, currency)} if currency else {}),
                **({"observed_provider": "runtime", "observed_model": model,
                    "observed_effort": "medium"} if model else {}), **fields}

    publish(first, 10, "USD")
    lost = launch(first, "developer", "lost-attempt", [finish("USD", 40, "model-a", outcome="failed")], currency="USD")
    clock(assignment.CLAIM_TTL)
    accepted(controller.put(INVENTORY_URL, json=INVENTORY))
    recovery = f"{INVENTORY_URL}/recovery/{lost[1].rsplit('/', 1)[1]}"
    assert post(controller, recovery, {"state": "lost_child"})["outcome"] == "released"

    a = launch(first, "developer", "initial-a", [
        {"request_id": "start", "phase": "started", "observed_provider": "runtime", "observed_model": "model-a",
         "observed_effort": "medium", "cost": spend(12, "USD"), "usage": {"input_tokens": 9, "output_tokens": 7}},
        finish("USD", 100, "model-a", usage={"input_tokens": 11, "output_tokens": 0}),
    ], currency="USD")
    a_submission = submit(a, "initial-a")
    rejected = review(launch(first, "reviewer", "review-a", [finish("USD", 25, "review-model")], currency="USD"),
                      a_submission, "rejected", 2)
    b = launch(first, "alternative", "corrected-b", [finish("USD", 150, "model-b")], currency="USD")
    b_correction = submit(b, "corrected-b")
    corrected = review(
        launch(first, "reviewer", "review-correction", [finish("USD", 30, "review-model")], currency="USD"),
        b_correction, "approved", 3,
    )

    clock(timedelta(days=1))
    publish(second, 0, "EUR")
    b_first = submit(
        launch(second, "alternative", "initial-b", [finish("EUR", 200, "model-b")], currency="EUR", dispatch_cost=2),
        "initial-b",
    )
    b_approved = review(
        launch(second, "reviewer", "review-b", [finish("EUR", 50)], currency="EUR", dispatch_cost=2),
        b_first, "approved", 5,
    )

    publish(partial, None, "CAD")
    partial_submission = submit(launch(partial, "alternative", "partial", [
        {"request_id": "start", "phase": "started", "cost": spend(20, "CAD"), "usage": {"input_tokens": 0}},
        finish(usage={"output_tokens": 6}),
    ], currency="CAD"), "partial")
    partial_review = review(
        launch(partial, "reviewer", "review-partial", [finish("CAD", 25)], currency="CAD"),
        partial_submission, "approved", 4,
    )

    publish(pending, None, "USD")
    unreviewed = submit(
        launch(pending, "developer", "unreviewed", [finish(model="model-a")], currency="USD"), "unreviewed",
    )

    # Current v2 writes require ratings. Simulate a historical native verdict
    # without a rating so legacy observations cannot be counted as zero.
    with Session(engine) as session:
        unrated = session.get(SubmissionReview, corrected)
        unrated.body = {key: value for key, value in unrated.body.items() if key != "developer_rating"}
        session.commit()
    inputs.append({"fixture": "historical rating absent", "review_execution_id": corrected})

    response = pm.get(PERFORMANCE)
    actual = accepted(response)
    assert response.headers["Cache-Control"] == "private, no-store"
    denied = {name: client.get(PERFORMANCE).status_code for name, client in clients.items() if name != "pm"}
    assert set(denied.values()) == {403}
    with TestClient(app) as anonymous:
        denied["anonymous"] = anonymous.get(PERFORMANCE).status_code
    assert denied["anonymous"] == 401
    assert PRIVATE_MARKER not in response.text
    assert all(secret not in response.text for secret in secret_tokens)
    assert actual == accepted(pm.get(PERFORMANCE))

    def totals(rows):
        return {key: sum(row[key] for row in rows) for key in
                ("first_approvals", "first_rejections", "first_verdict_count", "rework_count", "pending_review_count")}

    by_model = {model: totals([row for row in actual["observed_groups"]
                              if row["model"] == model and row["role"] == "developer"])
                for model in ("model-a", "model-b", None)}
    expected_models = {
        "model-a": {"first_approvals": 0, "first_rejections": 1, "first_verdict_count": 1,
                    "rework_count": 0, "pending_review_count": 1},
        "model-b": {"first_approvals": 1, "first_rejections": 0, "first_verdict_count": 1,
                    "rework_count": 1, "pending_review_count": 0},
        None: {"first_approvals": 1, "first_rejections": 0, "first_verdict_count": 1,
               "rework_count": 0, "pending_review_count": 0},
    }
    assert by_model == expected_models
    attempts = {row["execution_id"]: row for row in actual["attempts"]}
    for grouping in ("observed_groups", "selected_groups"):
        assert sorted(i for group in actual[grouping] for i in group["execution_ids"]) == sorted(attempts)
    initial_group, = [group for group in actual["observed_groups"] if group["execution_ids"] == [a_submission]]
    assert initial_group["provider"] == "runtime" and initial_group["effort"] == "medium"
    assert initial_group["date_utc"] == "2026-12-17" and initial_group["complexity"] == "major"
    assert initial_group["duration_microseconds"] == {"total": "20000000", "measured_count": 1, "finalized_count": 1}
    assert initial_group["input_tokens"] == {"total": "11", "measured_count": 1, "finalized_count": 1}
    assert initial_group["output_tokens"] == {"total": "0", "measured_count": 1, "finalized_count": 1}
    assert initial_group["model_spend"] == [{"currency": "USD", "amount_microunits": "100",
                                             "execution_ids": [a_submission], "finalized_count": 1}]
    assert next(group for group in actual["observed_groups"] if b_first in group["execution_ids"])["date_utc"] == "2026-12-18"
    assert attempts[b_first]["complexity"] == "minor"
    unknown = attempts[partial_submission]
    assert unknown["observed"] == {"provider": None, "model": None, "effort": None}
    assert unknown["selected"] == {"provider": "example", "model": "example-model", "effort": "high"}
    assert unknown["cost"] == spend(20, "CAD") and unknown["finalized_measurements"] == ["output_tokens"]
    assert attempts[a[3]]["role"] == "orchestrator" and attempts[a[3]]["selected"]["model"] is None

    contributions = {row["submission_id"]: row for row in actual["contributions"]}
    assert contributions[a_submission]["review"]["execution_id"] == rejected
    assert contributions[b_correction]["review"]["execution_id"] == corrected
    assert contributions[b_first]["review"]["execution_id"] == b_approved
    assert contributions[unreviewed]["review"] is None
    assert contributions[b_correction]["review"]["developer_rating"] is None
    assert contributions[b_correction]["revision"] == "corrected-b"
    assert Path(contributions[b_correction]["proof_ref"]).read_text() == "# Fixture proof for corrected-b\n"
    assert not contributions[b_correction]["first_submission"] and contributions[b_first]["first_submission"]

    rating = [{"reviewer_id": identities["reviewer"], "mean": 11 / 3, "rated_count": 3,
               "review_ids": [rejected, b_approved, partial_review]}]
    assert actual["qa_ratings"] == rating
    assert actual["human_feedback"] == {"state": "unavailable", "rated_count": 0}

    cost_rows = {row["task_id"]: row for row in actual["verified_task_costs"]}
    assert set(cost_rows) == {first, second, partial}
    assert cost_rows[first]["approved_submission_id"] == b_correction
    assert cost_rows[first]["approval_execution_id"] == corrected
    assert {a_submission, rejected, b_correction, corrected, lost[3]} <= set(cost_rows[first]["execution_ids"])
    assert "lost_child" in [attempts[i]["state"] for i in cost_rows[first]["execution_ids"]]
    assert cost_rows[first]["final_cost_count"] == len(cost_rows[first]["execution_ids"]) == 12
    assert cost_rows[partial]["state"] == "partial"
    assert cost_rows[partial]["final_cost_count"] == 3 and len(cost_rows[partial]["execution_ids"]) == 6
    assert cost_rows[partial]["final_spend"][0]["amount_microunits"] == "27"

    expected_costs = [
        {"currency": "EUR", "verified_task_count": 1, "amount_microunits": "254",
         "average_microunits": "254.000000", "task_ids": [second]},
        {"currency": "USD", "verified_task_count": 1, "amount_microunits": "360",
         "average_microunits": "360.000000", "task_ids": [first]},
    ]
    assert actual["cost_per_verified_task"] == expected_costs
    if proof_dir := os.getenv("MODEL_PERFORMANCE_PROOF_DIR"):
        evidence = Path(proof_dir)
        evidence.mkdir(parents=True, exist_ok=True)
        for row in contributions.values():
            # Preserve a usable evidence link after pytest cleans its fixture directory.
            proof = Path(row["proof_ref"])
            (evidence / proof.name).write_text(proof.read_text())
            row["proof_ref"] = str(evidence / proof.name)
        for event in inputs:
            if "proof_ref" in event.get("body", {}):
                event["body"]["proof_ref"] = str(evidence / Path(event["body"]["proof_ref"]).name)
        artifacts = {
            "fixture-inputs": inputs, "actual-response": actual, "denied-responses": denied,
            "expected-results": {"model_totals": expected_models, "cost_per_verified_task": expected_costs,
                                 "qa_ratings": rating, "partial_final_cost_count": 3,
                                 "partial_attempt_count": 6, "partial_final_spend": "27"},
        }
        for name, artifact in artifacts.items():
            (evidence / f"{name}.json").write_text(json.dumps(artifact, indent=2) + "\n")
