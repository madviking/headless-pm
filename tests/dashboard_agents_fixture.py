"""Add running and recovered assignments to the disposable dashboard project."""

from contextlib import ExitStack
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from src.models.assignment import AssignmentLease
from src.models.database import engine
from src.models.enums import AgentRole, DifficultyLevel, TaskStatus
from src.models.identity import IdentityResponsibility as Role
from src.models.models import Agent, Task
from src.models.orchestrator import OrchestratorSession
from src.services.assignment import _utcnow
from src.services.assignment_context import ContextPolicyInput, set_task_context
from src.services.identity_service import authenticate_credential, issue_credential
from src.services.orchestrator_inventory import INVENTORY_TTL


def seed_agent_activity(app, keys, ids, proof_dir, scenario):
    if scenario == "idle":
        with Session(engine) as session:
            inventory = session.exec(select(OrchestratorSession).where(
                OrchestratorSession.identity_id == ids["orchestrator"],
            )).one()
            inventory.refreshed_at = _utcnow() - INVENTORY_TTL - timedelta(minutes=1)
            session.commit()
        return
    if scenario not in {"busy", "interrupted"}:
        raise ValueError(f"Unknown disposable Agents scenario: {scenario}")

    now = _utcnow()
    with Session(engine) as session:
        original = session.get(Task, 1)
        tasks = [Task(
            title=title, description="Disposable Agents scenario", branch="v2",
            created_by_id=original.created_by_id, feature_id=original.feature_id, target_role=AgentRole.BACKEND_DEV,
            difficulty=DifficultyLevel.SENIOR, status=TaskStatus.PENDING,
        ) for title in ("Worker assignment", "Waiting assignment")]
        session.add_all(tasks)
        if scenario == "busy":
            session.add_all([
                Agent(agent_id=f"old-registration-{index}", role=AgentRole.BACKEND_DEV,
                      level=DifficultyLevel.SENIOR, last_seen=now - timedelta(days=2))
                for index in range(120)
            ])
        session.commit()
        first, second = (task.id for task in tasks)
        for task_id in (first, second):
            for role in (Role.DEVELOPER, Role.QA):
                set_task_context(session, task_id, role, ContextPolicyInput(
                    instruction_version=1, acceptance_criteria=["Check the Agents activity projection."],
                ))
        _, alternative = issue_credential(session, "Fixture replacement", [Role.DEVELOPER])
        alternative_id = authenticate_credential(session, alternative).identity_id

    with ExitStack() as stack:
        clients = {
            role: stack.enter_context(TestClient(app, headers={"X-API-Key": key}))
            for role, key in {**keys, "alternative": alternative}.items()
            if role in {"pm", "orchestrator", "developer", "qa", "alternative"}
        }
        pm, orch = clients["pm"], clients["orchestrator"]
        inventory = "/api/v2/orchestrator/sessions/dashboard-fixture"

        def release(task, priority):
            path = f"/api/v2/tasks/{task}"
            requirements = {"minimum_capability": "standard", "reasoning_effort": "high"}
            pm.put(f"{path}/plan", json={
                "revision": 0, "priority": priority, "proof_request": "Verify the Agents fixture output.",
                "model_requirements": {"developer": requirements, "qa": requirements},
            }).raise_for_status()
            pm.post(f"{path}/actions/release", json={"revision": 1, "notes": "Release Agents fixture"}).raise_for_status()

        def reserve(run, worker):
            hold = orch.post(f"{inventory}/assignments", json={"run_id": run, "worker_identity_id": worker})
            hold.raise_for_status()
            assignment = hold.json()["assignment_id"]
            return assignment, f"/api/v2/assignments/{assignment}"

        def claim(path, client):
            result = client.post(f"{path}/claim")
            result.raise_for_status()
            return {"X-Assignment-Token": result.headers["X-Assignment-Token"]}

        def expire(assignment):
            with Session(engine) as session:
                session.get(AssignmentLease, assignment).expires_at = _utcnow() - timedelta(seconds=1)
                session.commit()

        orch.put(inventory, json={
            "host": "dashboard-agents-fixture", "provider": "synthetic", "available_concurrency": 3,
            "models": [{"model_id": "fixture-model", "capability": "advanced", "reasoning_efforts": ["high"]}],
        }).raise_for_status()
        release(first, 80)
        release(second, 60)
        developer = clients["developer"]
        if scenario == "busy":
            _, path = reserve("running-worker", ids["developer"])
            token = claim(path, developer)
            developer.post(f"{path}/execution", headers=token, json={
                "request_id": "observed", "phase": "started", "observed_provider": "fixture-runtime",
                "observed_model": "runtime-model", "observed_effort": "medium",
            }).raise_for_status()
            developer.post(f"{path}/actions/progress", headers=token, json={
                "request_id": "checkpoint", "notes": "agents-private-checkpoint-marker",
            }).raise_for_status()
            reserve("waiting-worker", alternative_id)
            return

        interrupted, path = reserve("interrupted-worker", ids["developer"])
        claim(path, developer)
        expire(interrupted)
        recovered = orch.post(f"{inventory}/recovery/{interrupted}", json={"state": "lost_child"})
        assert recovered.raise_for_status().json()["outcome"] == "released"
        _, path = reserve("reviewed-replacement", alternative_id)
        worker = clients["alternative"]
        token = claim(path, worker)
        proof = proof_dir / "agents-replacement.md"
        proof.write_text("# Agents replacement proof\n\nIndependent approval of the replacement attempt.\n")
        submission = worker.post(f"{path}/complete", headers=token, json={
            "request_id": "submit", "contribution": "Recovered worker delivered the synthetic output",
            "base": "fixture-base", "revision": "fixture-agents-replacement", "proof_ref": str(proof),
            "test_results": ["Synthetic fixture check"], "gaps": [],
        }).raise_for_status().json()
        _, path = reserve("independent-reviewer", ids["qa"])
        qa = clients["qa"]
        token = claim(path, qa)
        qa.post(f"{path}/review", headers=token, json={
            "request_id": "review", "submission_id": submission["execution_id"], "verdict": "approved",
            "findings": "Fixture approval of the replacement", "proof_access": "verified", "developer_rating": 5,
        }).raise_for_status()
        expired, path = reserve("expired-ownership", ids["developer"])
        claim(path, developer)
        expire(expired)
