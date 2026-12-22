"""Integration tests for the Phase 2 contract/guarantee system.

Tests that a real supervisor + WorkerContract worker correctly:
- Runs contract verification on start
- Shows per-operation guarantees in status()
- Caches verified contracts
- Downgrades unverified contracts
- Re-verifies on hotswap
- Is backward compatible with non-WorkerContract workers
"""

from __future__ import annotations

import json
import os
import sys
import textwrap
import time
from pathlib import Path

import pytest

from hearthphoenix.health import HealthResult, HealthStatus
from hearthphoenix.lifecycle import WorkerLifecycle
from hearthphoenix.snapshot import SnapshotManager
from hearthphoenix.supervisor import Supervisor
from hearthphoenix.transports import FileTransport


# ---------------------------------------------------------------------------
# Ensure spawned subprocesses can import the hearthphoenix package.
# ---------------------------------------------------------------------------

_PROJECT_ROOT = str(Path(__file__).resolve().parent.parent.parent)

# Set PYTHONPATH for this test process so that ALL subprocesses
# (worker processes AND ContractVerifier verification subprocesses)
# can import hearthphoenix.
_existing_pythonpath = os.environ.get("PYTHONPATH", "")
os.environ["PYTHONPATH"] = (
    f"{_PROJECT_ROOT}:{_existing_pythonpath}"
    if _existing_pythonpath
    else _PROJECT_ROOT
)


class _FileTransportWithPythonPath(FileTransport):
    """FileTransport that also sets PYTHONPATH for the worker subprocess."""

    def configure(self) -> dict[str, str]:
        cfg = super().configure()
        existing = os.environ.get("PYTHONPATH", "")
        cfg["PYTHONPATH"] = (
            f"{_PROJECT_ROOT}:{existing}" if existing else _PROJECT_ROOT
        )
        return cfg


# ---------------------------------------------------------------------------
# Helpers — build WorkerContract worker scripts that also pump heartbeats
# ---------------------------------------------------------------------------


def _write_contract_worker(
    path: Path,
    heartbeat: Path,
    *,
    contract_methods: list[tuple[str, str, str]] | None = None,
    extra_class_body: str = "",
) -> None:
    """Write a WorkerContract worker that writes heartbeats while running.

    *contract_methods* is a list of ``(op_name, method_name, body)`` tuples.
    """
    if contract_methods is None:
        contract_methods = [
            ("STOP", "stop", "return True"),
            ("HEALTH_CHECK", "health", "return 'ok'"),
        ]

    # Build decorator lines with 12-space indentation so that after
    # textwrap.dedent strips the common 8-space prefix, they end up
    # at 4 spaces (correct for class body). Method bodies use 16→8.
    decorator_block = ""
    for op_name, method_name, body in contract_methods:
        decorator_block += f"            @contract(Operation.{op_name})\n"
        decorator_block += f"            def {method_name}(self):\n"
        for body_line in body.splitlines():
            decorator_block += f"                {body_line}\n"
        if not body.strip():
            decorator_block += "                pass\n"
        decorator_block += "\n"

    script = textwrap.dedent(f"""\
        import json
        import os
        import signal
        import sys
        import time

        from hearthphoenix.contracts import WorkerContract, contract, Operation


        class HPTestWorker(WorkerContract):
{decorator_block}{extra_class_body}

        def _on_term(signum, frame):
            sys.exit(0)


        if __name__ == "__main__":
            signal.signal(signal.SIGTERM, _on_term)

            hb_path = os.environ.get(
                "HEARTH_PHOENIX_HEARTBEAT_PATH", {str(heartbeat)!r}
            )

            while True:
                try:
                    with open(hb_path, "w") as f:
                        json.dump({{"status": "ok"}}, f)
                except OSError:
                    pass
                time.sleep(0.05)
    """)
    path.write_text(script, encoding="utf-8")


