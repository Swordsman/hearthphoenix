"""Versioned snapshot management with ``.safe`` promotion."""

import json
import logging
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class SnapshotManager:
    """Manage timestamped snapshots of a source directory or file.

    Args:
        snapshot_dir: Directory where snapshots are stored.
        max_snapshots: Maximum number of automatic snapshots to retain.
    """

    SAFE_NAME = ".safe"
    META_NAME = "metadata.json"

    def __init__(self, snapshot_dir: str, max_snapshots: int = 10):
        self.snapshot_dir = Path(snapshot_dir)
        self.max_snapshots = max(max_snapshots, 1)
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)

    def snapshot(
        self,
        source_path: str,
        label: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Create a timestamped snapshot of *source_path*.

        Returns:
            The snapshot ID (ISO timestamp string).
        """
        source = Path(source_path)
        if not source.exists():
            raise FileNotFoundError(f"Source path does not exist: {source}")

        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        snapshot_id = f"{ts}_{label or 'auto'}"
        dest = self.snapshot_dir / snapshot_id
        dest.mkdir(parents=True, exist_ok=True)

        if source.is_dir():
            shutil.copytree(source, dest / source.name, dirs_exist_ok=True)
        else:
            shutil.copy2(source, dest / source.name)

        meta = {
            "snapshot_id": snapshot_id,
            "timestamp": ts,
            "label": label,
            "source": str(source.resolve()),
            "extra": metadata or {},
        }
        (dest / self.META_NAME).write_text(json.dumps(meta, indent=2))

        if label == "safe":
            self.promote_to_safe(snapshot_id)

        self.prune_old_snapshots()
        logger.info("Snapshot created: %s", snapshot_id)
        return snapshot_id

    def list_snapshots(self) -> List[Dict[str, Any]]:
        """Return metadata dicts for all stored snapshots, newest first."""
        snapshots: List[Dict[str, Any]] = []
        for entry in sorted(self.snapshot_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
            if not entry.is_dir():
                continue
            meta_path = entry / self.META_NAME
            if meta_path.exists():
                try:
                    data = json.loads(meta_path.read_text())
                    data["_path"] = str(entry)
                    snapshots.append(data)
                except json.JSONDecodeError:
                    continue
        return snapshots

    def restore(self, snapshot_id: str, target_path: str) -> Path:
        """Restore *snapshot_id* to *target_path*.

        Returns:
            The path that was written.
        """
        src = self.snapshot_dir / snapshot_id
        if not src.exists():
            raise FileNotFoundError(f"Snapshot not found: {snapshot_id}")

        target = Path(target_path)
        target.parent.mkdir(parents=True, exist_ok=True)

        # Determine what was snapshotted
        children = [c for c in src.iterdir() if c.name != self.META_NAME]
        if len(children) == 1:
            src_item = children[0]
        else:
            src_item = src

        if src_item.is_dir():
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(src_item, target)
        else:
            shutil.copy2(src_item, target)

        logger.info("Restored snapshot %s -> %s", snapshot_id, target)
        return target

    def promote_to_safe(self, snapshot_id: str) -> None:
        """Copy *snapshot_id* into the designated ``.safe`` slot."""
        src = self.snapshot_dir / snapshot_id
        if not src.exists():
            raise FileNotFoundError(f"Snapshot not found: {snapshot_id}")
        safe = self.snapshot_dir / self.SAFE_NAME
        if safe.exists():
            shutil.rmtree(safe)
        shutil.copytree(src, safe)
        logger.info("Promoted %s to .safe", snapshot_id)

    def get_safe_snapshot(self) -> Optional[Path]:
        """Return the path to the ``.safe`` snapshot, or ``None``."""
        safe = self.snapshot_dir / self.SAFE_NAME
        return safe if safe.exists() else None

    def prune_old_snapshots(self) -> None:
        """Delete oldest snapshots until only *max_snapshots* remain.

        The ``.safe`` snapshot is never deleted.
        """
        entries = [
            e
            for e in self.snapshot_dir.iterdir()
            if e.is_dir() and e.name != self.SAFE_NAME and (e / self.META_NAME).exists()
        ]
        entries.sort(key=lambda p: p.stat().st_mtime)
        while len(entries) > self.max_snapshots:
            oldest = entries.pop(0)
            shutil.rmtree(oldest)
            logger.debug("Pruned old snapshot: %s", oldest.name)
