"""The TCS and RELIANCE fixtures (copied from the 11-12 Nov 2026 live cache) load offline and produce all outputs."""
from pathlib import Path

import pytest


@pytest.mark.parametrize("sym", ["TCS", "RELIANCE"])
def test_fixture_loads_offline(client, sym):
    from equity_agent.financials import build_financials

    fin = build_financials(client.fetch_company(sym))
    assert fin.symbol == sym
    assert len(fin.years) >= 10
    assert fin.price and fin.price > 0
    assert fin.consolidated


def test_tcs_outputs(built_tcs):
    _check_outputs(built_tcs)
    assert built_tcs.peers is not None and built_tcs.peers.peers
    assert built_tcs.market.price_close


def test_reliance_outputs(built_reliance):
    _check_outputs(built_reliance)
    assert built_reliance.peers is not None and built_reliance.peers.peers


def _check_outputs(res):
    for p in (res.xlsx_path, res.pdf_path, res.summary_path, res.pack_path):
        assert p and Path(p).exists() and Path(p).stat().st_size > 0
    v = res.valuation
    assert v.target_price > 0 and v.dcf_value > 0
    assert v.rating in ("BUY", "ADD", "REDUCE", "SELL")
