"""Orchestrate update → verify → rollback cycles."""

import dataclasses
import logging
import time
from typing import Callable

from .health import HealthMonitor
from .snapshot import SnapshotManager

logger = logging.getLogger(__name__)


@dataclasses.dataclass(frozen=True)
class UpdateResult:
    success: bool
    rolled_back: bool
    message: str
    snapshot_id: str = ""


class Updater:
    """Coordinate an update attempt with automatic rollback.

    The typical flow is:

    1. Snapshot current state.
    2. Call ``apply_fn(new_code_path)`` to install new code.
    3. Wait for ``health_monitor`` to report healthy (up to *health_timeout*).
    4. If it never becomes healthy, call ``rollback_fn()`` to restore the
       previous known-good state.
    """

    def __init__(
        self,
        snapshot_manager: SnapshotManager,
        health_monitor: HealthMonitor,
    ):
        self.snapshot_manager = snapshot_manager
        self.health_monitor = health_monitor

    def attempt_update(
        self,
        source_path: str,
        apply_fn: Callable[[str], None],
        rollback_fn: Callable[[], None],
        health_timeout: float = 30.0,
        poll_interval: float = 1.0,
    ) -> UpdateResult:
        """Attempt an update and automatically roll back on health failure.

        Args:
            source_path: Path to the new code / artifact to snapshot before applying.
            apply_fn: Callable that receives *source_path* and performs the update.
            rollback_fn: Callable that restores the last known-good state.
            health_timeout: Maximum seconds to wait for health after applying.
            poll_interval: Seconds between health polls during the wait.

        Returns:
            ``UpdateResult`` describing the outcome.
        """
        snapshot_id = self.snapshot_manager.snapshot(source_path, label="pre-update")
        logger.info("Updater: pre-update snapshot = %s", snapshot_id)

        try:
            apply_fn(source_path)
        except Exception as exc:
            logger.exception("Updater: apply_fn failed: %s", exc)
            return UpdateResult(
                success=False,
                rolled_back=False,
                message=f"apply_fn failed: {exc}",
                snapshot_id=snapshot_id,
            )

        logger.info("Updater: waiting for health (timeout=%.1fs)", health_timeout)
        deadline = time.monotonic() + health_timeout
        while time.monotonic() < deadline:
            if self.health_monitor.healthy:
                logger.info("Updater: health check passed — update committed")
                return UpdateResult(
                    success=True,
                    rolled_back=False,
                    message="Update applied and health confirmed",
                    snapshot_id=snapshot_id,
                )
            time.sleep(poll_interval)

        logger.warning("Updater: health never recovered — rolling back")
        try:
            rollback_fn()
        except Exception as exc:
            logger.exception("Updater: rollback_fn failed: %s", exc)
            return UpdateResult(
                success=False,
                rolled_back=False,
                message=f"Rollback failed: {exc}",
                snapshot_id=snapshot_id,
            )

        # After rollback, wait briefly for health to come back
        post_deadline = time.monotonic() + health_timeout
        while time.monotonic() < post_deadline:
            if self.health_monitor.healthy:
                logger.info("Updater: rollback successful, health restored")
                return UpdateResult(
                    success=False,
                    rolled_back=True,
                    message="Update rolled back; health restored",
                    snapshot_id=snapshot_id,
                )
            time.sleep(poll_interval)

        return UpdateResult(
            success=False,
            rolled_back=True,
            message="Update rolled back but health did not recover",
            snapshot_id=snapshot_id,
        )
