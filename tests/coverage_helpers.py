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


# --------------------------------------------------------------------------- #
# A company type that is still rejected (exit 3), for the tests that need a "clean rejection"
# --------------------------------------------------------------------------- #
# Banks and NBFCs run through the lender model since step 4, so they are no longer a rejection. Insurers and
# financial holding / investment companies still are. No insurer page is captured: the page below is DERIVED from
# the old HDFCBANK fixture page (bank statement layout) with its name and its Screener classification rewritten
# to a life insurer, which is how Screener shows an insurer that uses the financial layout.
INSURER = "SAMPLELIFE"
INSURER_NAME = "Sample Life Insurance Co Ltd"
INSURER_PATH = (("Broad Sector", "Financial Services"), ("Sector", "Financial Services"),
                ("Broad Industry", "Insurance"), ("Industry", "Life Insurance"))


def insurer_page() -> str:
    soup = BeautifulSoup((FIXTURES / "HDFCBANK" / "consolidated" / "page.html").read_text(encoding="utf-8"),
                         "html.parser")
    links = [a for a in soup.find("section", id="peers").find_all("a", href=True) if a["href"].startswith("/market/")]
    assert len(links) == len(INSURER_PATH)
    for a, (_, text) in zip(links, INSURER_PATH):
        a.string = text
    soup.find("h1").string = INSURER_NAME
    return str(soup)


def add_insurer(cache_dir) -> Path:
    """Write the synthetic insurer's consolidated page into ``cache_dir`` (offline runs then reject it, exit 3)."""
    dst = Path(cache_dir) / INSURER / "consolidated"
    dst.mkdir(parents=True, exist_ok=True)
    (dst / "page.html").write_text(insurer_page(), encoding="utf-8")
    return dst.parent


_REJECTED_CACHE = []


def rejected_cache() -> Path:
    """A cache folder for the session: every industrial Screener fixture (linked, not copied) plus the synthetic
    insurer. Tests that ran ``HDFCBANK`` against the fixtures as their rejected ticker use this folder and
    ``INSURER`` instead."""
    import atexit
    import os
    import tempfile

    if not _REJECTED_CACHE:
        root = Path(tempfile.mkdtemp(prefix="equity-agent-fixtures-"))
        atexit.register(shutil.rmtree, root, True)
        for src in sorted(FIXTURES.iterdir()):
            if src.is_dir() and src.name != "HDFCBANK":
                os.symlink(src, root / src.name, target_is_directory=True)
        add_insurer(root)
        _REJECTED_CACHE.append(root)
    return _REJECTED_CACHE[0]
