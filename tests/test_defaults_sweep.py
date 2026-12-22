"""Spec 5.2.18 (F17): missing or unusable settings never block.

Each converted site gets a direct test: no raise, exactly one WARNING that
names the setting and the value used, and the default actually works.
Default paths that would land in /tmp or XDG_RUNTIME_DIR are redirected
into tmp_path through the environment.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hearthphoenix.bootstrap import Bootstrap, default_control_paths
from hearthphoenix.bootstrap_handle import BootstrapHandle
from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.worker.endpoints import (FileEndpoint, HttpEndpoint, SocketEndpoint,
                                            endpoint_from_env)
from tests.helpers import free_port

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def rt(monkeypatch, tmp_path):
    """Redirect the default runtime dir into tmp_path; return the hearthphoenix base."""
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    return tmp_path / f"hearthphoenix-{os.getuid()}"


#: Loggers whose unrelated warnings (a fresh snapshot dir's metadata rebuild)
#: are not part of the site under test.
UNRELATED = ("hearthphoenix.snapshot",)


def warnings_of(caplog) -> list[str]:
    """Messages of the WARNING records captured from hearthphoenix loggers."""
    return [r.getMessage() for r in caplog.records
            if r.levelno == logging.WARNING and r.name.startswith("hearthphoenix")
            and r.name not in UNRELATED]


def one_warning(caplog, *needles: str) -> str:
    """Assert exactly one hearthphoenix WARNING, containing every needle."""
    msgs = warnings_of(caplog)
    assert len(msgs) == 1, msgs
    for needle in needles:
        assert needle in msgs[0], (needle, msgs[0])
    return msgs[0]


def wait_for(pred, timeout: float = 10.0, step: float = 0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = pred()
        if value:
            return value
        time.sleep(step)
    return pred()


# -- bootstrap CLI --fifo / --state -------------------------------------------


def test_fixture_bootstrap_without_paths(rt, tmp_path):
    """Contract fixture bootstrap-without-paths: runs, warns about both flags."""
    err = tmp_path / "stderr.log"
    env = dict(os.environ, PYTHONPATH=str(REPO))
    with open(err, "wb") as fh:
        proc = subprocess.Popen(
            [sys.executable, "-m", "hearthphoenix.bootstrap", "--", "sleep", "60"],
            stdin=subprocess.DEVNULL, stdout=fh, stderr=fh, env=env,
            start_new_session=True)
    run_dir = rt / f"sleep-{proc.pid}"
    try:
        st = wait_for(lambda: _running_state(run_dir / "state.json"))
        assert st, err.read_text()
        assert (run_dir / "cmd.fifo").exists()
        assert oct(run_dir.stat().st_mode & 0o777) == "0o700"
        text = err.read_text()
        fifo_lines = [l for l in text.splitlines() if "WARNING" in l and "--fifo" in l]
        state_lines = [l for l in text.splitlines() if "WARNING" in l and "--state" in l]
        assert len(fifo_lines) == 1 and str(run_dir / "cmd.fifo") in fifo_lines[0]
        assert len(state_lines) == 1 and str(run_dir / "state.json") in state_lines[0]
    finally:
        _exit_bootstrap(proc, run_dir / "cmd.fifo")


def _running_state(path: Path) -> dict | None:
    try:
        st = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return st if st.get("status") == "running" and st.get("daemon") else None


def _exit_bootstrap(proc: subprocess.Popen, fifo: Path) -> None:
    """Send exit over the FIFO; SIGKILL the bootstrap and daemon groups if needed."""
    st = _running_state(fifo.with_name("state.json")) or {}
    daemon_pgid = (st.get("daemon") or {}).get("pgid")
    try:
        if fifo.exists():
            fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
            try:
                os.write(fd, b'{"cmd": "exit"}\n')
            finally:
                os.close(fd)
        proc.wait(timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        pass
    for pgid in (proc.pid, daemon_pgid):
        if pgid:
            try:
                os.killpg(pgid, 9)
            except OSError:
                pass
    proc.wait(timeout=5)


def test_bootstrap_main_defaults_only_state(rt, tmp_path, monkeypatch, caplog):
    """--fifo given, --state missing: state.json goes beside the FIFO, one WARNING."""
    seen = {}
    monkeypatch.setattr(Bootstrap, "run", lambda self: seen.update(
        fifo=self.fifo_path, state=self.state_path))
    from hearthphoenix import bootstrap as bs
    with caplog.at_level(logging.WARNING):
        assert bs.main(["--fifo", str(tmp_path / "ctl"), "--", "true"]) == 0
    assert seen["fifo"] == tmp_path / "ctl"
    assert seen["state"] == tmp_path / "state.json"
    one_warning(caplog, "--state", str(tmp_path / "state.json"))


def test_default_control_paths_both_missing(rt, caplog):
    with caplog.at_level(logging.WARNING):
        fifo, state = default_control_paths(["/usr/bin/sleep", "5"], None, None)
    assert fifo.parent == state.parent == rt / f"sleep-{os.getpid()}"
    assert (fifo.name, state.name) == ("cmd.fifo", "state.json")
    msgs = warnings_of(caplog)
    assert len(msgs) == 2 and "--fifo" in msgs[0] and "--state" in msgs[1]


def test_bootstrap_cli_bad_graceful_timeout_and_respawn(tmp_path, monkeypatch, caplog):
    """Unusable --graceful-timeout and --respawn: each warns once, defaults apply."""
    seen = {}
    monkeypatch.setattr(Bootstrap, "run", lambda self: seen.update(
        gt=self.graceful_timeout, respawn=self.respawn))
    from hearthphoenix import bootstrap as bs
    with caplog.at_level(logging.WARNING):
        bs.main(["--fifo", str(tmp_path / "f"), "--state", str(tmp_path / "s"),
                 "--graceful-timeout", "soon", "--", "true"])
    assert seen["gt"] == 30.0
    one_warning(caplog, "graceful_timeout", "'soon'", "30.0")
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        bs.main(["--fifo", str(tmp_path / "f"), "--state", str(tmp_path / "s"),
                 "--respawn", "sometimes", "--", "true"])
    assert seen["respawn"] == "auto"
    one_warning(caplog, "'sometimes'", "'auto'")


def test_bootstrap_bad_respawn_runs_auto(tmp_path, caplog):
    with caplog.at_level(logging.WARNING):
        b = Bootstrap(["true"], tmp_path / "f", tmp_path / "s", respawn="never")
    assert b.respawn == "auto" and b.state_dict()["respawn"] == "auto"
    one_warning(caplog, "'never'", "'auto'")


# -- BootstrapHandle / FleetManager launch settings ---------------------------


def test_handle_launch_bad_respawn_runs(tmp_path, caplog):
    with caplog.at_level(logging.WARNING):
        h = BootstrapHandle.launch(["sleep", "30"], tmp_path / "svc", respawn="maybe")
    try:
        assert h.wait_for_daemon(timeout=10)
        assert h.state()["respawn"] == "auto"
        one_warning(caplog, "respawn='maybe'", "'auto'")
    finally:
        h.shutdown(timeout=15)


@pytest.mark.parametrize("kw,needles,key,value", [
    ({"respawn": "sometimes"}, ("respawn='sometimes'", "'auto'"), "respawn", "auto"),
    ({"priority": "high"}, ("priority='high'", "0"), "priority", 0),
    ({"graceful_timeout": "-3"}, ("graceful_timeout='-3'", "30.0"), "graceful_timeout", 30.0),
])
def test_fleet_launch_bad_settings(tmp_path, caplog, kw, needles, key, value):
    from hearthphoenix.fleet import FleetManager
    fleet = FleetManager(tmp_path / "root")
    with caplog.at_level(logging.WARNING):
        h = fleet.launch("svc", ["sleep", "30"], **kw)
    try:
        assert h.wait_for_daemon(timeout=10)
        meta = json.loads((tmp_path / "root" / "svc" / "meta.json").read_text())
        assert meta[key] == value
        one_warning(caplog, *needles)
    finally:
        fleet.stop("svc", timeout=15)


def test_fleet_launch_numeric_string_priority_no_warning(tmp_path, caplog):
    from hearthphoenix.fleet import _launch_settings
    with caplog.at_level(logging.WARNING):
        assert _launch_settings("s", "hold", "7", 5) == ("hold", 7, 5.0)
    assert warnings_of(caplog) == []


# -- worker endpoint configuration -------------------------------------------


def test_socket_env_neither_path_nor_port(rt, caplog):
    with caplog.at_level(logging.WARNING):
        ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "socket"})
    expected = str(rt / f"worker-{os.getpid()}.sock")
    assert isinstance(ep, SocketEndpoint) and ep.path == expected
    one_warning(caplog, "HEARTH_PHOENIX_SOCKET_PATH", expected)
    _assert_socket_serves(ep)


def test_socket_endpoint_constructor_neither(rt, caplog):
    with caplog.at_level(logging.WARNING):
        ep = SocketEndpoint()
    expected = str(rt / f"worker-{os.getpid()}.sock")
    assert ep.path == expected
    one_warning(caplog, "SocketEndpoint", expected)
    _assert_socket_serves(ep)


def _assert_socket_serves(ep: SocketEndpoint) -> None:
    """Start *ep*, ask for health over its Unix socket, stop it."""
    import socket as sk
    ep.start(lambda: HealthResult(status=HealthStatus.HEALTHY, message="ok"), lambda: None)
    try:
        with sk.socket(sk.AF_UNIX, sk.SOCK_STREAM) as s:
            s.settimeout(5)
            s.connect(ep.path)
            s.sendall(b'{"action": "health"}\n')
            reply = s.makefile("rb").readline()
        assert json.loads(reply)["status"] in ("healthy", "ok")
    finally:
        ep.stop()


def test_bad_socket_port_falls_back_to_unix_socket(rt, caplog):
    with caplog.at_level(logging.WARNING):
        ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "socket",
                                "HEARTH_PHOENIX_SOCKET_PORT": "http"})
    assert ep.port is None and ep.path.endswith(".sock")
    msgs = warnings_of(caplog)
    assert len(msgs) == 2 and "HEARTH_PHOENIX_SOCKET_PORT='http'" in msgs[0]


def test_unknown_transport_uses_rest(caplog):
    port = free_port()
    with caplog.at_level(logging.WARNING):
        ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "smoke-signal",
                                "HEARTH_PHOENIX_REST_PORT": str(port)})
    assert isinstance(ep, HttpEndpoint) and ep.port == port
    one_warning(caplog, "HEARTH_PHOENIX_TRANSPORT='smoke-signal'", "'rest'")
    ep.start(lambda: HealthResult(status=HealthStatus.HEALTHY, message="ok"), lambda: None)
    try:
        import urllib.request
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as r:
            assert r.status == 200
    finally:
        ep.stop()


def test_file_transport_without_heartbeat_path(rt, caplog):
    with caplog.at_level(logging.WARNING):
        ep = endpoint_from_env({"HEARTH_PHOENIX_TRANSPORT": "file",
                                "HEARTH_PHOENIX_HEARTBEAT_INTERVAL": "0.05"})
    expected = str(rt / f"worker-{os.getpid()}.heartbeat.json")
    assert isinstance(ep, FileEndpoint) and ep.path == expected
    one_warning(caplog, "HEARTH_PHOENIX_HEARTBEAT_PATH", expected)
    ep.start(lambda: HealthResult(status=HealthStatus.HEALTHY, message="ok"), lambda: None)
    try:
        assert wait_for(lambda: Path(expected).exists(), timeout=5)
    finally:
        ep.stop()


@pytest.mark.parametrize("env,needle,check", [
    ({"HEARTH_PHOENIX_TRANSPORT": "rest", "HEARTH_PHOENIX_REST_PORT": "abc"},
     "HEARTH_PHOENIX_REST_PORT='abc'", lambda ep: ep.port == 9876),
    ({"HEARTH_PHOENIX_TRANSPORT": "http_adapter", "HEARTH_PHOENIX_HTTP_PORT": "99999"},
     "HEARTH_PHOENIX_HTTP_PORT='99999'", lambda ep: ep.port == 9876),
    ({"HEARTH_PHOENIX_TRANSPORT": "http_adapter",
      "HEARTH_PHOENIX_HTTP_BACKEND_URL": "http://h:bad/"},
     "HEARTH_PHOENIX_HTTP_BACKEND_URL", lambda ep: (ep.host, ep.port) == ("h", 9876)),
    ({"HEARTH_PHOENIX_TRANSPORT": "file", "HEARTH_PHOENIX_HEARTBEAT_PATH": "/x/h",
      "HEARTH_PHOENIX_HEARTBEAT_INTERVAL": "-1"},
     "HEARTH_PHOENIX_HEARTBEAT_INTERVAL='-1'", lambda ep: ep.interval == 1.0),
])
def test_unusable_endpoint_numbers(caplog, env, needle, check):
    with caplog.at_level(logging.WARNING):
        ep = endpoint_from_env(env)
    assert check(ep)
    one_warning(caplog, needle)


# -- worker signals, logging, contracts env ---------------------------------


def test_graceful_shutdown_bad_timeout_is_none(tmp_path):
    """A bad timeout warns once and the handler still runs to exit code 0."""
    script = tmp_path / "w.py"
    script.write_text(
        "import logging, os, signal, sys, time\n"
        "logging.basicConfig(level=logging.WARNING)\n"
        "from hearthphoenix.worker.signals import install_graceful_shutdown\n"
        "install_graceful_shutdown(lambda: print('handler-done', flush=True), timeout=0)\n"
        "print('ready', flush=True)\n"
        "time.sleep(30)\n")
    env = dict(os.environ, PYTHONPATH=str(REPO))
    proc = subprocess.Popen([sys.executable, str(script)], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, env=env)
    try:
        assert proc.stdout.readline().strip() == "ready"
        proc.terminate()
        out, err = proc.communicate(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert proc.returncode == 0 and "handler-done" in out
    lines = [l for l in err.splitlines() if l.startswith("WARNING")]
    assert len(lines) == 1 and "timeout=0" in lines[0] and "None" in lines[0]


@pytest.fixture
def hp_logger():
    """Save and restore the 'hearthphoenix' logger's handlers and level."""
    lg = logging.getLogger("hearthphoenix")
    saved = (list(lg.handlers), lg.level)
    yield lg
    lg.handlers[:] = saved[0]
    lg.setLevel(saved[1])


