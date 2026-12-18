"""Replay task #17 against a disposable loopback dashboard."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import tempfile

from tests.check_dashboard_scope import DASHBOARD, dashboard_server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path, help="A fresh directory for redacted screenshots and results.")
    evidence = parser.parse_args().evidence.resolve()
    evidence.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix="headless-pm-task-detail-") as working, ExitStack() as stack:
        fixture = dashboard_server(stack, Path(working), evidence, "v2", {"DASHBOARD_FIXTURE_TASK_DETAIL": "true"})
        subprocess.run(["node", str(DASHBOARD / "tests/scoped-task-detail-check.mjs")],
                       input=json.dumps({"fixture": fixture, "evidence": str(evidence)}), text=True, check=True)
    for log in evidence.glob("*.log"):
        if any(key in log.read_text() for key in fixture["keys"].values()):
            log.unlink()
            raise RuntimeError("Credential leaked into a fixture log")


if __name__ == "__main__":
    main()
