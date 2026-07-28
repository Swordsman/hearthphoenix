"""Tests for capability detection."""

from __future__ import annotations

from pathlib import Path

import pytest

from hearthphoenix.capabilities import (
    Capability,
    CapabilityReport,
    CapabilityScanner,
    GuaranteeLevel,
)


@pytest.fixture
def scanner():
    return CapabilityScanner()


def test_nothing_detected(tmp_path: Path, scanner: CapabilityScanner):
    script = tmp_path / "worker.py"
    script.write_text("import time\ntime.sleep(60)\n")
    report = scanner.scan_script(script)
    assert report.guarantee_level == GuaranteeLevel.BRUTE_FORCE
    assert Capability.SIGTERM_HANDLER not in report.detected
    assert Capability.HEALTH_CHECK not in report.detected
    assert Capability.WORKER_APP not in report.detected
    assert len(report.risks) > 0


def test_sigterm_handler(tmp_path: Path, scanner: CapabilityScanner):
    script = tmp_path / "worker.py"
    script.write_text(
        "import signal\n"
        "def handler(signum, frame):\n"
        "    pass\n"
        "signal.signal(signal.SIGTERM, handler)\n"
    )
    report = scanner.scan_script(script)
    assert Capability.SIGTERM_HANDLER in report.detected
    assert report.guarantee_level == GuaranteeLevel.GRACEFUL


def test_sigint_handler(tmp_path: Path, scanner: CapabilityScanner):
    script = tmp_path / "worker.py"
    script.write_text(
        "import signal\n"
        "def handler(signum, frame):\n"
        "    pass\n"
        "signal.signal(signal.SIGINT, handler)\n"
    )
    report = scanner.scan_script(script)
    assert Capability.SIGTERM_HANDLER in report.detected
    assert report.guarantee_level == GuaranteeLevel.GRACEFUL


def test_health_function(tmp_path: Path, scanner: CapabilityScanner):
    script = tmp_path / "worker.py"
    script.write_text(
        "def health():\n"
        "    return {'status': 'ok'}\n"
    )
    report = scanner.scan_script(script)
    assert Capability.HEALTH_CHECK in report.detected
    assert report.guarantee_level == GuaranteeLevel.HEALTH_VERIFIED


def test_fastapi_health_route(tmp_path: Path, scanner: CapabilityScanner):
    script = tmp_path / "worker.py"
    script.write_text(
        "from fastapi import FastAPI\n"
        "app = FastAPI()\n"
        "@app.get('/health')\n"
        "def health():\n"
        "    return {'status': 'ok'}\n"
    )
    report = scanner.scan_script(script)
    assert Capability.HEALTH_CHECK in report.detected


def test_state_serialization(tmp_path: Path, scanner: CapabilityScanner):
    script = tmp_path / "worker.py"
    script.write_text(
        "def serialize_state():\n"
        "    return {}\n"
        "def deserialize_state(data):\n"
        "    pass\n"
    )
    report = scanner.scan_script(script)
    assert Capability.STATE_SERIALIZATION in report.detected
    assert report.guarantee_level == GuaranteeLevel.STATE_PRESERVING


def test_worker_app_import(tmp_path: Path, scanner: CapabilityScanner):
    script = tmp_path / "worker.py"
    script.write_text(
        "from hearthphoenix.worker import WorkerApp\n"
        "class MyApp(WorkerApp):\n"
        "    pass\n"
    )
    report = scanner.scan_script(script)
    assert Capability.WORKER_APP in report.detected
    assert report.guarantee_level == GuaranteeLevel.FULL_COOPERATION


def test_known_transport_env(tmp_path: Path, scanner: CapabilityScanner):
    script = tmp_path / "worker.py"
    script.write_text(
        "import os\n"
        "transport = os.environ.get('HEARTH_PHOENIX_TRANSPORT', 'rest')\n"
    )
    report = scanner.scan_script(script)
    assert Capability.KNOWN_TRANSPORT in report.detected


def test_scan_process_minimal(scanner: CapabilityScanner):
    import subprocess

    proc = subprocess.Popen(["sleep", "1"])
    try:
        report = scanner.scan_process(proc)
        assert report.guarantee_level == GuaranteeLevel.BRUTE_FORCE
        assert any("Runtime" in r for r in report.risks)
    finally:
        proc.kill()
        proc.wait()