def test_bad_log_level_uses_info(hp_logger, caplog):
    from hearthphoenix.logging_config import configure_logging
    with caplog.at_level(logging.WARNING):
        configure_logging(level="LOUD")
    assert hp_logger.level == logging.INFO
    one_warning(caplog, "'LOUD'", "'INFO'")


def test_auto_configure_bad_level_and_format(hp_logger, monkeypatch, caplog):
    from hearthphoenix.logging_config import auto_configure
    monkeypatch.setenv("HEARTH_PHOENIX_LOG_LEVEL", "chatty")
    monkeypatch.setenv("HEARTH_PHOENIX_LOG_FORMAT", "yaml")
    with caplog.at_level(logging.WARNING):
        auto_configure()
    assert hp_logger.level == logging.INFO
    msgs = warnings_of(caplog)
    assert len(msgs) == 2
    assert "'CHATTY'" in msgs[0] and "'INFO'" in msgs[0]
    assert "HEARTH_PHOENIX_LOG_FORMAT='yaml'" in msgs[1] and "'text'" in msgs[1]


def test_contracts_env_unknown_value_warns_once(monkeypatch, caplog):
    from hearthphoenix import contracts
    monkeypatch.setenv("HEARTH_PHOENIX_CONTRACTS", "sorta")
    monkeypatch.setattr(contracts, "_contracts_warned", set())
    with caplog.at_level(logging.WARNING):
        assert contracts._contracts_enabled() is True
        assert contracts._contracts_enabled() is True
    one_warning(caplog, "HEARTH_PHOENIX_CONTRACTS='sorta'", "'on'")


