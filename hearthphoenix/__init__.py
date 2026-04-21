"""HearthPhoenix — Self-healing service framework."""

from .core import HearthPhoenixService
from .snapshot import SnapshotManager
from .health import HealthMonitor, CrashLoopDetector
from .updater import SelfUpdater

__all__ = [
    "HearthPhoenixService",
    "SnapshotManager",
    "HealthMonitor",
    "CrashLoopDetector",
    "SelfUpdater",
]

__version__ = "0.1.0"
