"""Helpers for the step 6 tests: an earlier saved state of a Screener fixture.

The earlier state is DERIVED from the fixture, not invented: the newest quarter column is removed from the
quarterly table of a copy of the cached page (every remaining figure is the fixture's). The annual tables and
schedules are left as they are, so only what depends on the newest quarter moves between the two states.
"""
import shutil
from pathlib import Path

from bs4 import BeautifulSoup

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "screener"


def drop_latest_quarter(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    table = soup.find("section", id="quarters").find("table", class_="data-table")
    table.find("thead").find_all("th")[-1].decompose()
    for tr in table.find("tbody").find_all("tr", recursive=False):
        tds = tr.find_all("td", recursive=False)
        if len(tds) > 1:
            tds[-1].decompose()
    return str(soup)


def copy_fixture(symbol: str, cache_dir: Path, earlier: bool = False) -> Path:
    """Copy a ticker's fixture into ``cache_dir``; ``earlier`` = the state before its newest quarter."""
    dst = Path(cache_dir) / symbol
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(FIXTURES / symbol, dst)
    if earlier:
        for page in dst.glob("*/page.html"):
            if page.parent.name in ("consolidated", "standalone"):
                page.write_text(drop_latest_quarter(page.read_text(encoding="utf-8")), encoding="utf-8")
    return dst
