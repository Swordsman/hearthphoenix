import os
import shutil

import pytest

from hearthphoenix import snapshot
from hearthphoenix.lifecycle import WorkerLifecycle


class _Fake:
    pass


@pytest.fixture
def lc(monkeypatch):
    lc = WorkerLifecycle()
    monkeypatch.setattr(lc, "spawn", lambda cmd, config: _Fake())
    return lc


def _leftovers(parent):
    return [p.name for p in parent.iterdir() if p.name.endswith((".hp-prev", ".hp-tmp"))]


def test_dir_rollback(tmp_path, lc):
    safe = tmp_path / "safe"; safe.mkdir(); (safe / "a.py").write_text("safe")
    tgt = tmp_path / "work"; tgt.mkdir(); (tgt / "a.py").write_text("bad"); (tgt / "x").write_text("x")
    assert isinstance(lc.rollback_and_restart(safe, tgt, ["true"], {}), _Fake)
    assert (tgt / "a.py").read_text() == "safe"
    assert not (tgt / "x").exists()
    assert _leftovers(tmp_path) == []


def test_file_rollback(tmp_path, lc):
    safe = tmp_path / "safe.py"; safe.write_text("safe")
    tgt = tmp_path / "work.py"; tgt.write_text("bad")
    lc.rollback_and_restart(safe, tgt, ["true"], {})
    assert tgt.read_text() == "safe"
    assert _leftovers(tmp_path) == []


def test_failure_before_swap_keeps_target(tmp_path, lc, monkeypatch):
    safe = tmp_path / "safe"; safe.mkdir(); (safe / "a.py").write_text("safe")
    tgt = tmp_path / "work"; tgt.mkdir(); (tgt / "a.py").write_text("orig")
    real_rename = os.rename

    def boom(src, dst):
        raise OSError("injected")

    monkeypatch.setattr(snapshot.os, "rename", boom)
    with pytest.raises(OSError):
        lc.rollback_and_restart(safe, tgt, ["true"], {})
    assert (tgt / "a.py").read_text() == "orig"
    assert _leftovers(tmp_path) == []
    monkeypatch.setattr(snapshot.os, "rename", real_rename)
    lc.rollback_and_restart(safe, tgt, ["true"], {})
    assert (tgt / "a.py").read_text() == "safe"
    assert _leftovers(tmp_path) == []
