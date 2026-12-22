"""Tests for the repo-wide leak guard and free_port helper."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tests.helpers import free_port

CONFTEST = Path(__file__).with_name("conftest.py")
linux = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux /proc only")


def test_marker_set_and_inherited_by_new_session():
    marker = os.environ.get("HEARTH_PHOENIX_TEST_RUN")
    assert marker and len(marker) == 32
    out = subprocess.run(
        [sys.executable, "-c", "import os;print(os.environ['HEARTH_PHOENIX_TEST_RUN'])"],
        capture_output=True, text=True, start_new_session=True, check=True,
    )
    assert out.stdout.strip() == marker


def test_free_port_bindable():
    port = free_port()
    assert isinstance(port, int) and 1024 <= port <= 65535
    with socket.socket() as s:
        s.bind(("127.0.0.1", port))


def _inner(tmp_path: Path, body: str) -> subprocess.CompletedProcess:
    shutil.copy(CONFTEST, tmp_path / "conftest.py")
    (tmp_path / "test_inner.py").write_text(body)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(tmp_path)],
        capture_output=True, text=True, cwd=tmp_path, timeout=120,
    )


@linux
def test_leaked_sleeper_fails_session(tmp_path):
    pidfile = tmp_path / "pid"
    body = (
        "import subprocess\n"
        "def test_leak():\n"
        "    p = subprocess.Popen(['sleep', '60'], start_new_session=True)\n"
        f"    open({str(pidfile)!r}, 'w').write(str(p.pid))\n"
    )
    res = _inner(tmp_path, body)
    out = res.stdout + res.stderr
    assert res.returncode != 0, out
    pid = int(pidfile.read_text())
    assert f"pid={pid}" in out and "sleep 60" in out
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and os.path.exists(f"/proc/{pid}"):
        time.sleep(0.05)
    assert not os.path.exists(f"/proc/{pid}")


def test_clean_session_passes(tmp_path):
    res = _inner(tmp_path, "def test_ok():\n    assert True\n")
    assert res.returncode == 0, res.stdout + res.stderr
