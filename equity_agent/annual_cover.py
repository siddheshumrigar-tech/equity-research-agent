"""Annual-report cover artwork for the PDF report's first page.

The newest annual report linked on the company's Screener page (``documents.parse_documents``) is downloaded and its
cover page found among the first ``SCAN_PAGES`` pages (a BSE filing usually starts with the exchange covering letter,
so the cover is page 2). On a designed annual-report cover the title and the year ("Annual Report 2025-26") are vector
text drawn over a raster artwork, so the largest page-covering image on that page is the artwork without the words:
it is taken as it is, cropped to the part on the page. No renderer or OCR is needed (none is a dependency here), and
the vector title cannot leak into the picture because it is not part of it (words inside the artwork, such as signage
in a photograph, stay). A cut-out artwork (an /SMask over a vector background, as on the TCS FY26 cover) has its
transparent parts filled with the mean colour of its opaque edge pixels, or of all its opaque pixels when few touch the
edge: the vector background is not in the raster.

A collage cover (several photos over a vector background, as on the HUL FY26 cover: seven placed images, none over
20% of the page) has no single artwork. Its placed images are then composed in paint order at their positions (any
rotation or flip; clipping paths are not applied) on a canvas filled with the page's background colour: the colour of
the largest filled vector path (by bounding box) when it covers ``BG_SHARE`` of the page, else white. Only images are
drawn, so the vector title stays out here too. Gradients and other vector art are not drawn; on the HUL cover the
blue background rectangle shows through a semi-transparent gradient image, as on the page.

A page is a cover when it has few words (``MAX_WORDS``) including a title word or a year range, at least one visible
text-showing operator and either an axis-aligned image XObject covering ``MIN_COVERAGE`` of the page with a short edge
of ``MIN_EDGE_PX`` pixels, or placed images whose composite covers ``MIN_COVERAGE`` of the page at a resolution (their
pixels per point, weighted by area) that gives the page a short edge of ``MIN_EDGE_PX`` pixels. A scanned filing
(visible image, invisible OCR text) is rejected: there the words are in the picture. Fallbacks: no annual-report link, a blocked host, offline with nothing cached, no such page, any error ->
``None`` and the report starts with its usual front page. The PDF download is capped at ``MAX_PDF_BYTES``.

Cache: ``<cache_dir>/<SYMBOL>/assets/ar_cover.json`` (url, title, period, page, status 'ok' or 'none', reason, size)
and ``ar_cover.jpg``; the downloaded ``annual_report.pdf`` is deleted after extraction. A result is reused while the
newest annual-report URL is unchanged; a filing that cannot be parsed ('error: <type>') or is over the cap
('too large') is cached as 'none' too, network failures are not cached. ``EQUITY_AGENT_AR_COVER=0`` switches the feature off.
"""
from __future__ import annotations

import io
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

ENV = "EQUITY_AGENT_AR_COVER"  # "0" = off
SCAN_PAGES = 6
MAX_WORDS = 40
MIN_COVERAGE = 0.5
MIN_EDGE_PX = 500
MAX_EDGE_PX = 1600
MAX_PDF_BYTES = 60 * 1024 * 1024
OPAQUE = 250  # alpha from which a pixel counts as opaque when choosing the fill of a cut-out
EDGE_SHARE = 0.25  # opaque share of the edge pixels from which their mean colour is the fill
BG_SHARE = 0.1  # page share from which the largest filled path's colour is a collage's background
# title words matched one by one (TCS's cover text extracts as '/A.caltnnual Report'), or a year range
TITLE_RE = re.compile(r"annual|integrated|report|20\d\d\s*[-\u2013]\s*\d{2,4}", re.I)
TEXT_OPS = (b"Tj", b"TJ", b"'", b'"')
PDF_NAME = "annual_report.pdf"
JSON_NAME = "ar_cover.json"
JPG_NAME = "ar_cover.jpg"


@dataclass
class AnnualCover:
    image: bytes  # JPEG
    width: int
    height: int
    period: Optional[str]
    title: str
    url: str
    page: int


def latest_annual_report(documents) -> Optional[dict]:
    """The newest annual report with a working scripted download (by FY number, else the first listed: Screener lists
    newest first)."""
    docs = [d for d in documents or [] if d.get("type") == "annual_report" and d.get("scripted_download") == "ok"
            and d.get("url")]
    if not docs:
        return None

    def fy(d):
        m = re.search(r"(\d{2,4})", str(d.get("period") or ""))
        return int(m.group(1)) % 100 if m else -1

    best = max(fy(d) for d in docs)
    return next(d for d in docs if fy(d) == best)


