"""Unified ``hearthphoenix`` command line: a thin dispatcher over existing mains.

Subcommands: ``fleet``, ``bootstrap``, ``mcp`` and ``herd``. ``--root`` may be
given before or after the subcommand; it defaults to ``$HEARTH_PHOENIX_FLEET_ROOT``.
Exit codes: 0 success, 1 operational failure, 2 usage error.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

ROOT_ENV = "HEARTH_PHOENIX_FLEET_ROOT"
EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2


def resolve_root(explicit: str | os.PathLike[str] | None,
                 environ: dict[str, str] | None = None) -> Path | None:
    """Return the fleet root: explicit flag wins, then the env var, else None."""
    if explicit:
        return Path(explicit)
    env = (os.environ if environ is None else environ).get(ROOT_ENV)
    return Path(env) if env else None


def _add_root(p: argparse.ArgumentParser, default: object) -> None:
    p.add_argument("--root", default=default,
                   help=f"fleet root directory (default: ${ROOT_ENV})")


def build_parser() -> argparse.ArgumentParser:
    """Build the root parser with its subcommand groups registered."""
    parser = argparse.ArgumentParser(prog="hearthphoenix", description=__doc__)
    _add_root(parser, None)
    sub = parser.add_subparsers(dest="command", required=True)

    p_fleet = sub.add_parser("fleet", help="manage a fleet of services")
    _add_root(p_fleet, argparse.SUPPRESS)
    p_fleet.add_argument("args", nargs=argparse.REMAINDER,
                         help="fleet subcommand and its arguments")

    p_boot = sub.add_parser(
        "bootstrap",
        help="run a bootstrap (raw with --fifo/--state, else fleet launch sugar)")
    p_boot.add_argument("args", nargs=argparse.REMAINDER)

    p_mcp = sub.add_parser("mcp", help="serve a worker class over MCP stdio")
    p_mcp.add_argument("target", metavar="MODULE:CLASS")

    p_herd = sub.add_parser("herd", help="serve the fleet manager over MCP stdio")
    _add_root(p_herd, argparse.SUPPRESS)
    return parser


def _dispatch(parser: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    if args.command == "mcp":
        from . import mcp_server
        return mcp_server.main([args.target])

    if args.command == "bootstrap":
        rest = list(args.args)
        if any(a == f or a.startswith(f + "=") for a in rest
               for f in ("--fifo", "--state")):
            from . import bootstrap
            return bootstrap.main(rest)
        root = resolve_root(args.root)
        if root is None:
            parser.error(f"bootstrap: --root or ${ROOT_ENV} is required")
        if "--" in rest:
            i = rest.index("--")
            head, cmd = rest[:i], rest[i + 1:]
        else:
            head, cmd = rest[:1], rest[1:]
        if len(head) != 1 or not cmd:
            parser.error("bootstrap: usage: bootstrap NAME -- CMD...")
        from . import fleet
        return fleet.main(["--root", str(root), "launch", head[0], *cmd])

    root = resolve_root(args.root)
    if root is None:
        parser.error(f"{args.command}: --root or ${ROOT_ENV} is required")
    if args.command == "fleet":
        from . import fleet
        return fleet.main(["--root", str(root), *args.args])
    # herd
    from .fleet import FleetManager
    from .mcp_server import McpWorkerServer
    McpWorkerServer(FleetManager(root)).serve()
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    """Entry point for the ``hearthphoenix`` console script; returns an exit code."""
    parser = build_parser()
    try:
        raw = list(sys.argv[1:] if argv is None else argv)
        args, extras = parser.parse_known_args(raw)
        if args.command == "bootstrap":
            # REMAINDER cannot start with an option; pass everything after the
            # subcommand token through verbatim instead.
            args.args = raw[raw.index("bootstrap") + 1:]
        elif extras:
            parser.error("unrecognized arguments: " + " ".join(extras))
        rc = _dispatch(parser, args)
    except SystemExit as exc:
        code = exc.code
        if code is None:
            return EXIT_OK
        return code if isinstance(code, int) else EXIT_FAILURE
    except KeyboardInterrupt:
        return EXIT_FAILURE
    except Exception as exc:  # operational failure
        logger.debug("command failed", exc_info=True)
        print(f"hearthphoenix: error: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    return EXIT_OK if rc is None else int(rc)
