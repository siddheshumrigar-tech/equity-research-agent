"""Packaging: version, pyproject.toml in step with requirements.txt, console commands, the script shim, the run log
folded into history.py, and the server package staying importable without the optional ``mcp`` package."""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

import equity_agent
from equity_agent import history

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "screener"
PYPROJECT = (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def _requirements(name):
    lines = (ROOT / name).read_text(encoding="utf-8").splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]


def _array(section_key):
    """The quoted strings of a TOML array such as ``dependencies = [...]`` (no TOML parser on Python 3.10)."""
    m = re.search(rf"^{re.escape(section_key)}\s*=\s*\[(.*?)\]", PYPROJECT, re.S | re.M)
    assert m, section_key
    return re.findall(r'"([^"]+)"', m.group(1))


def test_version():
    assert re.fullmatch(r"\d+\.\d+\.\d+", equity_agent.__version__)
    assert 'version = { attr = "equity_agent.__version__" }' in PYPROJECT and 'dynamic = ["version"]' in PYPROJECT


def test_pyproject_mirrors_requirements():
    reqs = _requirements("requirements.txt")
    deps, server, test = _array("dependencies"), _array("server"), _array("test")
    assert sorted(deps + sorted(set(server + test))) == sorted(reqs)  # same packages, same version ranges
    assert not any(d.startswith(("mcp", "pytest")) for d in deps)  # the engine installs without them
    assert server == _requirements("requirements-server.txt") and all(s in reqs for s in server)
    assert 'requires-python = ">=3.10"' in PYPROJECT


def test_console_commands_point_at_real_functions():
    import importlib

    scripts = dict(re.findall(r'^(equity-agent[\w-]*)\s*=\s*"([^"]+)"', PYPROJECT, re.M))
    assert set(scripts) == {"equity-agent", "equity-agent-server"}
    for target in scripts.values():
        module, func = target.split(":")
        assert callable(getattr(importlib.import_module(module), func))


def test_script_is_the_packaged_cli():
    import generate_equity_report
    from equity_agent import cli

    assert generate_equity_report.main is cli.main and generate_equity_report.send_email is cli.send_email
    assert cli.ROOT == ROOT  # default output/ and cache/ stay in the checkout
    for cmd in ([sys.executable, str(ROOT / "generate_equity_report.py")], [sys.executable, "-m", "equity_agent.cli"]):
        r = subprocess.run(cmd + ["--version"], cwd=ROOT, capture_output=True, text=True, timeout=120)
        assert r.returncode == 0 and r.stdout.strip() == f"equity-agent {equity_agent.__version__}"
    r = subprocess.run([sys.executable, str(ROOT / "generate_equity_report.py")], cwd=ROOT, capture_output=True,
                       text=True, timeout=120)
    assert r.returncode == 2 and "--ticker" in r.stderr  # argparse usage error, as before


