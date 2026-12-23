"""Docs agree with the code (spec 10.2).

* Every ```python block in README.md and readme-docs/*.md starts with either
  ``# doctest: run`` (executed here, in a subprocess with HOME, TMPDIR and
  XDG_RUNTIME_DIR pointed into tmp_path) or ``# illustrative`` (compiled here,
  not run).
* Facts the docs state are checked against the code: version, public
  exports, environment variable names, recovery defaults, CLI subcommands,
  state names, and the files named in the work order (PHASE2_CHECKLIST.md
  enum form, the historical header on readme-docs-backup/README.md).

Runnable blocks start processes, so each runs in its own subprocess with a
timeout; the block itself stops what it starts (try/finally), and the
session leak guard in tests/conftest.py catches anything left behind.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
DOC_FILES = [REPO / "README.md", *sorted((REPO / "readme-docs").glob("*.md"))]
CURRENT_DOCS = [*DOC_FILES, REPO / "AGENTS.md"]
RUN_MARK = "# doctest: run"
ILLUSTRATIVE_MARK = "# illustrative"
FENCE = re.compile(r"^```python[ \t]*\n(.*?)^```[ \t]*$", re.S | re.M)


def python_blocks(path: Path) -> list[tuple[int, str]]:
    """(line number, body) of every ```python block in *path*."""
    text = path.read_text(encoding="utf-8")
    return [(text.count("\n", 0, m.start()) + 1, m.group(1)) for m in FENCE.finditer(text)]


def _all_blocks() -> list[tuple[Path, int, str]]:
    return [(p, line, body) for p in DOC_FILES for line, body in python_blocks(p)]


def _runnable() -> list:
    return [pytest.param(p, line, body, id=f"{p.relative_to(REPO)}:{line}")
            for p, line, body in _all_blocks() if body.startswith(RUN_MARK)]


# -- block extraction ----------------------------------------------------------


def test_extractor_finds_python_blocks_only(tmp_path):
    doc = tmp_path / "x.md"
    doc.write_text("text\n```python\n# doctest: run\nx = 1\n```\n"
                   "```bash\necho hi\n```\n```python\n# illustrative\ny = 2\n```\n")
    blocks = python_blocks(doc)
    assert [line for line, _ in blocks] == [2, 9]
    assert blocks[0][1] == "# doctest: run\nx = 1\n"
    assert blocks[1][1] == "# illustrative\ny = 2\n"


def test_every_python_block_is_marked():
    unmarked = [f"{p.relative_to(REPO)}:{line}" for p, line, body in _all_blocks()
                if not (body.startswith(RUN_MARK) or body.startswith(ILLUSTRATIVE_MARK))]
    assert unmarked == [], "python blocks must start with '# doctest: run' or '# illustrative'"


def test_every_python_block_compiles():
    for path, line, body in _all_blocks():
        try:
            compile(body, f"{path.name}:{line}", "exec")
        except SyntaxError as exc:  # pragma: no cover - failure path
            pytest.fail(f"{path.relative_to(REPO)}:{line}: {exc}")


def test_there_are_runnable_blocks():
    files = {p.name for p, _line, body in _all_blocks() if body.startswith(RUN_MARK)}
    assert {"README.md", "USAGE.md", "API.md"} <= files


