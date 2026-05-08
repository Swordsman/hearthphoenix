"""Unit tests for FileHealthMonitor."""

import json
import os
import time

import pytest

from hearthphoenix.health import HealthStatus
from hearthphoenix.wrappers.health_monitor import FileHealthMonitor


class TestFileHealthMonitor:
    def test_healthy_file(self, tmp_path):
        path = tmp_path / "heartbeat.json"
        path.write_text(json.dumps({"status": "ok"}))
        monitor = FileHealthMonitor(str(path), stale_timeout=30.0)
        result = monitor.health_check()
        assert result.status == HealthStatus.HEALTHY
        assert "fresh" in result.message

    def test_stale_file(self, tmp_path):
        path = tmp_path / "heartbeat.json"
        path.write_text(json.dumps({"status": "ok"}))
        # backdate mtime
        old_time = time.time() - 60.0
        os.utime(str(path), (old_time, old_time))
        monitor = FileHealthMonitor(str(path), stale_timeout=30.0)
        result = monitor.health_check()
        assert result.status == HealthStatus.DEGRADED
        assert "stale" in result.message

    def test_missing_file(self, tmp_path):
        path = tmp_path / "missing.json"
        monitor = FileHealthMonitor(str(path), stale_timeout=30.0)
        result = monitor.health_check()
        assert result.status == HealthStatus.UNHEALTHY
        assert "not found" in result.message

    def test_read_status_parses_json(self, tmp_path):
        path = tmp_path / "heartbeat.json"
        path.write_text(json.dumps({"pid": 123, "status": "healthy"}))
        monitor = FileHealthMonitor(str(path))
        data = monitor.read_status()
        assert data == {"pid": 123, "status": "healthy"}

    def test_read_status_missing_file(self, tmp_path):
        path = tmp_path / "missing.json"
        monitor = FileHealthMonitor(str(path))
        assert monitor.read_status() is None

    def test_read_status_invalid_json(self, tmp_path):
        path = tmp_path / "heartbeat.json"
        path.write_text("not json")
        monitor = FileHealthMonitor(str(path))
        assert monitor.read_status() is None
