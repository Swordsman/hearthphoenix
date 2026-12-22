"""Herd serve adapter: the fleet manager as a real MCP stdio server.

``hearthphoenix herd --root DIR`` resolves the fleet root and calls
:func:`serve`, which builds ``McpWorkerServer(FleetManager(root))`` and runs
the blocking MCP stdio loop (newline-delimited JSON-RPC 2.0). The tool set is
generated live from FleetManager's public methods by
:func:`hearthphoenix.mcp_schema.generate_tools`, so agents see launch, stop,
status_*, shutdown, health_all and the rest with their docstrings as tool
descriptions.

The root is required: an explicit ``--root`` wins, then
``$HEARTH_PHOENIX_FLEET_ROOT``; with neither, :func:`main` is a usage error
(exit 2). A root directory that does not exist yet is created by
FleetManager (0700).

Deployment: herd is a long-running process; run it as an auto-mode fleet
service. Usage::

    python -m hearthphoenix.herd --root /run/fleet     # blocks on stdio
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, TextIO

from .fleet import FleetManager
from .mcp_server import McpWorkerServer

logger = logging.getLogger(__name__)

ROOT_ENV = "HEARTH_PHOENIX_FLEET_ROOT"
EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2
NO_ROOT_REASON = f"no --root and no {ROOT_ENV}"

# JSON-RPC 2.0: the line parsed but is not a request object.
INVALID_REQUEST = -32600


class HerdServer(McpWorkerServer):
    """McpWorkerServer that answers a non-object request line with a
    JSON-RPC error instead of letting it end the serve loop.

    A long-running herd must survive any input an agent sends; the base
    ``handle`` assumes a dict and would raise on e.g. ``[]`` or ``5``.
    """

    def handle(self, request: Any) -> Optional[Dict[str, Any]]:
        """Reject non-object requests with -32600, else defer to the base."""
        if not isinstance(request, dict):
            return {"jsonrpc": "2.0", "id": None,
                    "error": {"code": INVALID_REQUEST,
                              "message": "invalid request: expected a JSON "
                                         f"object, got {type(request).__name__}"}}
        return super().handle(request)


def resolve_root(explicit: str | os.PathLike[str] | None,
                 environ: Mapping[str, str] | None = None) -> Path | None:
    """Return the fleet root: explicit value wins, then ``$HEARTH_PHOENIX_FLEET_ROOT``.

    Empty strings count as unset. Returns None when neither is usable.
    """
    if explicit:
        return Path(explicit)
    env = (os.environ if environ is None else environ).get(ROOT_ENV)
    return Path(env) if env else None


def build_server(root: str | os.PathLike[str]) -> McpWorkerServer:
    """Build the herd server: ``McpWorkerServer(FleetManager(root))``.

    The returned server exposes the generated fleet tool set. FleetManager
    creates *root* (0700) when it does not exist yet.
    """
    return HerdServer(FleetManager(Path(root)))


def serve(root: str | os.PathLike[str], in_stream: Optional[TextIO] = None,
          out_stream: Optional[TextIO] = None) -> None:
    """Serve the fleet at *root* over MCP stdio; blocks until input ends.

    *in_stream* / *out_stream* default to the process's stdin / stdout.
    """
    server = build_server(root)
    logger.info("herd serving fleet root %s on stdio", server.worker.root)
    server.serve(in_stream=in_stream, out_stream=out_stream)


def build_parser() -> argparse.ArgumentParser:
    """Argument parser for the herd entry (``--root`` only)."""
    parser = argparse.ArgumentParser(
        prog="hearthphoenix herd",
        description="Serve the fleet manager over MCP stdio.")
    parser.add_argument("--root", default=None,
                        help=f"fleet root directory (default: ${ROOT_ENV})")
    return parser


def main(argv: list[str] | None = None,
         environ: Mapping[str, str] | None = None) -> int:
    """Resolve the root, then serve on stdio. Returns an exit code.

    0 when input ends or the client goes away, 1 on an operational failure
    (e.g. the root cannot be created), 2 on a usage error such as no root.
    """
    parser = build_parser()
    try:
        args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else EXIT_USAGE
    root = resolve_root(args.root, environ)
    if root is None:
        parser.print_usage(sys.stderr)
        print(f"{parser.prog}: error: {NO_ROOT_REASON}", file=sys.stderr)
        return EXIT_USAGE
    try:
        serve(root)
    except (BrokenPipeError, KeyboardInterrupt):
        return EXIT_OK  # client closed the pipe or operator interrupt
    except OSError as exc:
        print(f"{parser.prog}: error: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
