"""Verify the four switch combinations with the disposable dashboard fixture."""

import argparse
from contextlib import ExitStack
from itertools import product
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

    for models, proofs in product((True, False), repeat=2):
        case = evidence / f"model-{'on' if models else 'off'}_proof-{'on' if proofs else 'off'}"
        case.mkdir()
        with tempfile.TemporaryDirectory(prefix="headless-pm-planning-") as working, ExitStack() as stack:
            fixture = dashboard_server(stack, Path(working), case, "v2", {
                "DASHBOARD_FIXTURE_MODEL_CAPABILITY_ENABLED": str(models).lower(),
                "DASHBOARD_FIXTURE_PROOFS_ENABLED": str(proofs).lower(),
            })
            subprocess.run(
                ["node", str(DASHBOARD / "tests/scoped-planning-check.mjs")],
                input=json.dumps({"fixture": fixture, "evidence": str(case), "models": models, "proofs": proofs}),
                text=True, check=True,
            )
        for log in case.glob("*.log"):
            if any(key in log.read_text() for key in fixture["keys"].values()):
                log.unlink()
                raise RuntimeError("Credential leaked into a fixture log")


if __name__ == "__main__":
    main()