def _mult(m, n):
    """m x n for PDF matrices [a b c d e f] (m applied first)."""
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (a * a2 + b * c2, a * b2 + b * d2, c * a2 + d * c2, c * b2 + d * d2, e * a2 + f * c2 + e2,
            e * b2 + f * d2 + f2)


def _apply(m, x, y):
    a, b, c, d, e, f = m
    return a * x + c * y + e, b * x + d * y + f


def _bbox(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _colour(operands):
    """RGB of a fill-colour operator's operands (1 gray, 3 RGB, 4 CMYK components), None for a pattern or other."""
    if not operands or not all(isinstance(v, (int, float)) for v in operands):
        return None
    v = [min(max(float(x), 0.0), 1.0) for x in operands]
    if len(v) == 1:
        v = v * 3
    elif len(v) == 4:
        v = [(1 - x) * (1 - v[3]) for x in v[:3]]
    elif len(v) != 3:
        return None
    return tuple(round(x * 255) for x in v)


def _scan(page, reader):
    """(visible text ops, invisible text ops, [(image xobject, ctm)] in paint order, [((x0, y0, x1, y1), rgb)] of the
    filled paths in a known colour) of a page."""
    from pypdf.generic import ContentStream
    contents = page.get_contents()
    if contents is None:
        return 0, 0, [], []
    res = page.get("/Resources")
    res = res.get_object() if res is not None else {}
    xobjs = res.get("/XObject")
    xobjs = xobjs.get_object() if xobjs is not None else {}
    ctm, mode, fill, stack = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), 0, (0, 0, 0), []
    visible = invisible = 0
    placed, fills, path = [], [], []
    for operands, op in ContentStream(contents, reader).operations:
        if op == b"q":
            stack.append((ctm, mode, fill))
        elif op == b"Q":
            if stack:
                ctm, mode, fill = stack.pop()
        elif op == b"cm" and len(operands) == 6:
            ctm = _mult(tuple(float(v) for v in operands), ctm)
        elif op == b"Tr" and operands:
            mode = int(operands[0])
        elif op in TEXT_OPS:
            if mode == 3:
                invisible += 1
            else:
                visible += 1
        elif op == b"cs":
            fill = None if operands and operands[0] == "/Pattern" else (0, 0, 0)
        elif op in (b"g", b"rg", b"k", b"sc", b"scn"):
            fill = _colour(operands)
        elif op == b"re" and len(operands) == 4:
            x, y, w, h = (float(v) for v in operands)
            path += [_apply(ctm, x, y), _apply(ctm, x + w, y), _apply(ctm, x, y + h), _apply(ctm, x + w, y + h)]
        elif op in (b"m", b"l", b"c", b"v", b"y"):
            v = [float(x) for x in operands]
            path += [_apply(ctm, v[j], v[j + 1]) for j in range(0, len(v) - 1, 2)]
        elif op in (b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"S", b"s", b"n"):
            if path and fill is not None and op not in (b"S", b"s", b"n"):
                fills.append((_bbox(path), fill))
            path = []
        elif op == b"Do" and operands:
            xo = xobjs.get(operands[0]) if hasattr(xobjs, "get") else None
            xo = xo.get_object() if xo is not None else None
            if xo is None or xo.get("/Subtype") != "/Image":
                continue
            a, b, c, d = ctm[:4]
            if a * d - b * c == 0:
                continue  # a degenerate placement
            placed.append((xo, ctm))
    return visible, invisible, placed, fills


def _on_page(box, page_box) -> float:
    x0, y0, x1, y1 = box
    px0, py0, px1, py1 = page_box
    return max(0.0, min(x1, px1) - max(x0, px0)) * max(0.0, min(y1, py1) - max(y0, py0))


def _background(fills, page_box):
    """The page's background colour: that of the largest filled path (by its bounding box on the page) when it covers
    ``BG_SHARE`` of the page, else white (the paper)."""
    px0, py0, px1, py1 = page_box
    area = (px1 - px0) * (py1 - py0)
    best = max(((_on_page(box, page_box), rgb) for box, rgb in fills), default=(0.0, None), key=lambda t: t[0])
    return best[1] if best[1] is not None and best[0] >= BG_SHARE * area else (255, 255, 255)


