"""Run Headless PM MCP over stdio against an existing local REST API."""

import argparse
import asyncio
from importlib import import_module
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
KEY_NAMES = ("API_KEY_HEADLESS_PM", "API_KEY", "HEADLESS_PM_API_KEY")


class SetupError(ValueError):
    """A configuration or connectivity error safe to display."""


def read_config(env_file: Path) -> tuple[str, str]:
    from dotenv import dotenv_values

    if not env_file.is_file():
        raise SetupError(f"{env_file} is missing. Configure and start the local REST API first.")

    settings = dotenv_values(env_file, interpolate=False, encoding="utf-8-sig")
    api_key = next((settings[name] for name in KEY_NAMES if settings.get(name)), None)
    if not api_key or any(ord(char) < 33 or ord(char) > 126 for char in api_key):
        raise SetupError(f"Set a valid API key in {env_file} using one of {', '.join(KEY_NAMES)}.")

    port = settings.get("SERVICE_PORT") or "6969"
    if not port.isascii() or not port.isdecimal() or len(port) > 5 or not 1 <= int(port) <= 65535:
        raise SetupError(f"Set SERVICE_PORT to an integer from 1 through 65535 in {env_file}.")

    return f"http://127.0.0.1:{int(port)}", api_key


async def serve(base_url: str, api_key: str) -> None:
    from mcp.server.stdio import stdio_server
    from src.mcp.server import HeadlessPMMCPServer

    adapter = HeadlessPMMCPServer(base_url, local_api_key=api_key)
    async with adapter.client:
        async with stdio_server() as (reader, writer):
            await adapter.server.run(
                reader, writer, adapter.server.create_initialization_options()
            )


def check_api(base_url: str, api_key: str) -> None:
    import httpx

    try:
        with httpx.Client(timeout=3.0, trust_env=False) as client:
            response = client.get(
                f"{base_url}/api/v1/tasks",
                params={"status": "pending"},
                headers={"X-API-Key": api_key},
            )
    except httpx.HTTPError:
        raise SetupError(f"Cannot reach the local REST API at {base_url}. Start it and retry.") from None
    if response.status_code in (401, 403):
        raise SetupError("The local REST API rejected the configured API key.")
    if response.status_code != 200:
        raise SetupError(f"The local REST API returned HTTP {response.status_code}.")
    try:
        if isinstance(response.json(), list):
            return
    except ValueError:
        pass
    raise SetupError("The local REST API returned an unexpected task response.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check the local REST API and exit.")
    args = parser.parse_args()
    sys.path.insert(0, str(REPO_ROOT))

    try:
        base_url, api_key = read_config(REPO_ROOT / ".env")
        import_module("mcp.server.stdio")
        import_module("src.mcp.server")
        if args.check:
            check_api(base_url, api_key)
            return 0
    except SetupError as error:
        print(f"Headless PM MCP: {error}", file=sys.stderr)
        return 1
    except ImportError:
        print("Headless PM MCP: Dependencies are missing or incompatible in this Python environment.", file=sys.stderr)
        return 1
    except Exception:
        print("Headless PM MCP: Could not read configuration or check the local API.", file=sys.stderr)
        return 1

    asyncio.run(serve(base_url, api_key))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
