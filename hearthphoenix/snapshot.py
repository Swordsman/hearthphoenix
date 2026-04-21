"""Versioned snapshot management for self-healing services.

Extracted pattern: always keep a known-good `.safe` backup plus an
arbitrary number of timestamped versioned snapshots.
"""

from __future__ import annotations

import json
import logging
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class SnapshotInfo:
    """Metadata describing a single snapshot."""

    timestamp: str
    label: str | None
    source_path: Path
    snapshot_path: Path
    size: int
    created_at: float
    metadata: dict = field(default_factory=dict)

    @property
    def is_safe(self) -> bool:
        """True when this snapshot is the promoted safe version."""
        return self.metadata.get("safe", False)


class SnapshotManager:
    """Manages timestamped snapshots and a designated *safe* version.

    Pattern extracted from ``bridge_supervisor.ps1`` and the
    ``/backup`` endpoint in ``claude_bridge_server.py``:

    1. Every update attempt begins by snapshotting the current code.
    2. A ``.safe`` copy is the last *known-working* version.
    3. Arbitrary timestamped backups allow forensic inspection.
    """

    SAFE_NAME = "safe"
    META_NAME = "snapshots.json"

    def __init__(self, snapshot_dir: str | Path, max_snapshots: int = 10) -> None:
        self.snapshot_dir = Path(snapshot_dir).expanduser().resolve()
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        self.max_snapshots = max_snapshots
        self._meta_path = self.snapshot_dir / self.META_NAME
        self._meta: dict[str, dict] = self._load_meta()

    def create_snapshot(
        self,
        source: str | Path,
        label: str | None = None,
        extra_metadata: dict | None = None,
    ) -> SnapshotInfo:
        """Copy *source* into the snapshot directory with a timestamp.

        Args:
            source: File or directory to snapshot.
            label: Optional human-readable label (e.g. "pre-v2.4-update").
            extra_metadata: Any additional JSON-serialisable metadata.

        Returns:
            A :class:`SnapshotInfo` describing the created snapshot.
        """
        source_path = Path(source).expanduser().resolve()
        if not source_path.exists():
            raise FileNotFoundError(f"Cannot snapshot missing path: {source_path}")

        timestamp = time.strftime("%Y%m%d-%H%M%S")
        name = f"{source_path.name}.{timestamp}"
        dest = self.snapshot_dir / name

        if source_path.is_dir():
            shutil.copytree(source_path, dest)
        else:
            shutil.copy2(source_path, dest)

        info = SnapshotInfo(
            timestamp=timestamp,
            label=label,
            source_path=source_path,
            snapshot_path=dest,
            size=dest.stat().st_size if dest.is_file() else self._dir_size(dest),
            created_at=time.time(),
            metadata={**(extra_metadata or {}), "label": label},
        )

        self._meta[dest.name] = {
            "timestamp": info.timestamp,
            "label": info.label,
            "source": str(info.source_path),
            "size": info.size,
            "created_at": info.created_at,
            **info.metadata,
        }
        self._write_meta()
        self._prune_old()

        logger.info("Snapshot created: %s -> %s", source_path, dest)
        return info

    def promote_to_safe(self, snapshot_name: str | Path) -> Path:
        """Copy an existing snapshot over the ``safe`` slot.

        This is the *manual* equivalent of the supervisor deciding a
        version is stable enough to become the fallback target.
        """
        snap = self.snapshot_dir / Path(snapshot_name).name
        if not snap.exists():
            raise FileNotFoundError(f"Snapshot not found: {snap}")

        safe = self.snapshot_dir / self.SAFE_NAME
        if safe.exists():
            if safe.is_dir():
                shutil.rmtree(safe)
            else:
                safe.unlink()

        if snap.is_dir():
            shutil.copytree(snap, safe)
        else:
            shutil.copy2(snap, safe)

        key = snap.name
        if key in self._meta:
            self._meta[key]["safe"] = True
            self._write_meta()

        logger.info("Promoted %s to safe slot: %s", snap.name, safe)
        return safe

    def restore_snapshot(self, snapshot_name: str | Path, destination: str | Path) -> Path:
        """Restore a snapshot to *destination*.

        This is used by the rollback mechanism when a health check fails.
        """
        snap = self.snapshot_dir / Path(snapshot_name).name
        if not snap.exists():
            raise FileNotFoundError(f"Snapshot not found: {snap}")

        dest = Path(destination).expanduser().resolve()
        if dest.exists():
            if dest.is_dir():
                shutil.rmtree(dest)
            else:
                dest.unlink()

        if snap.is_dir():
            shutil.copytree(snap, dest)
        else:
            shutil.copy2(snap, dest)

        logger.info("Restored %s -> %s", snap, dest)
        return dest

    def get_safe_version(self) -> Path | None:
        """Return the path to the known-good safe backup, if any."""
        safe = self.snapshot_dir / self.SAFE_NAME
        return safe if safe.exists() else None

    def list_snapshots(self) -> list[SnapshotInfo]:
        """Return all snapshots ordered newest-first."""
        infos: list[SnapshotInfo] = []
        for entry in self.snapshot_dir.iterdir():
            if entry.name == self.META_NAME or entry.name == self.SAFE_NAME:
                continue
            meta = self._meta.get(entry.name, {})
            infos.append(
                SnapshotInfo(
                    timestamp=meta.get("timestamp", entry.name.split(".")[-1]),
                    label=meta.get("label"),
                    source_path=Path(meta.get("source", "")),
                    snapshot_path=entry,
                    size=meta.get("size", entry.stat().st_size),
                    created_at=meta.get("created_at", entry.stat().st_mtime),
                    metadata=meta,
                )
            )
        infos.sort(key=lambda i: i.created_at, reverse=True)
        return infos

    def _load_meta(self) -> dict[str, dict]:
        if self._meta_path.exists():
            try:
                with self._meta_path.open("r", encoding="utf-8") as fh:
                    return json.load(fh)
            except (json.JSONDecodeError, OSError):
                logger.warning("Corrupt snapshot metadata; starting fresh.")
        return {}

    def _write_meta(self) -> None:
        with self._meta_path.open("w", encoding="utf-8") as fh:
            json.dump(self._meta, fh, indent=2, default=str)

    def _prune_old(self) -> None:
        """Keep only the most recent *max_snapshots* timestamped copies."""
        snaps = [
            p
            for p in self.snapshot_dir.iterdir()
            if p.name not in (self.META_NAME, self.SAFE_NAME)
        ]
        snaps.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for old in snaps[self.max_snapshots :]:
            if old.is_dir():
                shutil.rmtree(old)
            else:
                old.unlink()
            self._meta.pop(old.name, None)
            logger.debug("Pruned old snapshot: %s", old.name)
        if len(snaps) > self.max_snapshots:
            self._write_meta()

    @staticmethod
    def _dir_size(path: Path) -> int:
        total = 0
        for f in path.rglob("*"):
            if f.is_file():
                total += f.stat().st_size
        return total
