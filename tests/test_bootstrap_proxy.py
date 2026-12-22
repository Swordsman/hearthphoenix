"""Unit + contract tests for BootstrapProcessProxy (no processes spawned).

Liveness is faked with this test process's own procid: it is alive and
its start_jiffies are real. A dead procid is a recorded start time that
cannot match.
"""

from __future__ import annotations

import ast
import json
import os
import signal
import subprocess
from pathlib import Path

import pytest

from hearthphoenix import supervisor as supervisor_mod
from hearthphoenix.bootstrap_handle import BootstrapError
from hearthphoenix.bootstrap_lifecycle import BootstrapProcessProxy
from hearthphoenix.lifecycle import WorkerLifecycle
from hearthphoenix.procid import proc_start_jiffies

ME = os.getpid()
MY_START = proc_start_jiffies(ME)
DEAD_START = (MY_START or 0) + 12345


def _state(gen=3, status="running", alive=True, bootstrap_alive=True,
           held=None, last=None):
    return {
        "bootstrap_pid": ME if bootstrap_alive else 2**22 + 7,
        "status": status,
        "daemon": {"pid": ME, "pgid": 999999,
                   "start_jiffies": MY_START if alive else DEAD_START,
                   "generation": gen},
        "generation": gen, "respawn": "hold", "restarts": gen - 1,
        "argv": ["x"], "config_hash": None, "reaped": [],
        "last_exit": last, "held_exit": held,
        "respawn_at": None, "launch_env_hash": "h",
    }


def _write(run_dir: Path, st: dict | str) -> None:
    tmp = run_dir / "state.json.tmp"
    tmp.write_text(st if isinstance(st, str) else json.dumps(st))
    os.rename(tmp, run_dir / "state.json")


def _exit(gen, code=None, sig=None):
    return {"code": code, "signal": sig, "at": 1.0, "generation": gen}


# -- contract fixtures ------------------------------------------------------

def test_fixture_live_poll_none(tmp_path):
    _write(tmp_path, _state(gen=3))
    p = BootstrapProcessProxy(tmp_path, 3)
    assert p.poll() is None
    assert p.superseded is False
    assert p.pid == ME
    assert p.returncode is None


def test_fixture_generation_moved(tmp_path):
    _write(tmp_path, _state(gen=4))
    p = BootstrapProcessProxy(tmp_path, 3)
    assert p.poll() is not None
    assert p.superseded is True


# -- poll polarity -----------------------------------------------------------

def test_held_dead_reports_exit_code(tmp_path):
    e = _exit(3, code=7)
    _write(tmp_path, _state(status="held-dead", alive=False, held=e, last=e))
    p = BootstrapProcessProxy(tmp_path, 3)
    assert p.poll() == 7 and p.returncode == 7
    assert p.superseded is False


def test_held_dead_signal_is_negative(tmp_path):
    e = _exit(3, sig=signal.SIGSEGV)
    _write(tmp_path, _state(status="held-dead", alive=False, held=e, last=e))
    assert BootstrapProcessProxy(tmp_path, 3).poll() == -signal.SIGSEGV


def test_stopped_uses_last_exit(tmp_path):
    _write(tmp_path, _state(status="stopped", alive=False,
                            last=_exit(3, sig=signal.SIGTERM)))
    assert BootstrapProcessProxy(tmp_path, 3).poll() == -signal.SIGTERM


def test_status_running_but_procid_dead_is_exited(tmp_path):
    # PID reuse / stale record: the pid exists but the start time differs.
    _write(tmp_path, _state(alive=False))
    p = BootstrapProcessProxy(tmp_path, 3)
    assert p.poll() is not None and p.superseded is False


def test_bootstrap_dead_is_exited_not_superseded(tmp_path):
    _write(tmp_path, _state(gen=4, bootstrap_alive=False))
    p = BootstrapProcessProxy(tmp_path, 3)
    assert p.poll() is not None and p.superseded is False


@pytest.mark.parametrize("content", [None, "{not json", "[1,2]"])
def test_missing_or_corrupt_state_reads_as_exited_never_raises(tmp_path, content):
    if content is not None:
        _write(tmp_path, content)
    p = BootstrapProcessProxy(tmp_path, 3)
    assert p.poll() is not None


def test_reconcile_every_poll_until_exit_then_cached(tmp_path):
    _write(tmp_path, _state(gen=3))
    p = BootstrapProcessProxy(tmp_path, 3)
    assert p.poll() is None
    e = _exit(3, code=0)
    _write(tmp_path, _state(status="held-dead", alive=False, held=e, last=e))
    assert p.poll() == 0
    _write(tmp_path, _state(gen=3))  # impossible resurrection: still exited
    assert p.poll() == 0


# -- generation pinning / superseded (F10) -----------------------------------

def test_superseded_uses_pinned_last_exit(tmp_path):
    _write(tmp_path, _state(gen=4, last=_exit(3, sig=signal.SIGTERM)))
    p = BootstrapProcessProxy(tmp_path, 3)
    assert p.poll() == -signal.SIGTERM and p.superseded is True


