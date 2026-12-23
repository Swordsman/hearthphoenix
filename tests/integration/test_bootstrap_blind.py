"""Blind spec tests for bootstrap / handle / lifecycle (spec 5.2.1-5.2.3, 5.2.12-5.2.15; fleet design 2-4)."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from hearthphoenix.bootstrap_handle import BootstrapError, BootstrapHandle
from hearthphoenix.bootstrap_lifecycle import BootstrapLifecycle, OwnerLock

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="linux only")

STATE_KEYS = {
    "bootstrap_pid", "status", "daemon", "generation", "respawn", "restarts", "argv",
    "config_hash", "reaped", "last_exit", "held_exit", "respawn_at", "launch_env_hash",
}

FORKER = textwrap.dedent("""
    import os, sys, time
    out = sys.argv[1]
    g = os.fork()
    if g == 0:
        while True: time.sleep(1)
    with open(out, "a") as f: f.write(f"{os.getpid()} {g}\\n")
    while True: time.sleep(1)
""")


def alive(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def wait_for(pred, timeout=10.0, step=0.05):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            v = pred()
        except Exception:
            v = None
        if v:
            return v
        time.sleep(step)
    raise AssertionError("condition not met within %.1fs" % timeout)


class Env:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.handles: list[BootstrapHandle] = []
        self.pids: set[int] = set()
        self.n = 0

    def launch(self, cmd, respawn="auto", **kw) -> BootstrapHandle:
        self.n += 1
        rd = self.tmp / f"run{self.n}"
        h = BootstrapHandle.launch(cmd, rd, graceful_timeout=2.0, respawn=respawn, **kw)
        self.handles.append(h)
        return h

    def forker(self, respawn="auto"):
        out = self.tmp / f"pids{self.n + 1}"
        script = self.tmp / "forker.py"
        script.write_text(FORKER)
        h = self.launch([sys.executable, str(script), str(out)], respawn=respawn)
        wait_for(lambda: h.state().get("status") == "running" and out.exists() and out.read_text().strip())
        return h, out

    def tree(self, out: Path) -> list[int]:
        pids = [int(x) for line in out.read_text().split("\n") if line for x in line.split()]
        self.pids.update(pids)
        return pids

    def cleanup(self):
        for h in self.handles:
            try:
                if h.bootstrap_alive():
                    h.shutdown(timeout=10)
            except Exception:
                pass
            try:
                st = h.state()
                bp = st.get("bootstrap_pid")
                if bp and alive(bp):
                    os.kill(bp, signal.SIGKILL)
                d = st.get("daemon") or {}
                if d.get("pgid"):
                    try:
                        os.killpg(d["pgid"], signal.SIGKILL)
                    except OSError:
                        pass
            except Exception:
                pass
        for h in self.handles:
            pr = getattr(h, "proc", None) or getattr(h, "_proc", None)
            if pr is not None and pr.poll() is None:
                pr.kill(); pr.wait()
        for p in self.pids:
            if alive(p):
                try:
                    os.kill(p, signal.SIGKILL)
                except OSError:
                    pass


@pytest.fixture
def env(tmp_path):
    e = Env(tmp_path)
    yield e
    e.cleanup()


def st(h):
    return wait_for(lambda: h.state(), timeout=10)


# ---------------------------------------------------------------- schema

def test_state_schema_exact_and_restarts_invariant(env):
    h, out = env.forker()
    s = st(h)
    assert set(s) == STATE_KEYS
    assert s["status"] == "running" and s["respawn"] == "auto"
    assert set(s["daemon"]) == {"pid", "pgid", "start_jiffies", "generation"}
    assert s["generation"] == s["daemon"]["generation"] == 1
    assert s["restarts"] == 0
    assert s["held_exit"] is None and s["respawn_at"] is None
    assert isinstance(s["argv"], list) and all(isinstance(a, str) for a in s["argv"])
    assert s["bootstrap_pid"] == h.state()["bootstrap_pid"] and alive(s["bootstrap_pid"])
    for _ in range(3):
        h.restart(timeout=10)
    s = st(h)
    assert s["generation"] == 4 and s["restarts"] == 3
    assert set(s) == STATE_KEYS


# ---------------------------------------------------------------- matrix

def _to_state(env, state):
    h, out = env.forker(respawn="hold")
    if state == "held-dead":
        os.kill(st(h)["daemon"]["pid"], signal.SIGKILL)
        wait_for(lambda: st(h)["status"] == "held-dead")
    elif state == "stopped":
        h.stop(timeout=10)
    assert st(h)["status"] == state
    return h, out


@pytest.mark.parametrize("state", ["running", "held-dead", "stopped"])
@pytest.mark.parametrize("cmd", ["restart", "stop", "spawn", "exit"])
@pytest.mark.parametrize("match", [True, False])
def test_command_state_matrix(env, state, cmd, match):
    h, out = _to_state(env, state)
    before = st(h)
    g = before["generation"]
    msg = {"cmd": cmd, "expect_generation": g if match else g + 7}
    h.send(msg)
    if not match:
        time.sleep(1.0)
        after = st(h)
        assert h.bootstrap_alive()
        assert after["status"] == before["status"]
        assert after["generation"] == g
        assert after["daemon"] == before["daemon"]
        return
    if cmd == "exit":
        wait_for(lambda: not h.bootstrap_alive())
        assert st(h)["status"] == "stopped"
        return
    spawns = (cmd == "restart") or (cmd == "spawn" and state != "running")
    if spawns:
        wait_for(lambda: st(h)["generation"] == g + 1 and st(h)["status"] == "running")
        s = st(h)
        assert s["restarts"] == s["generation"] - 1
        assert s["daemon"]["pid"] != before["daemon"]["pid"]
    elif cmd == "stop" and state == "running":
        wait_for(lambda: st(h)["status"] == "stopped")
        assert st(h)["generation"] == g
    else:  # no-op cells
        time.sleep(1.0)
        s = st(h)
        assert s["status"] == state and s["generation"] == g
        assert s["daemon"] == before["daemon"]
    assert h.bootstrap_alive()


# ---------------------------------------------------------------- group containment

@pytest.mark.parametrize("action", ["stop", "restart", "exit", "sigterm"])
def test_grandchild_never_survives(env, action):
    h, out = env.forker()
    d, gc = env.tree(out)[:2]
    assert alive(d) and alive(gc)
    if action == "stop":
        h.stop(timeout=15)
    elif action == "restart":
        h.restart(timeout=15)
    elif action == "exit":
        h.shutdown(timeout=15)
    else:
        os.kill(st(h)["bootstrap_pid"], signal.SIGTERM)
        wait_for(lambda: not h.bootstrap_alive(), timeout=15)
        assert st(h)["status"] == "stopped"
    wait_for(lambda: not alive(d) and not alive(gc), timeout=10)
    if action == "restart":
        wait_for(lambda: len(env.tree(out)) == 4)
        assert all(alive(p) for p in env.tree(out)[2:])


# ---------------------------------------------------------------- backoff

def test_backoff_grows_then_resets(env, tmp_path):
    counter = tmp_path / "count"
    script = tmp_path / "flaky.py"
    script.write_text(textwrap.dedent(f"""
        import time, pathlib
        p = pathlib.Path({str(counter)!r})
        n = int(p.read_text()) if p.exists() else 0
        p.write_text(str(n + 1))
        if n == 4:
            time.sleep(10.6)
        raise SystemExit(3)
    """))
    h = env.launch([sys.executable, str(script)], respawn="auto")
    delays: dict[int, float] = {}
    statuses = set()
    end = time.monotonic() + 40
    while time.monotonic() < end and len(delays) < 5:
        s = st(h)
        statuses.add(s["status"])
        if s["status"] == "backoff" and s["respawn_at"] and s["last_exit"]:
            gen = s["last_exit"]["generation"]
            delays.setdefault(gen, s["respawn_at"] - s["last_exit"]["at"])
            assert s["held_exit"] is None
        time.sleep(0.02)
    # gens 1-4 quick (k=1..4): 1,2,4,8; gen5 lived >10s: 0.5
    assert sorted(delays) == [1, 2, 3, 4, 5], delays
    for gen, exp in [(1, 1.0), (2, 2.0), (3, 4.0), (4, 8.0), (5, 0.5)]:
        assert abs(delays[gen] - exp) < 0.35, (gen, delays)
    s = st(h)
    assert s["restarts"] == s["generation"] - 1
    assert s["last_exit"]["code"] == 3


def test_backoff_serves_commands_restart_and_stop(env, tmp_path):
    script = tmp_path / "die.py"
    script.write_text("raise SystemExit(1)\n")
    h = env.launch([sys.executable, str(script)], respawn="auto")
    # wait for a long backoff (k>=3 -> 4s)
    wait_for(lambda: st(h)["status"] == "backoff" and st(h)["respawn_at"] - time.time() > 2.0, timeout=20)
    g = st(h)["generation"]
    t0 = time.monotonic()
    h.send({"cmd": "restart"})
    wait_for(lambda: st(h)["generation"] == g + 1, timeout=1.5)
    assert time.monotonic() - t0 < 1.5
    wait_for(lambda: st(h)["status"] == "backoff" and st(h)["respawn_at"] - time.time() > 1.0, timeout=20)
    g = st(h)["generation"]
    h.send({"cmd": "stop"})
    wait_for(lambda: st(h)["status"] == "stopped", timeout=2)
    time.sleep(2.5)
    s = st(h)
    assert s["status"] == "stopped" and s["generation"] == g and s["respawn_at"] is None


def test_execvp_failure_is_quick_death(env):
    h = env.launch(["/nonexistent/definitely-not-here"], respawn="auto")
    s = wait_for(lambda: (lambda s: s if s["status"] == "backoff" and s["last_exit"] else None)(st(h)))
    assert s["last_exit"]["code"] == 127
    assert h.bootstrap_alive()


def test_hold_mode_records_held_exit(env):
    h, out = env.forker(respawn="hold")
    pid = st(h)["daemon"]["pid"]
    os.kill(pid, signal.SIGKILL)
    wait_for(lambda: st(h)["status"] == "held-dead")
    time.sleep(1.0)
    s = st(h)
    assert s["status"] == "held-dead" and s["generation"] == 1
    assert s["held_exit"] == s["last_exit"]
    assert s["last_exit"]["signal"] == signal.SIGKILL and s["last_exit"]["generation"] == 1


# ---------------------------------------------------------------- FIFO robustness

def test_malformed_and_oversized_lines_discarded(env):
    h, out = env.forker(respawn="hold")
    fpath = h.fifo_path
    assert fpath.exists()
    g = st(h)["generation"]
    big = json.dumps({"cmd": "restart", "pad": "x" * 5000})
    exact = '{"cmd":"restart","pad":"' + "x" * (4095 - len('{"cmd":"restart","pad":""}')) + '"}'
    assert len(exact) + 1 == 4096
    for line in [b"not json\n", b"\xff\xfe\n", b"[1,2]\n", b"42\n", (big + "\n").encode(), (exact + "\n").encode()]:
        fd = os.open(fpath, os.O_WRONLY)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
    time.sleep(1.0)
    assert h.bootstrap_alive()
    assert st(h)["generation"] == g and st(h)["status"] == "running"
    h.restart(timeout=10)
    assert st(h)["generation"] == g + 1


def test_spawn_argv_replaces_stored_argv(env, tmp_path):
    h, out = env.forker(respawn="hold")
    h.stop(timeout=10)
    marker = tmp_path / "argv_marker"
    new = [sys.executable, "-c", f"import time,pathlib;pathlib.Path({str(marker)!r}).write_text('x');time.sleep(60)"]
    pid = h.spawn(argv=new, timeout=10)
    assert pid and st(h)["argv"] == new
    wait_for(marker.exists)
    # no-op spawn with different argv while running changes nothing
    h.send({"cmd": "spawn", "argv": [sys.executable, "-c", "pass"]})
    time.sleep(1.0)
    assert st(h)["argv"] == new and st(h)["daemon"]["pid"] == pid
    marker.unlink()
    h.restart(timeout=10)
    wait_for(marker.exists)


def test_handle_timeouts_raise_bootstrap_error(env, tmp_path):
    script = tmp_path / "stubborn.py"
    script.write_text("import signal,time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\nwhile True: time.sleep(1)\n")
    h = env.launch([sys.executable, str(script)], respawn="hold")
    wait_for(lambda: st(h)["status"] == "running")
    time.sleep(0.3)
    with pytest.raises(BootstrapError):
        h.stop(timeout=0.3)


# ---------------------------------------------------------------- lifecycle

def test_owner_lock_refuses_second_instance_same_process(tmp_path):
    rd = tmp_path / "svc"
    rd.mkdir()
    a, b = OwnerLock(), OwnerLock()
    a.claim_owner(rd)
    a.claim_owner(rd)  # same instance re-claim ok
    with pytest.raises(BootstrapError):
        b.claim_owner(rd)
    data = json.loads((rd / "owner.lock").read_text())
    assert set(data) == {"pid", "start_jiffies", "token"} and data["pid"] == os.getpid()
    a.release_owner()


def test_lifecycle_second_instance_refused(tmp_path):
    rd = tmp_path / "svc"
    cmd = [sys.executable, "-c", "import time;time.sleep(60)"]
    lc1 = BootstrapLifecycle(rd)
    try:
        p = lc1.spawn(cmd, {"X": "1"})
        assert p.poll() is None
        lc2 = BootstrapLifecycle(rd)
        with pytest.raises(BootstrapError):
            lc2.spawn(cmd, {"X": "1"})
        assert p.poll() is None
    finally:
        try:
            BootstrapHandle.attach(rd).shutdown(timeout=10)
        except Exception:
            pass


def test_lifecycle_rejects_pipe_transport(tmp_path):
    """spec 5.2.18 (F17): a pipe transport no longer raises; the lifecycle
    swaps the worker to the socket transport in its run dir."""
    rd = tmp_path / "svc"
    lc = BootstrapLifecycle(rd)
    for t in ("pipe", "pipe_adapter"):
        assert lc._without_pipe({"HEARTH_PHOENIX_TRANSPORT": t}) == {
            "HEARTH_PHOENIX_TRANSPORT": "socket",
            "HEARTH_PHOENIX_SOCKET_PATH": str(rd.absolute() / "worker.sock")}


def test_new_supervisor_adopts_then_config_change_relaunches(tmp_path):
    rd = tmp_path / "svc"
    cmd = [sys.executable, "-c", "import time;time.sleep(120)"]
    first = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(f"""
            import sys
            from hearthphoenix.bootstrap_lifecycle import BootstrapLifecycle
            p = BootstrapLifecycle({str(rd)!r}).spawn({cmd!r}, {{"X": "1"}})
            print(p.pid)
        """)],
        capture_output=True, text=True, timeout=60, env={**os.environ, "PYTHONPATH": os.getcwd()},
    )
    assert first.returncode == 0, first.stderr
    pid1 = int(first.stdout.split()[-1])
    try:
        h = BootstrapHandle.attach(rd)
        bpid = h.state()["bootstrap_pid"]
        assert alive(pid1)
        lc = BootstrapLifecycle(rd)
        p = lc.spawn(cmd, {"X": "1"})
        assert p.pid == pid1 and p.poll() is None
        assert h.state()["bootstrap_pid"] == bpid and h.generation() == 1
        p2 = lc.spawn(cmd, {"X": "2"})
        assert p2.pid != pid1
        wait_for(lambda: not alive(pid1))
        h2 = BootstrapHandle.attach(rd)
        assert h2.state()["bootstrap_pid"] != bpid and not alive(bpid)
        assert p2.poll() is None
    finally:
        for p_ in (pid1,):
            if alive(p_):
                os.kill(p_, signal.SIGKILL)
        try:
            BootstrapHandle.attach(rd).shutdown(timeout=10)
        except Exception:
            pass


def test_proxy_generation_pinning_and_terminate(tmp_path):
    rd = tmp_path / "svc"
    cmd = [sys.executable, "-c", "import time;time.sleep(120)"]
    lc = BootstrapLifecycle(rd)
    try:
        p = lc.spawn(cmd, {})
        h = BootstrapHandle.attach(rd)
        assert p.poll() is None
        h.restart(timeout=10)
        wait_for(lambda: p.poll() is not None)
        assert p.superseded is True
        p2 = lc.spawn(cmd, {})
        assert p2.pid == h.daemon_pid and p2.poll() is None
        p2.terminate()
        assert p2.poll() is not None
        assert h.bootstrap_alive() and h.state()["status"] in ("stopped", "held-dead")
    finally:
        try:
            BootstrapHandle.attach(rd).shutdown(timeout=10)
        except Exception:
            pass
