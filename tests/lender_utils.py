"""Shared helpers for the lender tests: offline fixtures, a fixed valuation date, synthetic analyst inputs.

The bank build and bank group written by ``synthetic_build`` / ``synthetic_group`` are TEST INPUTS derived
arithmetically from the fixture so that they reconcile; they are not reported figures of any company. The REAL,
sourced inputs (review M3) are in ``tests/fixtures/lenders_real`` and run through ``analyse_real``.
"""
import copy
import functools
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LENDER_FIXTURES = ROOT / "tests" / "fixtures" / "lenders"
REAL_INPUTS = ROOT / "tests" / "fixtures" / "lenders_real"  # sourced bank_group / bank_build + subsidiary pages
LENDERS = ("HDFCBANK", "SBIN", "AUBANK", "LICHSGFIN", "BAJFINANCE")
VALUATION_DATE = "2026-12-04"  # the day the fixtures were captured
SRC = {"type": "other", "title": "Synthetic test input", "document": "tests/lender_utils.py", "date": "2026-12-04"}


def lender_cfg(**over):
    from equity_agent.config import load_market_config

    cfg = load_market_config()
    cfg["valuation_date"] = VALUATION_DATE
    cfg.update(over)
    return cfg


def lender_client():
    from equity_agent.screener_client import ScreenerClient

    return ScreenerClient(cache_dir=LENDER_FIXTURES, offline=True)


@functools.lru_cache(maxsize=None)
def lender_raw(sym):
    from equity_agent.bank.data import fetch_lender

    return fetch_lender(lender_client(), sym)


@functools.lru_cache(maxsize=None)
def lender_result(sym):
    """Draft run on the automatic core (shared: do not mutate)."""
    from equity_agent.bank.pipeline import analyse_lender

    return analyse_lender(sym, cache_dir=LENDER_FIXTURES, offline=True, cfg=lender_cfg())


def analyse_with(sym, inputs: dict, tmp_path, cfg=None):
    from equity_agent.bank.pipeline import analyse_lender

    path = Path(tmp_path) / f"{sym}_analyst_inputs.json"
    path.write_text(json.dumps(inputs), encoding="utf-8")
    return analyse_lender(sym, cache_dir=LENDER_FIXTURES, offline=True, cfg=cfg or lender_cfg(),
                          analyst_inputs_path=path)


def standalone_fin(sym):
    from equity_agent.bank.financials import build_bank_financials

    lr = lender_raw(sym)
    return build_bank_financials(copy.deepcopy(lr.view(False)), lr.kind, lr.view(True))


def synthetic_build(fin, basis=None, credit_cost=0.005, advances_share=0.62, calibration=0.90, growth=0.12):
    """A bank build that reconciles exactly with ``fin``: advances = a fixed share of total assets, NIM = reported
    NII / (calibration x average assets), cost to income = (reported expenses incl. depreciation - credit cost x
    average advances) / (NII + other income)."""
    L = fin.lines
    hist = {"advances": {}, "net_interest_margin": {}, "cost_to_income": {}, "credit_cost": {}}
    for k in range(fin.n - 3, fin.n):
        y = f"FY{fin.years[k] % 100:02d}"
        avg_a = (L["total_assets"][k] + L["total_assets"][k - 1]) / 2
        avg_adv = advances_share * avg_a
        hist["advances"][y] = advances_share * L["total_assets"][k]
        hist["net_interest_margin"][y] = L["nii"][k] / (calibration * avg_a)
        hist["cost_to_income"][y] = ((L["operating_cost"][k] - credit_cost * avg_adv)
                                     / (L["nii"][k] + L["other_income_normal"][k]))
        hist["credit_cost"][y] = credit_cost
    years = [f"FY{(fin.years[-1] + i) % 100:02d}" for i in range(1, 6)]
    last = f"FY{fin.years[-1] % 100:02d}"
    flat = lambda v: {y: v for y in years}
    return {"basis": basis or fin.view, "rationale": "synthetic test build",
            "kpis": {"advances": {"history": hist["advances"], "growth": flat(growth), "source": dict(SRC)},
                     "net_interest_margin": {"history": hist["net_interest_margin"],
                                             "forecast": flat(hist["net_interest_margin"][last]), "source": dict(SRC)},
                     "cost_to_income": {"history": hist["cost_to_income"],
                                        "forecast": flat(hist["cost_to_income"][last]), "source": dict(SRC)},
                     "credit_cost": {"history": hist["credit_cost"], "forecast": flat(credit_cost), "source": dict(SRC)}},
            "info": {"casa_ratio": {"history": {y: 0.35 for y in hist["advances"]}, "source": dict(SRC)}}}


def synthetic_group(cost=12000.0, dividends=1500.0, discount=0.20, subs=None):
    subs = subs if subs is not None else [
        {"name": "Listed subsidiary A", "stake": 0.50, "listed": True, "value_cr": 150000.0, "source": dict(SRC)},
        {"name": "Unlisted subsidiary B", "stake": 0.90, "listed": False, "value_cr": 60000.0,
         "method": "synthetic: 2.5x book", "source": dict(SRC)}]
    return {"investment_in_subsidiaries_cost_cr": {"value": cost, "source": dict(SRC)},
            "subsidiary_dividends_cr": {"value": dividends, "source": dict(SRC)},
            "holding_company_discount": {"value": discount, "source": dict(SRC)}, "subsidiaries": subs}


def real_cache(sym, dest) -> Path:
    """An offline Screener cache in ``dest``: the lender's fixture plus the captured pages of the listed
    subsidiaries (``tests/fixtures/lenders_real/screener``) whose market cap a ``symbol`` resolves."""
    import shutil

    dest = Path(dest)
    shutil.copytree(LENDER_FIXTURES / sym, dest / sym, dirs_exist_ok=True)
    for sub in (REAL_INPUTS / "screener").iterdir():
        shutil.copytree(sub, dest / sub.name, dirs_exist_ok=True)
    return dest


def real_inputs(*files) -> dict:
    """The real input files merged (later files add their blocks to the earlier ones)."""
    data: dict = {}
    for f in files:
        data.update(json.loads((REAL_INPUTS / f).read_text(encoding="utf-8")))
    return data


@functools.lru_cache(maxsize=None)
def analyse_real(sym, *files):
    """Run ``sym`` offline on the real sourced input files (shared: do not mutate)."""
    import tempfile

    from equity_agent.bank.pipeline import analyse_lender

    d = real_cache(sym, tempfile.mkdtemp(prefix=f"real_{sym}_"))
    path = d / f"{sym}_analyst_inputs.json"
    path.write_text(json.dumps(real_inputs(*files)), encoding="utf-8")
    return analyse_lender(sym, cache_dir=d, offline=True, cfg=lender_cfg(), analyst_inputs_path=path)