def _make_supervisor(
    worker_path: Path,
    heartbeat: Path,
    snap_dir: Path,
    *,
    worker_cmd: list[str] | None = None,
) -> Supervisor:
    """Create a Supervisor with FileTransport for integration testing."""
    if worker_cmd is None:
        worker_cmd = [sys.executable, str(worker_path)]
    return Supervisor(
        transport=_FileTransportWithPythonPath(heartbeat_path=str(heartbeat)),
        snapshot_manager=SnapshotManager(snap_dir),
        lifecycle=WorkerLifecycle(),
        worker_cmd=worker_cmd,
        worker_path=worker_path,
    )


# ---------------------------------------------------------------------------
# Test 1 — contract verification on start
# ---------------------------------------------------------------------------


def test_contract_verification_on_start(tmp_path: Path) -> None:
    """Start a supervisor with a WorkerContract worker.

    Assert that status() includes per_operation_guarantees with at least
    one GUARANTEED value, and the cache file is created.
    """
    worker_path = tmp_path / "worker.py"
    heartbeat = tmp_path / "hb.json"
    snap_dir = tmp_path / "snapshots"

    _write_contract_worker(
        worker_path,
        heartbeat,
        contract_methods=[
            ("STOP", "stop", "return True"),
            ("HEALTH_CHECK", "health", "return 'ok'"),
        ],
    )

    sup = _make_supervisor(worker_path, heartbeat, snap_dir)
    sup.start()
    time.sleep(0.5)

    try:
        st = sup.status()
        assert st["state"] == "running"

        # Per-operation guarantees should be present
        assert "per_operation_guarantees" in st
        guarantees = st["per_operation_guarantees"]

        # At least one declared+verified operation should be GUARANTEED
        guaranteed_ops = [op for op, level in guarantees.items() if level == "GUARANTEED"]
        assert len(guaranteed_ops) >= 1, f"No GUARANTEED ops in {guarantees}"

        # stop is declared and should verify
        assert guarantees["stop"] == "GUARANTEED", f"stop guarantee: {guarantees}"

        # Verification status should show verified contracts
        assert st["contracts_verified"] >= 1

        # Cache file should exist
        vreport = sup._verification_report
        assert vreport is not None, "No verification report stored"
        cache_path = (
            Path.home()
            / ".hearthphoenix"
            / vreport.worker_hash
            / "verified_contracts.json"
        )
        assert cache_path.is_file(), f"Cache file missing: {cache_path}"
    finally:
        sup.stop()


# ---------------------------------------------------------------------------
# Test 2 — unverified contract is BEST_EFFORT
# ---------------------------------------------------------------------------


def test_unverified_contract_is_best_effort(tmp_path: Path) -> None:
    """Worker declares a contract that raises on verification.

    The failing operation should show BEST_EFFORT (not GUARANTEED,
    not NOT_SUPPORTED — the downgrade engine may further reduce to
    NOT_SUPPORTED only for specific error patterns like health_500).
    """
    worker_path = tmp_path / "worker.py"
    heartbeat = tmp_path / "hb.json"
    snap_dir = tmp_path / "snapshots"

    # health() raises — verification will fail, but WITHOUT "500" in the error
    # so it stays at BEST_EFFORT (not downgraded to NOT_SUPPORTED)
    _write_contract_worker(
        worker_path,
        heartbeat,
        contract_methods=[
            ("STOP", "stop", "return True"),
            ("HEALTH_CHECK", "health", 'raise RuntimeError("generic failure")'),
        ],
    )

    sup = _make_supervisor(worker_path, heartbeat, snap_dir)
    sup.start()
    time.sleep(0.5)

    try:
        st = sup.status()
        guarantees = st["per_operation_guarantees"]

        # stop should be GUARANTEED (it returns True, verifies OK)
        assert guarantees["stop"] == "GUARANTEED", f"stop: {guarantees}"

        # health_check raised → unverified → BEST_EFFORT
        # (not GUARANTEED, and not NOT_SUPPORTED because no 500 pattern)
        assert guarantees["health_check"] == "BEST_EFFORT", (
            f"Expected BEST_EFFORT for failed health_check, got {guarantees}"
        )

        # Should not be all_verified
        assert st["verification_status"] == "partial"
        assert st["contracts_unverified"] >= 1
    finally:
        sup.stop()