# -- adapter directions -------------------------------------------------------


def test_fixture_cli_adapter_frontend(caplog):
    """Contract fixture cli-adapter-frontend: backend, warning, no raise."""
    from hearthphoenix.wrappers.adapters import CliAdapter
    from hearthphoenix.wrappers.protocol import InterfaceDirection
    with caplog.at_level(logging.WARNING):
        a = CliAdapter("c", cmd=[sys.executable, "-c", "print('{}')"], direction="frontend")
    assert a.direction is InterfaceDirection.BACKEND
    one_warning(caplog, "CliAdapter 'c'", "'frontend'", "'backend'")


@pytest.mark.parametrize("cls_name,default", [
    ("SocketAdapter", "bidirectional"), ("HttpAdapter", "bidirectional"),
    ("PipeAdapter", "backend"), ("CliAdapter", "backend")])
def test_adapter_bad_direction_string(caplog, cls_name, default):
    import io
    from hearthphoenix.wrappers import adapters
    cls = getattr(adapters, cls_name)
    kw = {"in_stream": io.BytesIO(), "out_stream": io.BytesIO()} if cls_name == "PipeAdapter" else {}
    with caplog.at_level(logging.WARNING):
        a = cls("x", direction="sideways", **kw)
    assert a.direction.value == default
    one_warning(caplog, "'sideways'", repr(default))