def _collage(placed, fills, page_box):
    """RGB image of the page's placed images composed in paint order, at their positions (any rotation or flip), on
    the page's background colour (``_background``); None when they cover less than ``MIN_COVERAGE`` of the page or
    their resolution gives a short edge under ``MIN_EDGE_PX``. Vector text and paths are not drawn."""
    from PIL import Image, ImageStat
    px0, py0, px1, py1 = page_box
    pw, ph = px1 - px0, py1 - py0
    parts = []
    for xo, ctm in placed:
        w, h = int(xo.get("/Width", 0)), int(xo.get("/Height", 0))
        on = _on_page(_bbox([_apply(ctm, u, v) for u in (0, 1) for v in (0, 1)]), page_box)
        if w and h and on > 0 and not xo.get("/ImageMask"):
            parts.append((xo, ctm, (w * h / abs(ctm[0] * ctm[3] - ctm[1] * ctm[2])) ** 0.5, on))
    covered = sum(p[3] for p in parts)
    if pw <= 0 or ph <= 0 or covered < MIN_COVERAGE * pw * ph:  # the sum bounds the union: nothing decoded yet
        return None
    res = sum(r * on for _, _, r, on in parts) / covered  # pixels per point, weighted by the area on the page
    if res * min(pw, ph) < MIN_EDGE_PX:
        return None
    s = min(res, MAX_EDGE_PX / max(pw, ph))
    size = (max(1, round(pw * s)), max(1, round(ph * s)))
    canvas = Image.new("RGBA", size, (0, 0, 0, 0))
    for xo, (a, b, c, d, e, f), _, _ in parts:
        img = xo.decode_as_image().convert("RGBA")
        w, h = img.size
        det = a * d - b * c
        dx, dy = px0 - e, py1 - f
        # canvas pixel (X, Y) -> page (px0 + X/s, py1 - Y/s) -> image unit square (u, v) -> pixel (u w, (1 - v) h)
        coeffs = (w * d / (s * det), w * c / (s * det), w * (d * dx - c * dy) / det,
                  h * b / (s * det), h * a / (s * det), h * (1 - (a * dy - b * dx) / det))
        part = img.convert("RGBa").transform(size, Image.AFFINE, coeffs, resample=Image.BICUBIC).convert("RGBA")
        canvas.alpha_composite(part)
    alpha = canvas.getchannel("A")
    if ImageStat.Stat(alpha).mean[0] < MIN_COVERAGE * 255:
        return None
    out = Image.new("RGB", size, _background(fills, page_box))
    out.paste(canvas.convert("RGB"), mask=alpha)
    return out


def _flatten(img):
    """RGB image with transparent parts filled (see module doc), or None when nothing in it is opaque."""
    from PIL import Image, ImageChops, ImageDraw, ImageStat
    if img.mode not in ("RGBA", "LA", "PA") and "transparency" not in img.info:
        return img.convert("RGB")
    img = img.convert("RGBA")
    alpha = img.getchannel("A")
    if alpha.getextrema()[0] == 255:
        return img.convert("RGB")
    opaque = alpha.point(lambda v: 255 if v >= OPAQUE else 0)
    if opaque.getbbox() is None:
        return None
    w, h = img.size
    edge = Image.new("L", img.size, 0)
    ImageDraw.Draw(edge).rectangle((0, 0, w - 1, h - 1), outline=255)
    edge = ImageChops.multiply(edge, opaque)
    rgb = img.convert("RGB")
    mask = edge if edge.histogram()[255] >= EDGE_SHARE * max(2 * (w + h) - 4, 1) else opaque
    out = Image.new("RGB", img.size, tuple(round(v) for v in ImageStat.Stat(rgb, mask=mask).mean))
    out.paste(rgb, mask=alpha)
    return out


