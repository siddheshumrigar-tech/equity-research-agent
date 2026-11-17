"""Page templates, running header / footer, draft watermark and numbered exhibits."""
from __future__ import annotations

import io
from datetime import date
from xml.sax.saxutils import escape
from typing import List, Optional

from reportlab.lib import colors
from reportlab.lib.utils import ImageReader
from reportlab.platypus.doctemplate import ActionFlowable, NullActionFlowable, _ktAllow
from reportlab.platypus.flowables import PageBreak, UseUpSpace
from reportlab.platypus import (BaseDocTemplate, Flowable, Frame, KeepTogether, NextPageTemplate, PageTemplate,
                                Paragraph, Spacer)

from .styles import CONTENT_W, FONT, FONT_B, GUTTER, HALF_W, INK, MARGIN, MUTED, PAGE_H, PAGE_W, RS, c

FRONT_BAND_TOP = 14  # gap between the page edge and the top of the front-page band
FRONT_BAND_H = 46
FRONT_BAND_GAP = 12  # space between the bottom of the band and the first line of content
BODY_TOP = 44
FOOT_H = 34


class ReportDoc(BaseDocTemplate):
    """A4 document with three page templates: ``front`` (header band), ``body`` (one column), ``two_col``."""

    def __init__(self, path, res, theme, final: bool, **kw):
        super().__init__(str(path), pagesize=(PAGE_W, PAGE_H), leftMargin=MARGIN, rightMargin=MARGIN,
                         topMargin=BODY_TOP, bottomMargin=FOOT_H, title=f"{res.fin.name} - Equity Research",
                         author="equity-research-agent", **kw)
        self.res, self.theme, self.final = res, theme, final
        h_body = PAGE_H - BODY_TOP - FOOT_H
        front_top = FRONT_BAND_TOP + FRONT_BAND_H + FRONT_BAND_GAP
        front = Frame(MARGIN, FOOT_H, CONTENT_W, PAGE_H - front_top - FOOT_H, id="front", leftPadding=0,
                      rightPadding=0, topPadding=0, bottomPadding=0)
        body = Frame(MARGIN, FOOT_H, CONTENT_W, h_body, id="body", leftPadding=0, rightPadding=0, topPadding=0,
                     bottomPadding=0)
        left = Frame(MARGIN, FOOT_H, HALF_W, h_body, id="left", leftPadding=0, rightPadding=0, topPadding=0,
                     bottomPadding=0)
        right = Frame(MARGIN + HALF_W + GUTTER, FOOT_H, HALF_W, h_body, id="right", leftPadding=0, rightPadding=0,
                      topPadding=0, bottomPadding=0)
        contents = Frame(MARGIN, FOOT_H, CONTENT_W, h_body, id="contents", leftPadding=0, rightPadding=0,
                         topPadding=0, bottomPadding=0)
        self.addPageTemplates([
            PageTemplate(id="front", frames=[front], onPage=self._front_page),
            PageTemplate(id="contents", frames=[contents], onPage=self._body_page),
            PageTemplate(id="body", frames=[body], onPage=self._body_page),
            PageTemplate(id="two_col", frames=[left, right], onPage=self._body_page),
        ])
        self.front_height = PAGE_H - front_top - FOOT_H
        self.keepTogetherClass = KeepHeading
        self.layout: dict = {}
        self.sections: List[dict] = []

    def build(self, flowables, *args, **kw):
        """One layout pass (``multiBuild`` runs several for the contents page): page metrics and the section list
        start afresh each pass."""
        self.layout, self.sections = {}, []
        super().build(flowables, *args, **kw)

    def handle_keepWithNext(self, flowables):
        """reportlab skips container flowables when it ties a heading to what follows, so a heading before an
        exhibit could end a page. Here a heading run absorbs a kept exhibit (moving with it) or opens a large one
        (joining its title and first part)."""
        i = 0
        while i < len(flowables) and flowables[i].getKeepWithNext() and _ktAllow(flowables[i]):
            i += 1
        if i and i < len(flowables) and isinstance(flowables[i], KeepTogether):
            nxt = flowables[i]
            if isinstance(nxt, Group):
                flowables[i:i + 1] = list(nxt._content)
            else:
                heads = flowables[:i]
                mbe = getattr(self, "_multiBuildEdits", None)  # undone after each multiBuild pass
                for f in heads:
                    if mbe:
                        mbe((setattr, f, "keepWithNext", f.keepWithNext) if "keepWithNext" in f.__dict__
                            else (delattr, f, "keepWithNext"))
                    f.__dict__["keepWithNext"] = 0
                flowables[:i + 1] = [KeepHeading(heads + list(nxt._content))]
                return
        super().handle_keepWithNext(flowables)

    # ------------------------------------------------------------------ page-fill metrics
    def afterFlowable(self, flowable):
        """Record, per page, how far down each frame is used and the last flowable drawn on it."""
        fr = getattr(self, "frame", None)
        if fr is None or not hasattr(self, "pageTemplate"):
            return  # action flowables handled before the first page starts
        top = fr._y2 - fr._topPadding
        cap = fr._height - fr._topPadding - fr._bottomPadding
        page = self.layout.setdefault(self.page, {"page": self.page, "template": self.pageTemplate.id,
                                                  "frames": {}, "last": None})
        used = page["frames"].setdefault(fr.id, [0.0, cap])
        if isinstance(flowable, PageBreak):
            page["hard_break"] = True
        if isinstance(flowable, Paragraph) and getattr(flowable.style, "name", "") == "h1":
            self._section(flowable.getPlainText(), getattr(flowable, "height", 0) + 12)
        if not isinstance(flowable, (Spacer, ActionFlowable, UseUpSpace)):
            used[0] = max(used[0], top - fr._y)
            page["last"] = flowable_kind(flowable)
            page["last_text"] = flowable.getPlainText()[:60] if isinstance(flowable, Paragraph) else ""

    def _section(self, title: str, top_offset: float):
        """A section heading (h1): PDF bookmark (outline entry) and a contents entry on this page."""
        key = f"sec{len(self.sections) + 1}"
        self.canv.bookmarkHorizontal(key, 0, min(PAGE_H, self.frame._y + top_offset))
        self.canv.addOutlineEntry(title, key, level=0)
        self.notify("TOCEntry", (0, escape(title), self.page, key))
        self.sections.append({"title": title, "page": self.page, "key": key})

    def page_layout(self) -> List[dict]:
        """One row per page: template, share of the page's frame height used (0-1) and the last flowable's kind."""
        out = []
        for n in sorted(self.layout):
            p = self.layout[n]
            used = sum(u for u, _ in p["frames"].values())
            cap = sum(cp for _, cp in p["frames"].values())
            if p["template"] == "two_col" and len(p["frames"]) == 1:
                cap *= 2  # the right column was never reached
            out.append({"page": n, "template": p["template"], "fill": round(used / cap, 3) if cap else 0.0,
                        "last": p["last"], "last_text": p.get("last_text", ""),
                        "hard_break_after": p.get("hard_break", False)})
        return out

    # ------------------------------------------------------------------ decorations
    def _footer(self, cv):
        t = self.theme
        cv.setStrokeColor(c("D1D5DB"))
        cv.setLineWidth(0.4)
        cv.line(MARGIN, FOOT_H - 8, PAGE_W - MARGIN, FOOT_H - 8)
        cv.setFont(FONT, 6.2)
        cv.setFillColor(c(MUTED))
        src = "Sources: Screener.in (reported financials), yfinance (prices), model estimates."
        if self.final and self.res.narrative is not None:
            src += " Narrative and analyst inputs by the host agent, sourced on the Sources page."
        cv.drawString(MARGIN, FOOT_H - 17, src)
        cv.drawString(MARGIN, FOOT_H - 25, "Model-generated research for education; not investment advice and not a "
                                           "SEBI-registered research report. See Disclosures.")
        cv.setFont(FONT_B, 7)
        cv.setFillColor(c(INK))
        cv.drawRightString(PAGE_W - MARGIN, FOOT_H - 17, f"{cv.getPageNumber()}")

    def _watermark(self, cv):
        if self.final:
            return
        cv.saveState()
        cv.setFillColor(colors.Color(0.85, 0.15, 0.15, alpha=0.10))
        cv.setFont(FONT_B, 42)
        cv.translate(PAGE_W / 2, PAGE_H / 2)
        cv.rotate(35)
        cv.drawCentredString(0, 0, "DRAFT - narrative pending")
        cv.restoreState()

    def _front_page(self, cv, doc):
        t, f, v = self.theme, self.res.fin, self.res.valuation
        cv.saveState()
        top = PAGE_H - FRONT_BAND_TOP
        cv.setFillColor(c(t.band))
        cv.rect(0, top - FRONT_BAND_H, PAGE_W, FRONT_BAND_H, stroke=0, fill=1)
        x = MARGIN
        logo = self.res.palette.logo_png
        if logo:
            try:
                img = ImageReader(io.BytesIO(logo))
                iw, ih = img.getSize()
                h = FRONT_BAND_H - 14
                w = min(70, iw * h / ih)
                cv.setFillColor(colors.white)
                cv.roundRect(x, top - FRONT_BAND_H + 7, w + 8, h, 3, stroke=0, fill=1)
                cv.drawImage(img, x + 4, top - FRONT_BAND_H + 9, width=w, height=h - 4, preserveAspectRatio=True,
                             mask="auto")
                x += w + 16
            except Exception:
                pass
        cv.setFillColor(colors.white)
        cv.setFont(FONT_B, 10.5)
        cv.drawString(x, top - 19, "EQUITY RESEARCH  |  INDIA")
        cv.setFont(FONT, 7.6)
        cv.drawString(x, top - 32, f"{f.sector}  >  {f.industry}")
        stage = "Initiating coverage" if self.final else "Model draft (narrative pending)"
        cv.setFont(FONT_B, 8.5)
        cv.drawRightString(PAGE_W - MARGIN, top - 19, stage)
        cv.setFont(FONT, 7.6)
        cv.drawRightString(PAGE_W - MARGIN, top - 32, date.fromisoformat(v.valuation_date).strftime("%d %B %Y"))
        cv.restoreState()
        self._footer(cv)
        self._watermark(cv)

    def _body_page(self, cv, doc):
        t, f, v = self.theme, self.res.fin, self.res.valuation
        cv.saveState()
        y = PAGE_H - 24
        cv.setFillColor(c(t.accent_fill))
        cv.rect(MARGIN, y - 2, 3, 11, stroke=0, fill=1)
        cv.setFont(FONT_B, 8)
        cv.setFillColor(c(INK))
        cv.drawString(MARGIN + 7, y, f"{f.name} ({f.symbol})")
        cv.setFont(FONT, 7.4)
        cv.setFillColor(c(MUTED))
        cv.drawRightString(PAGE_W - MARGIN, y, f"{v.rating}  |  CMP {RS}{f.price:,.0f}  |  12m target {RS}"
                                               f"{v.target_price:,.0f}  |  {date.fromisoformat(v.valuation_date):%d %b %Y}")
        cv.setStrokeColor(c(t.accent))
        cv.setLineWidth(0.7)
        cv.line(MARGIN, y - 7, PAGE_W - MARGIN, y - 7)
        cv.restoreState()
        self._footer(cv)
        self._watermark(cv)


