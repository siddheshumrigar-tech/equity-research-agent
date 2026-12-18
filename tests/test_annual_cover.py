"""Annual-report cover artwork: extraction from synthetic filings, caching, and the extra first PDF page."""
import copy
import io
import json
import re
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfReader
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from equity_agent import annual_cover as ac
from equity_agent.screener_client import DownloadTooLarge

PW, PH = A4
TITLE = "Annual Report 2025-26"
GRAD_MIN = 120  # darkest channel value of the synthetic artwork
URL = "https://www.bseindia.com/bseplus/AnnualReport/500112/x.pdf"
DOC = {"type": "annual_report", "title": "Annual Report 2026", "date": None, "period": "FY26", "url": URL,
       "host": "www.bseindia.com", "provider": "bse", "scripted_download": "ok"}


def _gradient(w=600, h=850) -> Image.Image:
    g = Image.linear_gradient("L").resize((w, h)).point(lambda v: GRAD_MIN + v * 100 // 255)
    return Image.merge("RGB", (g, g, Image.new("L", (w, h), 230)))


def _letter(cv):
    words = ("The company hereby submits its annual report for the financial year to the exchange "
             "as required under the listing regulations ").split()
    text = [words[i % len(words)] for i in range(300)]
    y = PH - 60
    for i in range(0, 300, 12):
        cv.drawString(50, y, " ".join(text[i:i + 12]))
        y -= 14
    cv.showPage()


def _filing(image_box=(0, 0, PW, PH), img=None, invisible=False, letter=True, bg=None) -> bytes:
    """A covering letter, then a cover page: a raster artwork in ``image_box`` (an RGBA image gets an /SMask) over an
    optional vector background ``bg`` (RGB 0-1), and the title as vector text."""
    buf = io.BytesIO()
    cv = canvas.Canvas(buf, pagesize=A4)
    if letter:
        _letter(cv)
    if bg:
        cv.setFillColorRGB(*bg)
        cv.rect(0, 0, PW, PH, fill=1, stroke=0)
    if image_box:
        x, y, w, h = image_box
        img = img or _gradient()
        cv.drawImage(ImageReader(img), x, y, width=w, height=h, mask="auto" if img.mode == "RGBA" else None)
    t = cv.beginText(60, PH - 160)
    t.setFont("Helvetica-Bold", 40)
    if invisible:
        t.setTextRenderMode(3)
    t.setFillColorRGB(0, 0, 0)
    t.textLine(TITLE)
    cv.drawText(t)
    cv.showPage()
    cv.save()
    return buf.getvalue()


def _text_only() -> bytes:
    buf = io.BytesIO()
    cv = canvas.Canvas(buf, pagesize=A4)
    _letter(cv)
    _letter(cv)
    cv.save()
    return buf.getvalue()


# ---------------------------------------------------------------------------------------------- extraction
def test_extract_cover_takes_the_artwork_without_the_title():
    img, page = ac.extract_cover(_filing())
    assert page == 2
    assert max(img.size) <= ac.MAX_EDGE_PX and img.mode == "RGB"
    assert min(min(lo for lo, _ in img.getextrema()), 255) >= GRAD_MIN - 30  # the black title is not in it


def test_extract_cover_downscales_and_crops_to_the_page():
    big = _gradient(2000, 4000)  # drawn twice the page height, centred: the middle half is on the page
    img, page = ac.extract_cover(_filing(image_box=(0, -PH / 2, PW, 2 * PH), img=big, letter=False))
    assert page == 1
    assert img.size == (ac.MAX_EDGE_PX, ac.MAX_EDGE_PX)  # 2000 x 2000 on the page, then downscaled


def test_text_only_pages_have_no_cover():
    assert ac.extract_cover(_text_only()) == (None, "no cover page")
    assert ac.extract_cover(_filing(image_box=None)) == (None, "no artwork image")  # a title page without artwork


def test_invisible_title_text_is_a_scan():
    assert ac.extract_cover(_filing(invisible=True)) == (None, "title text only invisible")


CUT = (40, 60, 110)  # the cut-out's colour
FRAME = (20, 90, 160)  # the colour of an opaque frame along its edge


def _cutout(frame: bool) -> Image.Image:
    """White where transparent (as in the TCS FY26 cover image), an opaque block in the middle, optionally an opaque
    frame along the edge."""
    img = Image.new("RGBA", (600, 850), (255, 255, 255, 0))
    if frame:
        img.paste(FRAME + (255,), (0, 0, 600, 850))
        img.paste((255, 255, 255, 0), (40, 40, 560, 810))
    img.paste(CUT + (255,), (150, 200, 450, 650))
    return img


@pytest.mark.parametrize("frame,fill", [(False, CUT), (True, FRAME)])
def test_transparent_artwork_is_filled_not_white(frame, fill):
    pdf = _filing(img=_cutout(frame), bg=(0.1, 0.2, 0.5))
    assert "/SMask" in pdf.decode("latin-1")
    img, page = ac.extract_cover(pdf)
    assert page == 2 and img.mode == "RGB"
    assert max(hi for _, hi in img.getextrema()) < 200  # no white band survives
    for xy in ((0, 0), (img.width - 1, img.height - 1), (img.width // 2, 100)):
        assert all(abs(a - b) <= 2 for a, b in zip(img.getpixel(xy), fill))
    assert all(abs(a - b) <= 2 for a, b in zip(img.getpixel((img.width // 2, img.height // 2)), CUT))


def test_fully_transparent_artwork_is_no_artwork():
    img = Image.new("RGBA", (600, 850), (255, 255, 255, 0))
    assert ac.extract_cover(_filing(img=img)) == (None, "no artwork image")


@pytest.mark.parametrize("box,img", [((0, 0, PW, PH * 0.4), None), ((0, 0, PW, PH), "small")])
def test_small_images_are_not_artwork(box, img):
    img = _gradient(300, 420) if img == "small" else None
    assert ac.extract_cover(_filing(image_box=box, img=img)) == (None, "no artwork image")


TILES = [(200, 60, 60), (60, 180, 60), (60, 60, 200), (200, 200, 60)]  # top-left, top-right, bottom-left, -right
TOP = (230, 120, 230)  # a small tile painted last over the middle


def _collage_filing(parts, bg=None, invisible=False) -> bytes:
    """A covering letter, then a collage cover: ``parts`` [(image, x, y, w, h, rotate)] drawn in order over an optional
    vector background rectangle ``bg`` (RGB 0-1) on the lower 70% of the page, and the black vector title."""
    buf = io.BytesIO()
    cv = canvas.Canvas(buf, pagesize=A4)
    _letter(cv)
    if bg:
        cv.setFillColorRGB(*bg)
        cv.rect(0, 0, PW, PH * 0.7, fill=1, stroke=0)
    for img, x, y, w, h, rot in parts:
        cv.saveState()
        cv.translate(x, y)
        cv.rotate(rot)
        cv.drawImage(ImageReader(img), 0, 0, width=w, height=h, mask="auto" if img.mode == "RGBA" else None)
        cv.restoreState()
    t = cv.beginText(60, 60)
    t.setFont("Helvetica-Bold", 40)
    if invisible:
        t.setTextRenderMode(3)
    t.setFillColorRGB(0, 0, 0)
    t.textLine(TITLE)
    cv.drawText(t)
    cv.showPage()
    cv.save()
    return buf.getvalue()


def _tiles(px=(300, 420)):
    """Four tiles over the top 60% of the page (15% each, no single artwork), then a small one on top."""
    w, h = PW / 2, PH * 0.3
    boxes = [(0, PH - h), (w, PH - h), (0, PH - 2 * h), (w, PH - 2 * h)]
    parts = [(Image.new("RGB", px, col), x, y, w, h, 0) for col, (x, y) in zip(TILES, boxes)]
    return parts + [(Image.new("RGB", (100, 100), TOP), PW / 2 - 40, PH - h - 40, 80, 80, 0)]


def _near(a, b, tol=6):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


@pytest.mark.parametrize("bg,colour", [((0.2, 0.4, 0.6), (51, 102, 153)), (None, (255, 255, 255))])
def test_collage_cover_composes_the_images_on_the_background_colour(bg, colour):
    img, page = ac.extract_cover(_collage_filing(_tiles(), bg=bg))
    assert page == 2 and img.mode == "RGB"
    assert abs(img.width / img.height - PW / PH) < 0.01 and min(img.size) >= ac.MIN_EDGE_PX
    w, h = img.size
    for col, (fx, fy) in zip(TILES, [(0.25, 0.15), (0.75, 0.15), (0.25, 0.45), (0.75, 0.45)]):
        assert _near(img.getpixel((int(fx * w), int(fy * h))), col)
    assert _near(img.getpixel((w // 2, int(0.3 * h))), TOP)  # paint order: the last image is on top
    for xy in ((10, h - 10), (w // 2, int(0.8 * h)), (w - 10, int(0.65 * h))):
        assert _near(img.getpixel(xy), colour)  # outside the images: the page's background colour
    assert img.convert("L").getextrema()[0] >= 30  # the black vector title is not in it


def test_collage_cover_places_rotated_images():
    left_red = Image.new("RGB", (1000, 700), (220, 40, 40))
    left_red.paste((40, 40, 220), (500, 0, 1000, 700))  # right half blue
    # rotated 90 degrees counter-clockwise over the whole page: the image's left half lands on the lower half
    img, page = ac.extract_cover(_collage_filing([(left_red, PW, 0, PH, PW, 90)]))
    assert page == 2
    assert _near(img.getpixel((img.width // 2, int(img.height * 0.9))), (220, 40, 40))
    assert _near(img.getpixel((img.width // 2, int(img.height * 0.1))), (40, 40, 220))


def test_collage_transparent_parts_show_the_background():
    cut = Image.new("RGBA", (300, 420), (255, 255, 255, 0))
    cut.paste((200, 60, 60, 255), (100, 100, 200, 300))
    parts = [(cut if i == 0 else im, x, y, w, h, r) for i, (im, x, y, w, h, r) in enumerate(_tiles()[:4])]
    parts.append((Image.new("RGB", (300, 420), (60, 180, 60)), 0, PH * 0.1, PW / 2, PH * 0.3, 0))
    img, _ = ac.extract_cover(_collage_filing(parts, bg=(0.2, 0.4, 0.6)))
    assert _near(img.getpixel((5, 5)), (51, 102, 153))  # transparent corner of the first tile
    assert _near(img.getpixel((int(img.width * 0.25), int(img.height * 0.15))), (200, 60, 60))


def test_collage_rejections():
    assert ac.extract_cover(_collage_filing(_tiles()[:2])) == (None, "no artwork image")  # 30% of the page
    assert ac.extract_cover(_collage_filing(_tiles(px=(150, 210)))) == (None, "no artwork image")  # too coarse
    assert ac.extract_cover(_collage_filing(_tiles(), invisible=True)) == (None, "title text only invisible")


def test_latest_annual_report_picks_the_newest_downloadable_link():
    docs = [dict(DOC, period="FY25", url="https://a/25.pdf"), dict(DOC, period="FY27", url="https://a/27.pdf",
                                                                    scripted_download="blocked"),
            dict(DOC, period="FY26", url="https://a/26.pdf"), {"type": "concall", "url": "https://a/c"}]
    assert ac.latest_annual_report(docs)["url"] == "https://a/26.pdf"
    assert ac.latest_annual_report([dict(DOC, period=None, url="https://a/1"), dict(DOC, period=None)])["url"] \
        == "https://a/1"
    assert ac.latest_annual_report([dict(DOC, scripted_download="blocked")]) is None


# ---------------------------------------------------------------------------------------------- download and cache
class FakeClient:
    """``ScreenerClient.fetch_binary`` stand-in: writes the download to assets/<name> and counts calls."""

    def __init__(self, cache_dir, data, offline=False):
        self.cache_dir, self.data, self.offline, self.calls = Path(cache_dir), data, offline, 0

    def fetch_binary(self, symbol, name, url, max_bytes=None):
        self.calls += 1
        if self.data is None:
            return None
        if max_bytes is not None and len(self.data) > max_bytes:
            raise DownloadTooLarge(url)
        path = self.cache_dir / symbol.upper() / "assets" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.data)
        return self.data


def test_get_annual_cover_downloads_once_and_caches(tmp_path, monkeypatch):
    monkeypatch.delenv(ac.ENV, raising=False)
    cl = FakeClient(tmp_path, _filing())
    assets = tmp_path / "SBIN" / "assets"
    cov = ac.get_annual_cover("sbin", [DOC], cl)
    assert isinstance(cov, ac.AnnualCover) and cov.page == 2 and cov.period == "FY26" and cov.url == URL
    assert Image.open(io.BytesIO(cov.image)).format == "JPEG"
    meta = json.loads((assets / "ar_cover.json").read_text(encoding="utf-8"))
    assert meta["status"] == "ok" and meta["url"] == URL and (assets / "ar_cover.jpg").exists()
    assert not (assets / "annual_report.pdf").exists()
    again = ac.get_annual_cover("SBIN", [DOC], cl)
    assert cl.calls == 1 and again.image == cov.image and (again.width, again.height) == (cov.width, cov.height)
    # a newer annual report: fetched again
    ac.get_annual_cover("SBIN", [dict(DOC, url=URL + "?v=2")], cl)
    assert cl.calls == 2
    monkeypatch.setenv(ac.ENV, "0")
    assert ac.get_annual_cover("SBIN", [DOC], cl) is None


def test_get_annual_cover_offline_failed_and_negative_results(tmp_path, monkeypatch):
    monkeypatch.delenv(ac.ENV, raising=False)
    off = FakeClient(tmp_path, _filing(), offline=True)
    assert ac.get_annual_cover("SBIN", [DOC], off) is None and off.calls == 0
    failed = FakeClient(tmp_path, None)
    assert ac.get_annual_cover("SBIN", [DOC], failed) is None and failed.calls == 1
    assert not (tmp_path / "SBIN" / "assets" / "ar_cover.json").exists()
    plain = FakeClient(tmp_path, _text_only())
    assert ac.get_annual_cover("SBIN", [DOC], plain) is None
    meta = json.loads((tmp_path / "SBIN" / "assets" / "ar_cover.json").read_text(encoding="utf-8"))
    assert meta["status"] == "none" and meta["reason"] == "no cover page"
    assert ac.get_annual_cover("SBIN", [DOC], plain) is None and plain.calls == 1
    assert ac.get_annual_cover("SBIN", [], plain) is None
    broken = FakeClient(tmp_path / "b", b"not a pdf")
    assert ac.get_annual_cover("SBIN", [DOC], broken) is None  # errors never fail a run
    meta = json.loads((tmp_path / "b" / "SBIN" / "assets" / "ar_cover.json").read_text(encoding="utf-8"))
    assert meta["status"] == "none" and meta["reason"].startswith("error: ")
    assert not (tmp_path / "b" / "SBIN" / "assets" / "annual_report.pdf").exists()
    assert ac.get_annual_cover("SBIN", [DOC], broken) is None and broken.calls == 1  # not downloaded again


def test_get_annual_cover_skips_and_caches_an_oversized_filing(tmp_path, monkeypatch):
    monkeypatch.delenv(ac.ENV, raising=False)
    monkeypatch.setattr(ac, "MAX_PDF_BYTES", 100)
    big = FakeClient(tmp_path, _filing())
    assert ac.get_annual_cover("SBIN", [DOC], big) is None
    meta = json.loads((tmp_path / "SBIN" / "assets" / "ar_cover.json").read_text(encoding="utf-8"))
    assert meta["status"] == "none" and meta["reason"] == "too large"
    assert ac.get_annual_cover("SBIN", [DOC], big) is None and big.calls == 1


# ---------------------------------------------------------------------------------------------- report pages
def _cover() -> ac.AnnualCover:
    buf = io.BytesIO()
    _gradient().save(buf, "JPEG", quality=88)
    return ac.AnnualCover(image=buf.getvalue(), width=600, height=850, period="FY26", title="Annual Report 2026",
                          url=URL, page=2)


def _render(res, write, path, cover):
    res = copy.copy(res)
    res.ar_cover = cover
    write(path, res)
    return res, PdfReader(str(path))


def _has_image(page) -> bool:
    xobjs = page["/Resources"].get_object().get("/XObject") or {}
    return any(x.get_object().get("/Subtype") == "/Image" for x in xobjs.get_object().values())


def _check_pair(res, write, tmp_path):
    plain_res, plain = _render(res, write, tmp_path / "plain.pdf", None)
    cov_res, cov = _render(res, write, tmp_path / "cover.pdf", _cover())
    fin = res.fin
    assert len(cov.pages) == len(plain.pages) + 1
    first = cov.pages[0].extract_text()
    assert fin.name in first and fin.symbol in first and "Cover image:" in first
    assert not re.search(r"annual\s+report\s+\d{4}", first, re.I)
    assert _has_image(cov.pages[0])
    assert "EQUITY RESEARCH" in cov.pages[1].extract_text()
    assert cov_res.report_layout[0]["template"] == "ar_cover" and cov_res.report_layout[1]["template"] == "front"
    plain_first = plain.pages[0].extract_text()
    assert "EQUITY RESEARCH  |  INDIA" in plain_first and "Cover image:" not in plain_first
    assert plain_res.report_layout[0]["template"] == "front"
    assert res.ar_cover is None  # the shared fixture is not mutated


def test_industrial_report_gets_the_cover_page(res_tcs, tmp_path):
    from equity_agent.report.builder import write_report
    assert res_tcs.ar_cover is None  # offline fixtures: no cached cover
    _check_pair(res_tcs, write_report, tmp_path)


def test_lender_report_gets_the_cover_page(tmp_path):
    from lender_utils import lender_result
    from equity_agent.report.bank_builder import write_lender_report
    res = lender_result("SBIN")
    assert res.ar_cover is None
    _check_pair(res, write_lender_report, tmp_path)