def test_superseded_false_when_newer_generation_not_running(tmp_path):
    e = _exit(4, code=1)
    _write(tmp_path, _state(gen=4, status="held-dead", alive=False, held=e, last=e))
    p = BootstrapProcessProxy(tmp_path, 3)
    assert p.poll() is not None and p.superseded is False


def test_superseded_is_read_only(tmp_path):
    _write(tmp_path, _state())
    p = BootstrapProcessProxy(tmp_path, 3)
    with pytest.raises(AttributeError):
        p.superseded = True  # type: ignore[misc]


def test_pid_none_when_pinned_generation_not_current(tmp_path):
    _write(tmp_path, _state(gen=4))
    assert BootstrapProcessProxy(tmp_path, 3).pid is None


def test_wait_returns_code_and_times_out(tmp_path):
    _write(tmp_path, _state())
    p = BootstrapProcessProxy(tmp_path, 3)
    with pytest.raises(subprocess.TimeoutExpired):
        p.wait(timeout=0.1)
    e = _exit(3, code=2)
    _write(tmp_path, _state(status="held-dead", alive=False, held=e, last=e))
    assert p.wait(timeout=1.0) == 2


def test_bad_pinned_generation_is_valueerror(tmp_path):
    with pytest.raises(ValueError):
        BootstrapProcessProxy(tmp_path, "3")  # type: ignore[arg-type]


# -- make-it-stop -------------------------------------------------------------

class FakeBootstrap:
    """Applies FIFO lines to the state file per the command x state matrix."""

    def __init__(self, run_dir, gen=3, supersede_on_first=False, ignore=False):
        self.run_dir, self.gen = run_dir, gen
        self.supersede_on_first, self.ignore = supersede_on_first, ignore
        self.sent: list[dict] = []
        _write(run_dir, _state(gen=gen))

    def __call__(self, msg):
        self.sent.append(msg)
        if self.ignore:
            return
        if self.supersede_on_first and len(self.sent) == 1:
            # A self-restart lands first: the stop targets a gone generation.
            self.gen += 1
            _write(self.run_dir, _state(gen=self.gen))
            return
        if msg["cmd"] == "stop" and msg.get("expect_generation") == self.gen:
            _write(self.run_dir, _state(gen=self.gen, status="stopped", alive=False,
                                        last=_exit(self.gen, sig=signal.SIGTERM)))


def _proxy(tmp_path, fake, **kw):
    p = BootstrapProcessProxy(tmp_path, 3, poll_interval=0.01, **kw)
    p._send = fake  # type: ignore[method-assign]
    return p


def test_terminate_sends_cas_fifo_stop_and_verifies(tmp_path):
    fake = FakeBootstrap(tmp_path)
    p = _proxy(tmp_path, fake)
    p.terminate()
    assert fake.sent == [{"cmd": "stop", "expect_generation": 3}]
    assert p.poll() == -signal.SIGTERM
    st = json.loads((tmp_path / "state.json").read_text())
    assert st["status"] == "stopped"  # stop, never exit: bootstrap survives (F0)


def test_make_it_stop_refreshes_generation_under_supersession(tmp_path):
    fake = FakeBootstrap(tmp_path, supersede_on_first=True)
    p = _proxy(tmp_path, fake)
    p.terminate()
    assert [m["expect_generation"] for m in fake.sent] == [3, 4]
    assert all(m["cmd"] == "stop" for m in fake.sent)
    assert p.poll() is not None


def test_make_it_stop_times_out_with_bootstrap_error(tmp_path):
    fake = FakeBootstrap(tmp_path, ignore=True)
    p = _proxy(tmp_path, fake, stop_timeout=0.3, resend_interval=0.1)
    with pytest.raises(BootstrapError):
        p.terminate()
    assert len(fake.sent) >= 2  # bounded loop re-sent, did not give up early


def test_kill_escalates_sigkill_after_fifo_stop(tmp_path, monkeypatch):
    fake = FakeBootstrap(tmp_path, ignore=True)
    p = _proxy(tmp_path, fake)
    sigs = []

    def fake_signal(st, sig):
        sigs.append((len(fake.sent), sig))
        g = st["generation"]
        _write(tmp_path, _state(gen=g, status="held-dead", alive=False,
                                held=_exit(g, sig=sig), last=_exit(g, sig=sig)))
    monkeypatch.setattr(p, "_signal_group", fake_signal)
    p.kill()
    assert fake.sent == [{"cmd": "stop", "expect_generation": 3}]
    assert sigs == [(1, signal.SIGKILL)]
    assert p.poll() == -signal.SIGKILL


def test_terminate_does_not_sigkill(tmp_path, monkeypatch):
    fake = FakeBootstrap(tmp_path)
    p = _proxy(tmp_path, fake)
    monkeypatch.setattr(p, "_signal_group", lambda st, sig: pytest.fail("signalled"))
    p.terminate()


