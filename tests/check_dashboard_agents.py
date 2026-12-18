"""Verify the scoped Agents page using three disposable loopback projects."""

import argparse
from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import tempfile

from tests.check_dashboard_scope import DASHBOARD, dashboard_server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path, help="A fresh directory for redacted results and browser captures.")
    args = parser.parse_args()
    args.evidence.mkdir(mode=0o700)
    for scenario in ("busy", "idle", "interrupted"):
        evidence = args.evidence.resolve() / scenario
        evidence.mkdir(mode=0o700)
        with tempfile.TemporaryDirectory(prefix=f"headless-pm-agents-{scenario}-") as working, ExitStack() as stack:
            fixture = dashboard_server(stack, Path(working), evidence, "v2", {"DASHBOARD_FIXTURE_AGENTS": scenario})
            subprocess.run(
                ["node", str(DASHBOARD / "tests/scoped-agents-check.mjs")], check=True, text=True,
                input=json.dumps({"scenario": scenario, "fixture": fixture, "evidence": str(evidence)}),
            )
        for path in evidence.iterdir():
            if path.suffix in {".json", ".log"} and any(key in path.read_text() for key in fixture["keys"].values()):
                path.unlink()
                raise RuntimeError("Credential leaked into Agents evidence")


if __name__ == "__main__":
    main()
