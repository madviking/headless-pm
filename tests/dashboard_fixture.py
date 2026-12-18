"""Disposable loopback fixture for dashboard phase 4. Read its bootstrap from a private pipe."""

import argparse
import json
import os
from pathlib import Path
import secrets
import socket


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path, help="A new directory for the SQLite project and synthetic proof.")
    parser.add_argument("--legacy", action="store_true", help="Serve only the v1 API.")
    args = parser.parse_args()
    args.project.mkdir(mode=0o700)
    test_local_reads = args.legacy and os.getenv("DASHBOARD_FIXTURE_AUTO_READ") == "1"
    overview_case = os.getenv("DASHBOARD_FIXTURE_OVERVIEW")
    agents_case = None if args.legacy else os.getenv("DASHBOARD_FIXTURE_AGENTS")
    if overview_case == "busy":
        agents_case = "busy"
    actions_case = not args.legacy and os.getenv("DASHBOARD_FIXTURE_TASK_ACTIONS") == "true"
    detail_fixture = not args.legacy and (
        os.getenv("DASHBOARD_FIXTURE_TASK_DETAIL") == "true" or agents_case is not None or actions_case
    )
    proof_dir = args.project.resolve()
    if detail_fixture:
        proof_dir = proof_dir / "proof"
        proof_dir.mkdir(mode=0o700)
        os.environ["DASHBOARD_PROOF_ROOT"] = str(proof_dir)
    legacy_key = secrets.token_hex(32)
    manual_key = secrets.token_hex(32) if test_local_reads else legacy_key
    os.environ["TMPDIR"] = str(args.project.resolve())
    os.environ.update({
        "DB_CONNECTION": "sqlite",
        "DATABASE_URL": f"sqlite:///{args.project.resolve() / 'project.sqlite3'}",
        "ENVIRONMENT": "production",
        "API_KEY": manual_key,
        "API_KEY_HEADLESS_PM": legacy_key,
        "HEADLESS_PM_API_KEY": legacy_key,
        "PROJECT_NAME": "Disposable dashboard project",
        "SHARED_PATH": str(args.project.resolve()),
        "PROOFS_ENABLED": "true",
        "MODEL_CAPABILITY_ENABLED": "true",
    })

    import uvicorn
    from fastapi import FastAPI
    from fastapi.responses import RedirectResponse
    from sqlmodel import Session

    from src.main import app
    from src.models.database import create_db_and_tables, engine
    from src.models.enums import AgentRole, DifficultyLevel, TaskStatus
    from src.models.identity import IdentityResponsibility as Role
    from src.models.models import Agent, Document, Epic, Feature, Task
    from src.models.document_enums import DocumentType
    from src.services.assignment_context import ContextPolicyInput, publish_instructions, set_task_context
    from src.services.identity_service import authenticate_credential, issue_credential, revoke_credential

    create_db_and_tables()
    with Session(engine) as session:
        author = Agent(agent_id="fixture-pm", role=AgentRole.PM, level=DifficultyLevel.SENIOR)
        feature = Feature(name="Dashboard fixture", description="Isolated", epic=Epic(name="Phase 4", description="Disposable"))
        legacy_task = Task(title="Legacy fixture task", description="Legacy v1 smoke check", branch="main", creator=author, feature=feature,
                           target_role=AgentRole.BACKEND_DEV, difficulty=DifficultyLevel.SENIOR,
                           status=TaskStatus.CREATED)
        planned = Task(title="Scoped fixture task", description="Scoped access and reviewed history", branch="v2", creator=author, feature=feature,
                       target_role=AgentRole.BACKEND_DEV, difficulty=DifficultyLevel.SENIOR,
                       status=TaskStatus.PENDING)
        session.add_all([legacy_task, planned])
        if test_local_reads:
            session.add(Document(doc_type=DocumentType.UPDATE, author_id=author.agent_id,
                                 title="Legacy fixture document", content="Local dashboard read check"))
        session.commit()
        task = planned.id
        older_task = legacy_task.id
        stalled = None
        pending = None
        if detail_fixture and not agents_case:
            parked = Task(title="Stalled fixture task", description="Expired worker claim", branch="v2",
                          creator=author, feature=feature, target_role=AgentRole.BACKEND_DEV,
                          difficulty=DifficultyLevel.SENIOR, status=TaskStatus.PENDING)
            session.add(parked)
            session.commit()
            stalled = parked.id
        if actions_case:
            candidate = Task(title="Pending fixture task", description="Release transition", branch="v2",
                             creator=author, feature=feature, target_role=AgentRole.BACKEND_DEV,
                             difficulty=DifficultyLevel.SENIOR, status=TaskStatus.PENDING)
            session.add(candidate)
            session.commit()
            pending = candidate.id
        if not args.legacy:
            keys, ids = {}, {}
            for role in Role:
                keys[role] = issue_credential(session, f"Fixture {role.value}", [role])[1]
                ids[role] = authenticate_credential(session, keys[role]).identity_id
            revoked_id, keys["revoked"] = issue_credential(session, "Fixture revoked", [Role.PM])
            revoke_credential(session, revoked_id)
            keys["combined"] = issue_credential(session, "Fixture combined", [Role.PM, Role.QA])[1]
            if actions_case:
                keys["contributor"] = issue_credential(session, "Fixture contributor", [Role.DEVELOPER, Role.QA])[1]
            for role in (Role.DEVELOPER, Role.QA):
                publish_instructions(session, role, 1, f"Fixture instructions for {role.value}")
                publish_instructions(session, role, 2, f"Fixture revised instructions for {role.value}")
                set_task_context(session, task, role, ContextPolicyInput(
                    instruction_version=1 if role == Role.DEVELOPER else 2,
                    acceptance_criteria=["Check the synthetic project"],
                ))
                if stalled is not None:
                    set_task_context(session, stalled, role, ContextPolicyInput(
                        instruction_version=1, acceptance_criteria=["Check the recovery fixture"],
                    ))
                if pending is not None:
                    set_task_context(session, pending, role, ContextPolicyInput(
                        instruction_version=1, acceptance_criteria=["Check the planning transition"],
                    ))

    # Mount real routes without the running application's service lifecycle.
    fixture = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    if test_local_reads:
        @fixture.get("/api/v1/documents/99999")
        def redirected_document():
            return RedirectResponse("/fixture-redirect-target")

        @fixture.get("/fixture-redirect-target")
        def record_redirect():
            (args.project / "followed-redirect").touch()
            return {"followed": True}

    fixture.router.routes.extend(
        route for route in app.routes
        if route.path.startswith("/api/v1/") or (not args.legacy and route.path.startswith("/api/v2/"))
    )
    fixture.user_middleware = app.user_middleware.copy()
    if not args.legacy:
        seed_history(fixture, task, keys, ids, proof_dir, observe=detail_fixture)
        if agents_case:
            from tests.dashboard_agents_fixture import seed_agent_activity

            seed_agent_activity(fixture, keys, ids, proof_dir, agents_case)
        if stalled is not None:
            checkpoint = proof_dir / "checkpoint.md" if actions_case else None
            stalled_token = seed_stalled_task(fixture, stalled, keys, ids, checkpoint)
            (proof_dir / "proof-1.md").unlink()
            (proof_dir / "proof-1.md").symlink_to(proof_dir / "proof-2.md")
        if pending is not None:
            from fastapi.testclient import TestClient

            with TestClient(fixture, headers={"X-API-Key": keys["pm"]}) as pm:
                pm.put(f"/api/v2/tasks/{pending}/plan", json={
                    "revision": 0, "priority": 60, "prerequisites": [stalled],
                    "proof_request": "Show release after clearing the outstanding prerequisite.",
                }).raise_for_status()
        # Seed the same history before applying the switch settings under test.
        for switch in ("MODEL_CAPABILITY_ENABLED", "PROOFS_ENABLED"):
            override = os.getenv(f"DASHBOARD_FIXTURE_{switch}")
            if override is not None:
                os.environ[switch] = override

    if overview_case:
        from tests.dashboard_overview_fixture import seed_overview

        seed_overview(fixture, overview_case, older_task, keys if not args.legacy else None)

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        bootstrap = {"api": f"http://127.0.0.1:{sock.getsockname()[1]}", "task": task, "older_task": older_task}
        if stalled is not None:
            bootstrap["stalled"] = stalled
        if pending is not None:
            bootstrap.update({"pending": pending, "stalled_token": stalled_token, "proof_dir": str(proof_dir)})
        bootstrap["keys"] = {"legacy": legacy_key} if args.legacy else keys
        if test_local_reads:
            bootstrap["keys"]["manual"] = manual_key
        print(json.dumps(bootstrap), flush=True)
        uvicorn.Server(uvicorn.Config(fixture, lifespan="off", access_log=False)).run(sockets=[sock])