# ---------------------------------------------------------------------------
# Test 3 — undeclared operations are UNKNOWN
# ---------------------------------------------------------------------------


def test_undeclared_operation_is_unknown(tmp_path: Path) -> None:
    """Worker declares only some operations. Undeclared ops are UNKNOWN."""
    worker_path = tmp_path / "worker.py"
    heartbeat = tmp_path / "hb.json"
    snap_dir = tmp_path / "snapshots"

    # Only declare STOP — everything else is undeclared
    _write_contract_worker(
        worker_path,
        heartbeat,
        contract_methods=[("STOP", "stop", "return True")],
    )

    sup = _make_supervisor(worker_path, heartbeat, snap_dir)
    sup.start()
    time.sleep(0.5)

    try:
        st = sup.status()
        guarantees = st["per_operation_guarantees"]

        # Declared + verified → GUARANTEED
        assert guarantees["stop"] == "GUARANTEED"

        # Undeclared operations → UNKNOWN by design (spec C3): UNKNOWN means
        # "not checked", the truth for an op neither declared nor tested
        assert guarantees["state_transfer"] == "UNKNOWN"
        assert guarantees["health_check"] == "UNKNOWN"
        assert guarantees["hotswap"] == "UNKNOWN"

        # start and rollback are always GUARANTEED
        assert guarantees["start"] == "GUARANTEED"
        assert guarantees["rollback"] == "GUARANTEED"
    finally:
        sup.stop()


# ---------------------------------------------------------------------------
# Test 4 — hotswap re-verifies contracts
# ---------------------------------------------------------------------------


def test_hotswap_reverifies_contracts(tmp_path: Path) -> None:
    """Hotswap from worker A to worker B — verification re-runs on new worker.

    The old worker's cache is preserved, and the new worker's cache is created.
    """
    worker_path = tmp_path / "worker.py"
    heartbeat = tmp_path / "hb.json"
    snap_dir = tmp_path / "snapshots"

    # Worker A — declares STOP and HEALTH_CHECK
    _write_contract_worker(
        worker_path,
        heartbeat,
        contract_methods=[
            ("STOP", "stop", "return True"),
            ("HEALTH_CHECK", "health", "return 'ok'"),
        ],
    )

    sup = _make_supervisor(worker_path, heartbeat, snap_dir)
    sup.start()
    time.sleep(0.5)

    # Record old worker hash
    old_report = sup._verification_report
    assert old_report is not None
    old_hash = old_report.worker_hash
    old_cache_path = (
        Path.home() / ".hearthphoenix" / old_hash / "verified_contracts.json"
    )
    assert old_cache_path.is_file(), f"Old cache missing: {old_cache_path}"

    # Worker B — declares STOP and STATE_TRANSFER (different set)
    v2_path = tmp_path / "worker_v2.py"
    _write_contract_worker(
        v2_path,
        heartbeat,
        contract_methods=[
            ("STOP", "stop", "return True"),
            ("STATE_TRANSFER", "serialize", "return None"),
        ],
    )

    result = sup.update(v2_path)
    assert result["success"] is True, f"Update failed: {result}"
    assert result["action"] == "commit"

    time.sleep(0.5)

    try:
        st = sup.status()
        guarantees = st["per_operation_guarantees"]

        # Worker B's contracts should be reflected
        assert guarantees["stop"] == "GUARANTEED"
        assert guarantees["state_transfer"] == "GUARANTEED"  # declared and verified

        # Worker B did NOT declare HEALTH_CHECK → UNKNOWN
        assert guarantees["health_check"] == "UNKNOWN"

        # New worker's cache should exist
        new_report = sup._verification_report
        assert new_report is not None
        assert new_report.worker_hash != old_hash, "Worker hash should change"
        new_cache_path = (
            Path.home()
            / ".hearthphoenix"
            / new_report.worker_hash
            / "verified_contracts.json"
        )
        assert new_cache_path.is_file(), f"New cache missing: {new_cache_path}"

        # Old cache should still exist (preserved)
        assert old_cache_path.is_file(), f"Old cache was deleted: {old_cache_path}"
    finally:
        sup.stop()


