"""Replay authoritative handoffs with separate credentials and disposable proof files."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable
from sqlmodel import Session, select

from src.main import app
from src.models.assignment import AssignmentHold
from src.models.submission import SubmissionReview, TaskSubmission
from src.services import assignment
from tests.test_v2_assignment_dispatch import INVENTORY, INVENTORY_URL, PROOF, REQUIREMENT, dispatch_board, reserve
from tests.test_v2_assignment_recovery import TOKEN_HEADER, assignment_url, clock
from tests.test_v2_execution_history import accepted
from tests.test_v2_task_planning import board


def _race_same_write(client, url, headers, body):
    gate = Barrier(2)

    def write(_):
        gate.wait(timeout=5)
        return accepted(client.post(url, headers=headers, json=body))

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, replay = pool.map(write, range(2))
    assert first == replay
    return first


@pytest.mark.parametrize("proofs_enabled", [True, False], ids=["proofs-on", "proofs-off"])
@pytest.mark.parametrize("models_enabled", [True, False], ids=["models-on", "models-off"])
def test_authoritative_two_attempt_history(dispatch_board, clock, monkeypatch, tmp_path, proofs_enabled, models_enabled):
    engine, clients, ids, task_id, *_ = dispatch_board
    monkeypatch.setenv("PROOFS_ENABLED", str(proofs_enabled))
    monkeypatch.setenv("MODEL_CAPABILITY_ENABLED", str(models_enabled))
    pm, controller, developer, corrector, qa = (clients[name] for name in (
        "pm", "first", "mixed", "alternative", "reviewer",
    ))
    task_url = f"/api/v2/tasks/{task_id}"
    submissions_url = f"{task_url}/submissions"
    accepted(pm.put(f"{task_url}/plan", json={
        "revision": 0, "priority": 50, "proof_request": PROOF if proofs_enabled else None,
        "model_requirements": {"developer": REQUIREMENT, "qa": REQUIREMENT},
    }))
    accepted(pm.post(f"{task_url}/actions/release", json={"revision": 1, "notes": "Release fixture"}))
    accepted(controller.put(INVENTORY_URL, json=INVENTORY))

    def claim(worker, run):
        hold = reserve(controller, run, ids[worker])
        assert hold.get("model_requirement") == (REQUIREMENT if models_enabled else None)
        url = assignment_url(hold)
        response = clients[worker].post(f"{url}/claim")
        context = accepted(response)
        return url, {TOKEN_HEADER: response.headers[TOKEN_HEADER]}, context

    first_url, first_token, first_context = claim("mixed", "developer-a")
    assert first_context["submissions"] == []
    assert first_context["proof_required"] is proofs_enabled
    initial_patch = tmp_path / "initial.patch"
    initial_patch.write_text("fixture contribution A: positive rounding only\n")
    original = {
        "request_id": "complete", "contribution": "Implemented positive rounding",
        "base": "fixture-base", "patch_ref": str(initial_patch),
        "test_results": ["Positive case passed"], "gaps": ["Negative case still fails"],
    }
    worker_observation = {
        "request_id": "reported", "phase": "finished", "outcome": "completed",
        "observed_model": "runtime-a", "proof_ref": str(tmp_path / "reported-only.txt"),
    }
    accepted(developer.post(f"{first_url}/execution", headers=first_token, json=worker_observation))
    assert accepted(pm.get(f"{task_url}/plan"))["status"] == "created"
    assert accepted(pm.get(submissions_url)) == []
    assert corrector.post(f"{first_url}/complete", headers=first_token, json=original).status_code == 404
    assert developer.post(f"{first_url}/complete", headers={TOKEN_HEADER: "0" * 64}, json=original).status_code == 409
    assert developer.post(f"{first_url}/complete", headers=first_token, json={
        **original, "patch_ref": None,
    }).status_code == 422
    if proofs_enabled:
        assert developer.post(f"{first_url}/complete", headers=first_token, json=original).status_code == 422
        assert accepted(pm.get(submissions_url)) == []
        original["proof_ref"] = str(tmp_path / "inaccessible.txt")
    first = _race_same_write(developer, f"{first_url}/complete", first_token, original)
    assert (first["actor_id"], first["run_id"], first["attempt"]) == (ids["mixed"], "developer-a", 1)
    assert first["proof_required"] is proofs_enabled and first["proof_ref"] == original.get("proof_ref")
    assert accepted(pm.get(f"{task_url}/plan"))["status"] == "dev_done"
    assert developer.post(f"{first_url}/complete", headers=first_token, json={
        **original, "proof_ref": str(tmp_path / "changed.txt"),
    }).status_code == 409
    assert reserve(controller, "self-review-a", ids["mixed"])["reason"] == "no_eligible_stage"

    lost_url, lost_token, _ = claim("reviewer", "lost-qa")
    clock(assignment.CLAIM_TTL)
    rejection = {
        "request_id": "verdict", "submission_id": first["execution_id"], "verdict": "rejected",
        "findings": "Could not open proof and negative rounding fails" if proofs_enabled else "Negative rounding fails",
        "developer_rating": 2, "rating_comment": "Positive case passed",
        "proof_access": "inaccessible" if proofs_enabled else None,
    }
    assert qa.post(f"{lost_url}/review", headers=lost_token, json=rejection).status_code == 409
    assert developer.post(f"{first_url}/review", headers=first_token, json=rejection).status_code == 403
    accepted(controller.put(INVENTORY_URL, json=INVENTORY))
    assert accepted(controller.post(
        f"{INVENTORY_URL}/recovery/{lost_url.rsplit('/', 1)[-1]}", json={"state": "lost_child"},
    ))["outcome"] == "released"
    qa_url, qa_token, context = claim("reviewer", "qa-a")
    assert context["submissions"][0]["execution_id"] == first["execution_id"]
    assert Path(context["submissions"][0]["patch_ref"]).read_text() == initial_patch.read_text()
    assert "review_assignment" in context["allowed_actions"]
    assert qa.post(f"{qa_url}/review", headers=lost_token, json=rejection).status_code == 409
    assert qa.post(f"{qa_url}/complete", headers=qa_token, json=original).status_code == 403
    assert qa.get(submissions_url).status_code == 403
    assert controller.get(submissions_url).status_code == 403
    assert corrector.get(f"{qa_url}/context").status_code == 404
    if proofs_enabled:
        assert not Path(context["submissions"][0]["proof_ref"]).exists()
        assert qa.post(f"{qa_url}/review", headers=qa_token, json={
            **rejection, "verdict": "approved",
        }).status_code == 422
        assert qa.post(f"{qa_url}/review", headers=qa_token, json={
            **rejection, "proof_access": None,
        }).status_code == 422
    unrated_rejection = {key: value for key, value in rejection.items() if key != "developer_rating"}
    assert qa.post(f"{qa_url}/review", headers=qa_token, json=unrated_rejection).status_code == 422
    for invalid_rating in (None, 0, 6, "2", True):
        assert qa.post(f"{qa_url}/review", headers=qa_token, json={
            **unrated_rejection, "developer_rating": invalid_rating,
        }).status_code == 422
    rejected = _race_same_write(qa, f"{qa_url}/review", qa_token, rejection)
    assert rejected["actor_id"] == ids["reviewer"] and rejected["developer_rating"] == 2
    assert accepted(pm.get(f"{task_url}/plan"))["status"] == "created"

    correction_url, correction_token, correction_context = claim("alternative", "developer-b")
    assert correction_context["submissions"][0]["review"]["findings"] == rejection["findings"]
    verified_proof = tmp_path / "verified.txt"
    verified_proof.write_text("fixture contribution B: positive and negative rounding passed\n")
    corrected_patch = tmp_path / "corrected.patch"
    corrected_patch.write_text("fixture contribution B: positive and negative rounding\n")
    revision = "fixture-revision-b"
    correction = {
        "request_id": "complete", "contribution": "Fixed negative rounding", "base": "fixture-base",
        "revision": revision, "patch_ref": str(corrected_patch), "proof_ref": str(verified_proof),
        "test_results": ["Positive case passed", "Negative case passed"], "gaps": [],
    }
    corrected = accepted(corrector.post(f"{correction_url}/complete", headers=correction_token, json=correction))
    assert (corrected["actor_id"], corrected["run_id"], corrected["attempt"]) == (
        ids["alternative"], "developer-b", 2,
    )
    assert corrected["execution_id"] != first["execution_id"]
    assert accepted(developer.post(f"{first_url}/complete", headers=first_token, json=original)) == first
    assert reserve(controller, "prior-contributor-review", ids["mixed"])["reason"] == "no_eligible_stage"

    qa2_url, qa2_token, corrected_context = claim("reviewer", "qa-b")
    second_review_target = corrected_context["submissions"][-1]
    assert "review" not in second_review_target
    assert second_review_target["revision"] == revision
    assert Path(second_review_target["patch_ref"]).read_text() == corrected_patch.read_text()
    assert Path(second_review_target["proof_ref"]).read_text() == verified_proof.read_text()
    approval = {
        "request_id": "verdict", "submission_id": corrected["execution_id"], "verdict": "approved",
        "findings": "Both cases passed and both readers can access the proof",
        "proof_access": "verified", "developer_rating": 5,
    }
    assert qa.post(f"{qa_url}/review", headers=qa_token, json=approval).status_code == 409
    assert qa.post(f"{qa2_url}/review", headers=qa_token, json=approval).status_code == 409
    assert qa.post(f"{qa2_url}/review", headers=qa2_token, json={
        **approval, "submission_id": first["execution_id"],
    }).status_code == 409
    assert qa.post(f"{qa2_url}/review", headers=qa2_token, json={
        **approval, "proof_access": None,
    }).status_code == 422
    assert accepted(qa.post(f"{qa_url}/review", headers=qa_token, json=rejection)) == rejected
    approved = accepted(qa.post(f"{qa2_url}/review", headers=qa2_token, json=approval))
    assert approved["actor_id"] == ids["reviewer"] and approved["rating_comment"] is None
    assert approved["execution_id"] != rejected["execution_id"]
    assert accepted(qa.post(f"{qa2_url}/review", headers=qa2_token, json=approval)) == approved
    assert accepted(pm.get(f"{task_url}/plan"))["status"] == "qa_done"

    engine.dispose()
    with closing(TestClient(app, headers=pm.headers)) as fresh_pm:
        history = accepted(fresh_pm.get(submissions_url))
        executions = accepted(fresh_pm.get(f"{task_url}/executions"))
    assert history == [{**first, "review": rejected}, {**corrected, "review": approved}]
    assert Path(history[1]["proof_ref"]).read_text() == verified_proof.read_text()
    workers = [entry for entry in executions if entry["kind"] == "worker"]
    assert [entry["state"] for entry in workers] == ["submitted", "lost_child", "rejected", "submitted", "approved"]
    assert [entry["stage"] for entry in workers] == ["developer", "qa", "qa", "rework", "qa"]
    assert workers[0]["reports"][0]["proof_ref"] != history[0]["proof_ref"]
    assert workers[0]["selected_model"] == "example-model" and workers[0]["reports"][0]["observed_model"] == "runtime-a"
    with Session(engine) as session:
        assert len(session.exec(select(TaskSubmission)).all()) == 2
        assert len(session.exec(select(SubmissionReview)).all()) == 2
        assert not session.exec(select(AssignmentHold)).all()

    monkeypatch.setenv("DASHBOARD_PROOF_ROOT", str(tmp_path))
    dashboard_task_url = f"/api/v2/dashboard/tasks/{task_id}"
    proof_url = f"{dashboard_task_url}/submissions/{corrected['execution_id']}/proof"
    for historical_body in (unrated_rejection, {**unrated_rejection, "developer_rating": None}):
        # Simulate both persisted forms of an unrated review in this disposable database.
        with Session(engine) as session:
            row = session.get(SubmissionReview, rejected["execution_id"])
            row.body = {key: value for key, value in historical_body.items() if key != "submission_id"}
            session.commit()
        expected_review = {**rejected, "developer_rating": None}
        historical = accepted(pm.get(submissions_url))
        assert historical == [{**first, "review": expected_review}, {**corrected, "review": approved}]
        detail = accepted(pm.get(f"{dashboard_task_url}/detail"))
        assert [entry["review"] for entry in detail["submissions"]] == [expected_review, approved]
        assert detail["proofs"][str(corrected["execution_id"])]["state"] == "file"
        assert pm.get(proof_url).content == verified_proof.read_bytes()
        assert developer.get(f"{dashboard_task_url}/detail").status_code == 403
        assert developer.get(proof_url).status_code == 403

    evidence = json.dumps({
        "submissions": history, "worker_executions": workers,
    }, indent=2).replace(str(tmp_path), "$ARTIFACT_ROOT")
    assert all(value not in evidence for value in [*first_token.values(), *qa_token.values(), *qa2_token.values()])
    print(f"proofs_enabled={proofs_enabled} models_enabled={models_enabled}")
    print("Denied wrong role, same-task contributor, expired token, changed replay and older submission verdict.")
    print("history_begin")
    print(evidence)
    print("history_end")


def test_submission_mysql_schema_compiles():
    for model in (TaskSubmission, SubmissionReview):
        ddl = str(CreateTable(model.__table__).compile(dialect=mysql.dialect()))
        assert "DATETIME(6)" in ddl and "FOREIGN KEY" in ddl
