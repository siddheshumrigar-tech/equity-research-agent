"""Charts in one house style (brand colour + greys). Every function returns a PNG path or None."""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Sequence

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import Formatter, FuncFormatter, MaxNLocator  # noqa: E402

from .styles import RS  # noqa: E402

DPI = 200
GRID = "#E5E7EB"
INK = "#1F2937"
MUTED = "#6B7280"
PCT_MIN_SPAN = 4.0  # percentage points: a percent axis never spans less, so small moves are not magnified
X_MIN_SPAN = 0.5  # multiples (x)
LAKH = 1e5  # ₹ Cr values from 1 lakh crore up are shown in ₹ lakh Cr
TICK_STEPS = [1, 2, 2.5, 5, 10]


def tick_decimals(locs) -> int:
    """Fewest decimals (0-3) that print every tick exactly, so neighbouring ticks never share a label."""
    for d in range(4):
        if all(abs(round(t, d) - t) < 1e-9 * max(1.0, abs(t)) for t in locs):
            return d
    return 3


def axis_text(v: float, d: int, unit: str = "", thousands: bool = False) -> str:
    """Tick text with ``d`` decimals; a value that rounds to zero prints an unsigned zero."""
    v = 0.0 if round(v, d) == 0 else v
    return (f"{v:,.{d}f}" if thousands else f"{v:.{d}f}") + unit


class StepFormatter(Formatter):
    """Tick labels with decimals taken from the tick step (``tick_decimals``) and a unit suffix."""

    def __init__(self, unit: str = "", scale: float = 1.0, thousands: bool = False):
        self.unit, self.scale, self.thousands = unit, scale, thousands

    def __call__(self, v, pos=None):
        lo, hi = self.axis.get_view_interval()
        locs = [t / self.scale for t in self.axis.get_majorticklocs() if lo - 1e-9 <= t <= hi + 1e-9]
        return axis_text(v / self.scale, tick_decimals(locs or [v / self.scale]), self.unit, self.thousands)


def _widen(ax, which: str, span: float):
    get, put = (ax.get_ylim, ax.set_ylim) if which == "y" else (ax.get_xlim, ax.set_xlim)
    lo, hi = get()
    if hi - lo < span:
        mid = (lo + hi) / 2
        put(mid - span / 2, mid + span / 2)


def pct_axis(ax, which: str = "y", min_span: float = PCT_MIN_SPAN, nbins: int = 5):
    """Percent axis (values already x100): at least ``min_span`` pp, ticks on 1-2-2.5-5 steps, decimals from the
    step."""
    _widen(ax, which, min_span)
    axis = ax.yaxis if which == "y" else ax.xaxis
    axis.set_major_locator(MaxNLocator(nbins=nbins, steps=TICK_STEPS))
    axis.set_major_formatter(StepFormatter("%"))


def x_axis(ax, which: str = "y", min_span: float = X_MIN_SPAN, nbins: int = 4):
    """Multiple axis ("2.5x")."""
    _widen(ax, which, min_span)
    axis = ax.yaxis if which == "y" else ax.xaxis
    axis.set_major_locator(MaxNLocator(nbins=nbins, steps=TICK_STEPS))
    axis.set_major_formatter(StepFormatter("x"))


def _percentile(xs: List[float], q: float) -> float:
    """Linear-interpolation percentile (numpy's default, Excel PERCENTILE.INC)."""
    s = sorted(xs)
    k = (len(s) - 1) * q
    i = int(k)
    return s[i] if i + 1 >= len(s) else s[i] + (s[i + 1] - s[i]) * (k - i)


def peer_band(others: Sequence[Sequence[Optional[float]]], n: int, lo_q: float = 0.10, hi_q: float = 0.90):
    """Per year: the peers' 10th and 90th percentile (None with fewer than 2 peer values that year)."""
    lo, hi = [], []
    for i in range(n):
        xs = [o[i] for o in others if i < len(o) and o[i] is not None]
        lo.append(_percentile(xs, lo_q) if len(xs) >= 2 else None)
        hi.append(_percentile(xs, hi_q) if len(xs) >= 2 else None)
    return lo, hi


def rs_axis(ax, values, which: str = "y", unit: str = "Cr") -> str:
    """₹ axis: ticks in ₹ Cr, or ₹ lakh Cr from 1 lakh crore up; the unit goes in the axis label (never "k").
    Returns the label."""
    big = max([abs(v) for v in values if v is not None] or [0])
    scale, lab = (LAKH, f"{RS} lakh {unit}") if unit == "Cr" and big >= LAKH else (1.0, f"{RS} {unit}")
    axis = ax.yaxis if which == "y" else ax.xaxis
    axis.set_major_locator(MaxNLocator(nbins=5, steps=TICK_STEPS))
    axis.set_major_formatter(StepFormatter("", scale, thousands=True))
    (ax.set_ylabel if which == "y" else ax.set_xlabel)(lab, fontsize=5.8)
    return lab


