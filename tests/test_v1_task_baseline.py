"""Characterize the v1 task workflow before changing its state machine."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import SQLModel, create_engine

from src.api.routes import router
from src.models import database
from src.services import task_service


@pytest.fixture
def api(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'v1.db'}",
        connect_args={"check_same_thread": False},
    )
    # The normal dependency and simulated pickup read database.engine.
    # Long polling opens fresh sessions with task_service.engine.
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(task_service, "engine", engine)
    monkeypatch.setenv("API_KEY_HEADLESS_PM", "isolated-v1-test")

    app = FastAPI()
    app.include_router(router)
    try:
        SQLModel.metadata.create_all(engine)
        with TestClient(
            app,
            base_url="http://testserver/api/v1/",
            headers={"X-API-Key": "isolated-v1-test"},
        ) as client:
            yield client
    finally:
        engine.dispose()


def json_ok(response):
    assert response.status_code == 200, response.text
    return response.json()


def register(api, agent_id, role, level="senior"):
    result = json_ok(api.post("register", json={
        "agent_id": agent_id,
        "role": role,
        "level": level,
    }))
    assert result["agent"]["agent_id"] == agent_id
    assert result["agent"]["role"] == role
    assert result["agent"]["level"] == level
    return result["next_task"]


@pytest.fixture
def hierarchy(api):
    assert register(api, "planning", "pm") is None
    epic = json_ok(api.post("epics", params={"agent_id": "planning"}, json={
        "name": "Baseline epic", "description": "Workflow example",
    }))
    feature = json_ok(api.post("features", params={"agent_id": "planning"}, json={
        "name": "Baseline feature", "description": "Workflow example", "epic_id": epic["id"],
    }))
    assert feature["epic_id"] == epic["id"]
    return epic["id"], feature["id"]


def create_task(api, hierarchy, creator="planning", title="Implement feature"):
    epic_id, feature_id = hierarchy
    task = json_ok(api.post("tasks/create", params={"agent_id": creator}, json={
        "feature_id": feature_id,
        "title": title,
        "description": "Exercise the v1 workflow",
        "target_role": "backend_dev",
        "difficulty": "senior",
        "branch": "example",
    }))
    assert task["epic_id"] == epic_id
    assert task["feature_id"] == feature_id
    assert task["created_by"] == creator
    assert task["status"] == "pending"
    assert task["locked_by"] is None
    return task["id"]


def next_task(api, role="backend_dev", level="senior", **params):
    return json_ok(api.get("tasks/next", params={"role": role, "level": level, **params}))


def lock(api, task_id, agent_id):
    return api.post(f"tasks/{task_id}/lock", params={"agent_id": agent_id})


def set_status(api, task_id, agent_id, status, notes=None):
    return json_ok(api.put(
        f"tasks/{task_id}/status",
        params={"agent_id": agent_id},
        json={"status": status, "notes": notes},
    ))


def test_v1_task_lifecycle(api, hierarchy):
    assert register(api, "developer", "backend_dev") is None
    assert register(api, "second-developer", "backend_dev") is None
    assert register(api, "reviewer", "qa", "junior") is None
    task_id = create_task(api, hierarchy, creator="developer")

    assert register(api, "developer", "backend_dev") is None
    assert next_task(api, timeout=0) is None
    assert next_task(api, role="qa", simulate=True) is None

    released = set_status(api, task_id, "planning", "created", "Ready for development")
    assert released["task"]["status"] == "created"
    assert released["task"]["notes"] == "Ready for development"
    assert next_task(api, role="frontend_dev", simulate=True) is None
    assert next_task(api, level="junior", simulate=True) is None
    assert next_task(api, role="qa", simulate=True) is None
    assert next_task(api, level="principal", simulate=True)["id"] == task_id
    assert next_task(api, timeout=0)["id"] == task_id
    candidate = register(api, "developer", "backend_dev")
    assert candidate["id"] == task_id
    assert candidate["locked_by"] is None

    locked = json_ok(lock(api, task_id, "developer"))
    assert locked["status"] == "created"
    assert locked["locked_by"] == "developer"
    assert locked["locked_at"] is not None
    assert lock(api, task_id, "second-developer").status_code == 409
    assert next_task(api, simulate=True) is None

    working = set_status(api, task_id, "developer", "under_work")
    assert working["task"]["locked_by"] == "developer"
    assert working["task"]["status"] == "under_work"

    follow_up_id = create_task(api, hierarchy, title="Follow-up work")
    set_status(api, follow_up_id, "planning", "created")
    done = set_status(api, task_id, "developer", "dev_done", "Ready for QA")
    assert done["task"]["status"] == "dev_done"
    assert done["task"]["locked_by"] is None
    assert done["task"]["locked_at"] is None
    assert done["next_task"]["id"] == follow_up_id
    assert done["workflow_status"] == "continue"
    assert done["auto_continue"] is True

    handoff = register(api, "reviewer", "qa", "junior")
    assert handoff["id"] == task_id
    assert handoff["target_role"] == "backend_dev"
    assert handoff["difficulty"] == "senior"
    assert json_ok(lock(api, task_id, "reviewer"))["locked_by"] == "reviewer"
    set_status(api, task_id, "reviewer", "under_work")
    reviewed = set_status(api, task_id, "reviewer", "qa_done")
    assert reviewed["task"]["status"] == "qa_done"
    assert reviewed["task"]["locked_by"] is None
    assert reviewed["next_task"] is None
    assert reviewed["workflow_status"] == "no_tasks"
    assert reviewed["auto_continue"] is False

    history = json_ok(api.get("changelog"))
    assert [
        (entry["old_status"], entry["new_status"], entry["changed_by"], entry["notes"])
        for entry in reversed(history) if entry["task_id"] == task_id
    ] == [
        ("pending", "pending", "developer", "Task created (pending)"),
        ("pending", "created", "planning", "Ready for development"),
        ("created", "under_work", "developer", None),
        ("under_work", "dev_done", "developer", "Ready for QA"),
        ("dev_done", "under_work", "reviewer", None),
        ("under_work", "qa_done", "reviewer", None),
    ]


def test_v1_direct_lock_and_status_do_not_enforce_pickup_rules(api, hierarchy):
    register(api, "frontend", "frontend_dev", "junior")
    task_id = create_task(api, hierarchy)
    assert next_task(api, role="frontend_dev", level="junior", simulate=True) is None

    locked = json_ok(lock(api, task_id, "frontend"))
    assert locked["status"] == "pending"
    assert locked["locked_by"] == "frontend"

    register(api, "developer", "backend_dev")
    released = set_status(api, task_id, "developer", "created")
    assert released["task"]["status"] == "created"
    assert released["task"]["locked_by"] == "frontend"

    skipped = set_status(api, task_id, "developer", "qa_done")
    assert skipped["task"]["status"] == "qa_done"
    assert skipped["task"]["locked_by"] == "frontend"


@pytest.mark.parametrize(("params", "expected_wait"), [
    ({"timeout": 0}, 0),
    ({}, 180),
])
def test_v1_idle_pickup_returns_null(api, monkeypatch, params, expected_wait):
    sleeps = []

    def advance(seconds):
        assert seconds > 0
        sleeps.append(seconds)
        assert sum(sleeps) <= expected_wait

    # Replace the service's reference so unrelated threads still use real time.
    monkeypatch.setattr(task_service, "time", SimpleNamespace(
        time=lambda: sum(sleeps),
        sleep=advance,
    ))

    assert next_task(api, **params) is None
    assert sum(sleeps) == expected_wait
