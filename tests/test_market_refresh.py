"""Step 5: explicit refresh of the 10-year G-sec yield in config/market.json (mocked responses; no network)."""
import json
from datetime import date
from pathlib import Path

import pytest

from equity_agent import market_refresh as mr
from equity_agent.errors import DataValidationError, NetworkError

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "tests" / "fixtures" / "market"
CONFIG = ROOT / "config" / "market.json"
TODAY = date(2026, 12, 4)


def _ccil():
    return (SAMPLES / "ccil_tenorwise.html").read_text(encoding="utf-8")


def _rbi():
    return (SAMPLES / "rbi_weekly_rates.html").read_text(encoding="utf-8")


def _get(pages):
    calls = []

    def get(url):
        calls.append(url)
        page = pages[url]
        if isinstance(page, Exception):
            raise page
        return page
    get.calls = calls
    return get


def test_parse_ccil_takes_the_government_security_not_the_state_loan():
    q = mr.parse_ccil(_ccil())
    assert (q.yield_, q.as_of, q.security) == (pytest.approx(0.072967), "2026-12-03", "6.94% GS 2036")
    assert q.source_text == ("India 10-year G-sec yield 7.30% on 3-Dec-2026 (CCIL tenorwise indicative yields: "
                             "6.94% GS 2036)")
    with pytest.raises(DataValidationError, match="layout may have changed"):
        mr.parse_ccil("<html><table id='dtTable'><tr><td>03-12-2026</td><td>10Y</td>"
                      "<td>7.51% ANDHRA PRADESH SGS 2036</td><td>8.0497</td></tr></table></html>")
    with pytest.raises(DataValidationError):
        mr.parse_ccil("<html>Access Denied</html>")


def test_parse_rbi_weekly_par_yield():
    q = mr.parse_rbi(_rbi())
    assert (q.yield_, q.as_of) == (pytest.approx(0.0732), "2026-11-27")
    assert q.security == "10-Year G-Sec Par Yield (FBIL)" and "RBI" in q.source
    with pytest.raises(DataValidationError):
        mr.parse_rbi("<html><table><tr><td>nothing</td></tr></table></html>")


def test_fetch_uses_ccil_first_and_rbi_as_fallback():
    get = _get({mr.CCIL_URL: _ccil(), mr.RBI_URL: _rbi()})
    assert mr.fetch_gsec_yield(get=get, today=TODAY).source.startswith("CCIL") and get.calls == [mr.CCIL_URL]
    get = _get({mr.CCIL_URL: NetworkError("HTTP 403 from ccil"), mr.RBI_URL: _rbi()})
    q = mr.fetch_gsec_yield(get=get, today=TODAY)
    assert q.source.startswith("RBI") and get.calls == [mr.CCIL_URL, mr.RBI_URL]
    get = _get({mr.CCIL_URL: "<html>maintenance</html>", mr.RBI_URL: _rbi()})
    assert mr.fetch_gsec_yield(get=get, today=TODAY).as_of == "2026-11-27"


def test_fetch_never_guesses():
    both_down = _get({mr.CCIL_URL: NetworkError("HTTP 503 from ccil"), mr.RBI_URL: NetworkError("HTTP 503 from rbi")})
    with pytest.raises(NetworkError, match="ccil: .* rbi: "):
        mr.fetch_gsec_yield(get=both_down, today=TODAY)
    stale = _get({mr.CCIL_URL: _ccil(), mr.RBI_URL: _rbi()})
    with pytest.raises(DataValidationError, match="days old"):  # both quotes are too old a month later
        mr.fetch_gsec_yield(get=stale, today=date(2027, 1, 10))
    silly = _ccil().replace("7.2967", "72.967")
    with pytest.raises(DataValidationError, match="outside 3%-15%"):
        mr.fetch_gsec_yield(get=_get({mr.CCIL_URL: silly, mr.RBI_URL: NetworkError("HTTP 500")}), today=TODAY)


def test_propose_shows_old_and_new():
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    prop = mr.propose(cfg, mr.parse_ccil(_ccil()), TODAY)
    assert prop.old["gsec_10y_yield"] == 0.0722 and prop.old["risk_free_rate"] == 0.0535
    assert prop.new["gsec_10y_yield"] == 0.073 and prop.new["as_of"] == "2026-12-03"
    assert prop.new["risk_free_rate"] == round(0.073 - cfg["india_default_spread"], 4) == 0.0543
    assert prop.new["risk_free_source"].startswith("INR risk-free rate = 10Y G-sec yield 7.30% - India default "
                                                   "spread 1.87%")
    assert prop.changed and prop.blocked is None
    table = prop.table()
    assert "0.0722" in table and "0.073" in table and "2026-11-11" in table and "Trading Economics" in table
    assert any("Damodaran's Jan 2026 table" in n for n in prop.notes)  # 337 days old on 4 Dec 2026
    assert mr.damodaran_note(cfg, date(2026, 3, 1)) is None
    assert "name no table date" in mr.damodaran_note({"equity_risk_premium_source": "typed by hand"}, TODAY)
    with pytest.raises(DataValidationError, match="india_default_spread"):
        mr.propose({}, mr.parse_ccil(_ccil()), TODAY)


