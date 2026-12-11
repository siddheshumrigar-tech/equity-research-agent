import pytest

from equity_agent.errors import BankNotSupported, NetworkError, SymbolNotFound
from equity_agent.screener_client import ScreenerClient, is_bank_layout, parse_number, parse_schedule


@pytest.mark.parametrize("text,expected", [
    ("1,234", 1234.0), ("-39", -39.0), ("17%", 17.0), ("17.57%", 17.57), ("", None), (None, None),
    ("₹ 2,45,348 Cr.", 245348.0), ("+15%", 15.0), ("₹ 676", 676.0), ("-1,328", -1328.0), ("  ", None),
])
def test_parse_number(text, expected):
    assert parse_number(text) == expected


def test_parse_tatatech_page(raw_tata):
    assert raw_tata.name == "Tata Technologies Ltd"
    assert raw_tata.company_id == "1284568"
    assert raw_tata.consolidated is True
    assert raw_tata.website.startswith("https://www.tatatechnologies.com")
    assert raw_tata.bse_code == "544028"
    assert "company-logos" in raw_tata.logo_url
    assert raw_tata.sector_path[-1] == "IT Enabled Services"
    pl = raw_tata.tables["profit-loss"]
    assert pl.headers[:2] == ["Mar 2019", "Mar 2020"] and pl.headers[-1] == "TTM"
    assert pl.rows["Sales"][pl.headers.index("Mar 2025")] == 5168
    assert pl.schedules["Expenses"] == "Expenses"
    bs = raw_tata.tables["balance-sheet"]
    assert bs.rows["Total Assets"][bs.headers.index("Mar 2026")] == 8860


def test_schedules_loaded(raw_tata):
    exp = raw_tata.schedule("profit-loss", "Expenses")
    assert set(exp) == {"Material Cost", "Employee Cost", "Other Expenses"}
    assert exp["Material Cost"].is_percent
    assert exp["Material Cost"].amounts["Mar 2026"] == 967
    oa = raw_tata.schedule("balance-sheet", "Other Assets")
    assert oa["Trade receivables"].values["Mar 2026"] == 1187


def test_parse_schedule_skips_meta_keys():
    payload = {"Trade Payables": {"Mar 2025": "1,234", "Sep 2025": "", "setAttributes": {"class": "x"}},
               "Material Cost %": {"Mar 2025": "12.5%", "tooltips": {"Mar 2025": "₹1,390 Cr"}, "isExpandable": "x"}}
    out = parse_schedule(payload)
    assert out["Trade Payables"].values == {"Mar 2025": 1234.0, "Sep 2025": None}
    assert out["Material Cost"].amounts == {"Mar 2025": 1390.0}


def test_bank_layout_is_not_read_by_the_industrial_client(client):
    """``fetch_company`` reads the industrial layout only. For a page in the bank / financial layout it raises an
    error marked ``bank_layout``, which ``pipeline.analyse`` hands to the lender model; the message no longer says
    that banks are unsupported."""
    with pytest.raises(BankNotSupported) as exc:
        client.fetch_company("HDFCBANK")
    assert getattr(exc.value, "bank_layout", False) is True
    assert "bank / financial statement layout" in str(exc.value) and "not yet supported" not in str(exc.value)
    assert BankNotSupported.exit_code == 3


def test_invalid_symbol_text(client):
    with pytest.raises(SymbolNotFound):
        client.fetch_company("NOT A SYMBOL!")


def test_offline_cache_miss_is_network_error(client):
    with pytest.raises(NetworkError):
        client.fetch_company("NOSUCHCOMPANY")


class _Resp:
    def __init__(self, status, text=""):
        self.status_code = status
        self.text = text
        self.content = text.encode()


class _Session:
    def __init__(self):
        self.headers = {}
        self.calls = []

    def get(self, url, params=None, timeout=None):
        self.calls.append(url)
        return _Resp(404)


class _Stream:
    def __init__(self, body, length=None):
        self.status_code, self.body, self.closed = 200, body, False
        self.headers = {} if length is None else {"Content-Length": str(length)}

    def iter_content(self, size):
        return (self.body[i:i + size] for i in range(0, len(self.body), size))

    def close(self):
        self.closed = True