def test_make_it_stop_noop_when_already_stopped(tmp_path):
    _write(tmp_path, _state(status="held-dead", alive=False))
    sent = []
    p = BootstrapProcessProxy(tmp_path, 3)
    p._send = sent.append  # type: ignore[method-assign]
    p.terminate()
    p.kill()
    assert sent == []


def test_real_send_writes_cas_stop_line_to_fifo(tmp_path):
    _write(tmp_path, _state())
    p = BootstrapProcessProxy(tmp_path, 3)
    fifo = p._handle.fifo_path
    os.mkfifo(fifo)
    rfd = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
    try:
        p._send({"cmd": "stop", "expect_generation": 3})
        assert json.loads(os.read(rfd, 4096).decode()) == {
            "cmd": "stop", "expect_generation": 3}
    finally:
        os.close(rfd)


# -- contract test: Popen, exception and config-env surfaces (spec 5.1) ----

POPEN_SURFACE = {"poll", "pid", "returncode", "terminate", "kill", "wait"}
STDIO = {"stdin", "stdout", "stderr", "communicate"}


def _proc_attrs(module) -> set[str]:
    """Attributes read off worker-process variables in *module*."""
    tree = ast.parse(Path(module.__file__).read_text())
    names = {"proc", "new_proc", "rollback_proc", "_proc"}
    attrs = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            v = node.value
            base = v.id if isinstance(v, ast.Name) else (
                v.attr if isinstance(v, ast.Attribute) else None)
            if base in names:
                attrs.add(node.attr)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "getattr" and len(node.args) >= 2
                and isinstance(node.args[0], ast.Name) and node.args[0].id in names
                and isinstance(node.args[1], ast.Constant)):
            attrs.add(node.args[1].value)
    return attrs


def test_supervisor_popen_surface_is_exactly_covered():
    used = _proc_attrs(supervisor_mod)
    # `proc.stderr` in supervisor.py belongs to a subprocess.run import check,
    # not to the worker; it is excluded by name below and asserted separately.
    worker_used = used - {"stderr"}
    # Falsification (Supervisor touching anything else) must fail here and be
    # escalated to renegotiation, not silently widened.
    assert worker_used <= POPEN_SURFACE | {"superseded"}, worker_used
    assert {"poll", "pid", "returncode"} <= worker_used


def test_supervisor_never_reads_worker_stdio():
    src = Path(supervisor_mod.__file__).read_text()
    tree = ast.parse(src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in STDIO:
            seg = ast.get_source_segment(src, node)
            # Only the subprocess.run import-check result may be read.
            assert seg == "proc.stderr", seg
            assert "capture_output=True" in src


def test_proxy_provides_exactly_the_popen_surface(tmp_path):
    _write(tmp_path, _state())
    p = BootstrapProcessProxy(tmp_path, 3)
    for name in POPEN_SURFACE | {"superseded"}:
        assert hasattr(p, name), name
    for name in ("terminate", "kill", "wait", "poll"):
        assert callable(getattr(p, name))
    for name in STDIO | {"send_signal"}:
        assert not hasattr(p, name), name


def test_lifecycle_popen_surface_documented():
    # WorkerLifecycle.kill additionally uses send_signal (direct-Popen group
    # kill fallback); a bootstrap lifecycle replaces kill(), so that method is
    # not part of the proxy contract.
    assert _proc_attrs(__import__("hearthphoenix.lifecycle", fromlist=["x"])) <= (
        POPEN_SURFACE | {"send_signal"})


def test_exception_surface_bootstrap_error_is_handled_by_supervisor():
    # Supervisor wraps lifecycle.spawn/rollback_and_restart in `except
    # Exception` on its recovery paths and lets RuntimeError propagate from
    # start(); BootstrapError is a RuntimeError, so it never leaks an
    # unhandled type.
    assert issubclass(BootstrapError, RuntimeError)
    tree = ast.parse(Path(supervisor_mod.__file__).read_text())
    handled = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Try):
            calls = {n.func.attr for b in node.body for n in ast.walk(b)
                     if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
            if calls & {"spawn", "rollback_and_restart"}:
                for h in node.handlers:
                    handled.add(getattr(h.type, "id", None))
    assert handled and handled <= {"Exception", "RuntimeError"}, handled


def test_config_env_surface(monkeypatch):
    # WorkerLifecycle passes config as env vars over os.environ; under a
    # bootstrap the env is fixed at launch (env propagation rule).
    seen = {}

    class FakePopen:
        def __init__(self, cmd, **kw):
            seen.update(kw)
            self.pid = 1

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    monkeypatch.setenv("HP_OUTER", "1")
    WorkerLifecycle().spawn(["x"], {"HEARTH_PHOENIX_TRANSPORT": "http",
                                    "HEARTH_PHOENIX_PORT": "1234"})
    env = seen["env"]
    assert env["HEARTH_PHOENIX_TRANSPORT"] == "http"
    assert env["HEARTH_PHOENIX_PORT"] == "1234"
    assert env["HP_OUTER"] == "1"
