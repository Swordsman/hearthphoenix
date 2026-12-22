"""Spec 10.1: every script in examples/ runs as an automated test."""

from __future__ import annotations

import ast
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hearthphoenix.health import HealthStatus
from hearthphoenix.transports import PipeTransport, RestTransport, SocketTransport
from tests.helpers import free_port

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples"
WORKERS = ["standalone_worker.py", "http_worker.py", "contract_worker.py"]
DEMOS = ["supervised_hotswap.py", "daemon_wrapper_example.py"]
COVERED = set(WORKERS) | set(DEMOS) | {"self_restart_daemon.py"}


@pytest.fixture(autouse=True)
def _reap(reap_test_processes):
    yield


def _env(extra: dict[str, str]) -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env.update(extra)
    return env


def _transport(kind: str, tmp_path: Path):
    """Return (env, make_transport(proc), close(transport))."""
    if kind == "rest":
        port = free_port()
        return ({"HEARTH_PHOENIX_TRANSPORT": "rest", "HEARTH_PHOENIX_REST_PORT": str(port)},
                lambda proc: RestTransport(port=port), lambda t: None)
    if kind == "socket":
        path = str(tmp_path / "w.sock")

        def close_sock(t):
            if t._sock is not None:
                t._sock.close()
                t._sock = None
        return ({"HEARTH_PHOENIX_TRANSPORT": "socket", "HEARTH_PHOENIX_SOCKET_PATH": path},
                lambda proc: SocketTransport(socket_path=path), close_sock)

    def make_pipe(proc):
        t = PipeTransport()
        t.set_process(proc)
        return t
    return ({"HEARTH_PHOENIX_TRANSPORT": "pipe"}, make_pipe,
            lambda t: t._stop_reader.set())


def _kill(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.kill()
    proc.wait(timeout=5)
    for s in (proc.stdin, proc.stdout, proc.stderr):
        if s is not None:
            s.close()


# (example, transport): http_worker is the REST example; the others are
# also exercised over a non-default transport to prove env selection.
WORKER_CASES = [
    ("standalone_worker.py", "rest"), ("standalone_worker.py", "socket"),
    ("http_worker.py", "rest"),
    ("contract_worker.py", "rest"), ("contract_worker.py", "pipe"),
]


@pytest.mark.parametrize("example,kind", WORKER_CASES)
def test_worker_healthy_within_10s_and_sigterm_exits_0_within_5s(tmp_path, example, kind):
    """Fixture worker-sigterm: healthy via matching transport, SIGTERM -> exit 0 < 5 s."""
    env, make, close = _transport(kind, tmp_path)
    pipe = kind == "pipe"
    proc = subprocess.Popen(
        [sys.executable, str(EXAMPLES / example)], env=_env(env),
        stdin=subprocess.PIPE if pipe else subprocess.DEVNULL,
        stdout=subprocess.PIPE if pipe else subprocess.DEVNULL,
        stderr=subprocess.PIPE)
    transport = None
    try:
        transport = make(proc)
        end = time.monotonic() + 10.0
        result = None
        while time.monotonic() < end:
            assert proc.poll() is None, proc.stderr.read().decode()
            result = transport.health_check(2.0)
            if result.status is HealthStatus.HEALTHY:
                break
            time.sleep(0.1)
        assert result is not None and result.status is HealthStatus.HEALTHY, result
        close(transport)
        t0 = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        code = proc.wait(timeout=5)
        assert time.monotonic() - t0 < 5
        assert code == 0, proc.stderr.read().decode()
    finally:
        if transport is not None:
            close(transport)
        _kill(proc)


def _run_demo(name: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(EXAMPLES / name)], env=_env({}),
                          stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=60)


def test_supervised_hotswap_commits_then_rolls_back():
    """Fixture hotswap-demo: exit 0, output shows one commit and one rollback."""
    r = _run_demo("supervised_hotswap.py")
    out = r.stdout
    assert r.returncode == 0, out + r.stderr
    assert out.count("action=commit") == 1, out
    assert out.count("action=rollback") == 1, out
    assert "Running version after rollback: v2" in out
    assert "Done." in out