class Exhibits:
    """Numbers exhibits in order of appearance."""

    def __init__(self, theme):
        self.theme = theme
        self.n = 0
        self.titles: List[str] = []
        self.keys: dict = {}  # canonical chart key -> exhibit number (each chart is drawn once)

    def number(self, key: Optional[str]) -> Optional[int]:
        return self.keys.get(key) if key else None

    def reference(self, key: str, what: str = ""):
        """'See Exhibit N: title.' for a chart already drawn (``key`` must be registered)."""
        n = self.keys[key]
        return Paragraph(f"{what or 'See'} Exhibit {n}: {self.titles[n - 1]}.", self.theme.st["small"])

    def make(self, title: str, content, source: str = "Screener.in, model estimates", keep: bool = True,
             width: Optional[float] = None, key: Optional[str] = None):
        """Title, content and source. ``keep``: kept on one page when under ``KEEP_MAX`` of the frame height; a
        larger exhibit flows (its title stays with the first part, a table repeats its header). ``key``: the
        canonical chart key; a key already drawn returns a reference to that exhibit instead of a second copy."""
        if key and key in self.keys:
            ref = self.reference(key)
            return ref if keep else [ref]
        if key:
            self.keys[key] = self.n + 1
        self.n += 1
        self.titles.append(title)
        st = self.theme.st
        head = Paragraph(f"Exhibit {self.n}: {title}", st["exhibit"])
        head.keepWithNext = True  # never leave an exhibit title alone at the foot of a page
        parts = [head]
        parts += content if isinstance(content, list) else [content]
        parts.append(Paragraph(f"Source: {source}", st["source"]))
        parts.append(Spacer(1, 5))
        if not keep:
            return parts
        return KeepTogether(parts) if height_of(parts, width or CONTENT_W) <= KEEP_MAX * BODY_H else Group(parts)