@pytest.mark.parametrize("path,line,body", _runnable())
def test_runnable_block(path, line, body, tmp_path):
    env = dict(os.environ)
    env.update(HOME=str(tmp_path), TMPDIR=str(tmp_path), XDG_RUNTIME_DIR=str(tmp_path),
               PYTHONPATH=os.pathsep.join(
                   [str(REPO), *filter(None, [os.environ.get("PYTHONPATH")])]))
    env.pop("HEARTH_PHOENIX_FLEET_ROOT", None)
    proc = subprocess.Popen([sys.executable, "-c", body], cwd=tmp_path, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        out, _ = proc.communicate(timeout=180)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert proc.returncode == 0, f"{path.relative_to(REPO)}:{line} failed:\n{out}"


# -- facts the docs state, checked against the code -----------------------------


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _api() -> str:
    return _text(REPO / "readme-docs" / "API.md")


def test_version_is_documented():
    import hearthphoenix

    assert f"Version:** {hearthphoenix.__version__}" in _text(REPO / "AGENTS.md")
    assert f"Version {hearthphoenix.__version__}" in _text(REPO / "README.md")
    assert f"Version {hearthphoenix.__version__}" in _api()


def test_every_public_name_is_in_api_reference():
    import hearthphoenix

    api = _api()
    missing = [name for name in hearthphoenix.__all__ if f"`{name}`" not in api]
    assert missing == []


def test_documented_env_vars_exist_in_code():
    """Catches stale names such as HEARTH_PHOENIX_FILE_PATH (recon R35)."""
    code = "\n".join(_text(p) for p in [*(REPO / "hearthphoenix").rglob("*.py"),
                                        REPO / "tests" / "conftest.py"])
    documented = set()
    for path in CURRENT_DOCS:
        documented |= set(re.findall(r"HEARTH_PHOENIX_[A-Z_]*[A-Z]", _text(path)))
    unknown = sorted(v for v in documented if v not in code)
    assert unknown == []
    assert "HEARTH_PHOENIX_FLEET_ROOT" in documented


def test_recovery_defaults_table_matches_policy():
    from hearthphoenix import RecoveryPolicy

    policy = RecoveryPolicy()
    rows = dict(re.findall(r"^\| `(\w+)` \| ([^|]+?) \|", _api(), re.M))
    for key in ("restart_tries", "stable_after", "quick_death", "post_change_window",
                "reprobe_interval", "max_older"):
        assert key in rows, key
        assert float(rows[key]) == float(getattr(policy, key)), key
    assert rows["ladder"].strip("`") == str(list(policy.ladder)).replace("'", '"')


def test_recovery_vocabulary_matches_engine():
    from hearthphoenix import FailureClass
    from hearthphoenix.recovery import EVENTS, RUNGS

    for path in (REPO / "readme-docs" / "API.md", REPO / "readme-docs" / "ARCHITECTURE.md",
                 REPO / "readme-docs" / "USAGE.md"):
        text = _text(path)
        for word in (*EVENTS, *RUNGS, *(fc.value for fc in FailureClass)):
            assert re.search(rf"[`\"]{word}[`\"]", text), (path.name, word)


def test_downgrade_names_match_engine():
    from hearthphoenix import DowngradeEngine

    api = _api()
    for op, reasons in DowngradeEngine._downgrade_rules().items():
        for reason in reasons:
            assert f"`{reason}`" in api, (op, reason)


def test_transport_names_match_endpoint_factory():
    from hearthphoenix.worker.endpoints import ACCEPTED_TRANSPORTS

    for path in (REPO / "AGENTS.md", REPO / "readme-docs" / "API.md"):
        text = _text(path)
        for name in ACCEPTED_TRANSPORTS:
            assert f"`{name}`" in text, (path.name, name)


def test_probe_types_match_health_loop():
    from hearthphoenix.fleet_health import PROBE_TYPES

    for kind in PROBE_TYPES:
        assert f'"type": "{kind}"' in _api(), kind


def test_cli_surface_is_documented():
    from hearthphoenix import cli

    agents = _text(REPO / "AGENTS.md")
    for sub in ("fleet", "bootstrap", "mcp", "herd"):
        assert f"hearthphoenix {sub}" in agents
    raw = ("--fifo", "--state", "--graceful-timeout", "--respawn", "--config-hash",
           "--reprobe-interval")
    for flag in raw:
        assert flag in agents, flag
    for flag, _dest, _append in cli.LAUNCH_FLAGS:
        assert flag in agents, flag


def test_supervisor_states_are_documented_as_coded():
    """S7 and F16: the documented states are the coded ones; unrecoverable is gone."""
    from hearthphoenix.supervisor import Supervisor

    coded = re.findall(r"^\s*(\w+)\s+\u2014", Supervisor.state.__doc__, re.M)
    assert coded == ["cold", "running", "updated", "rolling_back", "degraded", "quarantined"]
    for path in (REPO / "AGENTS.md", REPO / "readme-docs" / "API.md"):
        text = _text(path)
        for state in coded:
            assert f"`{state}`" in text, (path.name, state)


def test_unrecoverable_only_mentioned_as_replaced():
    for path in CURRENT_DOCS:
        for line in _text(path).splitlines():
            if "unrecoverable" in line:
                assert "quarantined" in line, f"{path.name}: {line.strip()}"


STALE = ("HEARTH_PHOENIX_FILE_PATH", "record_failure", "health_error", "state_transfer_crash",
         ".details", "latency:", "snapshot-YYYYMMDD", 'direction="frontend"',
         'direction="backend"', '@precondition("', '@contract("', "worker-YYYYMMDD")


def test_no_stale_api_in_current_docs():
    for path in CURRENT_DOCS:
        text = _text(path)
        found = [token for token in STALE if token in text]
        assert found == [], path.name


def test_worker_main_guard_note():
    """Contract verification imports the worker file, so docs tell workers to guard start()."""
    for path in (REPO / "README.md", REPO / "AGENTS.md", REPO / "readme-docs" / "USAGE.md",
                 REPO / "readme-docs" / "API.md"):
        text = _text(path)
        assert 'if __name__ == "__main__":' in text and "import" in text, path.name


def test_phase2_checklist_uses_operation_enum():
    text = _text(REPO / "PHASE2_CHECKLIST.md")
    assert "@contract(Operation.STOP)" in text
    assert '@contract("' not in text


def test_backup_readme_has_historical_header():
    first = _text(REPO / "readme-docs-backup" / "README.md").splitlines()[0]
    assert first.startswith("> Historical backup, not maintained")
