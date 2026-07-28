"""Tests for WorkerApp transport discovery and lifecycle."""

from __future__ import annotations

import os

import pytest

from hearthphoenix.worker.app import WorkerApp
from hearthphoenix.transports import (
    CliTransport,
    FileTransport,
    PipeTransport,
    RestTransport,
    SocketTransport,
)


def test_discover_rest(monkeypatch):
    monkeypatch.setenv("HEARTH_PHOENIX_TRANSPORT", "rest")
    monkeypatch.setenv("HEARTH_PHOENIX_REST_PORT", "9999")
    app = WorkerApp()
    transport = app._discover_transport()
    assert isinstance(transport, RestTransport)


def test_discover_socket(monkeypatch):
    monkeypatch.setenv("HEARTH_PHOENIX_TRANSPORT", "socket")
    monkeypatch.setenv("HEARTH_PHOENIX_SOCKET_PATH", "/tmp/test.sock")
    app = WorkerApp()
    transport = app._discover_transport()
    assert isinstance(transport, SocketTransport)


def test_discover_file(monkeypatch):
    monkeypatch.setenv("HEARTH_PHOENIX_TRANSPORT", "file")
    monkeypatch.setenv("HEARTH_PHOENIX_HEARTBEAT_PATH", "/tmp/hb.json")
    app = WorkerApp()
    transport = app._discover_transport()
    assert isinstance(transport, FileTransport)


def test_discover_pipe(monkeypatch):
    monkeypatch.setenv("HEARTH_PHOENIX_TRANSPORT", "pipe")
    app = WorkerApp()
    transport = app._discover_transport()
    assert isinstance(transport, PipeTransport)


def test_discover_cli(monkeypatch):
    monkeypatch.setenv("HEARTH_PHOENIX_TRANSPORT", "cli")
    app = WorkerApp()
    transport = app._discover_transport()
    assert isinstance(transport, CliTransport)


def test_discover_unknown_transport(monkeypatch):
    monkeypatch.setenv("HEARTH_PHOENIX_TRANSPORT", "unknown")
    app = WorkerApp()
    with pytest.raises(RuntimeError, match="Unknown transport type"):
        app._discover_transport()


def test_start_without_run_raises():
    app = WorkerApp()
    with pytest.raises(RuntimeError, match="No @run decorated function registered"):
        app.start()


def test_decorators_register_functions():
    app = WorkerApp()

    @app.health_check
    def health():
        return {"status": "ok"}

    @app.run
    def main():
        pass

    @app.shutdown
    def shutdown():
        pass

    assert app._health_fn is health
    assert app._run_fn is main
    assert app._shutdown_fn is shutdown