def test_server_package_imports_without_mcp():
    code = ("import sys; sys.modules['mcp'] = None\n"
            "import equity_agent.server, equity_agent.server.app as app\n"
            "from equity_agent.server import ToolService, JobManager, ServerConfig\n"
            "assert not any(m == 'mcp' or m.startswith(('mcp.', 'starlette', 'uvicorn')) for m in sys.modules "
            "if sys.modules[m] is not None)\n"
            "import os; os.environ['EQUITY_AGENT_SERVER_TOKEN'] = 'x' * 20\n"
            "rc = app.main(['--output-dir', sys.argv[1], '--cache-dir', sys.argv[1]])\n"
            "print('rc', rc)\n")
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        r = subprocess.run([sys.executable, "-c", code, tmp], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and "rc 1" in r.stdout, r.stderr
    assert "needs the 'mcp' package" in r.stderr and "requirements-server.txt" in r.stderr


# --------------------------------------------------------------------------- #
# run log
# --------------------------------------------------------------------------- #
class _Res:
    class fin:
        symbol, name, price = "tcs", "TCS Ltd", 100.0

    class valuation:
        target_price, verdict, upside = 120.0, "BUY", 0.2


def test_run_log_respects_the_history_switch(tmp_path, monkeypatch):
    assert history.log_run(_Res, memory_dir=tmp_path) is None  # tests run with EQUITY_AGENT_NO_HISTORY=1
    assert list(tmp_path.iterdir()) == []
    monkeypatch.delenv("EQUITY_AGENT_NO_HISTORY")
    path = history.log_run(_Res, memory_dir=tmp_path)
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    assert Path(path) == tmp_path / "learnings.json" and data["version"] == "2.0.0"
    entry = data["research_history"][0]
    assert {k: entry[k] for k in ("ticker", "name", "cmp", "target", "verdict", "margin_of_safety")} == {
        "ticker": "TCS", "name": "TCS Ltd", "cmp": 100.0, "target": 120.0, "verdict": "BUY",
        "margin_of_safety": "+20.0%"}
    for _ in range(60):
        history.log_run(_Res, memory_dir=tmp_path)
    assert len(json.loads(Path(path).read_text(encoding="utf-8"))["research_history"]) == 50


def test_run_log_location(tmp_path, monkeypatch):
    assert history.run_log_dir() == ROOT / "memory"  # a source checkout keeps memory/learnings.json
    monkeypatch.setenv("EQUITY_AGENT_RUN_LOG_DIR", str(tmp_path / "logs"))
    assert history.run_log_dir("ignored") == tmp_path / "logs"


def test_legacy_shims_retired_and_run_log_works(tmp_path):
    assert not (ROOT / "legacy" / "generate_equity_report_v4.py").exists()
    assert not (ROOT / "memory" / "memory_manager.py").exists()

    log = history.RunLog(tmp_path)
    assert log.memory_file == str(tmp_path / "learnings.json")
    log.log_research_run("tcs", "TCS Ltd", 100, 120, "BUY", "+20.0%")
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv("EQUITY_AGENT_NO_HISTORY", raising=False)
        assert history.log_run(_Res, memory_dir=tmp_path) == str(tmp_path / "learnings.json")
    entries = json.loads((tmp_path / "learnings.json").read_text(encoding="utf-8"))["research_history"]
    assert len(entries) == 2 and [e["ticker"] for e in entries] == ["TCS", "TCS"]


def test_cli_logs_the_run_unless_switched_off(tmp_path, monkeypatch, capsys):
    import generate_equity_report

    args = ["--ticker", "TATATECH", "--offline", "--cache-dir", str(FIXTURES), "--output-dir", str(tmp_path / "out"),
            "--no-pdf"]
    monkeypatch.setenv("EQUITY_AGENT_RUN_LOG_DIR", str(tmp_path / "log"))
    assert generate_equity_report.main(args) == 0
    assert not (tmp_path / "log").exists()  # switched off (conftest)
    monkeypatch.delenv("EQUITY_AGENT_NO_HISTORY")
    assert generate_equity_report.main(args) == 0
    log = json.loads((tmp_path / "log" / "learnings.json").read_text(encoding="utf-8"))["research_history"]
    assert len(log) == 1 and log[0]["ticker"] == "TATATECH" and log[0]["verdict"]
    capsys.readouterr()


def test_market_config_is_found():
    from equity_agent import config

    assert config.CONFIG_PATH == ROOT / "config" / "market.json"
    assert '"share/equity-agent/config" = ["config/market.json"]' in PYPROJECT  # the wheel carries it


def test_dockerfile_runs_as_non_root_and_dockerignore_excludes_workspaces():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    lines = [ln.strip() for ln in dockerfile.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    assert "ENV HOME=/home/app" in lines
    assert "USER app" in lines
    user_idx = lines.index("USER app")
    expose_idx = next(i for i, ln in enumerate(lines) if ln.startswith("EXPOSE "))
    entry_idx = next(i for i, ln in enumerate(lines) if ln.startswith("ENTRYPOINT "))
    assert user_idx < expose_idx < entry_idx
    assert "useradd -r -m -d /home/app -s /usr/sbin/nologin app" in dockerfile
    assert "/app/output" in dockerfile and "/app/cache" in dockerfile

    dockerignore = {ln.strip() for ln in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
                    if ln.strip() and not ln.strip().startswith("#")}
    required = {
        ".git", ".github", ".worktrees", ".worktrees/", "wt/", ".agents", ".agents/",
        ".venv", "venv", "memory/", "credentials.json",
        "output", "output/", "**/output", "**/output/",
        "cache", "cache/", "**/cache", "**/cache/",
        "__pycache__/", "*.pyc", ".pytest_cache/",
    }
    assert required <= dockerignore
