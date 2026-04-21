"""Self-update / rollback logic.

Extracted from ``bridge_update.py`` (in-place text replacement) and
``bridge_supervisor.ps1`` (crash-loop fallback to safe version).

This module provides a safer, file-based abstraction that does **not**
assume the service is a single Python script; it works with any
file or directory the service runs from.
"""

from __future__ import annotations

import json
import logging
import shutil
import time
from pathlib import Path
from typing import Callable

from .snapshot import SnapshotManager
from .health import HealthMonitor, HealthResult, HealthStatus

logger = logging.getLogger(__name__)


class SelfUpdater:
    """Orchestrates hot-reload with automatic rollback on failure.

    The high-level flow (extracted from the bridge supervisor pattern):

    1. **Snapshot** the current running code.
    2. **Validate** the new code (syntax checks, etc.).
    3. **Apply** the new code over the current path.
    4. **Health-check** after restart.
    5. **Rollback** to the pre-update snapshot if health check fails.
    """

    def __init__(
        self,
        snapshot_manager: SnapshotManager,
        health_monitor: HealthMonitor | None = None,
        validate_fn: Callable[[Path], bool] | None = None,
    ) -> None:
        self.snapshots = snapshot_manager
        self.health = health_monitor
        self.validate_fn = validate_fn
        self._last_update_meta: dict | None = None

    def update(
        self,
        new_code_path: str | Path,
        current_code_path: str | Path,
        *,
        label: str | None = None,
        wait_for_healthy_secs: float = 10.0,
        on_rollback: Callable[[], None] | None = None,
    ) -> dict:
        """Attempt to update *current_code_path* with *new_code_path*.

        Args:
            new_code_path: The replacement code (file or directory).
            current_code_path: The path currently in use by the service.
            label: Optional label for the pre-update snapshot.
            wait_for_healthy_secs: How long to wait for the health
                monitor to report healthy after the swap.
            on_rollback: Optional callback invoked if rollback occurs.

        Returns:
            A dict describing the outcome::

                {
                    "success": bool,
                    "snapshot": str,          # name of pre-update snapshot
                    "rolled_back": bool,
                    "message": str,
                }
        """
        new_code = Path(new_code_path).expanduser().resolve()
        current = Path(current_code_path).expanduser().resolve()

        if not new_code.exists():
            raise FileNotFoundError(f"New code not found: {new_code}")
        if not current.exists():
            raise FileNotFoundError(f"Current code not found: {current}")

        if self.validate_fn and not self.validate_fn(new_code):
            return {
                "success": False,
                "snapshot": None,
                "rolled_back": False,
                "message": "Validation failed for new code",
            }

        pre_snapshot = self.snapshots.create_snapshot(
            current, label=label or f"pre-update-{time.strftime('%Y%m%d-%H%M%S')}"
        )
        logger.info("Pre-update snapshot created: %s", pre_snapshot.snapshot_path.name)

        try:
            self._atomic_swap(new_code, current)
        except OSError as exc:
            logger.error("Swap failed: %s", exc)
            self._rollback(current, pre_snapshot.snapshot_path)
            if on_rollback:
                on_rollback()
            return {
                "success": False,
                "snapshot": pre_snapshot.snapshot_path.name,
                "rolled_back": True,
                "message": f"Swap failed: {exc}",
            }

        logger.info("Swapped in new code from %s -> %s", new_code, current)

        healthy = self._await_healthy(wait_for_healthy_secs)
        if not healthy:
            logger.error("Health check failed after update; rolling back")
            self._rollback(current, pre_snapshot.snapshot_path)
            if on_rollback:
                on_rollback()
            return {
                "success": False,
                "snapshot": pre_snapshot.snapshot_path.name,
                "rolled_back": True,
                "message": "Update applied but health check failed; rolled back",
            }

        self.snapshots.promote_to_safe(pre_snapshot.snapshot_path.name)
        self._last_update_meta = {
            "snapshot": pre_snapshot.snapshot_path.name,
            "timestamp": time.time(),
            "success": True,
        }

        logger.info("Update succeeded; safe version promoted")
        return {
            "success": True,
            "snapshot": pre_snapshot.snapshot_path.name,
            "rolled_back": False,
            "message": "Update applied and health check passed",
        }

    def rollback(self, current_code_path: str | Path) -> dict:
        """Manually roll back to the most recent safe version."""
        safe = self.snapshots.get_safe_version()
        if safe is None:
            return {
                "success": False,
                "message": "No safe version available for rollback",
            }

        current = Path(current_code_path).expanduser().resolve()
        self._rollback(current, safe)
        return {
            "success": True,
            "message": f"Rolled back to safe version: {safe.name}",
        }

    @staticmethod
    def _atomic_swap(source: Path, target: Path) -> None:
        """Replace *target* with *source* as atomically as possible."""
        if source.is_dir():
            if target.exists():
                backup = target.with_suffix(target.suffix + ".hp-tmp")
                if backup.exists():
                    shutil.rmtree(backup)
                target.rename(backup)
                shutil.copytree(source, target)
                shutil.rmtree(backup)
            else:
                shutil.copytree(source, target)
        else:
            tmp = target.with_suffix(target.suffix + ".hp-tmp")
            shutil.copy2(source, tmp)
            tmp.replace(target)

    def _rollback(self, current: Path, snapshot: Path) -> None:
        """Restore *snapshot* over *current*."""
        logger.warning("Rolling back %s -> %s", current, snapshot)
        self.snapshots.restore_snapshot(snapshot.name, current)

    def _await_healthy(self, max_seconds: float) -> bool:
        """Poll health monitor until healthy or timeout."""
        if self.health is None:
            return True

        deadline = time.time() + max_seconds
        while time.time() < deadline:
            if self.health.is_healthy():
                return True
            time.sleep(0.5)
        return False


def python_syntax_validator(path: Path) -> bool:
    """Validate that all ``.py`` files under *path* parse as valid Python."""
    import ast

    files = list(path.rglob("*.py")) if path.is_dir() else [path]
    for f in files:
        try:
            source = f.read_text(encoding="utf-8")
            ast.parse(source)
        except SyntaxError as exc:
            logger.error("Syntax error in %s: %s", f, exc)
            return False
        except OSError as exc:
            logger.error("Cannot read %s: %s", f, exc)
            return False
    return True


def json_schema_validator(path: Path, schema: dict) -> bool:
    """Validate a JSON file against a simple dict schema (keys required)."""
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return False
    for key in schema:
        if key not in data:
            return False
    return True
