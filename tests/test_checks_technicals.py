import copy
import math
import statistics
from datetime import date

import pytest

from equity_agent.checks import run_checks
from equity_agent.config import load_market_config
from equity_agent.technicals import (EXTENDED_SCALARS, bollinger, compute_technicals, ema, macd, period_return,
                                     risk_stats, rsi, sma)


def _codes(flags):
    return {f.code: f.severity for f in flags}


def _check(res, **changes):
    v = copy.deepcopy(res.valuation)
    for k, x in changes.items():
        setattr(v, k, x)
    return _codes(run_checks(res.fin, res.drivers, v, res.market, res.cfg, valuation_date=date(2026, 11, 11)))


def test_tv_share_flag(res_tata):
    assert _check(res_tata, tv_share=0.80)["TV_SHARE_HIGH"] == "high"
    assert "TV_SHARE_HIGH" not in _check(res_tata, tv_share=0.50)


def test_divergence_flag(res_tata):
    c = _check(res_tata, dcf_value_12m=100.0, pe_value=300.0, ev_ebitda_value=300.0)
    assert c["DCF_RELATIVE_DIVERGENCE"] == "high"
    assert "DCF_RELATIVE_DIVERGENCE" not in _check(res_tata, dcf_value_12m=250.0, pe_value=300.0, ev_ebitda_value=300.0)


def test_extreme_upside_and_negative_fcff(res_tata):
    assert _check(res_tata, upside=-0.58)["EXTREME_UPSIDE"] == "high"
    fcff = list(res_tata.valuation.fcff)
    fcff[-1] = -1.0
    assert _check(res_tata, fcff=fcff)["NEGATIVE_FCFF"] == "high"


def test_reverse_dcf_and_staleness(res_tata):
    assert _check(res_tata, reverse_dcf_growth=None)["REVERSE_DCF_UNREACHABLE"] == "medium"
    cfg = dict(load_market_config(), as_of="2026-01-01")
    flags = run_checks(res_tata.fin, res_tata.drivers, res_tata.valuation, res_tata.market, cfg,
                       valuation_date=date(2026, 11, 11))
    assert _codes(flags)["STALE_MARKET_INPUTS"] == "medium"


def test_clamped_driver_flag(res_tata):
    d = copy.deepcopy(res_tata.drivers)
    it = d.items["interest_rate"]
    it.clamped, it.raw = True, 1.5655
    flags = run_checks(res_tata.fin, d, res_tata.valuation, res_tata.market, res_tata.cfg)
    assert any(f.code == "DRIVER_CLAMPED" and "1.5655" in f.message for f in flags)


def test_ytd_growth(fin_tata):
    n, g = fin_tata.ytd_growth("sales")
    assert n >= 1 and g is not None
    labels = fin_tata.quarter_labels
    fy1 = fin_tata.years[-1] + 1
    cur = [lab for lab in labels if fin_tata.quarter_fy(lab) == fy1]
    assert len(cur) == n


def test_shareholding_parsed(fin_tata, fin_asian):
    for f in (fin_tata, fin_asian):
        assert "Promoters" in f.shareholding and f.shareholding_labels
        last = [f.shareholding[k][-1] for k in f.shareholding if f.shareholding[k][-1] is not None]
        assert sum(last) == pytest.approx(100, abs=0.5)


