"""Verify dedicated v2 identities and isolated session inventories."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from sqlalchemy import inspect
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable
from sqlmodel import Session, SQLModel, create_engine, select

from src.models.identity import IdentityResponsibility as Grant, OrchestratorGrant, ResponsibilityGrant
from src.models.orchestrator import OrchestratorSession
from src.services import orchestrator_inventory
from src.services.identity_service import issue_credential, revoke_credential
from tests.test_v2_identity import client, engine


INVENTORIES = "/api/v2/orchestrator/sessions"
INVENTORY = {
    "host": "Codex test host",
    "provider": "OpenAI",
    "available_concurrency": 1,
    "models": [{"model_id": "test-provider/launchable-model", "capability": "advanced",
                "reasoning_efforts": ["medium", "high"]}],
}


def _issue(engine, name, *grants):
    with Session(engine) as db:
        credential_id, token = issue_credential(db, name, grants)
    return credential_id, {"X-API-Key": token}


def test_orchestrator_grants_are_exclusive_across_issuance_and_rotation(engine, client):
    old_id, orchestrator = _issue(engine, "pilot", Grant.ORCHESTRATOR)
    for role in (Grant.PM, Grant.DEVELOPER, Grant.QA):
        _, other = _issue(engine, role.value, role)
        for name, grants in [
            ("mixed", [Grant.ORCHESTRATOR, role]),
            ("pilot", [role]),
            (role.value, [Grant.ORCHESTRATOR]),
        ]:
            with pytest.raises(ValueError, match="dedicated identity"):
                _issue(engine, name, *grants)
        assert client.get("/api/v2/identity", headers=other).json()["responsibilities"] == [role.value]
    original = client.get("/api/v2/identity", headers=orchestrator).json()
    _, replacement = _issue(engine, "pilot")
    assert original["responsibilities"] == ["orchestrator"]
    assert client.get("/api/v2/identity", headers=replacement).json() == original
    with Session(engine) as db:
        revoke_credential(db, old_id)
    assert client.get(INVENTORIES, headers=orchestrator).status_code == 401
    assert client.get(INVENTORIES, headers=replacement).json() == []


def test_inventory_read_and_write_require_only_the_dedicated_grant(engine, client, monkeypatch):
    _, orchestrator = _issue(engine, "orch", Grant.ORCHESTRATOR)
    for role in (Grant.PM, Grant.DEVELOPER, Grant.QA):
        _, headers = _issue(engine, role.value, role)
        assert client.put(f"{INVENTORIES}/run", headers=headers, json=INVENTORY).status_code == 403
        assert client.get(INVENTORIES, headers=headers).status_code == 403
    legacy = {"X-API-Key": "legacy-test-key"}
    monkeypatch.setenv("API_KEY_HEADLESS_PM", legacy["X-API-Key"])
    assert client.put(f"{INVENTORIES}/run", headers=legacy, json=INVENTORY).status_code == 401
    assert client.get(INVENTORIES, headers=legacy).status_code == 401
    assert client.get("/api/v1/agents", headers=legacy).json()[0]["agent_id"] == "legacy-runner"
    assert client.get("/api/v1/agents", headers=orchestrator).status_code == 401
    plan_url = "/api/v2/tasks/1/plan"
    assert client.get(plan_url, headers=orchestrator).status_code == 403
    assert client.put(
        plan_url, headers=orchestrator, json={"revision": 0, "priority": 50},
    ).status_code == 403
    for responsibility in ("developer", "qa"):
        assert client.get(
            "/api/v2/tasks/1/context", headers=orchestrator, params={"responsibility": responsibility},
        ).status_code == 404
    assert client.put(
        f"{INVENTORIES}/run", headers=orchestrator, json={**INVENTORY, "identity_id": 1},
    ).status_code == 422
    assert client.put(
        f"{INVENTORIES}/run", headers=orchestrator, json={**INVENTORY, "models": INVENTORY["models"] * 2},
    ).status_code == 422
    assert client.get(INVENTORIES, headers=orchestrator).json() == []


def test_refresh_two_sessions_and_hide_stale_inventory(engine, client, monkeypatch):
    _, orchestrator = _issue(engine, "orch", Grant.ORCHESTRATOR)
    _, another = _issue(engine, "another-orch", Grant.ORCHESTRATOR)
    now = datetime(2026, 12, 17, 11, 0, 0, 123456)
    monkeypatch.setattr(orchestrator_inventory, "_utcnow", lambda: now)

    def put(session_id, data, headers=orchestrator):
        response = client.put(f"{INVENTORIES}/{session_id}", json=data, headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    def active(headers=orchestrator):
        response = client.get(INVENTORIES, headers=headers)
        assert response.status_code == 200
        return {entry["session_id"]: entry for entry in response.json()}

    first = put("Run-1", INVENTORY)
    assert first == {
        **INVENTORY, "session_id": "Run-1",
        "refreshed_at": "2026-12-17T11:00:00.123456Z", "expires_at": "2026-12-17T11:05:00.123456Z",
    }
    assert put("Run-1", INVENTORY) == first
    assert active() == {"Run-1": first}
    second = put("run-1", {**INVENTORY, "host": "Second host"})
    assert active() == {"Run-1": first, "run-1": second}
    assert active(another) == {}
    isolated = put("Run-1", {**INVENTORY, "host": "Another owner"}, another)
    assert active(another) == {"Run-1": isolated}
    assert active() == {"Run-1": first, "run-1": second}

    now += timedelta(minutes=4)
    refreshed = put("Run-1", {**INVENTORY, "available_concurrency": 0, "models": []})
    assert refreshed["available_concurrency"] == 0
    assert refreshed["models"] == []
    assert refreshed["expires_at"] == "2026-12-17T11:09:00.123456Z"
    now += timedelta(minutes=1)
    assert active() == {"Run-1": refreshed}
    assert active(another) == {}
    now += timedelta(minutes=4)
    assert active() == {}
    with Session(engine) as db:
        assert len(db.exec(select(OrchestratorSession)).all()) == 3


def test_concurrent_refresh_and_grant_changes_keep_one_session_and_separate_grants(engine, client):
    _issue(engine, "unassigned")
    _, orchestrator = _issue(engine, "orch", Grant.ORCHESTRATOR)

    def grant(role):
        try:
            return _issue(engine, "unassigned", role)[1]
        except ValueError:
            return None

    def register(_):
        return client.put(f"{INVENTORIES}/same-session", headers=orchestrator, json=INVENTORY)

    with ThreadPoolExecutor(max_workers=2) as pool:
        granted = [headers for headers in pool.map(grant, [Grant.PM, Grant.ORCHESTRATOR]) if headers]
        assert len(granted) == 1
        assert len(client.get("/api/v2/identity", headers=granted[0]).json()["responsibilities"]) == 1
        assert [response.status_code for response in pool.map(register, range(2))] == [200, 200]
    assert [row["session_id"] for row in client.get(INVENTORIES, headers=orchestrator).json()] == ["same-session"]


def test_orchestrator_schema_is_additive_and_mysql_ddl_compiles(tmp_path):
    tables = [OrchestratorGrant.__table__, OrchestratorSession.__table__]
    with create_engine(f"sqlite:///{tmp_path / 'prior-v2.db'}").begin() as connection:
        SQLModel.metadata.create_all(connection, tables=[
            table for table in SQLModel.metadata.sorted_tables if table not in tables
        ])
        prior = set(inspect(connection).get_table_names())
        SQLModel.metadata.create_all(connection)
        SQLModel.metadata.create_all(connection)
        assert set(inspect(connection).get_table_names()) - prior == {table.name for table in tables}
    dialect = mysql.dialect()
    assert "'ORCHESTRATOR'" not in str(CreateTable(ResponsibilityGrant.__table__).compile(dialect=dialect))
    for table in tables:
        assert "CREATE TABLE" in str(CreateTable(table).compile(dialect=dialect))
