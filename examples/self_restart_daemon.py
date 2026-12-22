"""Self-restart example daemon (piscesdb-shaped canonical consumer).

Run under the bootstrap subreaper::

    python -m hearthphoenix.bootstrap --fifo F --state S -- \\
        python examples/self_restart_daemon.py --trigger /path/to/marker

When the marker file appears, the daemon removes it, re-reads the
bootstrap state (reconcile-on-connect) and writes the CAS-guarded command
``{"cmd": "restart", "expect_generation": <own generation>}`` to the FIFO
named by ``HEARTH_PHOENIX_BOOTSTRAP_FIFO``. The trigger is a marker file,
never stdin: the bootstrap runs daemons with stdin on /dev/null.

Startup race guard: the bootstrap writes the new state after fork with no
ordering guarantee, so the daemon trusts ``generation`` only once
``state.daemon.pid == os.getpid()``; until then it retries briefly.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import time
from pathlib import Path

logger = logging.getLogger(__name__)

FIFO_ENV = "HEARTH_PHOENIX_BOOTSTRAP_FIFO"
STATE_ENV = "HEARTH_PHOENIX_BOOTSTRAP_STATE"


def read_state(state_path: Path) -> dict | None:
    """Read the bootstrap state file; missing or corrupt reads as None."""
    try:
        data = json.loads(Path(state_path).read_text())
    except (OSError, ValueError) as e:
        logger.warning("state unreadable %s: %s", state_path, e)
        return None
    return data if isinstance(data, dict) else None


def own_generation(state: dict | None, pid: int) -> int | None:
    """Return the generation if *state* describes the daemon *pid*, else None."""
    if not state:
        return None
    daemon = state.get("daemon")
    if not isinstance(daemon, dict) or daemon.get("pid") != pid:
        return None
    gen = daemon.get("generation", state.get("generation"))
    return gen if isinstance(gen, int) and not isinstance(gen, bool) else None


def await_own_generation(state_path: Path, pid: int | None = None,
                         timeout: float = 5.0, interval: float = 0.05) -> int:
    """Startup race guard: retry until state names *pid*, return its generation.

    Raises TimeoutError if the state never shows ``daemon.pid == pid``.
    """
    pid = os.getpid() if pid is None else pid
    deadline = time.monotonic() + timeout
    while True:
        gen = own_generation(read_state(state_path), pid)
        if gen is not None:
            return gen
        if time.monotonic() >= deadline:
            raise TimeoutError(f"state {state_path} never showed pid {pid}")
        time.sleep(interval)


def restart_command(generation: int) -> bytes:
    """Compose the CAS-guarded restart line for *generation*."""
    if not isinstance(generation, int) or isinstance(generation, bool):
        raise ValueError(f"invalid generation: {generation!r}")
    return (json.dumps({"cmd": "restart", "expect_generation": generation})
            + "\n").encode()


def request_restart(env: dict[str, str] | None = None, pid: int | None = None,
                    timeout: float = 5.0) -> int:
    """Reconcile with the state, then write the CAS restart to the FIFO.

    Returns the generation used as ``expect_generation``.
    """
    env = os.environ if env is None else env
    fifo, state = env[FIFO_ENV], env[STATE_ENV]
    gen = await_own_generation(Path(state), pid, timeout=timeout)
    fd = os.open(fifo, os.O_WRONLY)
    try:
        os.write(fd, restart_command(gen))
    finally:
        os.close(fd)
    logger.info("requested self-restart expect_generation=%d", gen)
    return gen


def main(argv: list[str] | None = None) -> int:
    """Run the daemon loop: confirm identity, wait for the marker, restart."""
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--trigger", required=True, type=Path,
                   help="marker file whose appearance requests a self-restart")
    p.add_argument("--poll", type=float, default=0.05)
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    signal.signal(signal.SIGTERM, lambda s, f: sys.exit(0))
    gen = await_own_generation(Path(os.environ[STATE_ENV]))
    logger.info("self-restart daemon up: pid=%d generation=%d", os.getpid(), gen)
    while True:
        if args.trigger.exists():
            try:
                args.trigger.unlink()
            except FileNotFoundError:
                pass
            request_restart()
        time.sleep(args.poll)


if __name__ == "__main__":
    sys.exit(main())