BODY_H = PAGE_H - BODY_TOP - FOOT_H
KEEP_MAX = 0.45  # exhibits taller than this share of the frame are not kept on one page
MIN_PART = 60  # a heading moves to the next page unless this much of the flowable after it fits below it


def height_of(flowables, width: float) -> float:
    """Height of a list of flowables at ``width`` (as laid out in a fresh frame)."""
    h = 0.0
    for fl in flowables:
        _, fh = fl.wrap(width, BODY_H * 4)
        h += fh + fl.getSpaceBefore() + fl.getSpaceAfter()
    return h


class Group(KeepTogether):
    """A list of flowables that stays one story item but is never kept together (always splits into its parts)."""

    def split(self, aW, aH):
        # the leading no-op sends every part back through the document's keepWithNext handling
        return [NullActionFlowable()] + list(self._content)


class KeepHeading(KeepTogether):
    """The document's keepWithNext group (headings and exhibit titles with what follows). Kept whole when small;
    when the last flowable is a large one that can split, the headings only need room for its first part, so a long
    table starts under its title instead of leaving the rest of the page blank."""

    def split(self, aW, aH):
        if getattr(self, "_wrapInfo", None) != (aW, aH):
            self.wrap(aW, aH)
        if self._H > aH and len(self._content) > 1:
            *heads, last = self._content
            room = aH - height_of(heads, aW)
            if (room >= MIN_PART and height_of([last], aW) > KEEP_MAX * BODY_H
                    and not isinstance(last, KeepTogether) and len(last.split(aW, room) or []) >= 2):
                return list(self._content)
        return super().split(aW, aH)


