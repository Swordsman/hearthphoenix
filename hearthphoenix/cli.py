"""Unified ``hearthphoenix`` command line: a thin dispatcher over existing mains.

Subcommands: ``fleet``, ``bootstrap``, ``mcp`` and ``herd``. ``--root`` may be
given before or after the subcommand; it defaults to ``$HEARTH_PHOENIX_FLEET_ROOT``.
Exit codes: 0 success, 1 operational failure, 2 usage error.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys

# One root-resolution convention for every subcommand: herd owns it.
from .herd import ROOT_ENV, resolve_root

logger = logging.getLogger(__name__)

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_USAGE = 2

STATUS_VIEWS = ("running", "stopped", "error", "degraded")
RESPAWN_MODES = ("auto", "hold")
DEFAULT_RESPAWN = "auto"
DEFAULT_PRIORITY = 0
DEFAULT_GRACEFUL_TIMEOUT = 30.0
DEFAULT_STOP_TIMEOUT = 15.0
DEFAULT_WATCH_INTERVAL = 10.0
LAUNCH_WAIT = 15.0

# Flags shared by ``fleet launch`` and the ``bootstrap`` sugar, in the order
# they are forwarded: (flag, dest, append).
LAUNCH_FLAGS = (("--group", "group", False), ("--priority", "priority", False),
                ("--respawn", "respawn", False), ("--health-json", "health_json", False),
                ("--env", "env", True), ("--graceful-timeout", "graceful_timeout", False))


def _add_root(p: argparse.ArgumentParser, default: object) -> None:
    p.add_argument("--root", default=default,
                   help=f"fleet root directory (default: ${ROOT_ENV})")


def build_parser() -> argparse.ArgumentParser:
    """Build the root parser with its subcommand groups registered."""
    parser = argparse.ArgumentParser(prog="hearthphoenix", description=__doc__)
    _add_root(parser, None)
    sub = parser.add_subparsers(dest="command", required=True)

    # add_help=False: "fleet --help" reaches the fleet parser, which lists
    # the fleet subcommands.
    p_fleet = sub.add_parser("fleet", help="manage a fleet of services",
                             add_help=False)
    _add_root(p_fleet, argparse.SUPPRESS)
    p_fleet.add_argument("args", nargs=argparse.REMAINDER,
                         help="fleet subcommand and its arguments "
                              "(see: hearthphoenix fleet --help)")

    p_boot = sub.add_parser(
        "bootstrap",
        help="run a bootstrap (raw with --fifo/--state, else fleet launch sugar)",
        description="bootstrap NAME --root DIR [--respawn MODE] -- CMD...: sugar "
                    "for 'fleet launch'. With --fifo or --state before '--' the raw "
                    "bootstrap runs in the foreground instead.")
    p_boot.add_argument("args", nargs=argparse.REMAINDER)

    p_mcp = sub.add_parser("mcp", help="serve a worker class over MCP stdio")
    p_mcp.add_argument("target", metavar="MODULE:CLASS")

    p_herd = sub.add_parser("herd", help="serve the fleet manager over MCP stdio")
    _add_root(p_herd, argparse.SUPPRESS)
    return parser


# -- shared argument helpers ------------------------------------------------


def split_command(argv: list[str]) -> tuple[list[str], list[str] | None]:
    """Split *argv* at the first ``--``: (head, daemon command or None)."""
    if "--" not in argv:
        return list(argv), None
    i = argv.index("--")
    return list(argv[:i]), list(argv[i + 1:])


def _add_launch_flags(p: argparse.ArgumentParser) -> None:
    """Launch options. Values are parsed leniently (spec 5.2.18): an unusable
    value warns and falls back to the default instead of a usage error."""
    p.add_argument("--group", default=None, help="label for filtering and reports")
    p.add_argument("--priority", default=None,
                   help=f"int shutdown order, ascending (default {DEFAULT_PRIORITY})")
    p.add_argument("--respawn", default=None,
                   help=f"one of {', '.join(RESPAWN_MODES)} (default {DEFAULT_RESPAWN})")
    p.add_argument("--health-json", default=None, metavar="JSON",
                   help='declarative probe, e.g. \'{"type": "pid"}\' (default: pid probe)')
    p.add_argument("--env", action="append", default=None, metavar="KEY=VALUE",
                   help="environment delta for the daemon (repeatable)")
    p.add_argument("--graceful-timeout", default=None, metavar="SECONDS",
                   help=f"SIGTERM grace before SIGKILL (default {DEFAULT_GRACEFUL_TIMEOUT})")


def _warn_default(flag: str, value: object, reason: str, chosen: object) -> None:
    logger.warning("%s %r %s; using %r", flag, value, reason, chosen)


def coerce_float(flag: str, value: str | float | None, default: float) -> float:
    """Positive float from *value*; None means *default*; unusable warns."""
    if value is None:
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        _warn_default(flag, value, "is not a number", default)
        return default
    if not number > 0:
        _warn_default(flag, value, "is not positive", default)
        return default
    return number


def coerce_priority(value: str | int | None) -> int:
    """Int priority; None means the default; unusable warns."""
    if value is None:
        return DEFAULT_PRIORITY
    try:
        return int(value)
    except (TypeError, ValueError):
        _warn_default("--priority", value, "is not an integer", DEFAULT_PRIORITY)
        return DEFAULT_PRIORITY


def coerce_respawn(value: str | None) -> str:
    """Respawn mode; None means auto; an unknown mode warns."""
    if value is None:
        return DEFAULT_RESPAWN
    if value not in RESPAWN_MODES:
        _warn_default("--respawn", value, f"is not one of {RESPAWN_MODES}",
                      DEFAULT_RESPAWN)
        return DEFAULT_RESPAWN
    return value


def parse_health_json(text: str | None) -> dict | None:
    """Health spec dict from JSON; unusable JSON or spec warns, giving None
    (the health loop's default pid probe)."""
    if text is None:
        return None
    from .fleet_health import make_probe
    try:
        spec = json.loads(text)
        make_probe(spec)
    except ValueError as exc:  # JSONDecodeError is a ValueError
        _warn_default("--health-json", text, f"is unusable ({exc})",
                      "the default pid probe")
        return None
    return spec or None


def parse_env(items: list[str] | None) -> dict[str, str] | None:
    """Env delta from KEY=VALUE items; a malformed item warns and is skipped."""
    if not items:
        return None
    delta: dict[str, str] = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key:
            logger.warning("--env %r is not KEY=VALUE; ignoring that entry", item)
            continue
        delta[key] = value
    return delta or None


def launch_kwargs(args: argparse.Namespace) -> dict:
    """FleetManager.launch keyword arguments from parsed launch flags."""
    return {
        "group": args.group or None,
        "priority": coerce_priority(args.priority),
        "respawn": coerce_respawn(args.respawn),
        "health": parse_health_json(args.health_json),
        "env": parse_env(args.env),
        "graceful_timeout": coerce_float("--graceful-timeout", args.graceful_timeout,
                                         DEFAULT_GRACEFUL_TIMEOUT),
    }


def forward_launch_flags(args: argparse.Namespace) -> list[str]:
    """Re-emit the launch flags that were given, for ``fleet launch``."""
    out: list[str] = []
    for flag, dest, append in LAUNCH_FLAGS:
        value = getattr(args, dest)
        if value is None:
            continue
        for v in (value if append else [value]):
            out += [flag, str(v)]
    return out


# -- fleet subcommands ------------------------------------------------------


def build_fleet_parser(cmd_nargs: str = argparse.REMAINDER) -> argparse.ArgumentParser:
    """Parser for ``hearthphoenix fleet``. *cmd_nargs* is the launch command's
    nargs: REMAINDER when no ``--`` separates it, ``*`` when one does."""
    parser = argparse.ArgumentParser(
        prog="hearthphoenix fleet",
        description="Manage a directory of bootstrap-supervised services.")
    parser.add_argument("--root", default=None,
                        help=f"fleet root directory (default: ${ROOT_ENV})")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("launch", help="start a bootstrap for a service",
                       description="launch [OPTIONS] NAME [--] CMD...; with '--' the "
                                   "options may also follow NAME")
    _add_launch_flags(p)
    p.add_argument("name")
    p.add_argument("cmd", nargs=cmd_nargs, help="daemon command")

    p = sub.add_parser("status", help="status of one or all services")
    p.add_argument("name", nargs="?")
    for view in STATUS_VIEWS:
        sub.add_parser(f"status-{view}", help=f"services whose status is {view}")

    p = sub.add_parser("restart", help="cycle a service's daemon (resurrects a stopped one)")
    p.add_argument("name")

    p = sub.add_parser("stop", help="stop one service")
    p.add_argument("name")
    p.add_argument("--keep-bootstrap", action="store_true",
                   help="stop the daemon but keep the bootstrap alive")
    p.add_argument("--timeout", default=None, metavar="SECONDS",
                   help=f"default {DEFAULT_STOP_TIMEOUT}")

    p = sub.add_parser("shutdown", help="ordered stop of every service "
                                        "(ascending priority, then name)")
    p.add_argument("--timeout", default=None, metavar="SECONDS",
                   help=f"per service, default {DEFAULT_STOP_TIMEOUT}")
    p = sub.add_parser("stop-all", help="EMERGENCY unordered stop of every service")
    p.add_argument("--timeout", default=None, metavar="SECONDS",
                   help=f"per service, default {DEFAULT_STOP_TIMEOUT}")

    sub.add_parser("list", help="list known services")
    sub.add_parser("health", help="latest health.json of every service")
    p = sub.add_parser("watch", help="run the fleet health loop in the foreground")
    p.add_argument("--interval", default=None, metavar="SECONDS",
                   help=f"seconds between ticks (default {DEFAULT_WATCH_INTERVAL})")
    return parser


def parse_fleet_args(argv: list[str]) -> argparse.Namespace:
    """Parse fleet argv; ``launch`` takes its command after ``--`` or NAME."""
    head, tail = split_command(argv)
    if tail is None:
        parser = build_fleet_parser()
        args = parser.parse_args(argv)
    else:
        parser = build_fleet_parser("*")
        args = parser.parse_args(head)
        if args.command != "launch":
            parser.error(f"{args.command}: unexpected arguments after '--': {tail}")
        if args.cmd:
            parser.error(f"launch: unexpected arguments before '--': {args.cmd}")
        args.cmd = tail
    if args.command == "launch" and not args.cmd:
        parser.error("launch: a daemon command is required (NAME [--] CMD...)")
    return args


def _emit(data: object) -> None:
    print(json.dumps(data, indent=2, sort_keys=True))


def _cmd_launch(fleet, args: argparse.Namespace) -> int:
    from .bootstrap_handle import BootstrapError
    handle = fleet.launch(args.name, list(args.cmd), **launch_kwargs(args))
    try:
        pid = handle.wait_for_daemon(timeout=LAUNCH_WAIT)
    except BootstrapError as exc:
        raise BootstrapError(
            f"{args.name}: {exc}; its bootstrap is running (stop it with "
            f"'fleet stop {args.name}')") from exc
    _emit({"service": args.name, "daemon_pid": pid})
    return EXIT_OK


def _cmd_status(fleet, args: argparse.Namespace) -> int:
    _emit(fleet.status(args.name) if args.name else fleet.status_all())
    return EXIT_OK


def _cmd_view(fleet, args: argparse.Namespace) -> int:
    view = args.command.removeprefix("status-")
    _emit(getattr(fleet, f"status_{view}")())
    return EXIT_OK


def _cmd_restart(fleet, args: argparse.Namespace) -> int:
    _emit({"service": args.name, "daemon_pid": fleet.restart(args.name)})
    return EXIT_OK


def _cmd_stop(fleet, args: argparse.Namespace) -> int:
    timeout = coerce_float("--timeout", args.timeout, DEFAULT_STOP_TIMEOUT)
    fleet.stop(args.name, keep_bootstrap=args.keep_bootstrap, timeout=timeout)
    _emit({"service": args.name, "stopped": True,
           "keep_bootstrap": args.keep_bootstrap})
    return EXIT_OK


def _cmd_shutdown(fleet, args: argparse.Namespace) -> int:
    _emit(fleet.shutdown(timeout=coerce_float("--timeout", args.timeout,
                                              DEFAULT_STOP_TIMEOUT)))
    return EXIT_OK


def _cmd_stop_all(fleet, args: argparse.Namespace) -> int:
    fleet.stop_all(timeout=coerce_float("--timeout", args.timeout,
                                        DEFAULT_STOP_TIMEOUT))
    _emit({"stopped": fleet.services()})
    return EXIT_OK


def _cmd_list(fleet, args: argparse.Namespace) -> int:
    _emit(fleet.services())
    return EXIT_OK


def _cmd_health(fleet, args: argparse.Namespace) -> int:
    _emit(fleet.health_all())
    return EXIT_OK


def _cmd_watch(fleet, args: argparse.Namespace) -> int:
    """Foreground FleetHealthLoop; SIGTERM/SIGINT end it with exit 0."""
    from .fleet_health import FleetHealthLoop
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO)
    interval = coerce_float("--interval", args.interval, DEFAULT_WATCH_INTERVAL)
    FleetHealthLoop(fleet, interval=interval).run()
    return EXIT_OK