def seed_history(app, task, keys, ids, project, *, observe=False):
    from contextlib import ExitStack
    from fastapi.testclient import TestClient

    def accepted(response):
        if not response.is_success:
            raise RuntimeError(f"Fixture request failed ({response.status_code}) at {response.request.url.path}")
        return response.json()

    with ExitStack() as stack:
        clients = {
            role: stack.enter_context(TestClient(app, headers={"X-API-Key": keys[role]}))
            for role in ("pm", "developer", "qa", "orchestrator")
        }
        pm, orch = clients["pm"], clients["orchestrator"]
        base = f"/api/v2/tasks/{task}"
        inventory = "/api/v2/orchestrator/sessions/dashboard-fixture"
        accepted(pm.put(f"{base}/plan", json={
            "revision": 0, "priority": 70, "proof_request": "Verify the isolated fixture output.",
            "model_requirements": {
                "developer": {"minimum_capability": "standard", "reasoning_effort": "high"},
                "qa": {"minimum_capability": "advanced", "reasoning_effort": "high"},
            },
        }))
        accepted(pm.post(f"{base}/actions/release", json={"revision": 1, "notes": "Release fixture"}))
        accepted(orch.put(inventory, json={
            "host": "dashboard-fixture", "provider": "synthetic", "available_concurrency": 1,
            "models": [{"model_id": "fixture-model", "capability": "advanced", "reasoning_efforts": ["high"]}],
        }))

        def claim(role, run):
            hold = accepted(orch.post(f"{inventory}/assignments", json={
                "run_id": run, "worker_identity_id": ids[role],
            }))
            path = f'/api/v2/assignments/{hold["assignment_id"]}'
            response = clients[role].post(f"{path}/claim")
            accepted(response)
            return path, {"X-Assignment-Token": response.headers["X-Assignment-Token"]}

        for number, verdict in enumerate(("rejected", "approved"), start=1):
            proof = project / f"proof-{number}.md"
            proof.write_text(f"# Fixture proof for attempt {number}\n\nIndependent verdict {verdict}.\n")
            path, token = claim("developer", f"fixture-developer-{number}")
            if observe:
                accepted(clients["developer"].post(f"{path}/execution", headers=token, json={
                    "request_id": "observed", "phase": "started",
                    "observed_provider": "fixture-runtime", "observed_model": "runtime-model",
                    "observed_effort": "medium",
                }))
            submission = accepted(clients["developer"].post(f"{path}/complete", headers=token, json={
                "request_id": "submit", "contribution": f"Fixture output {number}", "base": "fixture-base",
                "revision": f"fixture-revision-{number}", "proof_ref": str(proof),
                "test_results": ["Synthetic fixture check"], "gaps": [],
            }))
            path, token = claim("qa", f"fixture-review-{number}")
            accepted(clients["qa"].post(f"{path}/review", headers=token, json={
                "request_id": "review", "submission_id": submission["execution_id"], "verdict": verdict,
                "findings": f"Fixture verdict {verdict}", "proof_access": "verified",
                "developer_rating": 2 if verdict == "rejected" else 5,
            }))


