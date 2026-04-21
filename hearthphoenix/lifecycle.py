"""WorkerLifecycle — spawn, kill, await health, rollback and restart."""

from __future__ import annotations

import logging
import os
import shutil
import signal
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from .contracts import Contract, precondition
from .health import HealthResult, HealthStatus

logger = logging.getLogger(__name__)


class WorkerLifecycle(Contract):
    """Manages the lifecycle of a worker subprocess."""

    def spawn(self, cmd: list[str], config: dict[str, str]) -> subprocess.Popen:
        """Spawn a worker subprocess with the given config as environment variables."""
        env = os.environ.copy()
        env.update(config)
        logger.info("Spawning worker: %s", " ".join(cmd))
        proc = subprocess.Popen(
            cmd,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return proc

    @precondition(lambda self, proc, graceful_timeout=5.0: proc.poll() is None)
    def kill(self, proc: subprocess.Popen, graceful_timeout: float = 5.0) -> bool:
        """Kill a worker process.

        Returns True if the process exited gracefully, False if SIGKILL was required.
        """
        logger.info("Sending SIGTERM to worker PID %s", proc.pid)
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=graceful_timeout)
            return True
        except subprocess.TimeoutExpired:
            logger.warning(
                "Worker PID %s did not exit gracefully; sending SIGKILL", proc.pid
            )
            proc.kill()
            proc.wait()
            return False

    def await_healthy(
        self,
        health_check_fn: Callable[[], HealthResult],
        timeout: float = 10.0,
        retries: int = 5,
    ) -> HealthResult:
        """Poll a health check function until healthy or exhausted."""
        interval = timeout / max(retries, 1)
        for attempt in range(retries):
            try:
                result = health_check_fn()
                if result.status == HealthStatus.HEALTHY:
                    logger.info("Health check passed on attempt %d", attempt + 1)
                    return result
            except Exception as exc:
                logger.debug("Health check attempt %d raised: %s", attempt + 1, exc)
            time.sleep(interval)
        return HealthResult(
            status=HealthStatus.UNHEALTHY,
            message=f"Health check failed after {retries} retries over {timeout}s",
        )

    def rollback_and_restart(
        self,
        safe_path: Path,
        target_path: Path,
        cmd: list[str],
        config: dict[str, str],
    ) -> subprocess.Popen:
        """Restore safe version to target_path and spawn a new worker."""
        logger.info("Rolling back to safe version: %s -> %s", safe_path, target_path)
        if target_path.exists():
            if target_path.is_dir():
                shutil.rmtree(target_path)
            else:
                target_path.unlink()

        if safe_path.is_dir():
            shutil.copytree(safe_path, target_path)
        else:
            shutil.copy2(safe_path, target_path)

        return self.spawn(cmd, config)
