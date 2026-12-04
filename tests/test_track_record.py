"""Step 6: track record of past reports against the share price since (cached market data only; offline)."""
import json

import pytest

from equity_agent import history, track_record

from conftest import FIXTURES


@pytest.fixture()
def series():
    return track_record.price_series(FIXTURES, "TCS")


def close_on(series, day):
    dates, closes, _ = series
    return closes[dates.index(day)]


def rec(day, rating, price, target):
    return {"date": day, "price_date": day, "rating": rating, "price": price, "target": target, "symbol": "TCS"}


def test_price_series_from_the_cached_market_data(series):
    dates, closes, basis = series
    assert dates[0] == "2024-11-11" and dates[-1] == "2026-11-09" and len(dates) == len(closes) == 493
    assert closes[-1] == pytest.approx(2475.4, abs=0.01) and "dividend-adjusted" in basis
    assert track_record.price_series(FIXTURES, "NOPE") == ([], [], "no cached market data")


def test_return_since_direction_and_hit_rates(series):
    dates, closes, basis = series
    d1, d2, d3 = dates[40], dates[200], dates[400]
    p1, p2, p3 = (close_on(series, d) for d in (d1, d2, d3))
    last = closes[-1]
    records = [rec(d1, "BUY", p1, p1 * 1.2), rec(d2, "SELL", p2, p2 * 0.8), rec(d3, "ADD", p3, p3 * 1.1),
               rec(dates[-1], "BUY", last, last * 1.2)]
    tr = track_record.evaluate(records, dates, closes, basis)
    rows = tr["reports"]
    assert [r["date"] for r in rows] == [d1, d2, d3, dates[-1]]
    for row, p in zip(rows, (p1, p2, p3)):
        assert row["return_since"] == pytest.approx(last / p - 1, abs=1e-4)
        assert row["price_now"] == last and row["price_now_date"] == "2026-11-09" and row["days"] > 0
    assert rows[0]["direction_matched"] is (last > p1)
    assert rows[1]["direction_matched"] is (last < p2)
    assert rows[2]["direction_matched"] is (last > p3)
    assert rows[3]["return_since"] is None and rows[3]["direction_matched"] is None
    assert "not older than the latest cached close" in rows[3]["note"]
    assert rows[0]["matured"] is True and rows[2]["matured"] is False
    # the stock fell over the fixture's two years: the SELL was right, the BUY was not
    assert last < p1 and last < p2
    assert tr["by_rating"]["BUY"] == {"reports": 1, "matched": 0, "hit_rate": 0.0,
                                      "average_return": round(last / p1 - 1, 4)}
    assert tr["by_rating"]["SELL"]["hit_rate"] == 1.0
    matched = sum(bool(r["direction_matched"]) for r in rows[:3])
    assert (tr["evaluated"], tr["matched"], tr["hit_rate"]) == (3, matched, round(matched / 3, 4))
    assert tr["as_of"] == "2026-11-09"
    json.dumps(tr)


def test_target_reached_within_a_year(series):
    dates, closes, basis = series
    d = dates[40]
    p = close_on(series, d)
    window = [c for x, c in zip(dates, closes) if d < x and (track_record._days(d, x) or 0) <= 365]
    low, high = min(window), max(window)
    rows = track_record.evaluate([rec(d, "SELL", p, low + 1.0)], dates, closes)["reports"]
    assert rows[0]["target_reached"] is True
    rows = track_record.evaluate([rec(d, "SELL", p, low - 1.0)], dates, closes)["reports"]
    assert rows[0]["target_reached"] is False
    rows = track_record.evaluate([rec(d, "BUY", p, high + 1.0)], dates, closes)["reports"]
    assert rows[0]["target_reached"] is False


def test_one_record_per_date_and_no_prices(series):
    dates, closes, _ = series
    d = dates[10]
    p = close_on(series, d)
    tr = track_record.evaluate([rec(d, "BUY", p, p * 1.1), rec(d, "SELL", p, p * 0.9)], dates, closes)
    assert len(tr["reports"]) == 1 and tr["reports"][0]["rating"] == "SELL"  # the day's last render
    none = track_record.evaluate([rec(d, "BUY", p, p * 1.1)], [], [], "no cached market data")
    assert none["evaluated"] == 0 and none["hit_rate"] is None and none["reports"][0]["note"] == "no cached market data"


def test_for_ticker_reads_history_and_respects_the_switch(tmp_path, monkeypatch, series):
    dates, closes, _ = series
    assert track_record.for_ticker(tmp_path, FIXTURES, "TCS") is None  # history is off in tests
    monkeypatch.delenv(history.HISTORY_ENV, raising=False)
    assert track_record.for_ticker(tmp_path, FIXTURES, "TCS") is None  # no reports yet
    history.append(history.history_path(tmp_path, "TCS"), rec(dates[100], "REDUCE", closes[100], closes[100] * 0.97))
    tr = track_record.for_ticker(tmp_path, FIXTURES, "TCS")
    assert tr["evaluated"] == 1 and tr["reports"][0]["return_since"] == pytest.approx(closes[-1] / closes[100] - 1, abs=1e-4)
    line = track_record.one_line(tr)
    assert line.startswith("1 report(s): ") and f"last REDUCE {dates[100]}: " in line
    assert track_record.one_line(None) == ""
    both = track_record.combine({"TCS": tr, "X": None, "Y": tr})
    assert both["evaluated"] == 2 and both["by_rating"]["REDUCE"]["reports"] == 2