FLEET_COMMANDS = {
    "launch": _cmd_launch, "status": _cmd_status, "restart": _cmd_restart,
    "stop": _cmd_stop, "shutdown": _cmd_shutdown, "stop-all": _cmd_stop_all,
    "list": _cmd_list, "health": _cmd_health, "watch": _cmd_watch,
    **{f"status-{view}": _cmd_view for view in STATUS_VIEWS},
}


def fleet_main(argv: list[str] | None = None) -> int:
    """``hearthphoenix fleet`` (and ``python -m hearthphoenix.fleet``).

    Returns 0 on success and 1 on an operational failure (unknown service,
    live duplicate launch, another watcher holding watch.lock, a stop that
    timed out); usage errors exit 2 through argparse.
    """
    from .bootstrap_handle import BootstrapError
    from .fleet import FleetManager
    from .fleet_health import WatchLockError
    argv = list(sys.argv[1:] if argv is None else argv)
    args = parse_fleet_args(argv)
    root = resolve_root(args.root)
    if root is None:
        build_fleet_parser().error(f"--root or ${ROOT_ENV} is required")
    try:
        return FLEET_COMMANDS[args.command](FleetManager(root), args)
    except KeyError as exc:  # unknown service name
        message = exc.args[0] if exc.args else exc
    except (BootstrapError, WatchLockError, OSError, ValueError) as exc:
        message = exc
    print(f"hearthphoenix fleet {args.command}: error: {message}", file=sys.stderr)
    return EXIT_FAILURE