# -- pipe transport under a bootstrap -----------------------------------------


def test_pipe_under_bootstrap_switches_worker_to_socket(tmp_path, caplog):
    from hearthphoenix.bootstrap_lifecycle import BootstrapLifecycle
    lc = BootstrapLifecycle(tmp_path / "svc")
    with caplog.at_level(logging.WARNING):
        cfg = lc._without_pipe({"HEARTH_PHOENIX_TRANSPORT": "pipe", "X": "1"})
    sock = str((tmp_path / "svc").absolute() / "worker.sock")
    assert cfg == {"HEARTH_PHOENIX_TRANSPORT": "socket",
                   "HEARTH_PHOENIX_SOCKET_PATH": sock, "X": "1"}
    one_warning(caplog, "'pipe'", sock)


def test_long_run_dir_socket_path_is_short_and_stable(tmp_path):
    from hearthphoenix.bootstrap_lifecycle import default_socket_path_in
    deep = tmp_path / ("d" * 60) / ("e" * 60)
    a, b = default_socket_path_in(deep), default_socket_path_in(deep)
    assert a == b and len(a) <= 107 and a.endswith(".sock")


WORKER = """
import sys
sys.path.insert(0, {repo!r})
from hearthphoenix.worker import WorkerApp
import threading
app = WorkerApp()
stop = threading.Event()

@app.run
def main():
    stop.wait()

@app.shutdown
def bye():
    stop.set()

app.start()
"""


