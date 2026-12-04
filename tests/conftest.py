import os
import sys
from pathlib import Path

import pytest

os.environ["EQUITY_AGENT_NO_HISTORY"] = "1"  # tests must not write to memory/learnings.json
os.environ["EQUITY_AGENT_CACHE_VALUES"] = "0"  # no LibreOffice pass per workbook (speed); tests opt in

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

FIXTURES = ROOT / "tests" / "fixtures" / "screener"


# --------------------------------------------------------------------------- #
# Required recalculation engine (CI)
# --------------------------------------------------------------------------- #
# The Excel-vs-Python parity tests skip when no engine can recalculate the workbook. That is right on a laptop,
# but in CI a green run must mean they ran. EQUITY_AGENT_REQUIRE_RECALC=1 needs any engine (LibreOffice or the
# 'formulas' package); =libreoffice needs LibreOffice. With it set, a missing engine stops the run, and any test
# that still skips for that reason fails.
REQUIRE_RECALC = os.environ.get("EQUITY_AGENT_REQUIRE_RECALC", "").strip().lower()
_RECALC_OFF = ("", "0", "false", "no")
_ENGINE_SKIP = ("recalculation engine", "libreoffice")


def pytest_sessionstart(session):
    if REQUIRE_RECALC in _RECALC_OFF:
        return
    from equity_agent import recalc as engine

    if REQUIRE_RECALC == "libreoffice" and engine.soffice_path() is None:
        raise pytest.UsageError("EQUITY_AGENT_REQUIRE_RECALC=libreoffice, but LibreOffice (soffice) was not found.")
    if not engine.available():
        raise pytest.UsageError("EQUITY_AGENT_REQUIRE_RECALC is set, but no recalculation engine is installed "
                                "(LibreOffice or the 'formulas' package).")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if REQUIRE_RECALC in _RECALC_OFF or not rep.skipped:
        return
    reason = rep.longrepr[2] if isinstance(rep.longrepr, tuple) else str(rep.longrepr)
    keys = _ENGINE_SKIP if REQUIRE_RECALC == "libreoffice" else _ENGINE_SKIP[:1]
    if any(k in reason.lower() for k in keys):
        rep.outcome = "failed"
        rep.longrepr = f"Skipped although EQUITY_AGENT_REQUIRE_RECALC is set: {reason}"


@pytest.fixture(scope="session")
def fixtures_dir():
    return FIXTURES


@pytest.fixture(scope="session")
def client():
    from equity_agent.screener_client import ScreenerClient

    return ScreenerClient(cache_dir=FIXTURES, offline=True)


@pytest.fixture(scope="session")
def raw_tata(client):
    return client.fetch_company("TATATECH")


@pytest.fixture(scope="session")
def raw_asian(client):
    return client.fetch_company("ASIANPAINT")


@pytest.fixture(scope="session")
def raw_tcs(client):
    return client.fetch_company("TCS")


@pytest.fixture(scope="session")
def raw_reliance(client):
    return client.fetch_company("RELIANCE")


@pytest.fixture(scope="session")
def fin_tata(raw_tata):
    from equity_agent.financials import build_financials

    return build_financials(raw_tata)


@pytest.fixture(scope="session")
def fin_asian(raw_asian):
    from equity_agent.financials import build_financials

    return build_financials(raw_asian)


@pytest.fixture(scope="session")
def fin_tcs(raw_tcs):
    from equity_agent.financials import build_financials

    return build_financials(raw_tcs)


@pytest.fixture(scope="session")
def fin_reliance(raw_reliance):
    from equity_agent.financials import build_financials

    return build_financials(raw_reliance)


@pytest.fixture(scope="session")
def fin_maruti(client):
    """Financials only (no market or peer fixture): seasonal quarters for the FY1 anchor."""
    from equity_agent.financials import build_financials

    return build_financials(client.fetch_company("MARUTI"))


def _analyse(symbol):
    from equity_agent.pipeline import analyse

    return analyse(symbol, cache_dir=FIXTURES, offline=True)


@pytest.fixture(scope="session")
def res_tata():
    return _analyse("TATATECH")


@pytest.fixture(scope="session")
def res_asian():
    return _analyse("ASIANPAINT")


@pytest.fixture(scope="session")
def res_tcs():
    return _analyse("TCS")


@pytest.fixture(scope="session")
def res_reliance():
    return _analyse("RELIANCE")


@pytest.fixture(scope="session")
def out_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("outputs")


@pytest.fixture(scope="session")
def built_tata(res_tata, out_dir):
    from equity_agent.pipeline import write_outputs

    return write_outputs(res_tata, out_dir / "tata", make_pdf=True)


@pytest.fixture(scope="session")
def built_asian(res_asian, out_dir):
    from equity_agent.pipeline import write_outputs

    return write_outputs(res_asian, out_dir / "asian", make_pdf=True)


@pytest.fixture(scope="session")
def built_tcs(res_tcs, out_dir):
    from equity_agent.pipeline import write_outputs

    return write_outputs(res_tcs, out_dir / "tcs", make_pdf=True)


@pytest.fixture(scope="session")
def built_reliance(res_reliance, out_dir):
    from equity_agent.pipeline import write_outputs

    return write_outputs(res_reliance, out_dir / "reliance", make_pdf=True)


@pytest.fixture(scope="session")
def built_tata_final(out_dir):
    """TATATECH final report: sample analyst inputs and the narrative fixture (every narrative section)."""
    from equity_agent.checks import high_flags
    from equity_agent.narrative import load_narrative
    from equity_agent.pipeline import analyse, write_outputs

    agent = ROOT / "tests" / "fixtures" / "agent"
    res = analyse("TATATECH", cache_dir=FIXTURES, offline=True,
                  analyst_inputs_path=agent / "TATATECH_analyst_inputs.json")
    res.narrative = load_narrative(agent / "TATATECH_narrative.json", res, [f.code for f in high_flags(res.flags)])
    return write_outputs(res, out_dir / "tata_final", make_pdf=True)


def _recalc(built):
    import recalc

    if not recalc.available():
        pytest.skip("No recalculation engine (LibreOffice or the 'formulas' package) installed")
    return recalc.recalc(built.xlsx_path)


@pytest.fixture(scope="session")
def recalc_tata(built_tata):
    return _recalc(built_tata)


@pytest.fixture(scope="session")
def recalc_tcs(built_tcs):
    return _recalc(built_tcs)


@pytest.fixture(scope="session")
def recalc_reliance(built_reliance):
    return _recalc(built_reliance)


@pytest.fixture(scope="session")
def recalc_asian(built_asian):
    return _recalc(built_asian)
