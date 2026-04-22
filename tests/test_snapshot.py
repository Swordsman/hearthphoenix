"""Tests for SnapshotManager."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from hearthphoenix.snapshot import SnapshotManager


@pytest.fixture
def tmp_snapshots(tmp_path: Path):
    snap_dir = tmp_path / "snapshots"
    snap_dir.mkdir()
    return snap_dir


def test_snapshot_creates_backup(tmp_snapshots: Path):
    source_dir = tmp_snapshots.parent / "src"
    source_dir.mkdir()
    source = source_dir / "service.py"
    source.write_text("print('hello')")
    mgr = SnapshotManager(tmp_snapshots)
    snap = mgr.snapshot(source)
    assert snap.snapshot_path.exists()
    assert snap.snapshot_path.read_text() == "print('hello')"


def test_promote_safe(tmp_snapshots: Path):
    source_dir = tmp_snapshots.parent / "src"
    source_dir.mkdir()
    source = source_dir / "service.py"
    source.write_text("v1")
    mgr = SnapshotManager(tmp_snapshots)
    snap = mgr.snapshot(source)
    mgr.promote(snap)
    safe = mgr.get_safe_path()
    assert safe is not None
    assert safe.read_text() == "v1"


def test_restore(tmp_snapshots: Path):
    source_dir = tmp_snapshots.parent / "src"
    source_dir.mkdir()
    source = source_dir / "service.py"
    source.write_text("v1")
    mgr = SnapshotManager(tmp_snapshots)
    snap = mgr.snapshot(source)
    mgr.promote(snap)
    source.write_text("v2")
    mgr.restore(source)
    assert source.read_text() == "v1"


def test_prune_keeps_recent(tmp_snapshots: Path):
    source_dir = tmp_snapshots.parent / "src"
    source_dir.mkdir()
    source = source_dir / "service.py"
    source.write_text("x")
    mgr = SnapshotManager(tmp_snapshots, max_snapshots=3)
    for _ in range(5):
        time.sleep(0.01)
        mgr.snapshot(source)
    assert len(mgr.list_snapshots()) == 3


def test_list_snapshots_order(tmp_snapshots: Path):
    source_dir = tmp_snapshots.parent / "src"
    source_dir.mkdir()
    source = source_dir / "service.py"
    source.write_text("x")
    mgr = SnapshotManager(tmp_snapshots)
    snap1 = mgr.snapshot(source, label="first")
    time.sleep(0.05)
    snap2 = mgr.snapshot(source, label="second")
    snaps = mgr.list_snapshots()
    assert snaps[0].label == "second"
    assert snaps[1].label == "first"


def test_prune_does_not_remove_safe_target(tmp_snapshots: Path):
    source_dir = tmp_snapshots.parent / "src"
    source_dir.mkdir()
    source = source_dir / "service.py"
    source.write_text("v1")
    mgr = SnapshotManager(tmp_snapshots, max_snapshots=2)
    snap1 = mgr.snapshot(source)
    mgr.promote(snap1)
    # Create enough newer snapshots to exceed max_snapshots
    time.sleep(0.05)
    mgr.snapshot(source)
    time.sleep(0.05)
    mgr.snapshot(source)
    time.sleep(0.05)
    mgr.snapshot(source)
    safe = mgr.get_safe_path()
    assert safe is not None
    assert safe.exists()
    assert safe.read_text() == "v1"


# Gap 1.3: Concurrent snapshot + promote


def test_concurrent_snapshot_and_promote(tmp_snapshots: Path):
    source_dir = tmp_snapshots.parent / "src"
    source_dir.mkdir()
    source = source_dir / "service.py"
    source.write_text("x")
    mgr = SnapshotManager(tmp_snapshots, max_snapshots=20)

    errors = []
    snaps = []

    def worker():
        try:
            s = mgr.snapshot(source)
            snaps.append(s)
            mgr.promote(s)
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"Concurrent operations raised errors: {errors}"
    assert len(mgr.list_snapshots()) >= 1
    safe = mgr.get_safe_path()
    assert safe is not None


# Gap 1.12: Metadata corruption fallback


def test_metadata_corruption_rebuild(tmp_snapshots: Path):
    source_dir = tmp_snapshots.parent / "src"
    source_dir.mkdir()
    source = source_dir / "service.py"
    source.write_text("v1")
    mgr = SnapshotManager(tmp_snapshots)
    snap = mgr.snapshot(source)

    # Corrupt the metadata file
    meta_path = tmp_snapshots / "snapshots.json"
    meta_path.write_text("this is not json {{{")

    # Creating a new manager should rebuild metadata from filesystem
    mgr2 = SnapshotManager(tmp_snapshots)
    snaps = mgr2.list_snapshots()
    assert len(snaps) >= 1
    assert any(s.name == snap.name for s in snaps)


def test_metadata_missing_rebuild(tmp_snapshots: Path):
    source_dir = tmp_snapshots.parent / "src"
    source_dir.mkdir()
    source = source_dir / "service.py"
    source.write_text("v1")
    mgr = SnapshotManager(tmp_snapshots)
    mgr.snapshot(source)

    # Delete metadata file
    meta_path = tmp_snapshots / "snapshots.json"
    meta_path.unlink()

    mgr2 = SnapshotManager(tmp_snapshots)
    snaps = mgr2.list_snapshots()
    assert len(snaps) >= 1


def test_snapshot_directory_source(tmp_snapshots: Path):
    source_dir = tmp_snapshots.parent / "src_pkg"
    source_dir.mkdir()
    (source_dir / "__init__.py").write_text("# init")
    (source_dir / "module.py").write_text("print('hello')")

    mgr = SnapshotManager(tmp_snapshots)
    snap = mgr.snapshot(source_dir)
    assert snap.snapshot_path.exists()
    assert snap.snapshot_path.is_dir()
    assert (snap.snapshot_path / "__init__.py").read_text() == "# init"
    assert (snap.snapshot_path / "module.py").read_text() == "print('hello')"


def test_promote_and_restore_directory(tmp_snapshots: Path):
    source_dir = tmp_snapshots.parent / "src_pkg"
    source_dir.mkdir()
    (source_dir / "__init__.py").write_text("v1")

    mgr = SnapshotManager(tmp_snapshots)
    snap = mgr.snapshot(source_dir)
    mgr.promote(snap)

    # Modify source
    (source_dir / "__init__.py").write_text("v2")
    mgr.restore(source_dir)
    assert (source_dir / "__init__.py").read_text() == "v1"
