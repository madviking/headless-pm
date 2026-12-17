"""Identity lifecycle on isolated SQLite and optional disposable MySQL."""

import os

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import inspect
from sqlalchemy.dialects import mysql
from sqlalchemy.schema import CreateTable
from sqlmodel import Session, SQLModel, create_engine

from src.main import app
from src.models.database import get_session
from src.models.enums import AgentRole, DifficultyLevel
from src.models.identity import Credential, Identity, Responsibility, ResponsibilityGrant
from src.models.models import Agent
from src.services.identity_service import issue_credential, revoke_credential


@pytest.fixture(params=["sqlite", "mysql"])
def engine(request, tmp_path):
    if request.param == "sqlite":
        url = f"sqlite:///{tmp_path / 'identity.db'}"
    else:
        url = os.environ.get("HEADLESS_PM_TEST_MYSQL_URL")
        if not url:
            pytest.skip("Set HEADLESS_PM_TEST_MYSQL_URL to a disposable empty schema.")
    engine = create_engine(url)
    try:
        assert not inspect(engine).get_table_names(), "Identity tests require an empty database."
        added = [table.__table__ for table in (Identity, Credential, ResponsibilityGrant)]
        legacy_tables = [table for table in SQLModel.metadata.sorted_tables if table not in added]
        try:
            SQLModel.metadata.create_all(engine, tables=legacy_tables)
            with Session(engine) as db:
                db.add(Agent(agent_id="legacy-runner", role=AgentRole.PM, level=DifficultyLevel.SENIOR))
                db.commit()
            SQLModel.metadata.create_all(engine)
            yield engine
        finally:
            SQLModel.metadata.drop_all(engine)
    finally:
        engine.dispose()


@pytest.fixture
def client(engine, monkeypatch):
    def sessions():
        with Session(engine) as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_session, sessions)
    client = TestClient(app)
    try:
        yield client
    finally:
        client.close()


def test_v2_authority_stays_bound_to_the_credential(engine, client, monkeypatch):
    monkeypatch.setenv("API_KEY_HEADLESS_PM", "trusted-legacy-test-key")
    with Session(engine) as db:
        _, developer = issue_credential(db, "developer", [Responsibility.DEVELOPER], "legacy-runner")
        _, pm = issue_credential(db, "project-owner", [Responsibility.PM])

    owner = client.get("/api/v2/identity", headers={"X-API-Key": pm}).json()
    assert owner["responsibilities"] == ["pm"]
    forged = {"agent_id": "project-owner", "role": "pm", "level": "principal", "capability": "release"}
    response = client.get("/api/v2/identity", params=forged, headers={"X-API-Key": developer})
    assert response.status_code == 200
    presenter = response.json()
    assert presenter.pop("identity_id") != owner["identity_id"]
    assert presenter == {
        "name": "developer",
        "legacy_agent_id": "legacy-runner",
        "responsibilities": ["developer"],
    }

    legacy = {"X-API-Key": "trusted-legacy-test-key"}
    assert client.get("/api/v2/identity", headers=legacy).status_code == 401
    agents = client.get("/api/v1/agents", headers=legacy)
    assert agents.status_code == 200
    assert agents.json()[0]["agent_id"] == "legacy-runner"

    # Even accidental v1 configuration of a v2 credential cannot enable legacy writes.
    monkeypatch.setenv("API_KEY_HEADLESS_PM", developer)
    rejected = client.post("/api/v1/register", json=forged, headers={"X-API-Key": developer})
    assert rejected.status_code == 401


def test_revoke_rejects_a_credential_without_breaking_a_replacement(engine, client):
    with Session(engine) as db:
        old_id, old_token = issue_credential(db, "developer", [Responsibility.DEVELOPER])
        _, new_token = issue_credential(db, "developer", [])
        assert db.get(Credential, old_id).digest != old_token
    headers = {"X-API-Key": old_token}
    before = client.get("/api/v2/identity", headers=headers)
    assert before.status_code == 200
    with Session(engine) as db:
        revoke_credential(db, old_id)
        revoke_credential(db, old_id)
    assert client.get("/api/v2/identity", headers=headers).status_code == 401
    assert client.get("/api/v2/identity", headers={"X-API-Key": new_token}).json() == before.json()
    tampered = new_token[:-1] + ("0" if new_token[-1] != "0" else "1")
    assert client.get("/api/v2/identity", headers={"X-API-Key": tampered}).status_code == 401


def test_identity_tables_compile_for_mysql():
    for model in (Identity, Credential, ResponsibilityGrant):
        assert "CREATE TABLE" in str(CreateTable(model.__table__).compile(dialect=mysql.dialect()))


def test_local_cli_provisions_and_revokes(engine, client, monkeypatch):
    from typer.testing import CliRunner

    from src.cli import main as cli

    monkeypatch.setattr(cli, "engine", engine)
    runner = CliRunner()
    issued = runner.invoke(cli.app, ["issue-credential", "qa-runner", "--responsibility", "qa"])
    assert issued.exit_code == 0
    token = issued.stdout.strip()
    credential_id = issued.stderr.strip().removeprefix("Credential ID: ")
    headers = {"X-API-Key": token}
    assert client.get("/api/v2/identity", headers=headers).json()["responsibilities"] == ["qa"]
    revoked = runner.invoke(cli.app, ["revoke-credential", credential_id])
    assert revoked.exit_code == 0
    assert client.get("/api/v2/identity", headers=headers).status_code == 401


def test_identity_and_legacy_links_use_exact_names(engine, client):
    with Session(engine) as db:
        _, lead = issue_credential(db, "TeamLéad", [Responsibility.PM], "legacy-runner")
        _, case_variant = issue_credential(db, "teamléad", [])
        _, accent_variant = issue_credential(db, "TeamLead", [])
        _, replacement = issue_credential(db, "TeamLéad", [])
        with pytest.raises(ValueError, match="Legacy agent ID does not exist"):
            issue_credential(db, "wrong-link-case", [], "Legacy-runner")
        with pytest.raises(ValueError, match="Legacy agent ID does not exist"):
            issue_credential(db, "wrong-link-accent", [], "légacy-runner")
        with pytest.raises(ValueError, match="already linked"):
            issue_credential(db, "wrong-owner", [], "legacy-runner")
        issue_credential(db, "TeamLéad", [Responsibility.QA])

    def identity(token):
        response = client.get("/api/v2/identity", headers={"X-API-Key": token})
        assert response.status_code == 200
        return response.json()

    lead_identity = identity(lead)
    assert identity(replacement) == lead_identity
    assert set(lead_identity["responsibilities"]) == {"pm", "qa"}
    assert lead_identity["legacy_agent_id"] == "legacy-runner"
    for token in (case_variant, accent_variant):
        unrelated = identity(token)
        assert unrelated["identity_id"] != lead_identity["identity_id"]
        assert unrelated["responsibilities"] == []
        assert unrelated["legacy_agent_id"] is None