# ---------------------------------------------------------------------------
# Test 5 — runtime downgrade via verification failure
# ---------------------------------------------------------------------------


def test_runtime_downgrade(tmp_path: Path) -> None:
    """Worker's health_check raises a 500 error → downgraded to NOT_SUPPORTED.

    The downgrade persists in the returned status.
    """
    worker_path = tmp_path / "worker.py"
    heartbeat = tmp_path / "hb.json"
    snap_dir = tmp_path / "snapshots"

    # health() raises with "500" in the error → triggers health_500 downgrade
    _write_contract_worker(
        worker_path,
        heartbeat,
        contract_methods=[
            ("STOP", "stop", "return True"),
            (
                "HEALTH_CHECK",
                "health",
                'raise RuntimeError("500 Internal Server Error")',
            ),
        ],
    )

    sup = _make_supervisor(worker_path, heartbeat, snap_dir)
    sup.start()

    try:
        # Poll until the downgrade lands instead of a fixed sleep.
        deadline = time.monotonic() + 15.0
        while True:
            st = sup.status()
            guarantees = st["per_operation_guarantees"]
            if (
                guarantees.get("health_check") == "NOT_SUPPORTED"
                and guarantees.get("stop") == "GUARANTEED"
            ) or time.monotonic() > deadline:
                break
            time.sleep(0.05)

        # stop is verified → GUARANTEED
        assert guarantees["stop"] == "GUARANTEED"

        # health_check raised with "500" → downgrade engine fires →
        # health_500 → NOT_SUPPORTED
        assert guarantees["health_check"] == "NOT_SUPPORTED", (
            f"Expected NOT_SUPPORTED for 500 error, got {guarantees}"
        )

        # Downgrade persists — call status() again
        st2 = sup.status()
        assert st2["per_operation_guarantees"]["health_check"] == "NOT_SUPPORTED"
    finally:
        sup.stop()


# ---------------------------------------------------------------------------
# Test 6 — non-WorkerContract worker unaffected
# ---------------------------------------------------------------------------


def test_non_workercontract_worker_unaffected(tmp_path: Path) -> None:
    """Plain (non-WorkerContract) worker — supervisor starts normally,
    status() returns UNKNOWN for all ops, backward compatible."""
    worker_path = tmp_path / "worker.py"
    heartbeat = tmp_path / "hb.json"
    snap_dir = tmp_path / "snapshots"

    # Plain worker — no WorkerContract, no @contract decorators
    script = textwrap.dedent(f"""\
        import json
        import os
        import signal
        import sys
        import time

        def _on_term(signum, frame):
            sys.exit(0)


        if __name__ == "__main__":
            signal.signal(signal.SIGTERM, _on_term)

            hb_path = os.environ.get(
                "HEARTH_PHOENIX_HEARTBEAT_PATH", {str(heartbeat)!r}
            )

            while True:
                try:
                    with open(hb_path, "w") as f:
                        json.dump({{"status": "ok"}}, f)
                except OSError:
                    pass
                time.sleep(0.05)
    """)
    worker_path.write_text(script, encoding="utf-8")

    sup = _make_supervisor(worker_path, heartbeat, snap_dir)
    sup.start()
    time.sleep(0.5)

    try:
        st = sup.status()
        # Supervisor should be running normally
        assert st["state"] == "running"
        assert st["worker_status"] == "running"

        # Per-operation guarantees should exist but all UNKNOWN
        assert "per_operation_guarantees" in st
        guarantees = st["per_operation_guarantees"]
        for op in ("start", "stop", "restart", "health_check",
                    "hotswap", "rollback", "state_transfer"):
            assert guarantees[op] == "UNKNOWN", f"{op}: {guarantees[op]}"

        # Verification not run — no WorkerContract detected
        assert st["verification_status"] == "not_run"
        assert st["contracts_verified"] == 0
    finally:
        sup.stop()
