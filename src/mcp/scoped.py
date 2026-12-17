"""Launch credential-scoped MCP over stdio or Streamable HTTP."""

import argparse
import asyncio
import os


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transport", choices=("stdio", "streamable-http"))
    parser.add_argument("--api-url", required=True, help="Base URL of the v2 REST API")
    parser.add_argument("--port", type=int, default=6970, help="Loopback port for Streamable HTTP")
    args = parser.parse_args()
    if args.transport == "stdio":
        # Capture host input before importing the client and its local API settings.
        credential = os.environ.get("HEADLESS_PM_V2_CREDENTIAL")
        if not credential:
            parser.error("The host must supply HEADLESS_PM_V2_CREDENTIAL for scoped stdio")
        from src.mcp.scoped_server import serve_stdio

        asyncio.run(serve_stdio(args.api_url, credential))
    else:
        import uvicorn
        from src.mcp.scoped_server import streamable_app

        uvicorn.run(streamable_app(args.api_url), host="127.0.0.1", port=args.port)


if __name__ == "__main__":
    main()