def _style():
    plt.rcParams.update({
        "font.family": "DejaVu Sans", "font.size": 7, "axes.titlesize": 7.5, "axes.labelsize": 6.8,
        "xtick.labelsize": 6.3, "ytick.labelsize": 6.3, "legend.fontsize": 6.2, "axes.edgecolor": "#9CA3AF",
        "axes.linewidth": 0.6, "xtick.color": MUTED, "ytick.color": MUTED, "axes.labelcolor": MUTED,
        "xtick.major.size": 2, "ytick.major.size": 0, "axes.spines.top": False, "axes.spines.right": False,
        "axes.spines.left": False, "legend.frameon": False,
    })


class Charts:
    def __init__(self, theme, out_dir: Path):
        _style()
        self.t = theme
        self.dir = Path(out_dir)
        self.P = "#" + theme.brand
        self.D = "#" + theme.chart[1]
        self.L = "#" + theme.chart[3]
        self.G = "#9CA3AF"

    def _fig(self, w_pt: float, h_pt: float, ncols: int = 1):
        fig, ax = plt.subplots(1, ncols, figsize=(w_pt / 72, h_pt / 72))
        return fig, ax

    def _ax(self, ax, ylab: Optional[str] = None):
        ax.grid(axis="y", color=GRID, lw=0.5)
        ax.set_axisbelow(True)
        if ylab:
            ax.set_ylabel(ylab)

    def _save(self, fig, name: str) -> str:
        p = self.dir / f"{name}.png"
        fig.tight_layout(pad=0.3)
        fig.savefig(p, dpi=DPI)
        plt.close(fig)
        return str(p)

    # ------------------------------------------------------------------ charts
    def price_vs_index(self, name, dates, close, index, w, h, label="Stock", bench="Nifty 50") -> Optional[str]:
        if len(close) < 20:
            return None
        fig, ax = self._fig(w, h)
        s0, i0 = close[0], index[0]
        x = range(len(close))
        ax.plot(x, [p / s0 * 100 for p in close], color=self.P, lw=1.3, label=label)
        ax.plot(x, [p / i0 * 100 for p in index], color=self.G, lw=1.0, label=bench)
        ax.axhline(100, color=GRID, lw=0.6)
        step = max(1, len(dates) // 4)
        ax.set_xticks(list(x)[::step])
        ax.set_xticklabels([dates[k][2:7] for k in range(0, len(dates), step)])
        self._ax(ax)
        ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2, handlelength=1.2, borderaxespad=0.2)
        return self._save(fig, name)

    def technical(self, name, dates, close, sma50, sma200, rsi, supports, resistances, w, h,
                  label="Close", bb_upper=None, bb_lower=None, macd=None, macd_signal=None) -> Optional[str]:
        """Price with 50/200-day averages and support / resistance lines, RSI(14) in a panel below; with
        ``macd`` / ``macd_signal`` a third MACD panel, with ``bb_upper`` / ``bb_lower`` a Bollinger band."""
        if len(close) < 20:
            return None
        from datetime import datetime

        nan = float("nan")
        x = list(range(len(close)))
        clean = lambda vals: [nan if v is None else v for v in vals]
        if macd is not None:
            fig, (ax, ax2, ax3) = plt.subplots(3, 1, figsize=(w / 72, h / 72), sharex=True,
                                               gridspec_kw={"height_ratios": [3, 1, 1], "hspace": 0.08})
        else:
            fig, (ax, ax2) = plt.subplots(2, 1, figsize=(w / 72, h / 72), sharex=True,
                                          gridspec_kw={"height_ratios": [3, 1], "hspace": 0.08})
            ax3 = None
        if bb_upper is not None and bb_lower is not None:
            ax.fill_between(x, clean(bb_lower), clean(bb_upper), color=self.P, alpha=0.12, lw=0,
                            label="Bollinger (20, 2)")
        ax.plot(x, close, color=self.P, lw=1.2, label=label)
        ax.plot(x, clean(sma50), color=INK, lw=0.9, label="50-day average")
        ax.plot(x, clean(sma200), color=self.G, lw=0.9, ls="--", label="200-day average")
        marks = [(lvl, f"R{k + 1} {RS}{lvl:,.0f}", "#B91C1C") for k, lvl in enumerate(resistances)]
        marks += [(lvl, f"S{k + 1} {RS}{lvl:,.0f}", "#15803D") for k, lvl in enumerate(supports)]
        for lvl, _, col in marks:
            ax.axhline(lvl, color=col, ls=":", lw=0.7)
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
        # labels in the right margin, nudged apart so close levels stay legible
        lo, hi = ax.get_ylim()
        gap = (hi - lo) * 0.05
        placed: List[float] = []
        for lvl, text, col in sorted(marks):
            y = max(lvl, placed[-1] + gap) if placed else lvl
            placed.append(y)
            ax.annotate(text, xy=(len(x) - 1, lvl), xytext=(len(x) + len(x) * 0.012, y), textcoords="data",
                        color=col, fontsize=5.8, va="center", ha="left", annotation_clip=False)
        self._ax(ax)
        ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=4 if bb_upper is not None else 3, handlelength=1.6,
                  borderaxespad=0.2)
        ax2.plot(x, clean(rsi), color=INK, lw=0.8)
        ax2.axhline(70, color="#B91C1C", ls="--", lw=0.6)
        ax2.axhline(30, color="#15803D", ls="--", lw=0.6)
        ax2.set_ylim(0, 100)
        ax2.set_yticks([30, 50, 70])
        ax2.set_ylabel("RSI(14)")
        self._ax(ax2)
        bottom = ax2
        if ax3 is not None:
            m, s = clean(macd), clean(macd_signal or [None] * len(macd))
            hist = [a - b for a, b in zip(m, s)]
            ax3.bar(x, [0.0 if v != v else v for v in hist], width=0.8, lw=0,
                    color=["#15803D" if v == v and v >= 0 else "#B91C1C" for v in hist], alpha=0.45)
            ax3.plot(x, m, color=INK, lw=0.8, label="MACD")
            ax3.plot(x, s, color=self.P, lw=0.8, ls="--", label="Signal")
            ax3.axhline(0, color=MUTED, lw=0.5)
            ax3.set_ylabel("MACD")
            self._ax(ax3)
            ax3.legend(loc="upper left", ncol=2, fontsize=5.5, frameon=False, handlelength=1.2, borderaxespad=0.1)
            bottom = ax3
        # a tick at the first session of every other month
        ticks, labs, prev = [], [], None
        for i, d in enumerate(dates):
            try:
                dt = datetime.strptime(str(d)[:10], "%Y-%m-%d")
            except ValueError:
                continue
            if prev is not None and dt.month != prev and dt.month % 2 == 1:
                ticks.append(i)
                labs.append(dt.strftime("%b %y"))
            prev = dt.month
        bottom.set_xticks(ticks)
        bottom.set_xticklabels(labs)
        bottom.set_xlim(0, len(x) - 1)
        p = self.dir / f"{name}.png"
        fig.subplots_adjust(left=0.07, right=0.91, top=0.93, bottom=0.07)
        fig.savefig(p, dpi=DPI)
        plt.close(fig)
        return str(p)

    def bars_line(self, name, labels, bars, line, n_actual, w, h, bar_label, line_label, line_pct=True) -> str:
        fig, ax = self._fig(w, h)
        cols = [self.D] * n_actual + [self.L] * (len(labels) - n_actual)
        ax.bar(labels, bars, color=cols, width=0.65, label=bar_label)
        rs_axis(ax, bars)
        self._ax(ax)
        ax2 = ax.twinx()
        nan = float("nan")
        ax2.plot(labels, [nan if v is None else (v * 100 if line_pct else v) for v in line], color=INK, marker="o",
                 ms=2.2, lw=1.0, label=line_label)
        ax2.spines["right"].set_visible(False)
        ax2.tick_params(labelsize=6.2, colors=MUTED, length=0)
        # headroom so the legend above the plot never sits on the tallest bar or the highest point
        top = max([b for b in bars if b is not None] or [0])
        if top > 0:
            ax.set_ylim(top=top * 1.15)
        lv = [v * 100 if line_pct else v for v in line if v is not None]
        if lv:
            lo, hi = min(lv), max(lv)
            span = max(hi - lo, PCT_MIN_SPAN if line_pct else 0) or abs(hi) or 1
            ax2.set_ylim(lo - 0.1 * span, hi + 0.2 * span)
        if line_pct:
            pct_axis(ax2)
        ax.tick_params(axis="x", rotation=90 if len(labels) > 10 else 0)
        h1, l1 = ax.get_legend_handles_labels()
        h2, l2 = ax2.get_legend_handles_labels()
        ax.legend(h1 + h2, l1 + l2, loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2, handlelength=1.2,
                  borderaxespad=0.2)
        return self._save(fig, name)

    def lines(self, name, labels, series: Sequence[tuple], w, h, pct=True, split: Optional[int] = None,
              legend_cols=3, hlines: Sequence[tuple] = ()) -> str:
        """``hlines`` = [(value, label)] reference lines in the same units as the series."""
        fig, ax = self._fig(w, h)
        palette = [self.P, INK, self.G, self.L]
        nan = float("nan")
        for k, (lab, vals) in enumerate(series):
            ys = [nan if v is None else (v * 100 if pct else v) for v in vals]
            ax.plot(labels, ys, color=palette[k % len(palette)], marker="o", ms=2, lw=1.1, label=lab)
        if split is not None and 0 < split < len(labels):
            ax.axvline(split - 0.5, color=MUTED, ls=":", lw=0.7)
        for val, lab in hlines:
            y = val * 100 if pct else val
            ax.axhline(y, color="#B91C1C", ls="--", lw=0.8)
            ax.text(len(labels) - 1, y, f" {lab}", color="#B91C1C", fontsize=5.8, va="bottom", ha="right")
        if pct:
            pct_axis(ax)
        self._ax(ax)
        ax.tick_params(axis="x", rotation=90 if len(labels) > 10 else 0)
        # legend above the plot so it never covers a line
        ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=legend_cols, handlelength=1.2, borderaxespad=0.2)
        return self._save(fig, name)

    def bars(self, name, labels, values, w, h, n_actual: Optional[int] = None, pct=False, colours=None,
             rotation: Optional[int] = None) -> str:
        fig, ax = self._fig(w, h)
        if colours is None:
            na = len(labels) if n_actual is None else n_actual
            colours = [self.D] * na + [self.L] * (len(labels) - na)
        ax.bar(labels, [v * 100 if pct else v for v in values], color=colours, width=0.65)
        ax.axhline(0, color=MUTED, lw=0.5)
        if pct:
            pct_axis(ax)
        else:
            rs_axis(ax, values)
        self._ax(ax)
        ax.tick_params(axis="x", rotation=rotation if rotation is not None else 90 if len(labels) > 10 else 0)
        return self._save(fig, name)

    def grouped_bars(self, name, labels, series: Sequence[tuple], w, h, n_actual: Optional[int] = None) -> str:
        """Side-by-side bars per label; forecast columns (index >= n_actual) in lighter shades."""
        fig, ax = self._fig(w, h)
        k = max(1, len(series))
        width = 0.8 / k
        na = len(labels) if n_actual is None else n_actual
        dark, light = [self.D, self.G, INK], [self.L, "#D1D5DB", "#9CA3AF"]
        x = list(range(len(labels)))
        for j, (lab, vals) in enumerate(series):
            cols = [dark[j % 3] if i < na else light[j % 3] for i in x]
            ax.bar([i + (j - (k - 1) / 2) * width for i in x], [v if v is not None else 0 for v in vals],
                   width=width * 0.95, color=cols, label=lab)
        ax.set_xticks(x)
        ax.set_xticklabels(labels)
        ax.axhline(0, color=MUTED, lw=0.5)
        rs_axis(ax, [v for _, vals in series for v in vals])
        self._ax(ax)
        ax.tick_params(axis="x", rotation=90 if len(labels) > 10 else 0)
        ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=len(series), handlelength=1.2, borderaxespad=0.2)
        return self._save(fig, name)

    def pe_band(self, name, labels, values, median: float, current: Optional[float], w, h,
                base: Optional[float] = None, decimals: int = 0) -> Optional[str]:
        """Fiscal-year-end P/E bars, the current P/E, the median and the base (target) multiple as reference lines.
        ``decimals``: decimals of the multiples (0 for a P/E; a price-to-book band passes 1)."""
        d = decimals
        if not values:
            return None
        labs, vals = list(labels), list(values)
        cols = [self.D] * len(vals)
        if current:
            labs.append("Now")
            vals.append(current)
            cols.append(self.P)
        fig, ax = self._fig(w, h)
        ax.bar(labs, vals, color=cols, width=0.6)
        for i, v in enumerate(vals):
            ax.text(i, v, f"{v:.{d}f}x", ha="center", va="bottom", fontsize=5.8, color=INK)
        ax.axhline(median, color="#B91C1C", ls="--", lw=0.8, label=f"Median of fiscal year-ends {median:.{d}f}x")
        if base is not None:
            ax.axhline(base, color=INK, ls=":", lw=0.8, label=f"Target multiple {base:.{d}f}x")
        ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), handlelength=1.6, borderaxespad=0.2, ncol=2)
        ax.set_ylim(0, max(vals + [median]) * 1.15)
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.{d}f}x"))
        self._ax(ax)
        return self._save(fig, name)

    def peer_bars(self, name, names: Sequence[str], values: Sequence[Optional[float]], highlight: int,
                  median: Optional[float], w, h, unit: str = "pct") -> str:
        """Horizontal bars, one per company; the subject (index ``highlight``) in the brand colour.

        ``unit``: "pct" = fractions shown as %, "pctpt" = numbers already in %, "x" = multiples."""
        scale = 100 if unit == "pct" else 1
        fmt = (lambda v: axis_text(v, 1, "x")) if unit == "x" else (lambda v: axis_text(v, 1, "%"))
        rows = [(n, v * scale, i == highlight) for i, (n, v) in enumerate(zip(names, values)) if v is not None]
        fig, ax = self._fig(w, h)
        if not rows:
            ax.axis("off")
            return self._save(fig, name)
        ys = list(range(len(rows)))[::-1]
        ax.barh(ys, [v for _, v, _ in rows], color=[self.P if hi else "#D1D5DB" for _, _, hi in rows], height=0.62)
        lo = min(0.0, min(v for _, v, _ in rows))
        hi_v = max(0.0, max(v for _, v, _ in rows))
        span = (hi_v - lo) or 1
        for y, (_, v, hi) in zip(ys, rows):
            ax.text(v + (0.02 * span if v >= 0 else -0.02 * span), y, fmt(v), va="center",
                    ha="left" if v >= 0 else "right", fontsize=5.4, color=INK, fontweight="bold" if hi else "normal",
                    bbox=dict(facecolor="white", edgecolor="none", pad=0.4), zorder=3)
        if median is not None:
            ax.axvline(median * scale, color="#B91C1C", ls="--", lw=0.7)
        ax.set_yticks(ys)
        ax.set_yticklabels([n for n, _, _ in rows], fontsize=5.4)
        # room for the value labels at both ends
        ax.set_xlim(lo - (0.38 * span if lo < 0 else 0), hi_v + 0.34 * span)
        ax.xaxis.set_major_locator(MaxNLocator(nbins=3, steps=TICK_STEPS))
        ax.tick_params(axis="x", labelsize=5.2)
        ax.xaxis.set_major_formatter(StepFormatter("x" if unit == "x" else "%"))
        ax.grid(axis="x", color=GRID, lw=0.4)
        ax.set_axisbelow(True)
        return self._save(fig, name)

    def scatter(self, name, points: Sequence[tuple], w, h, xlab: str, ylab: str, x_pct: bool = True,
                y_unit: str = "x") -> Optional[str]:
        """``points`` = [(label, x, y, kind)]; kind "subject" (brand colour), "peer" (grey) or "excluded" (hollow).
        x as a fraction when ``x_pct``; y a multiple."""
        pts = [(lab, x * (100 if x_pct else 1), y, kind) for lab, x, y, kind in points if x is not None and y is not None]
        if len(pts) < 2:
            return None
        fig, ax = self._fig(w, h)
        for lab, x, y, kind in pts:
            if kind == "subject":
                ax.scatter([x], [y], s=26, color=self.P, zorder=4)
            elif kind == "excluded":
                ax.scatter([x], [y], s=16, facecolors="none", edgecolors=self.G, lw=0.8, zorder=3)
            else:
                ax.scatter([x], [y], s=16, color=self.G, zorder=3)
            ax.annotate(lab, (x, y), xytext=(3, 2), textcoords="offset points", fontsize=5.0,
                        color=INK if kind == "subject" else MUTED, fontweight="bold" if kind == "subject" else "normal")
        ax.set_xlabel(xlab, fontsize=5.6)
        ax.set_ylabel(ylab, fontsize=5.6)
        ax.grid(color=GRID, lw=0.4)
        ax.set_axisbelow(True)
        xs = [p[1] for p in pts]
        span = (max(xs) - min(xs)) or 1
        ax.set_xlim(min(xs) - 0.08 * span, max(xs) + 0.25 * span)  # room for the labels on the right
        if x_pct:
            pct_axis(ax, "x")
        ax.yaxis.set_major_locator(MaxNLocator(nbins=5, steps=TICK_STEPS))
        ax.yaxis.set_major_formatter(StepFormatter(y_unit))
        return self._save(fig, name)

    def peer_history(self, name, years: Sequence[str], panels: Sequence[tuple], w, h, subject: str = "Company") -> str:
        """One panel per ratio: the peers' 10th-90th percentile band per year (shaded), the peer median dashed, the
        company in brand colour. The band keeps outlier peers from running off or flattening the panel.

        panels = [(title, company_values, median_values, [peer_values, ...])], values as fractions."""
        fig, axes = self._fig(w, h, ncols=len(panels))
        axes = axes if len(panels) > 1 else [axes]
        nan = float("nan")
        pc = lambda vals: [nan if v is None else v * 100 for v in vals]
        x = list(range(len(years)))
        for ax, (title, comp, med, others) in zip(axes, panels):
            lo_b, hi_b = peer_band(others, len(years))
            if any(v is not None for v in lo_b):
                ax.fill_between(x, pc(lo_b), pc(hi_b), color="#E5E7EB", lw=0, label="Peers, 10th-90th percentile")
            ax.plot(x, pc(med), color=INK, lw=1.0, ls="--", label="Peer median")
            ax.plot(x, pc(comp), color=self.P, lw=1.6, marker="o", ms=2.2, label=subject)
            core = [v * 100 for v in list(comp) + list(med) + lo_b + hi_b if v is not None]
            if core:
                lo, hi = min(core), max(core)
                pad = max(hi - lo, PCT_MIN_SPAN) * 0.12
                ax.set_ylim(lo - pad, hi + pad)
            ax.set_title(title, loc="left", color=INK, fontweight="bold", fontsize=6.6)
            ax.set_xticks(x)
            ax.set_xticklabels(years, rotation=90, fontsize=5.4)
            pct_axis(ax)
            ax.tick_params(axis="y", labelsize=5.4)
            self._ax(ax)
        h_, l_ = axes[0].get_legend_handles_labels()
        fig.legend(h_, l_, loc="upper center", ncol=3, handlelength=1.6, bbox_to_anchor=(0.5, 1.0))
        fig.tight_layout(pad=0.3, rect=(0, 0, 1, 0.9))
        p = self.dir / f"{name}.png"
        fig.savefig(p, dpi=DPI)
        plt.close(fig)
        return str(p)

    def stacked(self, name, labels, series: Sequence[tuple], w, h, pct=True) -> str:
        fig, ax = self._fig(w, h)
        bottom = [0.0] * len(labels)
        shades = [self.D, self.P, self.L, self.G, "#D1D5DB", "#4B5563", "#E5E7EB"]
        for k, (lab, vals) in enumerate(series):
            ys = [v * 100 if pct else v for v in vals]
            ax.bar(labels, ys, bottom=bottom, color=shades[k % len(shades)], width=0.65, label=lab)
            bottom = [b + y for b, y in zip(bottom, ys)]
        if pct:
            pct_axis(ax)
        else:
            rs_axis(ax, bottom)
        self._ax(ax)
        ax.tick_params(axis="x", rotation=90 if len(labels) > 10 else 0)
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.18), ncol=min(4, len(series)), handlelength=1.0)
        return self._save(fig, name)

    def small_multiples(self, name, labels, panels: Sequence[tuple], w, h) -> str:
        """One small line chart per ratio; ``kind`` "pct" (fractions, axis in %, at least 4 pp) or "x" (multiples,
        at least 0.5x). The latest value is labelled at the end of each line."""
        fig, axes = self._fig(w, h, ncols=len(panels))
        nan = float("nan")
        x = list(range(len(labels)))
        for ax, (title, vals, kind) in zip(axes, panels):
            ys = [None if v is None else (v * 100 if kind == "pct" else v) for v in vals]
            ax.plot(x, [nan if v is None else v for v in ys], color=self.P, marker="o", ms=2, lw=1.1)
            ax.set_title(title, loc="left", color=INK, fontweight="bold")
            got = [v for v in ys if v is not None]
            if got:
                lo, hi = min(got), max(got)
                pad = (hi - lo) * 0.15
                ax.set_ylim(lo - pad, hi + pad)
            if kind == "pct":
                pct_axis(ax, nbins=4)
            else:
                x_axis(ax)
            last = max((i for i, v in enumerate(ys) if v is not None), default=None)
            if last is not None:
                v = ys[last]
                ax.annotate(axis_text(v, 1, "%") if kind == "pct" else axis_text(v, 2, "x"), (last, v),
                            xytext=(0, 4), textcoords="offset points", ha="center", va="bottom", fontsize=5.6,
                            color=INK, fontweight="bold")
            ax.set_xticks(x)
            ax.set_xticklabels(labels)
            ax.set_xlim(-0.4, len(labels) - 0.4)
            self._ax(ax)
            ax.tick_params(axis="x", rotation=90, labelsize=5.6)
        return self._save(fig, name)

    def football(self, name, rows: List[tuple], price: float, target: float, w, h) -> Optional[str]:
        """rows = [(label, low, high)]"""
        rows = [r for r in rows if r[1] is not None and r[2] is not None]
        if not rows:
            return None
        fig, ax = self._fig(w, h)
        for k, (lab, lo, hi) in enumerate(rows):
            lo, hi = min(lo, hi), max(lo, hi)
            ax.barh(k, max(hi - lo, (hi or 1) * 0.004), left=lo, color=self.P if k % 2 == 0 else self.L, height=0.5)
            ax.annotate(f"{RS}{lo:,.0f} - {RS}{hi:,.0f}", (hi, k), xytext=(4, 0), textcoords="offset points",
                        va="center", fontsize=6, color=INK, zorder=4,
                        bbox=dict(facecolor="white", edgecolor="none", pad=0.6))
        ax.set_yticks(range(len(rows)))
        ax.set_yticklabels([r[0] for r in rows])
        ax.axvline(price, color=INK, lw=1.0, ls="--")
        ax.axvline(target, color=self.D, lw=1.4)
        # labels beside their lines, on the side away from the other line, so neither label sits on a line
        p_side, t_side = ("right", "left") if price < target else ("left", "right")
        off = lambda side: (-3 if side == "right" else 3)
        ax.annotate(f"CMP {RS}{price:,.0f}", (price, len(rows) - 0.4), xytext=(off(p_side), 0),
                    textcoords="offset points", fontsize=6, ha=p_side, va="center", color=INK)
        ax.annotate(f"Target {RS}{target:,.0f}", (target, -0.9), xytext=(off(t_side), 0),
                    textcoords="offset points", fontsize=6, ha=t_side, va="center", color=self.D)
        ax.set_ylim(-1.2, len(rows) - 0.1)
        ax.grid(axis="x", color=GRID, lw=0.5)
        ax.xaxis.set_major_locator(MaxNLocator(nbins=6, steps=TICK_STEPS))
        ax.xaxis.set_major_formatter(StepFormatter("", thousands=True))
        lo_all = min(min(r[1], r[2]) for r in rows + [("", price, target)])
        hi_all = max(max(r[1], r[2]) for r in rows + [("", price, target)])
        ax.set_xlim(lo_all - 0.05 * abs(hi_all - lo_all), hi_all + 0.32 * abs(hi_all - lo_all))
        return self._save(fig, name)

    def target_history(self, name, dates: Sequence[str], close: Sequence[float], points: Sequence[tuple], w, h,
                       lead_days: int = 90) -> Optional[str]:
        """Share price with the 12-month target as a step line from each report date and the rating at each
        report. ``points`` = [(ISO date, target, rating)]; the price starts ``lead_days`` before the first report."""
        from datetime import date as _date, timedelta

        import matplotlib.dates as mdates

        pts = sorted((p for p in points if p[1] is not None), key=lambda p: p[0])
        if len(pts) < 2:
            return None
        d0 = (_date.fromisoformat(pts[0][0]) - timedelta(days=lead_days)).isoformat()
        px = [(_date.fromisoformat(d[:10]), c) for d, c in zip(dates, close) if d[:10] >= d0 and c is not None]
        fig, ax = self._fig(w, h)
        if px:
            ax.plot([d for d, _ in px], [c for _, c in px], color=self.G, lw=1.0, label="Share price")
        xs = [_date.fromisoformat(p[0]) for p in pts]
        end = max(xs[-1], px[-1][0] if px else xs[-1])
        ax.step(xs + [end], [p[1] for p in pts] + [pts[-1][1]], where="post", color=self.P, lw=1.4,
                label="12-month target")
        ax.scatter(xs, [p[1] for p in pts], color=self.P, s=10, zorder=4)
        for k, (x, (_, tgt, rating)) in enumerate(zip(xs, pts)):
            if k and rating == pts[k - 1][2]:
                continue  # the rating is labelled where it starts (repeats would overlap on close dates)
            ax.annotate(rating, (x, tgt), xytext=(0, 4), textcoords="offset points", ha="center", va="bottom",
                        fontsize=5.8, color=INK, fontweight="bold")
        self._ax(ax, f"{RS} per share")
        ax.yaxis.set_major_locator(MaxNLocator(nbins=5, steps=TICK_STEPS))
        ax.yaxis.set_major_formatter(StepFormatter("", thousands=True))
        ax.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=3, maxticks=6))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%b-%y"))
        lo, hi = ax.get_ylim()
        ax.set_ylim(lo, hi + 0.08 * (hi - lo))  # room for the rating labels
        ax.legend(loc="lower left", bbox_to_anchor=(0, 1.0), ncol=2, handlelength=1.2, borderaxespad=0.2)
        return self._save(fig, name)

    def risk_reward(self, name, bear, base, bull, price, w, h) -> str:
        fig, ax = self._fig(w, h)
        vals = [("Bear", bear, "#B91C1C"), ("Base", base, self.D), ("Bull", bull, "#15803D")]
        lo = min(v for _, v, _ in vals + [("", price, "")])
        hi = max(v for _, v, _ in vals + [("", price, "")])
        span = hi - lo or abs(hi) or 1
        ax.hlines(0, lo - 0.08 * span, hi + 0.08 * span, color="#D1D5DB", lw=3)
        for k, (lab, v, col) in enumerate(vals):
            ax.plot([v], [0], "o", color=col, ms=5)
            y = 1.25 if k == 1 else 0.45  # base label on a higher row so close values do not overlap
            ax.text(v, y, f"{lab} {RS}{v:,.0f}", ha="center", va="bottom", fontsize=5.8, color=col)
        ax.plot([price], [0], "|", color=INK, ms=12, mew=1.4)
        ax.text(price, -0.55, f"CMP {RS}{price:,.0f}", ha="center", va="top", fontsize=5.8, color=INK)
        ax.set_ylim(-1.6, 2.3)
        ax.set_xlim(lo - 0.15 * span, hi + 0.15 * span)
        ax.axis("off")
        return self._save(fig, name)

    def histogram(self, name, edges: Sequence[float], counts: Sequence[int], price: float, target: float,
                  marks: Sequence[tuple], w, h) -> Optional[str]:
        """Histogram of simulated targets with the share price, the base target and percentile marks
        (``marks`` = [(label, value)])."""
        if not counts or sum(counts) == 0:
            return None
        fig, ax = self._fig(w, h)
        total = float(sum(counts))
        widths = [b - a for a, b in zip(edges[:-1], edges[1:])]
        ax.bar(edges[:-1], [100 * c / total for c in counts], width=widths, align="edge", color=self.L, edgecolor="white",
               lw=0.3)
        top = max(100 * c / total for c in counts)
        for lab, x in marks:
            ax.axvline(x, color=self.G, lw=0.7, ls=":")
            ax.text(x, top * 1.02, lab, ha="center", va="bottom", fontsize=5.5, color="#6B7280")
        ax.axvline(price, color=INK, lw=1.0, ls="--")
        ax.axvline(target, color=self.D, lw=1.4)
        p_side, t_side = ("right", "left") if price < target else ("left", "right")
        off = lambda side: (-3 if side == "right" else 3)
        ax.annotate(f"CMP {RS}{price:,.0f}", (price, top * 1.17), xytext=(off(p_side), 0), textcoords="offset points",
                    fontsize=6, ha=p_side, va="center", color=INK)
        ax.annotate(f"Base target {RS}{target:,.0f}", (target, top * 1.27), xytext=(off(t_side), 0),
                    textcoords="offset points", fontsize=6, ha=t_side, va="center", color=self.D)
        ax.set_ylim(0, top * 1.36)
        lo, hi = min(edges[0], price, target), max(edges[-1], price, target)
        ax.set_xlim(lo - 0.04 * (hi - lo), hi + 0.04 * (hi - lo))
        self._ax(ax, "Share of draws")
        ax.yaxis.set_major_locator(MaxNLocator(nbins=5, steps=TICK_STEPS))
        ax.yaxis.set_major_formatter(StepFormatter("%"))
        ax.xaxis.set_major_locator(MaxNLocator(nbins=6, steps=TICK_STEPS))
        ax.xaxis.set_major_formatter(StepFormatter("", thousands=True))
        return self._save(fig, name)

    def impact_bars(self, name, labels: Sequence[str], values: Sequence[float], w, h) -> Optional[str]:
        """Horizontal bars of a % impact (fractions); negative red, positive green, largest at the top."""
        rows = [(lab, v * 100) for lab, v in zip(labels, values) if v is not None]
        if not rows:
            return None
        rows.sort(key=lambda x: abs(x[1]))
        fig, ax = self._fig(w, h)
        ys = list(range(len(rows)))
        ax.barh(ys, [v for _, v in rows], color=["#B91C1C" if v < 0 else "#15803D" for _, v in rows], height=0.6)
        lo, hi = min(0.0, min(v for _, v in rows)), max(0.0, max(v for _, v in rows))
        span = (hi - lo) or 1
        for y, (_, v) in zip(ys, rows):
            txt = axis_text(v, 1, "%")
            ax.text(v + (0.02 * span if v >= 0 else -0.02 * span), y, txt if txt.startswith(("-", "0")) else "+" + txt,
                    va="center", ha="left" if v >= 0 else "right", fontsize=5.8, color=INK)
        ax.axvline(0, color=MUTED, lw=0.6)
        ax.set_yticks(ys)
        ax.set_yticklabels([lab for lab, _ in rows], fontsize=5.8)
        ax.set_xlim(lo - 0.25 * span, hi + 0.25 * span)
        pct_axis(ax, "x")
        ax.grid(axis="x", color=GRID, lw=0.4)
        ax.set_axisbelow(True)
        return self._save(fig, name)

    def timeline(self, name, items: Sequence[tuple], w, h) -> Optional[str]:
        """items = [(datetime, label, impact)] with impact positive / negative / neutral; labels alternate sides."""
        items = sorted(items, key=lambda x: x[0])
        if not items:
            return None
        import matplotlib.dates as mdates

        fig, ax = self._fig(w, h)
        cols = {"positive": "#15803D", "negative": "#B91C1C"}
        xs = [float(mdates.date2num(d)) for d, _, _ in items]
        ax.axhline(0, color="#9CA3AF", lw=1.4, zorder=1)
        for k, ((_, lab, imp), x) in enumerate(zip(items, xs)):
            col = cols.get(str(imp).lower(), self.D)
            y = 0.55 if k % 2 == 0 else -0.55
            ax.plot([x], [0], "o", color=col, ms=5, zorder=3)
            ax.plot([x, x], [0, y * 0.75], color=col, lw=0.7, zorder=2)
            ax.text(x, y, lab, ha="center", va="bottom" if y > 0 else "top", fontsize=5.6, color=INK)
        span = xs[-1] - xs[0]
        pad = max(span * 0.12, 30)
        ax.set_xlim(xs[0] - pad, xs[-1] + pad)
        ax.set_ylim(-1.4, 1.4)
        # one tick per month (or per quarter / year on long ranges) so labels never repeat
        if span + 2 * pad <= 400:
            ax.xaxis.set_major_locator(mdates.MonthLocator())
        elif span + 2 * pad <= 1200:
            ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=(1, 4, 7, 10)))
        else:
            ax.xaxis.set_major_locator(mdates.YearLocator())
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %y"))
        ax.set_yticks([])
        ax.spines["bottom"].set_visible(False)
        return self._save(fig, name)

    def donut(self, name, labels, values, w, h, title: str = "") -> Optional[str]:
        vals = [max(0.0, v or 0.0) for v in values]
        if sum(vals) <= 0:
            return None
        fig, ax = self._fig(w, h)
        cols = [self.D, self.L, self.G, "#4B5563", "#D1D5DB", self.P]
        ax.pie(vals, colors=cols[:len(vals)], startangle=90, counterclock=False,
               wedgeprops=dict(width=0.38, edgecolor="white"), autopct=lambda p: f"{p:.0f}%" if p >= 4 else "",
               pctdistance=0.8, textprops={"fontsize": 5.8, "color": "white"})
        ax.text(0, 0, title, ha="center", va="center", fontsize=6.5, fontweight="bold", color=INK)
        ax.legend(labels, loc="center left", bbox_to_anchor=(1.0, 0.5), fontsize=5.8, handlelength=0.9)
        ax.set_aspect("equal")
        return self._save(fig, name)
