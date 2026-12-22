"""Release check (spec 11): build, install into a fresh venv, run, import.

Builds the wheel and sdist into a temp dir with ``python -m build``, installs
the wheel (no index, no dependencies) into a fresh venv without system site
packages, runs ``hearthphoenix --help``, ``python -m hearthphoenix --help`` and
``python -m hearthphoenix.bootstrap --help``, imports every name in
``hearthphoenix.__all__`` from the installed copy, and checks the sdist holds
exactly the include list of spec 11.

Skips, never fails, when the network blocks building isolated environments;
set ``HEARTH_PHOENIX_BUILD_NO_ISOLATION=1`` to build with ``--no-isolation``
(needs hatchling in the running interpreter).
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

import hearthphoenix

pytestmark = pytest.mark.slow

REPO = Path(__file__).resolve().parents[2]
# The spec 11 include list, plus the two files hatchling always writes into an
# sdist whatever the include list says: generated PKG-INFO and .gitignore.
SDIST_TOP = {"hearthphoenix", "tests", "examples", "readme-docs",
             "README.md", "AGENTS.md", "pyproject.toml", "PKG-INFO", ".gitignore"}
NO_ISOLATION_ENV = "HEARTH_PHOENIX_BUILD_NO_ISOLATION"
NETWORK_SIGNS = (
    "no matching distribution", "could not find a version", "failed to establish",
    "proxyerror", "connectionerror", "network is unreachable", "name resolution",
    "max retries exceeded", "connection refused", "timed out", "ssl",
)


def _clean_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV")}
    return env


def _run(argv, *, cwd: Path, env=None, timeout: float = 300) -> subprocess.CompletedProcess:
    return subprocess.run([str(a) for a in argv], capture_output=True, text=True,
                          cwd=str(cwd), env=env if env is not None else _clean_env(),
                          timeout=timeout)


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> dict[str, Path]:
    """Build sdist and wheel once for the module; skip when the network blocks it."""
    if importlib.util.find_spec("build") is None:
        pytest.skip("the 'build' package is not installed (dev extra)")
    out = tmp_path_factory.mktemp("dist")
    argv = [sys.executable, "-m", "build", "--outdir", out]
    if os.environ.get(NO_ISOLATION_ENV) == "1":
        argv.append("--no-isolation")
    r = _run(argv + [REPO], cwd=out, env=dict(os.environ), timeout=600)
    if r.returncode != 0:
        text = (r.stdout + r.stderr).lower()
        if "--no-isolation" not in argv and any(s in text for s in NETWORK_SIGNS):
            pytest.skip("network blocks building isolated environments (python -m build "
                        f"could not fetch hatchling); rerun with {NO_ISOLATION_ENV}=1")
        pytest.fail(f"python -m build failed:\n{r.stdout}\n{r.stderr}")
    wheels = list(out.glob("hearthphoenix-*.whl"))
    sdists = list(out.glob("hearthphoenix-*.tar.gz"))
    assert len(wheels) == 1 and len(sdists) == 1, list(out.iterdir())
    return {"wheel": wheels[0], "sdist": sdists[0]}


@pytest.fixture(scope="module")
def venv(built, tmp_path_factory) -> Path:
    """A fresh venv (no system site packages) with only the built wheel installed."""
    root = tmp_path_factory.mktemp("venv") / "env"
    r = _run([sys.executable, "-m", "venv", root], cwd=root.parent)
    assert r.returncode == 0, r.stderr
    py = root / "bin" / "python"
    r = _run([py, "-m", "pip", "install", "--no-index", "--no-deps",
              "--disable-pip-version-check", built["wheel"]], cwd=root.parent)
    assert r.returncode == 0, r.stdout + r.stderr
    return root


def test_artifact_names_carry_version(built):
    v = hearthphoenix.__version__
    assert built["wheel"].name == f"hearthphoenix-{v}-py3-none-any.whl"
    assert built["sdist"].name == f"hearthphoenix-{v}.tar.gz"


def test_sdist_contains_exactly_spec_include(built):
    with tarfile.open(built["sdist"]) as tf:
        names = tf.getnames()
    prefix = f"hearthphoenix-{hearthphoenix.__version__}/"
    assert all(n.startswith(prefix) or n + "/" == prefix for n in names)
    top = {n[len(prefix):].split("/")[0] for n in names if n.startswith(prefix)} - {""}
    assert top == SDIST_TOP
    rel = {n[len(prefix):] for n in names}
    for must in ("hearthphoenix/__init__.py", "hearthphoenix/__main__.py",
                 "hearthphoenix/cli.py", "hearthphoenix/recovery.py",
                 "tests/conftest.py", "README.md", "AGENTS.md", "pyproject.toml"):
        assert must in rel
    assert not any(n.startswith(("agent-residents", "design", "readme-docs-backup"))
                   for n in rel)


def test_wheel_has_entry_point_and_no_tests(built):
    with zipfile.ZipFile(built["wheel"]) as zf:
        names = zf.namelist()
        ep = next(n for n in names if n.endswith(".dist-info/entry_points.txt"))
        text = zf.read(ep).decode()
    assert "hearthphoenix = hearthphoenix.cli:main" in text
    assert {n.split("/")[0] for n in names} == {
        "hearthphoenix", f"hearthphoenix-{hearthphoenix.__version__}.dist-info"}


def test_console_script_help(venv, tmp_path):
    """Fixture help-runs: hearthphoenix --help in a fresh venv exits 0."""
    r = _run([venv / "bin" / "hearthphoenix", "--help"], cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert "fleet" in r.stdout and "herd" in r.stdout


def test_python_dash_m_help(venv, tmp_path):
    r = _run([venv / "bin" / "python", "-m", "hearthphoenix", "--help"], cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert "fleet" in r.stdout


def test_bootstrap_module_help(venv, tmp_path):
    r = _run([venv / "bin" / "python", "-m", "hearthphoenix.bootstrap", "--help"],
             cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert "usage" in r.stdout.lower()
    assert "found in sys.modules" not in r.stderr


def test_installed_copy_imports_all_names_stdlib_only(venv, tmp_path):
    code = (
        "import sys, importlib.metadata\n"
        "before = set(sys.modules)\n"
        "import hearthphoenix\n"
        "missing = [n for n in hearthphoenix.__all__ if not hasattr(hearthphoenix, n)]\n"
        "assert not missing, missing\n"
        "ns = {}\n"
        "exec('from hearthphoenix import *', ns)\n"
        "assert all(n in ns for n in hearthphoenix.__all__)\n"
        "new = {m.split('.')[0] for m in set(sys.modules) - before}\n"
        "bad = sorted(n for n in new if n != 'hearthphoenix' "
        "and n not in sys.stdlib_module_names)\n"
        "assert not bad, bad\n"
        "assert sys.prefix != sys.base_prefix\n"
        "assert hearthphoenix.__file__.startswith(sys.prefix), hearthphoenix.__file__\n"
        "assert importlib.metadata.version('hearthphoenix') == hearthphoenix.__version__\n"
        "from hearthphoenix.mcp_server import SERVER_INFO\n"
        "assert SERVER_INFO['version'] == hearthphoenix.__version__\n"
        "print(hearthphoenix.__version__, len(hearthphoenix.__all__))\n"
    )
    r = _run([venv / "bin" / "python", "-c", code], cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert r.stdout.split() == [hearthphoenix.__version__, str(len(hearthphoenix.__all__))]


def test_venv_has_no_system_site_packages(venv):
    cfg = (venv / "pyvenv.cfg").read_text()
    assert "include-system-site-packages = false" in cfg
