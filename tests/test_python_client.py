"""Use the typed client against an isolated API with distinct credentials."""

from contextlib import AsyncExitStack

import httpx
import pytest
from pydantic import SecretStr

from src.client import ScopedClient
from src.main import app
from src.services.assignment import IdleAssignment, ReservedAssignment, ReserveInput
from src.services.execution import DispatchReport, WorkerReport
from src.services.orchestrator_inventory import InventoryInput
from src.services.submission import ReviewInput, SubmissionInput
from src.services.task_planning import PlanInput, PlanningAction
from tests.test_v2_assignment_dispatch import INVENTORY, PROOF, REQUIREMENT, dispatch_board
from tests.test_v2_task_planning import board


@pytest.mark.asyncio
@pytest.mark.parametrize("proofs_enabled", [True, False], ids=["proofs-on", "proofs-off"])
@pytest.mark.parametrize("models_enabled", [True, False], ids=["models-on", "models-off"])
async def test_scoped_clients_preserve_proof_and_http_rejections(
    dispatch_board, tmp_path, monkeypatch, proofs_enabled, models_enabled,
):
    _, fixtures, ids, task_id, *_ = dispatch_board
    monkeypatch.setenv("PROOFS_ENABLED", str(proofs_enabled).lower())
    monkeypatch.setenv("MODEL_CAPABILITY_ENABLED", str(models_enabled).lower())
    proof_request = PROOF if proofs_enabled else None
    async with AsyncExitStack() as stack:
        clients = {}
        for role in ("pm", "first", "mixed", "alternative", "reviewer", "invalid"):
            http = await stack.enter_async_context(httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://client.test", trust_env=False,
            ))
            key = fixtures[role].headers["X-API-Key"] if role in fixtures else "fixture-invalid"
            clients[role] = ScopedClient(http, key)
        pm, orch, developer, other, qa, invalid = (clients[role] for role in clients)
        with pytest.raises(httpx.HTTPStatusError) as denied:
            await invalid.identity()
        assert denied.value.response.status_code == 401
        assert (await developer.identity()).identity_id == ids["mixed"]

        plan = await pm.save_plan(task_id, PlanInput(
            revision=0, priority=50, proof_request=proof_request,
            model_requirements={"developer": REQUIREMENT, "qa": REQUIREMENT},
        ))
        await orch.register_inventory("example", InventoryInput.model_validate(INVENTORY))
        request = ReserveInput(run_id="idle", worker_identity_id=ids["mixed"])
        idle = await orch.reserve_assignment("example", request)
        assert isinstance(idle, IdleAssignment)
        assert idle.reason == "no_eligible_stage"

        release = PlanningAction(revision=plan.revision, notes="Release isolated fixture")
        with pytest.raises(httpx.HTTPStatusError) as denied:
            await developer.plan_action(task_id, "release", release)
        assert denied.value.response.status_code == 403
        await pm.plan_action(task_id, "release", release)
        hold = await orch.reserve_assignment("example", request.model_copy(update={"run_id": "dev"}))
        assert isinstance(hold, ReservedAssignment)
        assert not hasattr(hold, "context")

        for read in (other.assignment_context, other.claim_assignment):
            with pytest.raises(httpx.HTTPStatusError) as denied:
                await read(hold.assignment_id)
            assert denied.value.response.status_code == 404
        claim = await developer.claim_assignment(hold.assignment_id)
        assert claim.context.proof_request == proof_request
        assert claim.token.get_secret_value() not in repr(claim)
        assert await developer.assignment_context(hold.assignment_id) == claim.context

        patch = tmp_path / "contribution.patch"
        patch.write_text("Exact isolated contribution\n")
        proof = tmp_path / "checks.txt"
        proof.write_text("Isolated check passed\n")
        proof_ref = str(proof) if proofs_enabled else None
        submission = SubmissionInput(
            request_id="done", contribution="Check fixture", base="base", patch_ref=str(patch),
            proof_ref=proof_ref, test_results=["Isolated check passed"], gaps=[],
        )
        with pytest.raises(httpx.HTTPStatusError) as denied:
            await developer.complete_assignment(hold.assignment_id, SecretStr("0" * 64), submission)
        assert denied.value.response.status_code == 409
        await orch.report_dispatch("example", "dev", DispatchReport(request_id="start", phase="started"))
        await developer.report_worker(
            hold.assignment_id, claim.token,
            WorkerReport(request_id="end", phase="finished", outcome="completed", observed_model="fixture"),
        )
        if proofs_enabled:
            missing_proof = submission.model_copy(update={"proof_ref": None})
            with pytest.raises(httpx.HTTPStatusError) as denied:
                await developer.complete_assignment(hold.assignment_id, claim.token, missing_proof)
            assert denied.value.response.status_code == 422
        submitted = await developer.complete_assignment(hold.assignment_id, claim.token, submission)
        qa_hold = await orch.reserve_assignment(
            "example", ReserveInput(run_id="qa", worker_identity_id=ids["reviewer"]),
        )
        assert isinstance(qa_hold, ReservedAssignment)
        review_claim = await qa.claim_assignment(qa_hold.assignment_id)
        assert review_claim.token.get_secret_value() not in repr(review_claim)
        previous, = review_claim.context.submissions
        assert previous.execution_id == submitted.execution_id
        assert previous.proof_required is proofs_enabled
        assert previous.proof_request == proof_request
        assert previous.proof_ref == proof_ref
        assert await qa.assignment_context(qa_hold.assignment_id) == review_claim.context
        with pytest.raises(httpx.HTTPStatusError) as denied:
            await qa.claim_assignment(qa_hold.assignment_id)
        assert denied.value.response.status_code == 409
        await qa.review_assignment(qa_hold.assignment_id, review_claim.token, ReviewInput(
            request_id="checked", submission_id=submitted.execution_id, verdict="approved",
            findings="Reproduced isolated check", proof_access="verified" if proofs_enabled else None,
            developer_rating=4,
        ))
        history, = await pm.task_submissions(task_id)
        assert history.review is not None
        assert history.review.verdict == "approved"
        assert history.patch_ref == str(patch)
        assert {entry.run_id for entry in await pm.task_executions(task_id)} >= {"dev", "qa"}
        with pytest.raises(httpx.HTTPStatusError) as denied:
            await qa.task_executions(task_id)
        assert denied.value.response.status_code == 403
