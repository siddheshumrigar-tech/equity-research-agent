"""Sector report from coverage mode (equity_agent/sector_report.py, CLI --sector-report): per-company rows from the
coverage entries and summaries, sums and medians over the non-financial companies, lenders listed with 'n/a' and
left out of the sums, failed tickers left out. Runs offline from tests/fixtures/screener (TCS and TATATECH are both
Screener sector 'Information Technology')."""
import copy
import json
from pathlib import Path
from statistics import median

import pytest
from pypdf import PdfReader

from equity_agent import cli, sector_report
from equity_agent.scores import VARIANT_LABELS

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "screener"
SYMBOLS = ("TCS", "TATATECH")


@pytest.fixture(scope="module")
def sector_run(tmp_path_factory):
    out = tmp_path_factory.mktemp("sector")
    code = cli.main(["--tickers", ",".join(SYMBOLS), "--offline", "--cache-dir", str(FIXTURES), "--output-dir",
                     str(out), "--no-pdf", "--sector-report"])
    return code, out


def _summary(out, sym):
    return json.loads((out / f"{sym}_summary.json").read_text(encoding="utf-8"))


def test_cli_writes_the_sector_report(sector_run):
    code, out = sector_run
    assert code == 0
    cov = json.loads((out / "coverage.json").read_text(encoding="utf-8"))
    assert cov["files"]["sector_report_json"] == "sector_report.json"
    assert "sector_report_pdf" not in cov["files"] and not (out / "sector_report.pdf").exists()  # --no-pdf
    data = json.loads((out / "sector_report.json").read_text(encoding="utf-8"))
    assert data["sector"] == "Information Technology" and data["sector_note"] is None
    assert len(data["companies"]) == 2 and {c["symbol"] for c in data["companies"]} == set(SYMBOLS)
    assert data["excluded"] == []


def test_aggregates_are_sums_and_medians_of_the_summaries(sector_run):
    _, out = sector_run
    data = json.loads((out / "sector_report.json").read_text(encoding="utf-8"))
    summ = {s: _summary(out, s) for s in SYMBOLS}
    agg = data["aggregates"]
    assert agg["companies"] == 2
    rev = sum(summ[s]["latest_year"]["revenue_cr"] for s in SYMBOLS)
    ebitda = sum(summ[s]["latest_year"]["ebitda_cr"] for s in SYMBOLS)
    assert agg["revenue_cr"] == pytest.approx(rev, abs=0.01)
    assert agg["ebitda_cr"] == pytest.approx(ebitda, abs=0.01)
    assert agg["net_profit_cr"] == pytest.approx(sum(summ[s]["latest_year"]["net_profit_cr"] for s in SYMBOLS),
                                                 abs=0.01)
    assert agg["ebitda_margin"] == pytest.approx(ebitda / rev, abs=1e-6)
    kr = {s: summ[s]["key_ratios"] for s in SYMBOLS}
    by_hand = lambda yr, k: (kr["TCS"][yr][k] + kr["TATATECH"][yr][k]) / 2  # median of two values
    assert agg["median_pe"] == pytest.approx(by_hand("latest", "pe"))
    assert agg["median_ev_ebitda"] == pytest.approx(by_hand("latest", "ev_ebitda"))
    assert agg["median_roe"] == pytest.approx(by_hand("latest", "roe"))
    assert agg["median_fy1_revenue_growth"] == pytest.approx(by_hand("fy1", "revenue_growth"))
    assert agg["median_upside"] == pytest.approx(median(summ[s]["valuation"]["upside"] for s in SYMBOLS))
    ratings = {}
    for s in SYMBOLS:
        ratings[summ[s]["valuation"]["rating"]] = ratings.get(summ[s]["valuation"]["rating"], 0) + 1
    assert agg["ratings"] == ratings


def test_company_rows_carry_key_ratios_and_health(sector_run):
    _, out = sector_run
    data = json.loads((out / "sector_report.json").read_text(encoding="utf-8"))
    for c in data["companies"]:
        s = _summary(out, c["symbol"])
        assert c["company_type"] == "industrial" and c["rating"] == s["valuation"]["rating"]
        assert c["key_ratios"]["latest"] == s["key_ratios"]["latest"]
        assert c["key_ratios"]["fy1"]["label"].endswith("E") and c["key_ratios"]["fy1"] == s["key_ratios"]["fy1"]
        assert c["health"]["variant_label"] == VARIANT_LABELS["z2"]  # IT services: Altman Z''
        assert set(c["health"]) >= {"alt_z", "alt_zone", "pio_f", "pio_zone", "ben_m", "ben_zone", "ohl_p",
                                    "ohl_zone", "slo_ratio", "slo_zone", "mon_c", "mon_zone"}
    ranked = [c["expected_total_return"] for c in data["companies"]]
    assert ranked == sorted(ranked, reverse=True) and [c["rank"] for c in data["companies"]] == [1, 2]


