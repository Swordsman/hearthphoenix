"""Tests for PipeTransport."""

from __future__ import annotations

import json
import subprocess
import sys
import time

import pytest

from hearthphoenix.health import HealthStatus
from hearthphoenix.transports import PipeTransport


PIPE_WORKER = """
import json
import sys

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    if msg.get("action") == "health":
        sys.stdout.write(json.dumps({"status": "healthy"}) + "\\n")
        sys.stdout.flush()
    elif msg.get("action") == "shutdown":
        sys.stdout.write(json.dumps({"status": "shutting_down"}) + "\\n")
        sys.stdout.flush()
        break
"""


def test_pipe_configure():
    t = PipeTransport()
    cfg = t.configure()
    assert cfg["HEARTH_PHOENIX_TRANSPORT"] == "pipe"


def test_pipe_health_check():
    proc = subprocess.Popen(
        [sys.executable, "-c", PIPE_WORKER],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=False,
    )
    t = PipeTransport()
    t.set_process(proc)
    assert t.is_connected() is True

    result = t.health_check(timeout=2.0)
    assert result.status == HealthStatus.HEALTHY
    proc.stdin.close()
    proc.wait(timeout=2.0)


def test_pipe_shutdown():
    proc = subprocess.Popen(
        [sys.executable, "-c", PIPE_WORKER],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=False,
    )
    t = PipeTransport()
    t.set_process(proc)
    t.shutdown()
    proc.wait(timeout=2.0)
    assert not t.is_connected()


def test_pipe_not_connected_without_proc():
    t = PipeTransport()
    assert t.is_connected() is False
    result = t.health_check(timeout=1.0)
    assert result.status == HealthStatus.UNHEALTHY