class _StreamSession(_Session):
    def __init__(self, resp):
        super().__init__()
        self.resp, self.kw = resp, None

    def get(self, url, params=None, timeout=None, **kw):
        self.calls.append(url)
        self.kw = kw
        return self.resp


@pytest.mark.parametrize("body,length,ok", [(b"x" * 100, None, True), (b"x" * 101, None, False),
                                            (b"x" * 10, 5000, False)])
def test_fetch_binary_with_a_cap_streams_and_stops(tmp_path, body, length, ok):
    from equity_agent.screener_client import DownloadTooLarge
    sess = _StreamSession(_Stream(body, length))
    c = ScreenerClient(cache_dir=tmp_path, session=sess, min_interval=0)
    if ok:
        assert c.fetch_binary("SBIN", "a.pdf", "https://x/a.pdf", max_bytes=100) == body
        assert (tmp_path / "SBIN" / "assets" / "a.pdf").read_bytes() == body
    else:
        with pytest.raises(DownloadTooLarge):
            c.fetch_binary("SBIN", "a.pdf", "https://x/a.pdf", max_bytes=100)
        assert not (tmp_path / "SBIN" / "assets" / "a.pdf").exists()
    assert sess.kw == {"stream": True} and sess.resp.closed


def test_unknown_symbol_404(tmp_path):
    sess = _Session()
    c = ScreenerClient(cache_dir=tmp_path, session=sess, min_interval=0)
    with pytest.raises(SymbolNotFound):
        c.fetch_company("NOSUCHCO")
    assert any("/company/NOSUCHCO/consolidated/" in u for u in sess.calls)
    assert any(u.endswith("/company/NOSUCHCO/") for u in sess.calls)


def test_bank_layout_detection(raw_tata):
    assert not is_bank_layout(raw_tata.tables)


# --------------------------------------------------------------------------- #
# Insurers and financial holding / investment companies (no bank layout, still unsupported)
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("path, kind", [
    (["Insurance", "Life Insurance"], "an insurer"),
    (["Insurance", "General Insurance"], "an insurer"),
    (["Financial Services", "Financial Services", "Insurance", "Life Insurance"], "an insurer"),
    (["Insurance", "Other Insurance Companies"], "an insurer"),
    (["Insurance", "Insurance Distributors"], None),  # a fee business (Medi Assist), not an underwriter
    (["Financial Technology (Fintech)", "Financial Technology (Fintech)"], None),  # PB Fintech (Policybazaar)
    (["Finance", "Holding Company"], "a financial holding company"),
    (["Finance", "Investment Company"], "an investment company"),
    (["Finance", "Non Banking Financial Company (NBFC)"], None),
    (["Capital Markets", "Exchange and Data Platform"], None),
    (["Capital Markets", "Asset Management Company"], None),
    (["Capital Markets", "Stockbroking & Allied"], None),
    (["Financial Services", "Financial Services", "Capital Markets", "Exchange and Data Platform"], None),
    (["Financial Services", "Financial Services", "Capital Markets", "Asset Management Company"], None),
    (["Financial Services", "Financial Services", "Capital Markets", "Stockbroking & Allied"], None),
    (["IT - Software", "Computers - Software & Consulting"], None),
    (["Information Technology", "Information Technology", "IT - Software", "Computers - Software & Consulting"], None),
    ([], None),
])
def test_unsupported_financial(path, kind):
    from equity_agent.screener_client import unsupported_financial

    assert unsupported_financial(path) == kind


def _client_with_path(monkeypatch, fixtures_dir, consolidated_path, standalone_path):
    """Offline client on the TCS fixture whose classification path is replaced (per view)."""
    from equity_agent import screener_client as sc

    real = sc.parse_company_page
    marker = "<!--standalone-view-->"

    def fake_parse(html, symbol=None):
        parsed = real(html.replace(marker, ""), symbol) if symbol is not None else real(html.replace(marker, ""))
        parsed["sector_path"] = list(standalone_path if marker in html else consolidated_path)
        return parsed

    class Client(sc.ScreenerClient):
        def fetch_page(self, symbol, consolidated):
            html = super().fetch_page("TCS", True)
            return html if consolidated else html + marker

    monkeypatch.setattr(sc, "parse_company_page", fake_parse)
    return Client(cache_dir=fixtures_dir, offline=True)


