"""Tests for logging configuration."""

from __future__ import annotations

import json
import logging
import os

import pytest

from hearthphoenix.logging_config import JSONFormatter, auto_configure, configure_logging


def test_json_formatter():
    formatter = JSONFormatter()
    record = logging.LogRecord(
        name="test", level=logging.INFO, pathname="", lineno=0,
        msg="hello", args=(), exc_info=None,
    )
    line = formatter.format(record)
    data = json.loads(line)
    assert data["level"] == "INFO"
    assert data["logger"] == "test"
    assert data["message"] == "hello"
    assert "timestamp" in data


def test_json_formatter_with_extra():
    formatter = JSONFormatter()
    record = logging.LogRecord(
        name="test", level=logging.WARNING, pathname="", lineno=0,
        msg="alert", args=(), exc_info=None,
    )
    record.worker_id = "w-123"
    line = formatter.format(record)
    data = json.loads(line)
    assert data["context"]["worker_id"] == "w-123"


def test_configure_logging_text():
    configure_logging(json_format=False, level="DEBUG")
    root = logging.getLogger("hearthphoenix")
    assert root.level == logging.DEBUG
    assert len(root.handlers) >= 1


def test_configure_logging_json():
    configure_logging(json_format=True, level="ERROR")
    root = logging.getLogger("hearthphoenix")
    assert root.level == logging.ERROR
    handler = root.handlers[0]
    assert isinstance(handler.formatter, JSONFormatter)


def test_auto_configure_from_env(monkeypatch):
    monkeypatch.setenv("HEARTH_PHOENIX_LOG_FORMAT", "json")
    monkeypatch.setenv("HEARTH_PHOENIX_LOG_LEVEL", "WARNING")
    auto_configure()
    logger = logging.getLogger("hearthphoenix")
    assert logger.level == logging.WARNING
