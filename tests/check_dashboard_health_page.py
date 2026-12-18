"""Replay System Health in disposable v1 and v2 loopback projects."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import tempfile

from tests.check_dashboard_scope import DASHBOARD, dashboard_server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path, help="A fresh directory for redacted output and screenshots.")
    evidence = parser.parse_args().evidence.resolve()
    evidence.mkdir(mode=0o700)

    with tempfile.TemporaryDirectory(prefix="headless-pm-health-page-") as working, ExitStack() as stack:
        scratch = Path(working)
        scoped = dashboard_server(stack, scratch, evidence, "v2", {"DASHBOARD_FIXTURE_TASK_DETAIL": "true"})
        legacy = dashboard_server(stack, scratch, evidence, "v1")
        database = scratch / "project-v2" / "project.sqlite3"
        proof = scratch / "project-v2" / "proof" / "proof-2.md"
        subprocess.run(["node", str(DASHBOARD / "tests/scoped-health-check.mjs")], check=True, text=True,
                       input=json.dumps({"scoped": scoped, "legacy": legacy, "evidence": str(evidence),
                                         "database": str(database), "proof": str(proof)}))
        for log in evidence.glob("*.log"):
            contents = log.read_text()
            if any(key in contents for config in (scoped, legacy) for key in config["keys"].values()):
                log.unlink()
                raise RuntimeError("Credential leaked into a fixture log")


if __name__ == "__main__":
    main()
