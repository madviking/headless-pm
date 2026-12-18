"""Compare before and after dashboards on the same disposable loopback projects."""

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request

from tests.check_dashboard_scope import DASHBOARD, dashboard_server, terminate


def start_baseline(stack, scratch, evidence, source, api):
    project = scratch / "baseline"
    shutil.copytree(source, project, ignore=shutil.ignore_patterns("node_modules", ".next", ".env*"))
    (project / "node_modules").symlink_to(DASHBOARD / "node_modules", target_is_directory=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    env = {name: os.environ[name] for name in ("PATH", "HOME", "TMPDIR", "USER") if name in os.environ}
    env.update(DASHBOARD_MODE="v2", DASHBOARD_ORIGIN=origin, DASHBOARD_V2_API_URL=api, NEXT_TELEMETRY_DISABLED="1")
    log = stack.enter_context((evidence / "dashboard-before.log").open("w"))
    server = stack.enter_context(subprocess.Popen([
        "node", "node_modules/next/dist/bin/next", "dev", "--hostname", "127.0.0.1", "--port", str(port),
    ], cwd=project, env=env, stdout=log, stderr=log))
    stack.callback(terminate, server)
    for _ in range(120):
        if server.poll() is not None:
            break
        try:
            urllib.request.urlopen(origin + "/api/scoped/session", timeout=10).close()
        except urllib.error.HTTPError as error:
            if error.code == 401:
                return origin
        except urllib.error.URLError:
            time.sleep(0.25)
    raise RuntimeError(f"Before dashboard never became ready, see {log.name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("--case", choices=("busy", "completed", "partial", "legacy"), action="append")
    args = parser.parse_args()
    root = args.evidence.resolve()
    root.mkdir(mode=0o700, exist_ok=True)
    for case in args.case or ("busy", "completed", "partial", "legacy"):
        evidence = root / case
        evidence.mkdir(mode=0o700)
        with tempfile.TemporaryDirectory(prefix="dashboard-overview-") as temp, ExitStack() as stack:
            scratch = Path(temp)
            product = dashboard_server(stack, scratch, evidence, "v1" if case == "legacy" else "v2",
                                       {"DASHBOARD_FIXTURE_OVERVIEW": case})
            baseline = None if case == "legacy" else start_baseline(
                stack, scratch, evidence, args.baseline.resolve(), product["api"],
            )
            raw_result = subprocess.run(["node", str(DASHBOARD / "tests/scoped-overview-check.mjs")], text=True,
                                        input=json.dumps(dict(product=product, baseline=baseline, case=case,
                                                              evidence=str(evidence))), capture_output=True)
            for log in evidence.glob("*.log"):
                contents = log.read_text()
                if any(key in contents for key in product["keys"].values()):
                    log.unlink()
                    raise RuntimeError("Credential appeared in a fixture access log")
            output = raw_result.stdout + raw_result.stderr
            for key in product["keys"].values():
                output = output.replace(key, "[redacted fixture credential]")
            (evidence / "browser.log").write_text(output)
            if raw_result.returncode:
                raise RuntimeError(f"{case} browser checks failed, see {evidence / 'browser.log'}")
        print(f"{case}: browser verification passed", flush=True)


if __name__ == "__main__":
    main()