def test_technical_indicators():
    s = [float(x) for x in range(1, 301)]
    assert sma(s, 50)[-1] == pytest.approx(sum(s[-50:]) / 50)
    assert sma(s, 50)[48] is None
    assert rsi(s)[-1] == pytest.approx(100.0)
    assert period_return(s, 21) == pytest.approx(300 / 279 - 1)
    zig = [100 + (i % 20 if (i // 20) % 2 == 0 else 20 - i % 20) for i in range(300)]
    t = compute_technicals([f"d{i}" for i in range(300)], zig, [100.0] * 300)
    assert t is not None and t.high_52w == max(zig[-252:]) and 0 <= t.rsi14 <= 100
    assert all(x > t.last_close for x in t.resistances) and all(x < t.last_close for x in t.supports)


def test_technicals_on_fixture(res_tata):
    t = res_tata.technicals
    assert t is not None and t.sma200 is not None
    assert t.returns["12M"] is not None and "12M" in t.relative
    assert t.macd is not None and t.volatility is not None and t.max_drawdown is not None
    assert t.risk_free == res_tata.cfg["risk_free_rate"] and t.sharpe is not None


def _dates(n):
    return [f"2025-{1 + i // 28 % 12:02d}-{1 + i % 28:02d}" for i in range(n)]


def test_macd_and_bollinger_on_a_constant_series():
    s = [100.0] * 300
    assert ema(s, 12)[10] is None and ema(s, 12)[11] == pytest.approx(100.0)
    m, sig, hist = macd(s)
    assert m[24] is None and m[-1] == pytest.approx(0.0, abs=1e-9) and hist[-1] == pytest.approx(0.0, abs=1e-9)
    up, mid, lo = bollinger(s)
    assert up[18] is None and up[-1] == mid[-1] == lo[-1] == 100.0
    t = compute_technicals(_dates(300), s, [100.0] * 300, extended=True, risk_free=0.05)
    assert t.bb_pct_b is None and t.macd == pytest.approx(0.0, abs=1e-9)
    assert t.volatility == 0 and t.sharpe is None and t.max_drawdown == 0


def test_ema_seed_and_macd_definition():
    s = [float(x) for x in range(1, 61)]
    e = ema(s, 12)
    assert e[11] == pytest.approx(sum(s[:12]) / 12)
    assert e[12] == pytest.approx(e[11] + 2 / 13 * (s[12] - e[11]))
    m, sig, hist = macd(s)
    e26 = ema(s, 26)
    assert m[-1] == pytest.approx(e[-1] - e26[-1])
    assert sig[25 + 8] == pytest.approx(sum(m[25:34]) / 9) and sig[25 + 7] is None
    assert hist[-1] == pytest.approx(m[-1] - sig[-1])


def test_drawdown_volatility_and_sharpe():
    rising = [100 + i for i in range(100)]
    rs = risk_stats(_dates(100), rising, 0.06)
    assert rs["max_drawdown"] == 0 and rs["peak_date"] is None
    up = [100 + 20 * i / 30 for i in range(31)]  # 100 -> 120
    down = [120 - 24 * i / 20 for i in range(1, 21)]  # -> 96
    back = [96 + 14 * i / 15 for i in range(1, 16)]  # -> 110
    s = up + down + back
    d = _dates(len(s))
    assert len(s) >= 61
    rs = risk_stats(d, s, 0.06)
    assert rs["max_drawdown"] == pytest.approx(-0.20)
    assert rs["peak_date"] == d[30] and rs["trough_date"] == d[50]
    r = [s[i] / s[i - 1] - 1 for i in range(1, len(s))]
    vol = statistics.stdev(r) * math.sqrt(252)
    assert rs["volatility"] == pytest.approx(vol)
    assert rs["sharpe"] == pytest.approx((statistics.mean(r) * 252 - 0.06) / vol)
    assert risk_stats(d, s, None)["sharpe"] is None
    assert risk_stats(d[:60], s[:60], 0.06)["volatility"] is None  # 59 returns


def test_extended_only_on_request():
    s = [100 + i * 0.5 + (3 if i % 15 < 7 else -3) for i in range(300)]
    t = compute_technicals(_dates(300), s, [100.0] * 300)
    assert all(getattr(t, k) is None for k in EXTENDED_SCALARS)
    assert t.macd_series == [] and t.bb_upper_series == []
    d = t.to_dict()
    assert not set(EXTENDED_SCALARS) & set(d) and "macd_series" not in d
    te = compute_technicals(_dates(300), s, [100.0] * 300, extended=True, risk_free=0.05)
    assert te.macd is not None and te.bb_pct_b is not None and te.sharpe is not None
    assert len(te.macd_series) == 300 and "macd" in te.to_dict() and "macd_series" not in te.to_dict()
    assert te.bb_pct_b == pytest.approx((s[-1] - te.bb_lower) / (te.bb_upper - te.bb_lower))


def test_pct_b_uses_the_snapshot_price():
    """%B is measured at the snapshot price shown in the levels table (one market snapshot), not the last close."""
    s = [100 + i * 0.5 + (3 if i % 15 < 7 else -3) for i in range(300)]
    snap = s[-1] + 5.0
    t = compute_technicals(_dates(300), s, [100.0] * 300, price=snap, extended=True, risk_free=0.05)
    assert t.last_close == snap
    assert t.bb_pct_b == pytest.approx((snap - t.bb_lower) / (t.bb_upper - t.bb_lower))
    assert t.bb_pct_b != pytest.approx((s[-1] - t.bb_lower) / (t.bb_upper - t.bb_lower))
