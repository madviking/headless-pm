"""Verify automatic loopback access with disposable dashboard and API processes."""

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

    with tempfile.TemporaryDirectory(prefix="headless-pm-local-reads-") as working, ExitStack() as stack:
        scratch = Path(working)
        settings = {"DASHBOARD_FIXTURE_AUTO_READ": "1"}
        auto_dir = scratch / "auto"
        manual_dir = scratch / "manual"
        for directory in (auto_dir, manual_dir):
            directory.mkdir()
            (evidence / directory.name).mkdir()
        auto = dashboard_server(stack, auto_dir, evidence / "auto", "v1", settings, local_reads=True)
        manual = dashboard_server(stack, manual_dir, evidence / "manual", "v1")
        scoped = dashboard_server(stack, scratch, evidence, "v2", local_reads=True)
        subprocess.run(["node", str(DASHBOARD / "tests/local-legacy-read-check.mjs")], check=True,
                       input=json.dumps({"auto": auto, "manual": manual, "scoped": scoped,
                                         "evidence": str(evidence)}), text=True)
        assert not (auto_dir / "project-v1" / "followed-redirect").exists(), "The server followed an upstream redirect"
        for log in evidence.rglob("*.log"):
            contents = log.read_text()
            if any(key in contents for config in (auto, manual, scoped) for key in config["keys"].values()):
                log.unlink()
                raise RuntimeError("Credential leaked into a fixture log")
    print(f"Redacted report and browser captures saved to {evidence}")


if __name__ == "__main__":
    main()
