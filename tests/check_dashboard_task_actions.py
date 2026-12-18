"""Replay scoped planning and handoff controls with disposable loopback fixtures."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import tempfile

from tests.check_dashboard_scope import DASHBOARD, dashboard_server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path, help="A fresh directory for redacted results.")
    evidence = parser.parse_args().evidence.resolve()
    evidence.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix="headless-pm-task-actions-") as working, ExitStack() as stack:
        fixture = dashboard_server(
            stack, Path(working), evidence, "v2", {"DASHBOARD_FIXTURE_TASK_ACTIONS": "true"},
        )
        result = subprocess.run(
            ["node", str(DASHBOARD / "tests/scoped-task-actions-check.mjs")],
            input=json.dumps({"fixture": fixture, "evidence": str(evidence)}), text=True, capture_output=True,
        )
    secrets = [*fixture["keys"].values(), fixture["stalled_token"]]
    transcript = result.stdout + result.stderr
    for credential in secrets:
        transcript = transcript.replace(credential, "[redacted]")
    (evidence / "browser-check.log").write_text(transcript)
    for log in evidence.glob("*.log"):
        if any(credential in log.read_text() for credential in secrets):
            log.unlink()
            raise RuntimeError("Credential leaked into a fixture log")
    if result.returncode:
        raise SystemExit(f"Browser check failed. See {evidence / 'browser-check.log'}")
    print(transcript, end="")


if __name__ == "__main__":
    main()
