"""Tests for capability scanner async-def and serialize-name coverage (spec C2)."""

from __future__ import annotations

from pathlib import Path

import pytest

from hearthphoenix.capabilities import Capability, CapabilityScanner

SYNC_SRC = '''
import signal
from hearthphoenix.contracts import Operation

def handler(signum, frame):
    pass

signal.signal(signal.SIGTERM, handler)

class W:
    def health(self):
        return {}

    def serialize_state(self):
        return {}

    @app.get("/healthz")
    def hz(self):
        return {}

    @contract(Operation.START)
    def start(self):
        pass
'''


def _scan(tmp_path: Path, source: str, name: str = "w.py") -> set[Capability]:
    p = tmp_path / name
    p.write_text(source, encoding="utf-8")
    return set(CapabilityScanner().scan_script(p).detected)


def test_async_equals_sync(tmp_path: Path) -> None:
    async_src = SYNC_SRC.replace("    def ", "    async def ")
    assert "async def" in async_src
    sync_caps = _scan(tmp_path, SYNC_SRC, "s.py")
    async_caps = _scan(tmp_path, async_src, "a.py")
    assert Capability.HEALTH_CHECK in sync_caps
    assert Capability.STATE_SERIALIZATION in sync_caps
    assert async_caps == sync_caps


@pytest.mark.parametrize("name", ["serialize_state", "deserialize_state"])
def test_async_existing_state_names(tmp_path: Path, name: str) -> None:
    src = f"class W:\n    async def {name}(self): ...\n"
    assert Capability.STATE_SERIALIZATION in _scan(tmp_path, src)


def test_async_health_decorator_only(tmp_path: Path) -> None:
    src = 'class W:\n    @app.get("/health")\n    async def h(self): ...\n'
    assert Capability.HEALTH_CHECK in _scan(tmp_path, src)


def test_async_contract_decorator_only(tmp_path: Path) -> None:
    src = "class W:\n    @contract(X)\n    async def s(self): ...\n"
    assert Capability.CONTRACT_DECLARED in _scan(tmp_path, src)


@pytest.mark.parametrize("kw", ["def", "async def"])
@pytest.mark.parametrize("name", ["serialize", "deserialize"])
def test_serialize_names(tmp_path: Path, kw: str, name: str) -> None:
    src = f"class W:\n    {kw} {name}(self): ...\n"
    assert Capability.STATE_SERIALIZATION in _scan(tmp_path, src)


def test_fixture_async_serialize(tmp_path: Path) -> None:
    src = "class W:\n    async def serialize(self): ...\n"
    assert Capability.STATE_SERIALIZATION in _scan(tmp_path, src)


def test_fixture_no_methods(tmp_path: Path) -> None:
    caps = _scan(tmp_path, "class W: pass\n")
    assert Capability.STATE_SERIALIZATION not in caps


def test_unrelated_name_not_detected(tmp_path: Path) -> None:
    src = "class W:\n    async def serialized_blob(self): ...\n"
    assert Capability.STATE_SERIALIZATION not in _scan(tmp_path, src)