def test_supervisor_pipe_transport_under_bootstrap_runs(tmp_path, caplog):
    """End to end: a Supervisor given PipeTransport + BootstrapLifecycle warns
    once, uses a socket in the run dir, and the worker becomes healthy."""
    from hearthphoenix.bootstrap_lifecycle import BootstrapLifecycle
    from hearthphoenix.snapshot import SnapshotManager
    from hearthphoenix.supervisor import Supervisor
    from hearthphoenix.transports import PipeTransport, SocketTransport
    rd = tmp_path / "svc"
    worker = tmp_path / "w.py"
    worker.write_text(WORKER.format(repo=str(REPO)))
    snaps = SnapshotManager(tmp_path / "snaps")
    lifecycle = BootstrapLifecycle(rd, graceful_timeout=2.0)
    with caplog.at_level(logging.WARNING):
        sup = Supervisor(PipeTransport(), snaps, lifecycle,
                         worker_cmd=[sys.executable, str(worker)], worker_path=worker)
    assert isinstance(sup.transport, SocketTransport)
    assert sup.transport.socket_path == str(rd.absolute() / "worker.sock")
    one_warning(caplog, "PipeTransport", str(rd.absolute() / "worker.sock"))
    try:
        sup.start(wait_healthy=True, timeout=15)
        assert sup.state == "running"
    finally:
        sup.stop()
        try:
            BootstrapHandle.attach(rd).shutdown(timeout=15)
        except Exception:
            pass