def test_daemon_wrapper_example_exits_0_and_roundtrips():
    r = _run_demo("daemon_wrapper_example.py")
    out = r.stdout
    assert r.returncode == 0, out + r.stderr
    assert "Backend health: healthy" in out
    assert "{'action': 'ping', 'payload': {'hello': 'world'}}" in out
    assert "enabled after toggle off: False" in out
    assert "enabled after toggle on: True" in out


def test_daemon_wrapper_example_reads_status_as_dict_and_uses_enum_directions():
    src = (EXAMPLES / "daemon_wrapper_example.py").read_text()
    assert "InterfaceDirection.BACKEND" in src and "InterfaceDirection.FRONTEND" in src
    assert 'direction="' not in src
    assert '["backend_health"]["status"]' in src or 'bh["status"]' in src
    assert ".status." not in src.replace("status.value", "")


def test_self_restart_daemon_example_under_bootstrap(tmp_path):
    """Starts under a bootstrap, self-restarts (generation +1), stops cleanly."""
    fifo, state, trigger = tmp_path / "fifo", tmp_path / "state.json", tmp_path / "go"
    proc = subprocess.Popen(
        [sys.executable, "-m", "hearthphoenix.bootstrap", "--fifo", str(fifo),
         "--state", str(state), "--graceful-timeout", "1.0", "--respawn", "auto", "--",
         sys.executable, str(EXAMPLES / "self_restart_daemon.py"), "--trigger", str(trigger)],
        env=_env({}), stdin=subprocess.DEVNULL)

    def st(pred, timeout=10.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                s = json.loads(state.read_text())
            except (OSError, ValueError):
                s = None
            if s and pred(s):
                return s
            time.sleep(0.05)
        raise AssertionError("state condition not met")

    pids: list[int] = []
    try:
        s1 = st(lambda s: s["status"] == "running" and s.get("daemon") and s["generation"] == 1)
        pids.append(s1["daemon"]["pid"])
        time.sleep(0.5)  # daemon's startup race guard
        trigger.touch()
        s2 = st(lambda s: s["generation"] == 2 and s["status"] == "running" and s.get("daemon")
                and s["daemon"]["pid"] != s1["daemon"]["pid"])
        pids.append(s2["daemon"]["pid"])
        assert s2["generation"] - s1["generation"] == 1
        proc.terminate()
        assert proc.wait(timeout=10) == 0
        for pid in pids:
            assert not os.path.exists(f"/proc/{pid}") or \
                open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] == "Z"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for pid in pids:
            try:
                os.killpg(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass


def test_every_example_is_covered():
    assert {p.name for p in EXAMPLES.glob("*.py")} <= COVERED


@pytest.mark.parametrize("path", sorted(EXAMPLES.glob("*.py")), ids=lambda p: p.name)
def test_examples_use_no_undocumented_health_fields(path):
    """R17: HealthResult(status, message) only; no details/latency anywhere."""
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            assert node.attr not in {"details", "latency"}, (path.name, node.lineno)
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "HealthResult":
            assert {k.arg for k in node.keywords} <= {"status", "message", "timestamp"}
            assert len(node.args) <= 2


@pytest.mark.parametrize("name", WORKERS)
def test_worker_side_effects_guarded_by_main(name):
    """Importing a worker (as contract verification does) must not start it."""
    tree = ast.parse((EXAMPLES / name).read_text())
    for node in tree.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            f = node.value.func
            assert not (isinstance(f, ast.Attribute) and f.attr == "start"), name


def test_daemon_wrapper_example_leaves_no_temp_dir():
    """The demo removes its socket directory even when the socket is already gone."""
    import glob
    import tempfile
    pattern = os.path.join(tempfile.gettempdir(), "hp_demo_*")
    before = set(glob.glob(pattern))
    r = _run_demo("daemon_wrapper_example.py")
    assert r.returncode == 0, r.stdout + r.stderr
    assert set(glob.glob(pattern)) - before == set()