# -- bootstrap: raw vs sugar --------------------------------------------------


def is_raw_bootstrap(argv: list[str]) -> bool:
    """Raw mode iff ``--fifo`` or ``--state`` appears before any ``--``."""
    head, _ = split_command(argv)
    return any(a == f or a.startswith(f + "=")
               for a in head for f in ("--fifo", "--state"))


def build_bootstrap_sugar_parser() -> argparse.ArgumentParser:
    """Parser for ``bootstrap NAME --root DIR [--respawn MODE] -- CMD``."""
    p = argparse.ArgumentParser(prog="hearthphoenix bootstrap")
    p.add_argument("--root", default=None)
    _add_launch_flags(p)
    p.add_argument("name")
    return p


def bootstrap_sugar_argv(argv: list[str], top_root: str | None) -> list[str]:
    """Translate bootstrap sugar into ``fleet`` argv (``--root R launch ...``).

    With ``--``, options may come before or after NAME. Without it, NAME is
    the first positional and everything after it is the daemon command.
    """
    parser = build_bootstrap_sugar_parser()
    head, cmd = split_command(argv)
    if cmd is None:
        parser.add_argument("cmd", nargs=argparse.REMAINDER)
        args = parser.parse_args(argv)
        cmd = args.cmd
    else:
        args = parser.parse_args(head)
    if not cmd:
        parser.error("usage: bootstrap NAME --root DIR [--respawn MODE] -- CMD...")
    root = resolve_root(top_root or args.root)
    if root is None:
        parser.error(f"bootstrap: --root or ${ROOT_ENV} is required")
    opts = forward_launch_flags(args)
    sep = ["--"] if opts or cmd[0].startswith("-") else []
    return ["--root", str(root), "launch", *opts, args.name, *sep, *cmd]


