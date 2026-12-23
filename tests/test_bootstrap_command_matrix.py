"""Unit tests: FIFO command x state matrix and line discipline (spec 4.1, F2, F6)."""

from __future__ import annotations

import json
import logging

import pytest

from hearthphoenix.bootstrap import PIPE_BUF, Bootstrap, main


@pytest.fixture
def bs(tmp_path, monkeypatch):
    b = Bootstrap(["true"], tmp_path / "fifo", tmp_path / "state.json")
    calls: list[str] = []

    def spawn():
        calls.append("spawn:" + " ".join(b.daemon_cmd))
        b.generation += 1
        b.daemon_pid = 1000 + b.generation
        b.status = "running"

    def kill():
        calls.append("kill")
        b.daemon_pid = None

    monkeypatch.setattr(b, "_spawn_daemon", spawn)
    monkeypatch.setattr(b, "_kill_daemon", kill)
    monkeypatch.setattr(b, "_write_state", lambda: calls.append("write"))
    b.calls = calls
    return b


def _set(b, status):
    b.generation = 3
    b.status = status
    b.daemon_pid = 1003 if status == "running" else None


def _line(**kw):
    return json.dumps(kw).encode()


MATRIX = [
    ("restart", "running", ["kill", "spawn:true"], "running"),
    ("restart", "held-dead", ["spawn:true"], "running"),
    ("restart", "stopped", ["spawn:true"], "running"),
    ("stop", "running", ["kill", "write"], "stopped"),
    ("stop", "held-dead", [], "held-dead"),
    ("stop", "stopped", [], "stopped"),
    ("spawn", "running", [], "running"),
    ("spawn", "held-dead", ["spawn:true"], "running"),
    ("spawn", "stopped", ["spawn:true"], "running"),
]


@pytest.mark.parametrize("cmd,status,calls,after", MATRIX)
def test_matrix_cell(bs, cmd, status, calls, after):
    _set(bs, status)
    bs._handle(_line(cmd=cmd))
    assert bs.calls == calls and bs.status == after


@pytest.mark.parametrize("cmd,status,calls,after", MATRIX)
def test_matrix_cell_with_current_generation(bs, cmd, status, calls, after):
    _set(bs, status)
    bs._handle(_line(cmd=cmd, expect_generation=3))
    assert bs.calls == calls and bs.status == after


def test_spawn_argv_replaces_stored_argv(bs):
    _set(bs, "stopped")
    bs._handle(_line(cmd="spawn", argv=["sleep", "9"]))
    assert bs.calls == ["spawn:sleep 9"] and bs.daemon_cmd == ["sleep", "9"]
    bs.calls.clear()
    bs.status = "held-dead"
    bs._handle(_line(cmd="restart"))
    assert bs.calls == ["spawn:sleep 9"]


def test_noop_spawn_keeps_argv(bs):
    _set(bs, "running")
    bs._handle(_line(cmd="spawn", argv=["other"]))
    _set(bs, "stopped")
    bs._handle(_line(cmd="spawn", argv=["other"], expect_generation=2))
    assert bs.daemon_cmd == ["true"] and bs.calls == []


def test_spawn_without_argv_reuses_stored(bs):
    _set(bs, "held-dead")
    bs._handle(_line(cmd="spawn"))
    assert bs.calls == ["spawn:true"]


def test_custom_argv_must_fit_pipe_buf(bs):
    _set(bs, "stopped")
    line = _line(cmd="spawn", argv=["x" * PIPE_BUF])
    assert len(line) >= PIPE_BUF
    bs._handle(line)
    assert bs.calls == [] and bs.daemon_cmd == ["true"]


@pytest.mark.parametrize("raw", [
    b"\xff\xfe not utf8", b"not json", b"[1, 2]", b'"str"', b"42",
    b'{"cmd": "bogus"}', b'{"nocmd": 1}',
    b'{"cmd": "spawn", "argv": "notalist"}',
    b'{"cmd": "spawn", "argv": [1, 2]}', b'{"cmd": "spawn", "argv": []}',
    b'{"cmd": "restart", "expect_generation": "3"}',
    b'{"cmd": "restart", "pad": "' + b"x" * PIPE_BUF + b'"}',
])
def test_malformed_lines_discarded_with_warning(bs, raw, caplog):
    _set(bs, "stopped")
    with caplog.at_level(logging.WARNING, logger="hearthphoenix.bootstrap"):
        bs._handle(raw)
    assert bs.calls == [] and bs.status == "stopped"
    assert any(r.levelno == logging.WARNING for r in caplog.records)


def test_unknown_fields_ignored(bs):
    _set(bs, "stopped")
    bs._handle(_line(cmd="spawn", extra={"a": 1}))
    assert bs.calls == ["spawn:true"]


def test_feed_drops_oversized_line_across_reads(bs, caplog):
    _set(bs, "stopped")
    buf, disc = bs._feed(b"", b"x" * PIPE_BUF, False)
    assert (buf, disc) == (b"", True)
    buf, disc = bs._feed(buf, b'yyy\n{"cmd": "spawn"}\n', disc)
    assert (buf, disc) == (b"", False) and bs.calls == ["spawn:true"]


def test_feed_contains_handler_errors(bs, monkeypatch):
    def boom(line):
        raise RuntimeError("x")
    monkeypatch.setattr(bs, "_handle", boom)
    assert bs._feed(b"", b'{"cmd": "spawn"}\n', False) == (b"", False)


def test_cli_respawn_and_config_hash(monkeypatch, tmp_path):
    seen = {}

    def fake_run(self):
        seen.update(respawn=self.respawn, ch=self.config_hash,
                    st=self.state_dict())
    monkeypatch.setattr(Bootstrap, "run", fake_run)
    main(["--fifo", str(tmp_path / "f"), "--state", str(tmp_path / "s"),
          "--respawn", "hold", "--config-hash", "abc", "--", "true"])
    assert seen["respawn"] == "hold" and seen["ch"] == "abc"
    assert seen["st"]["config_hash"] == "abc" and seen["st"]["respawn"] == "hold"


def test_respawn_default_auto(tmp_path, caplog):
    b = Bootstrap(["true"], tmp_path / "f", tmp_path / "s")
    assert b.respawn == "auto"
    # spec 5.2.18 (F17): an unknown mode warns and uses auto instead of raising.
    with caplog.at_level(logging.WARNING, logger="hearthphoenix.bootstrap"):
        b = Bootstrap(["true"], tmp_path / "f", tmp_path / "s", respawn="x")
    assert b.respawn == "auto"
    assert any("'x'" in r.getMessage() and "auto" in r.getMessage()
               for r in caplog.records)


def test_daemon_env_fixed(tmp_path):
    b = Bootstrap(["true"], tmp_path / "f", tmp_path / "s",
                  launch_env={"A": "1"})
    assert b.daemon_env == {
        "A": "1",
        "HEARTH_PHOENIX_BOOTSTRAP_FIFO": str((tmp_path / "f").absolute()),
        "HEARTH_PHOENIX_BOOTSTRAP_STATE": str((tmp_path / "s").absolute())}