def extract_cover(pdf_bytes: bytes) -> tuple:
    """(PIL RGB image of the cover artwork, 1-based page number), or (None, reason) with reason 'no cover page',
    'no artwork image' or 'title text only invisible'. Transparent artwork is flattened (``_flatten``); a page
    without a single artwork image is tried as a collage (``_collage``)."""
    from PIL import Image, ImageOps
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(pdf_bytes))
    candidates = invisible_only = 0
    for i, page in enumerate(reader.pages[:SCAN_PAGES]):
        if int(page.get("/Rotate", 0) or 0) % 360:
            continue
        text = page.extract_text() or ""
        if len(text.split()) > MAX_WORDS or not TITLE_RE.search(text):
            continue
        candidates += 1
        visible, invisible, placed, fills = _scan(page, reader)
        mb = page.mediabox
        px0, py0, px1, py1 = float(mb.left), float(mb.bottom), float(mb.right), float(mb.top)
        area = (px1 - px0) * (py1 - py0)
        best = None
        for xo, (a, b, c, d, e, f) in placed:
            if b != 0 or c != 0:
                continue  # rotated or skewed placement: only part of a collage
            x0, y0, x1, y1, fx, fy = min(e, e + a), min(f, f + d), max(e, e + a), max(f, f + d), a < 0, d < 0
            cx0, cy0, cx1, cy1 = max(x0, px0), max(y0, py0), min(x1, px1), min(y1, py1)
            if cx1 <= cx0 or cy1 <= cy0 or area <= 0:
                continue
            cover = (cx1 - cx0) * (cy1 - cy0)
            if cover / area < MIN_COVERAGE or min(int(xo.get("/Width", 0)), int(xo.get("/Height", 0))) < MIN_EDGE_PX:
                continue
            if best is None or cover > best[0]:
                best = (cover, xo, (x0, y0, x1, y1), (cx0, cy0, cx1, cy1), fx, fy)
        if best is None:  # no single artwork: a collage of placed images, if they cover the page
            img = _collage(placed, fills, (px0, py0, px1, py1))
            if img is None:
                continue
            if not visible:
                invisible_only += 1
                continue
            return img, i + 1
        if not visible:
            invisible_only += 1  # a scan: the words are in the picture
            continue
        _, xo, (x0, y0, x1, y1), (cx0, cy0, cx1, cy1), fx, fy = best
        img = xo.decode_as_image()
        if fx:
            img = ImageOps.mirror(img)
        if fy:
            img = ImageOps.flip(img)
        w, h = img.size
        box = (round((cx0 - x0) / (x1 - x0) * w), round((y1 - cy1) / (y1 - y0) * h),
               round((cx1 - x0) / (x1 - x0) * w), round((y1 - cy0) / (y1 - y0) * h))
        if box != (0, 0, w, h):
            img = img.crop(box)
        img = _flatten(img)
        if img is None:
            continue  # a fully transparent image
        if max(img.size) > MAX_EDGE_PX:
            img.thumbnail((MAX_EDGE_PX, MAX_EDGE_PX), Image.LANCZOS)
        return img, i + 1
    if not candidates:
        return None, "no cover page"
    return None, "title text only invisible" if invisible_only else "no artwork image"


def get_annual_cover(symbol: str, documents: List[dict], client) -> Optional[AnnualCover]:
    """The cover artwork of the newest annual report (cached per URL), or None. Never raises."""
    try:  # the cover is decorative and must never fail a run
        if os.environ.get(ENV, "1") == "0":
            return None
        doc = latest_annual_report(documents)
        if doc is None:
            return None
        url, title, period = doc["url"], doc.get("title") or "", doc.get("period")
        assets = Path(client.cache_dir) / symbol.upper() / "assets"
        meta_path, jpg_path = assets / JSON_NAME, assets / JPG_NAME
        if meta_path.exists():
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if meta.get("url") == url:
                if meta.get("status") == "none":
                    return None
                if meta.get("status") == "ok" and jpg_path.exists():
                    return AnnualCover(image=jpg_path.read_bytes(), width=int(meta["width"]),
                                       height=int(meta["height"]), period=meta.get("period"),
                                       title=meta.get("title") or "", url=url, page=int(meta["page"]))
        if client.offline:
            return None
        from .screener_client import DownloadTooLarge
        try:
            data = client.fetch_binary(symbol, PDF_NAME, url, max_bytes=MAX_PDF_BYTES)
        except DownloadTooLarge:
            data, img, info = None, None, "too large"
        else:
            if data is None:
                return None  # a network failure: not cached, tried again next run
            try:
                img, info = extract_cover(data)
            except Exception as exc:  # a malformed or encrypted filing: cached so it is not downloaded again
                img, info = None, f"error: {type(exc).__name__}"
            finally:
                (assets / PDF_NAME).unlink(missing_ok=True)
        meta = {"url": url, "title": title, "period": period, "page": info if img is not None else None,
                "status": "ok" if img is not None else "none", "reason": None if img is not None else info,
                "width": img.size[0] if img is not None else None, "height": img.size[1] if img is not None else None}
        assets.mkdir(parents=True, exist_ok=True)
        cover = None
        if img is not None:
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=88)
            jpg_path.write_bytes(buf.getvalue())
            cover = AnnualCover(image=buf.getvalue(), width=img.size[0], height=img.size[1], period=period,
                                title=title, url=url, page=info)
        meta_path.write_text(json.dumps(meta, indent=1), encoding="utf-8")
        return cover
    except Exception:
        return None