# -- root dispatch ------------------------------------------------------------


def _wants_help(argv: list[str]) -> bool:
    head, _ = split_command(argv)
    return any(a in ("-h", "--help") for a in head)


def _mcp(target: str) -> int:
    """``mcp MODULE:CLASS``: serve that worker class via ``mcp_server.main``."""
    from . import mcp_server
    return mcp_server.main([target])


def _herd(root: str | None) -> int:
    """``herd [--root DIR]``: delegate to ``herd.main``, the one herd entry.

    herd.main resolves the root (flag, then ``$HEARTH_PHOENIX_FLEET_ROOT``),
    returns 2 when neither is set, and serves MCP on stdio otherwise.
    """
    from . import herd
    return herd.main(["--root", root] if root else [])


def _dispatch(parser: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    if args.command == "mcp":
        return _mcp(args.target)
    if args.command == "herd":
        return _herd(args.root)

    if args.command == "bootstrap":
        rest = list(args.args)
        if is_raw_bootstrap(rest):
            from . import bootstrap
            return bootstrap.main(rest)
        from . import fleet
        return fleet.main(bootstrap_sugar_argv(rest, args.root))

    root = resolve_root(args.root)
    if args.command == "fleet" and root is None and _wants_help(args.args):
        from . import fleet
        return fleet.main(list(args.args))
    if root is None:
        parser.error(f"{args.command}: --root or ${ROOT_ENV} is required")
    from . import fleet
    return fleet.main(["--root", str(root), *args.args])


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
        elif args.command == "fleet":
            # Options before the fleet subcommand (e.g. --help) belong to
            # the fleet parser, which rejects unknown ones as usage errors.
            args.args = [*extras, *args.args]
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