def seed_stalled_task(app, task, keys, ids, checkpoint=None):
    from datetime import timedelta
    from hashlib import sha256

    from fastapi.testclient import TestClient
    from sqlmodel import Session

    from src.models.assignment import AssignmentLease
    from src.models.database import engine
    from src.models.orchestrator import OrchestratorSession
    from src.services.orchestrator_inventory import _utcnow

    base = f"/api/v2/tasks/{task}"
    with TestClient(app, headers={"X-API-Key": keys["pm"]}) as pm:
        pm.put(f"{base}/plan", json={"revision": 0, "priority": 50, "proof_request": "Check the recovery fixture."}).raise_for_status()
        pm.post(f"{base}/actions/release", json={"revision": 1, "notes": "Release recovery fixture"}).raise_for_status()
    with TestClient(app, headers={"X-API-Key": keys["orchestrator"]}) as orch:
        hold = orch.post("/api/v2/orchestrator/sessions/dashboard-fixture/assignments", json={
            "run_id": "stalled-worker", "worker_identity_id": ids["developer"],
        }).raise_for_status().json()
    with TestClient(app, headers={"X-API-Key": keys["developer"]}) as worker:
        path = f'/api/v2/assignments/{hold["assignment_id"]}'
        claim = worker.post(f"{path}/claim").raise_for_status()
        token = claim.headers["X-Assignment-Token"]
        if checkpoint is not None:
            checkpoint.write_text("# Fixture checkpoint\n\nWork saved before lease expiry.\n")
            worker.post(f"{path}/actions/progress", headers={"X-Assignment-Token": token}, json={
                "request_id": "fixture-checkpoint", "notes": "Resume the original work.", "artifact": str(checkpoint),
            }).raise_for_status()
    with Session(engine) as session:
        lease = session.get(AssignmentLease, hold["assignment_id"])
        inventory = session.get(OrchestratorSession, (ids["orchestrator"], sha256(b"dashboard-fixture").hexdigest()))
        lease.expires_at = _utcnow() - timedelta(minutes=1)
        inventory.refreshed_at = _utcnow() - timedelta(minutes=6)
        session.commit()
    return token


if __name__ == "__main__":
    main()
