"""Package surface: version, public exports, packaging metadata (spec 11)."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import types
from pathlib import Path

import pytest

import hearthphoenix

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    tomllib = None

REPO = Path(__file__).resolve().parent.parent

# Public names added by the fleet integration cycle (fleet spec 4.9a) and the
# completion cycle (spec 6.1 endpoints, spec 5.2.17 recovery ladder), with the
# module that defines each one.
NEW_PUBLIC = {
    "BootstrapLifecycle": "hearthphoenix.bootstrap_lifecycle",
    "BootstrapProcessProxy": "hearthphoenix.bootstrap_lifecycle",
    "FleetHealthLoop": "hearthphoenix.fleet_health",
    "register_io_contract": "hearthphoenix.wrappers.io_contracts",
    "WorkerEndpoint": "hearthphoenix.worker.endpoints",
    "endpoint_from_env": "hearthphoenix.worker.endpoints",
    "Decision": "hearthphoenix.recovery",
    "Failure": "hearthphoenix.recovery",
    "FailureClass": "hearthphoenix.recovery",
    "Ladder": "hearthphoenix.recovery",
    "RecoveryPolicy": "hearthphoenix.recovery",
}

SDIST_INCLUDE = ["hearthphoenix", "tests", "examples", "readme-docs",
                 "README.md", "AGENTS.md", "pyproject.toml"]


def missing_exports(module: types.ModuleType, names) -> list[str]:
    """Return the names that are absent from ``module.__all__`` or not importable."""
    exported = set(getattr(module, "__all__", ()))
    return [n for n in names if n not in exported or not hasattr(module, n)]


def _pyproject_text() -> str:
    return (REPO / "pyproject.toml").read_text(encoding="utf-8")


def _pyproject() -> dict:
    if tomllib is None:
        pytest.skip("tomllib needs Python 3.11+")
    with open(REPO / "pyproject.toml", "rb") as f:
        return tomllib.load(f)


# -- exports -----------------------------------------------------------------

def test_new_public_names_exported():
    assert missing_exports(hearthphoenix, NEW_PUBLIC) == []


@pytest.mark.parametrize("name,module", sorted(NEW_PUBLIC.items()))
def test_new_public_name_is_the_defining_object(name, module):
    mod = __import__(module, fromlist=[name])
    assert getattr(hearthphoenix, name) is getattr(mod, name)


def test_every_all_name_importable_and_unique():
    names = hearthphoenix.__all__
    assert len(names) == len(set(names))
    ns: dict = {}
    exec("from hearthphoenix import *", ns)
    assert [n for n in names if n not in ns] == []


def test_missing_export_is_detected():
    """Fixture missing-export: WorkerEndpoint absent from __all__ fails the check."""
    fake = types.ModuleType("fake_hearthphoenix")
    fake.__dict__.update({n: getattr(hearthphoenix, n) for n in hearthphoenix.__all__})
    fake.__all__ = [n for n in hearthphoenix.__all__ if n != "WorkerEndpoint"]
    assert missing_exports(fake, NEW_PUBLIC) == ["WorkerEndpoint"]


def test_name_in_all_but_not_importable_is_detected():
    fake = types.ModuleType("fake_hearthphoenix")
    fake.__all__ = ["endpoint_from_env"]
    assert missing_exports(fake, ["endpoint_from_env"]) == ["endpoint_from_env"]


def test_existing_names_still_exported():
    for name in ("Supervisor", "FleetManager", "Bootstrap", "BootstrapHandle",
                 "BootstrapError", "DaemonWrapper", "HealthStatus", "contract"):
        assert name in hearthphoenix.__all__ and hasattr(hearthphoenix, name)


# -- version -----------------------------------------------------------------

def test_version_is_0_3_0():
    assert hearthphoenix.__version__ == "0.3.0"


def test_pyproject_version_matches_package():
    m = re.search(r'^version\s*=\s*"([^"]+)"', _pyproject_text(), re.M)
    assert m and m.group(1) == hearthphoenix.__version__


def test_mcp_server_info_uses_package_version():
    from hearthphoenix.mcp_server import SERVER_INFO, McpWorkerServer

    assert SERVER_INFO["version"] == hearthphoenix.__version__

    class Worker:
        pass

    reply = McpWorkerServer(Worker()).handle(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
    assert reply["result"]["serverInfo"]["version"] == "0.3.0"


# -- pyproject (spec 11) -----------------------------------------------------

def test_console_script_entry():
    assert _pyproject()["project"]["scripts"] == {"hearthphoenix": "hearthphoenix.cli:main"}


def test_sdist_include_exactly_as_spec():
    assert _pyproject()["tool"]["hatch"]["build"]["targets"]["sdist"]["include"] == SDIST_INCLUDE


def test_sdist_include_paths_exist():
    assert [p for p in SDIST_INCLUDE if not (REPO / p).exists()] == []


def test_dev_extra_and_no_pisces_extra():
    extras = _pyproject()["project"]["optional-dependencies"]
    assert extras["dev"] == ["pytest>=7.0", "pytest-asyncio>=0.21",
                             "pytest-timeout>=2.1", "build>=1.0"]
    assert "pisces" not in extras
    assert _pyproject()["project"].get("dependencies", []) == []


def test_pytest_options():
    opts = _pyproject()["tool"]["pytest"]["ini_options"]
    assert opts["timeout"] == 300
    assert opts["asyncio_default_fixture_loop_scope"] == "function"
    assert any(m.startswith("slow:") for m in opts["markers"])


def test_dunder_main_present():
    assert (REPO / "hearthphoenix" / "__main__.py").is_file()


# -- stdlib only ---------------------------------------------------------------

def test_import_loads_only_stdlib():
    """Importing the package (all of __all__) loads no third-party module, pisces included."""
    code = (
        "import sys\n"
        "before = set(sys.modules)\n"
        "import hearthphoenix\n"
        "from hearthphoenix import *\n"
        "new = {m.split('.')[0] for m in set(sys.modules) - before}\n"
        "bad = sorted(n for n in new if n != 'hearthphoenix' "
        "and n not in sys.stdlib_module_names)\n"
        "print(','.join(bad))\n"
    )
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONPATH"] = str(REPO)
    r = subprocess.run([sys.executable, "-c", code], capture_output=True,
                       text=True, env=env, timeout=60, cwd=str(REPO))
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == ""


# -- lazy loading ----------------------------------------------------------------

def _run_py(code_or_args: list[str]) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env["PYTHONPATH"] = str(REPO)
    return subprocess.run([sys.executable, *code_or_args], capture_output=True,
                          text=True, env=env, timeout=60, cwd=str(REPO))


def test_import_is_lazy():
    r = _run_py(["-c", "import sys, hearthphoenix\n"
                 "print(sorted(m for m in sys.modules if m.startswith('hearthphoenix.')))"])
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "[]"


def test_unknown_attribute_raises_attribute_error():
    with pytest.raises(AttributeError, match="no_such_name"):
        hearthphoenix.no_such_name  # noqa: B018


def test_dir_lists_public_names():
    assert set(hearthphoenix.__all__) <= set(dir(hearthphoenix))


def test_bootstrap_module_runs_without_double_import_warning():
    """python -m hearthphoenix.bootstrap (how BootstrapHandle launches it) loads the module once."""
    r = _run_py(["-W", "error::RuntimeWarning", "-m", "hearthphoenix.bootstrap", "--help"])
    assert r.returncode == 0, r.stderr
    assert "found in sys.modules" not in r.stderr