HEADING_STYLES = ("headline", "h1", "h2", "h3", "exhibit")


def flowable_kind(fl) -> str:
    """'heading' for titles (and the rule under a section title), else the flowable's class name."""
    if isinstance(fl, HRule) or (isinstance(fl, Paragraph) and getattr(fl.style, "name", "") in HEADING_STYLES):
        return "heading"
    return type(fl).__name__


class HRule(Flowable):
    def __init__(self, width: float, colour: str, thickness: float = 0.8, space: float = 3):
        super().__init__()
        self.width, self.colour, self.thickness, self.space = width, colour, thickness, space

    def wrap(self, aw, ah):
        self._w = min(self.width, aw)
        return self._w, self.thickness + 2 * self.space

    def draw(self):
        self.canv.setStrokeColor(c(self.colour))
        self.canv.setLineWidth(self.thickness)
        self.canv.line(0, self.space, getattr(self, "_w", self.width), self.space)


def section_title(theme, text: str, number: Optional[int] = None):
    """Heading and rule, kept on the same page as the flowable that follows them."""
    st = theme.st
    label = f"{number}. {text}" if number is not None else text
    head, rule = Paragraph(label, st["h1"]), HRule(CONTENT_W, theme.accent, 0.8, 2)
    head.keepWithNext = rule.keepWithNext = True
    return [head, rule]


__all__ = ["ReportDoc", "Exhibits", "HRule", "section_title", "NextPageTemplate"]
