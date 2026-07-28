"""Tests for FileTransport."""

from __future__ import annotations

import json
import os
import tempfile
import time

import pytest

from hearthphoenix.health import HealthStatus
from hearthphoenix.transports import FileTransport


@pytest.fixture
def file_transport():
    path = os.path.join(tempfile.gettempdir(), "test_hp_heartbeat.json")
    if os.path.exists(path):
        os.unlink(path)
    t = FileTransport(heartbeat_path=path)
    yield t
    if os.path.exists(path):
        os.unlink(path)


def write_heartbeat(path: str, status: str = "ok"):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"status": status, "ts": time.time()}, fh)


def test_configure(file_transport: FileTransport):
    cfg = file_transport.configure()
    assert cfg["HEARTH_PHOENIX_TRANSPORT"] == "file"


def test_health_check_missing(file_transport: FileTransport):
    result = file_transport.health_check(timeout=1.0)
    assert result.status == HealthStatus.UNHEALTHY


def test_health_check_stale(file_transport: FileTransport):
    path = file_transport.heartbeat_path
    write_heartbeat(path)
    time.sleep(0.1)
    result = file_transport.health_check(timeout=0.05)
    assert result.status == HealthStatus.UNHEALTHY


def test_health_check_fresh(file_transport: FileTransport):
    path = file_transport.heartbeat_path
    write_heartbeat(path)
    result = file_transport.health_check(timeout=2.0)
    assert result.status == HealthStatus.HEALTHY


def test_is_connected(file_transport: FileTransport):
    path = file_transport.heartbeat_path
    write_heartbeat(path)
    assert file_transport.is_connected() is True
