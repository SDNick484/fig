"""The service: the tools over Streamable HTTP, behind Cloudflare Access.

    python -m fig_mcp.http

All settings come from the environment (mcp/README.md lists them), and it takes no
arguments. The shared module has a flag to run without sign-in. That is not offered here:
the module's own arguments are never read from the command line, and nothing is served
without the Access settings.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import anyio.to_thread
from mcp.server.mcpserver import MCPServer

from . import logsafe, remote
from .client import FigClient
from .server import build_server, writes_playlists

log = logging.getLogger("fig_mcp")

DEFAULT_PORT = 8081
DEFAULT_PATH = "/mcp"
REQUIRED = ("CF_ACCESS_TEAM_DOMAIN", "CF_ACCESS_AUD", "FIG_MCP_SECRET", "FIG_URL")


@dataclass(frozen=True)
class Service:
    server: MCPServer
    config: remote.HttpConfig
    health_check: remote.HealthChecker


def build_service(env: Mapping[str, str]) -> Service:
    """Everything that `remote` needs to serve. Raises ValueError if a setting is missing or wrong."""
    values = {name: value.strip() for name, value in env.items()}
    missing = [name for name in REQUIRED if not values.get(name)]
    if missing:
        raise ValueError(f"set {', '.join(missing)}. The service does not start without sign-in, or without fig")

    parser = argparse.ArgumentParser()
    remote.add_http_arguments(parser, default_port=DEFAULT_PORT, default_path=DEFAULT_PATH)
    config = remote.http_config(parser.parse_args([]), values)
    config.check()
    if config.access is None or config.insecure_no_auth:
        raise ValueError("set CF_ACCESS_TEAM_DOMAIN to the team's host name")

    fig = FigClient(values["FIG_URL"], values["FIG_MCP_SECRET"])

    async def health_check() -> bool:
        return await anyio.to_thread.run_sync(fig.healthy)

    return Service(build_server(fig, playlists=writes_playlists(values)), config, health_check)


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    """Run the service. Returns 2, with one line on stderr, when it must not start."""
    if sys.argv[1:] if argv is None else argv:
        print("fig-mcp: it takes no arguments. Its settings are environment variables", file=sys.stderr)
        return 2
    logsafe.setup_logging(logging.INFO, fmt="%(asctime)s %(levelname)s %(name)s: %(message)s")
    try:
        service = build_service(os.environ if env is None else env)
    except ValueError as error:  # remote.ConfigError is one
        print(f"fig-mcp: {error}", file=sys.stderr)
        return 2
    remote.serve_http(service.server, service.config, health_check=service.health_check)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
