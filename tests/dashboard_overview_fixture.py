"""Extend the shared disposable project with comparable dashboard counts."""

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlmodel import Session

from src.models.database import engine
from src.models.document_enums import ServiceStatus
from src.models.enums import AgentRole, DifficultyLevel, TaskStatus
from src.models.models import Service, Task
from src.services.orchestrator_inventory import _utcnow


def seed_overview(app, scenario, committed_task, credentials):
    now = _utcnow()
    with Session(engine) as session:
        previous = session.get(Task, committed_task)
        previous.status = TaskStatus.COMMITTED
        previous.title = "Recorded committed task"
        session.add(Service(service_name="Fixture running service", owner_agent_id="fixture-pm",
                            ping_url="", status=ServiceStatus.UP, last_heartbeat=now))
        if scenario == "busy":
            session.add(Service(service_name="Fixture stale service", owner_agent_id="fixture-pm",
                                ping_url="", status=ServiceStatus.UP,
                                last_heartbeat=now - timedelta(hours=1)))
            blocked = Task(title="Fixture plan awaiting approval", description="Synthetic PM blocker", branch="v2",
                           created_by_id=previous.created_by_id, feature_id=previous.feature_id,
                           target_role=AgentRole.BACKEND_DEV, difficulty=DifficultyLevel.SENIOR,
                           status=TaskStatus.PENDING)
            session.add(blocked)
        session.commit()
        if scenario == "busy":
            blocked_id = blocked.id

    if scenario == "busy":
        with TestClient(app, headers={"X-API-Key": credentials["pm"]}) as pm:
            path = f"/api/v2/tasks/{blocked_id}"
            pm.put(f"{path}/plan", json={"revision": 0, "priority": 30}).raise_for_status()
            pm.post(f"{path}/actions/block", json={"revision": 1, "notes": "Waiting for fixture approval"}).raise_for_status()
    if scenario == "partial":
        with engine.begin() as connection:
            connection.exec_driver_sql("ALTER TABLE service RENAME TO fixture_unavailable_service")
