"""Tests for CliTransport."""

from __future__ import annotations

import pytest

from hearthphoenix.health import HealthStatus
from hearthphoenix.transports import CliTransport


def test_configure():
    t = CliTransport(health_cmd=["echo", "ok"])
    cfg = t.configure()
    assert cfg["HEARTH_PHOENIX_TRANSPORT"] == "cli"
    assert cfg["HEARTH_PHOENIX_CLI_HEALTH_CMD"] == "echo ok"


def test_configure_no_cmd():
    t = CliTransport()
    cfg = t.configure()
    assert cfg["HEARTH_PHOENIX_TRANSPORT"] == "cli"
    assert cfg["HEARTH_PHOENIX_CLI_HEALTH_CMD"] == ""


def test_health_check_success():
    t = CliTransport(health_cmd=["echo", "healthy"])
    result = t.health_check(timeout=2.0)
    assert result.status == HealthStatus.HEALTHY
    assert result.message == "healthy"


def test_health_check_failure():
    t = CliTransport(health_cmd=["false"])
    result = t.health_check(timeout=2.0)
    assert result.status == HealthStatus.UNHEALTHY


def test_health_check_no_cmd():
    t = CliTransport()
    result = t.health_check(timeout=2.0)
    assert result.status == HealthStatus.UNHEALTHY
    assert "No health command" in result.message


def test_is_connected():
    t = CliTransport()
    assert t.is_connected() is True