# -- Supervisor.update() without worker_path ----------------------------------


def _ops_supervisor(tmp_path, worker_cmd, healthy=None):
    from hearthphoenix.snapshot import SnapshotManager
    from hearthphoenix.supervisor import Supervisor
    from tests.test_supervisor_ops import FakeLifecycle, FakeTransport
    ref: list = []
    lc = FakeLifecycle(ref, healthy)
    snaps = SnapshotManager(tmp_path / "snaps")
    sup = Supervisor(FakeTransport(ref), snaps, lc, worker_cmd=worker_cmd,
                     cooldown_seconds=0.0)
    ref.append(sup)
    return sup, lc


def test_update_derives_worker_path_and_commits(tmp_path, caplog):
    worker = tmp_path / "worker.py"
    worker.write_text("x = 1\n")
    new = tmp_path / "v2.py"
    new.write_text("x = 2\n")
    sup, lc = _ops_supervisor(tmp_path, [sys.executable, "-u", str(worker)], [True])
    sup.start()
    try:
        with caplog.at_level(logging.WARNING):
            r = sup.update(new)
        assert r["action"] == "commit" and sup.worker_path == worker.absolute()
        assert worker.read_text() == "x = 2\n"
        one_warning(caplog, "worker_path", str(worker.absolute()))
    finally:
        sup.stop()


def test_update_derived_worker_path_can_roll_back(tmp_path):
    worker = tmp_path / "worker.py"
    worker.write_text("x = 1\n")
    new = tmp_path / "v2.py"
    new.write_text("x = 2\n")
    sup, lc = _ops_supervisor(tmp_path, [sys.executable, str(worker)], [False, True])
    sup.start()
    try:
        r = sup.update(new)
        assert r["action"] == "rollback" and r["state"] == "running"
    finally:
        sup.stop()


def test_update_nothing_derivable_still_raises(tmp_path):
    """Kept hard error (spec 5.2.18): no worker path can be derived."""
    sup, lc = _ops_supervisor(tmp_path, ["fake", "--no-such-file"])
    sup.start()
    try:
        with pytest.raises(ValueError, match="requires worker_path"):
            sup.update(tmp_path)
    finally:
        sup.stop()


# -- FleetHealthLoop settings -------------------------------------------------


@pytest.mark.parametrize("kw,attr,value,needle", [
    ({"interval": 0}, "interval", 10.0, "interval=0"),
    ({"interval": "soon"}, "interval", 10.0, "interval='soon'"),
    ({"unhealthy_threshold": 0}, "unhealthy_threshold", 3, "unhealthy_threshold=0"),
    ({"grace": "x"}, "grace", 30.0, "grace='x'"),
    ({"crash_window": -1}, "crash_window", 600.0, "crash_window=-1"),
])
def test_fleet_health_loop_bad_settings(tmp_path, caplog, kw, attr, value, needle):
    from hearthphoenix.fleet import FleetManager
    from hearthphoenix.fleet_health import FleetHealthLoop
    fleet = FleetManager(tmp_path / "root")
    with caplog.at_level(logging.WARNING):
        loop = FleetHealthLoop(fleet, **kw)
    assert getattr(loop, attr) == value
    one_warning(caplog, needle, repr(value))
    assert loop.tick() == {}  # the loop runs with the default