@pytest.mark.parametrize("path", [["Insurance", "Life Insurance"], ["Finance", "Holding Company"]])
def test_insurer_and_holding_company_rejected(monkeypatch, fixtures_dir, path):
    c = _client_with_path(monkeypatch, fixtures_dir, path, path)
    with pytest.raises(BankNotSupported) as exc:
        c.fetch_company("TCS")
    assert exc.value.exit_code == 3 and "not supported" in str(exc.value)


def test_classification_read_from_standalone_when_consolidated_has_none(monkeypatch, fixtures_dir):
    c = _client_with_path(monkeypatch, fixtures_dir, [], ["Insurance", "General Insurance"])
    with pytest.raises(BankNotSupported):
        c.fetch_company("TCS")


def test_operating_company_not_rejected(monkeypatch, fixtures_dir):
    c = _client_with_path(monkeypatch, fixtures_dir, [], [])
    assert c.fetch_company("TCS").name


@pytest.mark.parametrize("path, kept", [(["Insurance", "Life Insurance"], False), (["Finance", "Holding Company"], False),
                                         (["Insurance", "Insurance Distributors"], True), ([], True)])
def test_peer_snapshot_drops_unsupported_financials(monkeypatch, fixtures_dir, path, kept):
    from equity_agent import peers, screener_client as sc

    c = _client_with_path(monkeypatch, fixtures_dir, path, path)
    monkeypatch.setattr(peers, "parse_company_page", sc.parse_company_page)  # peers imported the name; use the patched one
    assert (peers.fetch_peer_snapshot(c, "TCS", True) is not None) == kept


@pytest.mark.parametrize("path, expected_sector, expected_industry", [
    # Exact live Screener classification paths verified for BSE/MCX, HDFCAMC and ANGELONE
    (["Capital Markets", "Exchange and Data Platform"], "Capital Markets", "Exchange and Data Platform"),
    (["Capital Markets", "Asset Management Company"], "Capital Markets", "Asset Management Company"),
    (["Capital Markets", "Stockbroking & Allied"], "Capital Markets", "Stockbroking & Allied"),
    (["Financial Services", "Financial Services", "Capital Markets", "Stockbroking & Allied"],
     "Financial Services", "Stockbroking & Allied"),
])
def test_non_lender_capital_markets_financials_run_through_industrial_model(
    monkeypatch, fixtures_dir, path, expected_sector, expected_industry
):
    """Exchanges, asset managers and brokers report in Screener's industrial layout under 'Capital Markets':
    they are accepted by ScreenerClient, kept as peers, and modelled by the industrial pipeline (exit 0),
    whereas if any of those paths appeared on a bank-layout page, bank.data.kind_from_path rejects it (exit 3)."""
    from equity_agent import peers, screener_client as sc
    from equity_agent.bank.data import kind_from_path
    from equity_agent.financials import build_financials
    from equity_agent.pipeline import analyse

    c = _client_with_path(monkeypatch, fixtures_dir, path, path)
    monkeypatch.setattr(peers, "parse_company_page", sc.parse_company_page)

    raw = c.fetch_company("TCS")
    assert raw.sector_path == path and not is_bank_layout(raw.tables)
    fin = build_financials(raw)
    assert (fin.sector, fin.industry) == (expected_sector, expected_industry)
    assert peers.fetch_peer_snapshot(c, "TCS", True) is not None

    res = analyse("TCS", cache_dir=fixtures_dir, offline=True, client=c)
    assert not getattr(res, "is_lender", False)
    assert (res.fin.sector, res.fin.industry) == (expected_sector, expected_industry)
    assert res.valuation.target_price > 0

    with pytest.raises(BankNotSupported) as exc:
        kind_from_path(path)
    assert exc.value.exit_code == 3 and "neither a bank nor a lending NBFC" in str(exc.value)
