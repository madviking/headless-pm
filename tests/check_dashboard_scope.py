"""Run #34 browser checks against fresh loopback v1 and v2 projects."""

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
DASHBOARD = ROOT / "dashboard"
INERT_MARKER = "dashboard-legacy-inert-marker"


def terminate(process):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def dashboard_server(stack, scratch, evidence, mode, fixture_overrides=None, *, local_reads=False):
    args = [sys.executable, "-m", "tests.dashboard_fixture", str(scratch / f"project-{mode}")]
    if mode == "v1":
        args += ["--legacy"]
    api_log = stack.enter_context((evidence / f"api-{mode}.log").open("w"))
    api = stack.enter_context(subprocess.Popen(
        args, cwd=ROOT, stdout=subprocess.PIPE, stderr=api_log, text=True,
        env={**os.environ, **(fixture_overrides or {})},
    ))
    stack.callback(terminate, api)
    try:
        bootstrap = json.loads(api.stdout.readline())
    except json.JSONDecodeError as error:
        raise RuntimeError(f"Disposable {mode} fixture failed to initialize, see {api_log.name}") from error

    project = scratch / f"dashboard-{mode}"
    shutil.copytree(DASHBOARD, project, ignore=shutil.ignore_patterns(
        "node_modules", ".next", ".env*", "*.log", "test-results", "playwright-report", "*.tsbuildinfo",
        "screenshots", "tests",
    ))
    (project / "node_modules").symlink_to(DASHBOARD / "node_modules", target_is_directory=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    dashboard_origin = f"http://127.0.0.1:{port}"
    env = {name: os.environ[name] for name in ("PATH", "HOME", "TMPDIR", "USER") if name in os.environ}
    env.update({"DASHBOARD_MODE": mode, "NEXT_TELEMETRY_DISABLED": "1"})
    if mode == "v2":
        env.update({"DASHBOARD_ORIGIN": dashboard_origin, "DASHBOARD_V2_API_URL": bootstrap["api"]})
    else:
        env["NEXT_PUBLIC_API_URL"] = bootstrap["api"]
    if local_reads:
        env.update({
            "DASHBOARD_V1_AUTO_READ": "1",
            "DASHBOARD_ORIGIN": dashboard_origin,
            "DASHBOARD_V1_API_URL": bootstrap["api"],
            "API_KEY_HEADLESS_PM": bootstrap["keys"].get("legacy", bootstrap["keys"].get("pm")),
        })
    dash_log = stack.enter_context((evidence / f"dashboard-{mode}.log").open("w"))
    next_server = stack.enter_context(subprocess.Popen([
        "node", "node_modules/next/dist/bin/next", "dev", "--hostname", "127.0.0.1", "--port", str(port),
    ], cwd=project, env=env, stdout=dash_log, stderr=dash_log))
    stack.callback(terminate, next_server)

    for _ in range(120):
        if next_server.poll() is not None:
            raise RuntimeError(f"Disposable {mode} dashboard aborted, see {dash_log.name}")
        try:
            # This route verifies the port without rendering any UI or logging credentials.
            urllib.request.urlopen(dashboard_origin + "/api/scoped/session", timeout=10).close()
        except urllib.error.HTTPError as error:
            if error.code == (401 if mode == "v2" else 404):
                break
        except urllib.error.URLError:
            time.sleep(0.25)
    else:
        raise RuntimeError(f"Disposable {mode} dashboard did not start, see {dash_log.name}")

    return {**bootstrap, "dashboard": dashboard_origin, "assets": str(project / ".next/static")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path, help="A fresh directory for redacted output and screenshots.")
    evidence = parser.parse_args().evidence.resolve()
    evidence.mkdir(mode=0o700)

    with tempfile.TemporaryDirectory(prefix="headless-pm-dashboard-") as working, ExitStack() as stack:
        scratch = Path(working)
        modern = dashboard_server(stack, scratch, evidence, "v2")
        legacy = dashboard_server(stack, scratch, evidence, "v1")
        subprocess.run(["node", str(DASHBOARD / "tests/scoped-dashboard-check.mjs")], check=True,
                       input=json.dumps({"modern": modern, "legacy": legacy, "evidence": str(evidence),
                                         "inertMarker": INERT_MARKER}), text=True)
        for log in evidence.glob("*.log"):
            contents = log.read_text()
            if any(key in contents for config in (modern, legacy) for key in config["keys"].values()):
                log.unlink()
                raise RuntimeError("Credential leaked into a fixture log")
            if INERT_MARKER in contents:
                raise RuntimeError("Legacy form marker appeared in a fixture log")
    print(f"Redacted report and browser captures saved to {evidence}")


if __name__ == "__main__":
    main()