def test_fleet_health_loop_register_unusable_check(tmp_path, caplog):
    from hearthphoenix.fleet import FleetManager
    from hearthphoenix.fleet_health import FleetHealthLoop
    fleet = FleetManager(tmp_path / "root")
    (tmp_path / "root" / "a").mkdir()
    loop = FleetHealthLoop(fleet)
    with caplog.at_level(logging.WARNING):
        loop.register("a", 42)
    one_warning(caplog, "register('a')", "42")
    assert loop.observe("a").source == "default"


# -- DaemonWrapper settings ---------------------------------------------------


@pytest.mark.parametrize("kw,attr,value", [
    ({"health_interval": 0}, "health_interval", 5.0),
    ({"health_interval": "fast"}, "health_interval", 5.0),
    ({"unhealthy_threshold": 0}, "unhealthy_threshold", 3),
])
def test_daemon_wrapper_bad_settings(caplog, kw, attr, value):
    from hearthphoenix.wrappers import DaemonWrapper
    from tests.test_daemon_wrapper import FakeAdapter
    with caplog.at_level(logging.WARNING):
        w = DaemonWrapper(daemon_cmd=[], backend=FakeAdapter("b"), frontends=[],
                          manage_daemon=False, **kw)
    assert getattr(w, attr) == value
    one_warning(caplog, f"{next(iter(kw))}={kw[next(iter(kw))]!r}", repr(value))
    w.start()
    try:
        assert w.state == "running"
    finally:
        w.stop()


# -- Supervisor worker_cmd from worker_path; bootstrap lifecycle numbers -------


def test_supervisor_worker_cmd_derived_from_worker_path(tmp_path, caplog):
    from hearthphoenix.snapshot import SnapshotManager
    from hearthphoenix.supervisor import Supervisor
    from tests.test_supervisor_ops import FakeLifecycle, FakeTransport
    worker = tmp_path / "w.py"
    worker.write_text("x = 1\n")
    ref: list = []
    lc = FakeLifecycle(ref)
    snaps = SnapshotManager(tmp_path / "snaps")
    with caplog.at_level(logging.WARNING):
        sup = Supervisor(FakeTransport(ref), snaps, lc, worker_path=worker)
    ref.append(sup)
    assert sup.worker_cmd == [sys.executable, str(worker)]
    one_warning(caplog, "worker_cmd", str(worker))
    seen = []
    lc.spawn_hook = lambda: seen.append(True)
    sup.start()
    try:
        assert seen and sup.state == "running"
    finally:
        sup.stop()


@pytest.mark.parametrize("cls_name,kw,attr,value", [
    ("BootstrapLifecycle", {"graceful_timeout": "x"}, "graceful_timeout", 5.0),
    ("BootstrapLifecycle", {"spawn_timeout": 0}, "spawn_timeout", 10.0),
])
def test_bootstrap_lifecycle_bad_numbers(tmp_path, caplog, cls_name, kw, attr, value):
    from hearthphoenix import bootstrap_lifecycle as bl
    with caplog.at_level(logging.WARNING):
        obj = getattr(bl, cls_name)(tmp_path / "svc", **kw)
    assert getattr(obj, attr) == value
    one_warning(caplog, f"{attr}=", repr(value))


@pytest.mark.parametrize("kw,attr,value", [
    ({"stop_timeout": "x"}, "stop_timeout", 15.0),
    ({"poll_interval": 0}, "poll_interval", 0.05),
    ({"resend_interval": -1}, "resend_interval", 1.0),
])
def test_bootstrap_proxy_bad_numbers(tmp_path, caplog, kw, attr, value):
    from hearthphoenix.bootstrap_lifecycle import BootstrapProcessProxy
    (tmp_path / "svc").mkdir()
    (tmp_path / "svc" / "state.json").write_text(json.dumps(
        {"status": "stopped", "generation": 1, "daemon": None}))
    with caplog.at_level(logging.WARNING):
        proxy = BootstrapProcessProxy(tmp_path / "svc", 1, **kw)
    assert getattr(proxy, attr) == value
    one_warning(caplog, f"{attr}=", repr(value))
    assert proxy.poll() is not None  # no bootstrap there: reads as exited