def test_refresh_is_a_dry_run_unless_asked(tmp_path):
    path = tmp_path / "market.json"
    original = CONFIG.read_text(encoding="utf-8")
    path.write_text(original, encoding="utf-8")
    get = _get({mr.CCIL_URL: _ccil()})
    prop = mr.refresh(path, get=get, today=TODAY)
    assert prop.changed and path.read_text(encoding="utf-8") == original  # nothing written

    mr.refresh(path, write=True, get=get, today=TODAY)
    text = path.read_text(encoding="utf-8")
    new, old = json.loads(text), json.loads(original)
    changed = {k for k in old if old[k] != new[k]}
    assert changed == {"as_of", "gsec_10y_yield", "gsec_10y_source", "risk_free_rate", "risk_free_source"}
    assert set(new) == set(old)
    assert (new["as_of"], new["gsec_10y_yield"], new["risk_free_rate"]) == ("2026-12-03", 0.073, 0.0543)
    assert new["risk_free_rate"] == round(new["gsec_10y_yield"] - new["india_default_spread"], 4)
    # only those five lines differ: the layout and every other byte are kept
    a, b = original.splitlines(), text.splitlines()
    assert len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 5
    # the engine still loads it, and a second refresh changes nothing
    from equity_agent.config import load_market_config

    assert load_market_config(path)["risk_free_rate"] == 0.0543
    assert mr.refresh(path, write=True, get=get, today=TODAY).changed is False
    assert path.read_text(encoding="utf-8") == text


def test_large_move_needs_force(tmp_path):
    path = tmp_path / "market.json"
    path.write_text(CONFIG.read_text(encoding="utf-8"), encoding="utf-8")
    jump = _ccil().replace("7.2967", "9.2967")
    get = _get({mr.CCIL_URL: jump})
    assert "repeat with --force" in mr.refresh(path, get=get, today=TODAY).blocked  # a dry run only reports it
    with pytest.raises(DataValidationError, match="repeat with --force"):
        mr.refresh(path, write=True, get=get, today=TODAY)
    assert json.loads(path.read_text(encoding="utf-8"))["gsec_10y_yield"] == 0.0722
    mr.refresh(path, write=True, force=True, get=get, today=TODAY)
    assert json.loads(path.read_text(encoding="utf-8"))["gsec_10y_yield"] == 0.093


def test_unexpected_file_layout_is_left_alone(tmp_path):
    path = tmp_path / "market.json"
    compact = json.dumps(json.loads(CONFIG.read_text(encoding="utf-8")))  # one line: keys not on their own lines
    path.write_text(compact, encoding="utf-8")
    with pytest.raises(DataValidationError, match="file not changed"):
        mr.refresh(path, write=True, get=_get({mr.CCIL_URL: _ccil()}), today=TODAY)
    assert path.read_text(encoding="utf-8") == compact


def test_script_dry_run_and_write(tmp_path, monkeypatch, capsys):
    import importlib.util

    spec = importlib.util.spec_from_file_location("refresh_market_inputs",
                                                  ROOT / "scripts" / "refresh_market_inputs.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    monkeypatch.setattr(mr, "_http_get", lambda url, timeout=30.0: _ccil())
    monkeypatch.setattr(mr, "date", type("D", (date,), {"today": classmethod(lambda cls: TODAY)}))
    path = tmp_path / "market.json"
    original = CONFIG.read_text(encoding="utf-8")
    path.write_text(original, encoding="utf-8")
    assert script.main(["--config", str(path)]) == 0
    out = capsys.readouterr().out
    assert "Dry run: nothing written" in out and "0.0722" in out and "0.073" in out
    assert path.read_text(encoding="utf-8") == original
    assert script.main(["--config", str(path), "--write"]) == 0
    assert json.loads(path.read_text(encoding="utf-8"))["gsec_10y_yield"] == 0.073
    monkeypatch.setattr(mr, "_http_get", lambda url, timeout=30.0: (_ for _ in ()).throw(NetworkError("HTTP 403")))
    assert script.main(["--config", str(path)]) == 5


def test_a_report_run_never_refreshes(monkeypatch, res_tata):
    """The refresh is not wired into the pipeline or the CLI: nothing there imports it, and the repository config
    is still the hand-typed one the fixtures were built on."""
    import equity_agent.cli as cli
    import equity_agent.pipeline as pipeline

    for module in (cli, pipeline):
        assert "market_refresh" not in Path(module.__file__).read_text(encoding="utf-8")
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    assert (cfg["as_of"], cfg["gsec_10y_yield"], cfg["risk_free_rate"]) == ("2026-11-11", 0.0722, 0.0535)
    assert res_tata.cfg["risk_free_rate"] == 0.0535
