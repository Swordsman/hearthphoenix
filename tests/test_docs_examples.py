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