def test_summary_key_ratios_come_from_the_ratio_modules(res_tcs):
    from equity_agent.pipeline import key_ratios
    from equity_agent.ratios import annual, extended, multiples, operating_leverage

    kr = key_ratios(res_tcs)
    n = res_tcs.fin.n
    ext = extended(res_tcs)
    assert kr["latest"]["label"] == res_tcs.fin.year_labels[-1] and kr["fy1"]["label"] == res_tcs.forecast.year_labels[0]
    assert kr["latest"]["roe"] == pytest.approx(annual(res_tcs)["roe"][n - 1], abs=1e-6)
    assert kr["fy1"]["pe"] == pytest.approx(multiples(res_tcs, res_tcs.fin.price, ext)["pe"][n], abs=1e-6)
    assert kr["latest"]["dol"] == pytest.approx(operating_leverage(res_tcs, ext)["dol"][n - 1], abs=1e-6)
    assert kr["latest"]["net_debt_ebitda"] == pytest.approx(ext["net_debt_ebitda"][n - 1], abs=1e-6)
    sc = res_tcs.scores
    assert kr["health"]["alt_z"] == pytest.approx(sc.latest("alt_z"), abs=1e-6)
    assert kr["health"]["alt_zone"] == sc.latest("alt_zone") and kr["health"]["variant_label"] == sc.variant_label


def test_sector_pdf_has_the_title_and_both_symbols(sector_run, tmp_path):
    _, out = sector_run
    data = json.loads((out / "sector_report.json").read_text(encoding="utf-8"))
    path = sector_report.write_sector_pdf(tmp_path / "sector_report.pdf", data)
    reader = PdfReader(str(path))
    text = " ".join(" ".join((p.extract_text() or "").split()) for p in reader.pages)
    assert len(reader.pages) >= 2
    assert "Sector report: Information Technology" in text
    for sym in SYMBOLS:
        assert sym in text
    assert "Financial health" in text and "Disclaimer" in text


def test_lender_is_listed_with_na_and_left_out_of_the_sums(sector_run, tmp_path):
    _, out = sector_run
    cov = json.loads((out / "coverage.json").read_text(encoding="utf-8"))
    entries = copy.deepcopy(cov["tickers"])
    summaries = {e["symbol"]: _summary(out, e["symbol"]) for e in entries}
    lender = {"status": "ok", "company_type": "lender", "symbol": "AUBANK", "name": "AU Small Finance Bank",
              "sector": "Financials", "industry": "Banks", "market_cap_cr": 50000.0,
              "latest_year": {"fiscal_year": 2026, "net_interest_income_cr": 8000.0, "net_profit_cr": 2000.0},
              "valuation": {"rating": "BUY", "target_price": 900.0, "upside": 0.2, "expected_total_return": 0.21}}
    entries.append({"symbol": "AUBANK", "status": "ok", "name": lender["name"], "sector": "Financials",
                    "rating": "BUY", "target": 900.0, "price": 750.0, "upside": 0.2, "expected_total_return": 0.21,
                    "report_stage": "draft", "high_flags": [], "flags": {"model": [], "company": []}})
    entries.append({"symbol": "BADCO", "status": "failed", "exit_code": 5, "error_type": "NetworkError",
                    "message": "no network"})
    summaries["AUBANK"] = lender
    data = sector_report.build_from(entries, summaries)
    base = sector_report.build_from(cov["tickers"], {s: summaries[s] for s in SYMBOLS})
    row = next(c for c in data["companies"] if c["symbol"] == "AUBANK")
    assert row["company_type"] == "lender" and row["key_ratios"] is None and row["health"] is None
    assert row["latest_year"] is None and row["rating"] == "BUY"
    assert data["aggregates"] == base["aggregates"]  # the lender is not in the sums, medians or rating counts
    assert data["sector"] == "Information Technology" and "Financials (AUBANK)" in data["sector_note"]
    assert [e["symbol"] for e in data["excluded"]] == ["BADCO"]
    assert "BADCO" not in {c["symbol"] for c in data["companies"]}
    path = sector_report.write_sector_pdf(tmp_path / "mixed.pdf", data)
    text = " ".join(" ".join((p.extract_text() or "").split()) for p in PdfReader(str(path)).pages)
    assert "AUBANK" in text and "n/a" in text and "BADCO" in text


def test_mixed_fiscal_years_are_noted(sector_run, tmp_path):
    _, out = sector_run
    cov = json.loads((out / "coverage.json").read_text(encoding="utf-8"))
    summaries = {s: _summary(out, s) for s in SYMBOLS}
    same = sector_report.build_from(cov["tickers"], summaries)["aggregates"]
    fy = summaries["TCS"]["latest_year"]["fiscal_year"]
    assert same["fiscal_year_note"] is None and list(same["fiscal_years"]) == [str(fy)]
    assert sorted(same["fiscal_years"][str(fy)]) == sorted(SYMBOLS)
    summaries["TATATECH"] = copy.deepcopy(summaries["TATATECH"])
    summaries["TATATECH"]["latest_year"]["fiscal_year"] = fy - 1  # a lagging annual column
    data = sector_report.build_from(cov["tickers"], summaries)
    agg = data["aggregates"]
    assert agg["fiscal_years"] == {str(fy - 1): ["TATATECH"], str(fy): ["TCS"]}
    assert f"FY{(fy - 1) % 100:02d} (TATATECH)" in agg["fiscal_year_note"] and f"FY{fy % 100:02d} (TCS)" in agg[
        "fiscal_year_note"]
    assert agg["revenue_cr"] == same["revenue_cr"]  # still summed; the note says the years differ
    path = sector_report.write_sector_pdf(tmp_path / "mixed_years.pdf", data)
    text = " ".join(" ".join((p.extract_text() or "").split()) for p in PdfReader(str(path)).pages)
    assert "latest reported years differ" in text


def test_sector_report_with_a_single_ticker_is_a_usage_error(tmp_path):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--ticker", "TCS", "--offline", "--cache-dir", str(FIXTURES), "--output-dir", str(tmp_path),
                  "--sector-report"])
    assert exc.value.code == 2
