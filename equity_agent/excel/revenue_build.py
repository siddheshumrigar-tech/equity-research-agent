"""Revenue Build sheet: segment revenue from sourced KPIs, reconciled to reported revenue."""
from __future__ import annotations

from openpyxl.comments import Comment
from openpyxl.styles import Font

from .base import F_EPS, F_NUM, F_PCT, OVERRIDE_FILL, S_IS, S_RB, Ctx, _fill, _period_header, _put, _section, _title
from .layout import rb_provided
from .quarterly import q_anchored, q_cell


def write_revenue_build(wb, ctx: Ctx):
    """Segment revenue from sourced KPIs (template formula), reconciled to reported revenue in the base year; the
    active-scenario revenue row feeds the Income Statement. Without a build: a note on the top-down fallback."""
    from ..revenue_build import BASE_YEAR_TOLERANCE, FALLBACK_WARNING, FY1_LINT, REGISTRY

    ws = wb.create_sheet(S_RB)
    pal, fin, n = ctx.palette, ctx.fin, ctx.n_act
    rb = ctx.drivers.revenue_build
    if not rb_provided(ctx):
        detected = REGISTRY[rb.detected if rb is not None else "generic"]
        _title(ws, f"{fin.name} - Revenue build", f"{FALLBACK_WARNING}: revenue growth follows the Drivers path.", pal)
        ws.column_dimensions["A"].width = 110
        lines = [f"Template for this company ({fin.sector} / {fin.industry}): {detected.label}. {detected.description}."]
        if detected.builds:
            lines.append(f"Formula: {detected.formula_text}. KPIs per segment (each sourced, >= 3 reported years plus "
                         f"every forecast year): " + ", ".join(k.label for k in detected.kpis) + "."
                         + (" Company KPIs: " + ", ".join(k.label for k in detected.company_kpis) + "."
                            if detected.company_kpis else ""))
        lines.append("Supply analyst_inputs.revenue_build to replace the top-down path (see the research pack).")
        for j, text in enumerate(lines, 4):
            ws.cell(j, 1, text)
        ws.sheet_view.showGridLines = False
        return
    tpl, R, c = rb.tpl, ctx.rows[S_RB], ctx.col
    _title(ws, f"{fin.name} - Revenue build ({tpl.label.lower()} template)",
           f"Per segment: {tpl.formula_text}. Blue = reported inputs, orange = sourced forecast inputs. The active-"
           "scenario revenue row feeds the Income Statement.", pal)
    _period_header(ws, ctx)
    col_of = {y: i for i, y in enumerate(fin.years)}
    base_i = col_of[rb.base_year]
    nf = len(ctx.forecast.years)
    fc_cols = range(n, n + nf)
    hist_cols = [col_of[y] for y in rb.hist_years]
    width = ctx.n_all

    def put(key, i, v, fmt=F_NUM, bold=False, fill=None):
        cell = _put(ws, R[key], 2 + i, v, fmt, bold=bold)
        if fill:
            cell.fill = _fill(fill)
        return cell

    def label(key, text, bold=False, note=None):
        a = ws.cell(R[key], 1, text)
        a.font = Font(bold=bold)
        if note:
            a.comment = Comment(note, "equity-research-agent")

    fmt_of = lambda kpi: {"pct": F_PCT, "inr": F_EPS, "lakh": F_EPS}.get(kpi.unit, F_NUM)

    def kpi_rows(sb, specs, key_of, indent="  "):
        """Reported (blue) and sourced forecast (orange) KPI values; projected KPIs are formulas (below)."""
        for kpi in specs:
            if kpi.key == "revenue_cr":
                continue
            label(key_of(kpi.key), f"{indent}{kpi.label}" + (" %" if kpi.unit == "pct" else ""),
                  note=f"Source: {sb.sources[kpi.key]}")
            for y, v in sb.history[kpi.key].items():
                put(key_of(kpi.key), col_of[y], v, fmt_of(kpi))
            if kpi.project is None:
                for t, v in enumerate(sb.forecast.get(kpi.key, [])):
                    put(key_of(kpi.key), n + t, v, fmt_of(kpi), fill=OVERRIDE_FILL)

    co_cells = lambda i: {}
    if tpl.company_kpis:
        _section(ws, R["h_co"], "Company KPIs (one set for all segments)", pal, width)
        kpi_rows(rb.company, tpl.company_kpis, lambda key: f"c_{key}", indent="")
        co_cells = lambda i: {kpi.key: f"{c(i)}{R['c_' + kpi.key]}" for kpi in tpl.company_kpis}

    _section(ws, R["h_seg"], f"Segment build: {tpl.formula_text}", pal, width)
    for j, s in enumerate(rb.segments):
        k = lambda key: f"s{j}_{key}"
        st = tpl.segment(s.kind)
        ws.cell(R[k("head")], 1, s.name + (f" ({st.formula_text})" if s.kind else "")).font = Font(
            bold=True, color=pal.dark)
        rev, gr = R[k("rev")], R[k("growth")]
        label(k("rev"), "  Revenue (₹ Cr)", True, f"Source: {s.sources['revenue_cr']}")
        label(k("growth"), "  Revenue growth %")
        hist = s.history["revenue_cr"]
        for y, v in hist.items():
            i = col_of[y]
            put(k("rev"), i, v, bold=True)
            if y - 1 in hist:
                put(k("growth"), i, f"={c(i)}{rev}/{c(i - 1)}{rev}-1", F_PCT)
        kpi_rows(s, st.kpis, k)
        cells = lambda i: {**co_cells(i), **{kpi.key: f"{c(i)}{R[k(kpi.key)]}" for kpi in st.kpis
                                             if kpi.key != "revenue_cr"}}
        for i in fc_cols:
            for kpi in st.kpis:
                if kpi.project is not None:
                    put(k(kpi.key), i, "=" + kpi.excel_project(cells(i), cells(i - 1)), fmt_of(kpi))
            put(k("growth"), i, "=" + st.excel_growth(cells(i), cells(i - 1)), F_PCT)
            put(k("rev"), i, f"={c(i - 1)}{rev}*(1+{c(i)}{gr})", bold=True)
        if rb.has_ebitda:
            label(k("ebitda"), "  EBITDA (₹ Cr) = revenue x EBITDA margin")
            mrow = R[k(tpl.margin_kpi)]
            for i in [col_of[y] for y in hist if y in s.history[tpl.margin_kpi]] + list(fc_cols):
                put(k("ebitda"), i, f"={c(i)}{rev}*{c(i)}{mrow}")
        label(k("share"), "  Share of segment total")
        for i in hist_cols + list(fc_cols):
            put(k("share"), i, f"={c(i)}{rev}/{c(i)}{R['seg_total']}", F_PCT)

    _section(ws, R["h_total"], "Reconciliation to reported revenue", pal, width)
    label("seg_total", "Segment total (₹ Cr)", True)
    label("reported", "Reported revenue (Income Statement)")
    label("recon", "Reconciling item (reported - segments; forecast at the base-year share)")
    label("recon_pct", "  Reconciling item, % of segment total")
    label("cons", "Revenue, base case (₹ Cr)", True)
    label("cons_growth", "  Revenue growth, base case (Drivers, green cells)")
    rr = f"${c(base_i)}${R['recon_pct']}"
    for i in hist_cols + list(fc_cols):
        put("seg_total", i, "=" + "+".join(f"{c(i)}{R[f's{j}_rev']}" for j in range(len(rb.segments))), bold=True)
        put("cons", i, f"={c(i)}{R['seg_total']}+{c(i)}{R['recon']}", bold=True)
        if i < n:
            put("reported", i, f"={ctx.ref(S_IS, 'sales', i)}")
            put("recon", i, f"={c(i)}{R['reported']}-{c(i)}{R['seg_total']}")
            put("recon_pct", i, f"={c(i)}{R['recon']}/{c(i)}{R['seg_total']}", F_PCT)
        else:
            put("recon", i, f"={c(i)}{R['seg_total']}*{rr}")
            put("cons_growth", i, f"={c(i)}{R['cons']}/{c(i - 1)}{R['cons']}-1", F_PCT)

    if rb.has_ebitda:
        _section(ws, R["h_ebitda"], "EBITDA: segments + eliminations (Drivers EBITDA margin, green cells)", pal, width)
        label("seg_ebitda", "Segment EBITDA (₹ Cr)", True)
        label("reported_ebitda", "Reported EBITDA (Income Statement)")
        label("elim", "Eliminations / unallocated (reported - segments; forecast at the base-year share)")
        label("elim_pct", "  Eliminations, % of segment EBITDA")
        label("cons_ebitda", "EBITDA, base case (₹ Cr)", True)
        label("cons_margin", "  EBITDA margin, base case (Drivers)")
        e_cols = [col_of[y] for y in rb.hist_years if rb.segment_ebitda(y) is not None]
        er = f"${c(base_i)}${R['elim_pct']}"
        for i in e_cols + list(fc_cols):
            put("seg_ebitda", i, "=" + "+".join(f"{c(i)}{R[f's{j}_ebitda']}" for j in range(len(rb.segments))),
                bold=True)
            put("cons_ebitda", i, f"={c(i)}{R['seg_ebitda']}+{c(i)}{R['elim']}", bold=True)
            put("cons_margin", i, f"={c(i)}{R['cons_ebitda']}/{c(i)}{R['cons']}", F_PCT)
            if i < n:
                put("reported_ebitda", i, f"={ctx.ref(S_IS, 'ebitda', i)}")
                put("elim", i, f"={c(i)}{R['reported_ebitda']}-{c(i)}{R['seg_ebitda']}")
                put("elim_pct", i, f"={c(i)}{R['elim']}/{c(i)}{R['seg_ebitda']}", F_PCT)
            else:
                put("elim", i, f"={c(i)}{R['seg_ebitda']}*{er}")

    _section(ws, R["h_scen"], "Active scenario (Drivers C4)", pal, width)
    g_row = ctx.drow["sales_growth"]
    label("offset", "Scenario growth offset (Drivers: active - base revenue growth)")
    label("scen_rev", "Revenue, active scenario (to the Income Statement)", True)
    label("scen_growth", "  Revenue growth, active scenario")
    put("scen_rev", n - 1, f"={ctx.ref(S_IS, 'sales', n - 1)}", bold=True)
    for i in fc_cols:
        put("offset", i, f"=Drivers!$F${g_row}-Drivers!$C${g_row}", F_PCT)
        put("scen_rev", i, f"={c(i - 1)}{R['scen_rev']}*(1+{c(i)}{R['cons_growth']}+{c(i)}{R['offset']})", bold=True)
        put("scen_growth", i, f"={c(i)}{R['scen_rev']}/{c(i - 1)}{R['scen_rev']}-1", F_PCT)

    _section(ws, R["h_check"], "Checks", pal, width)
    label("gap", f"Base-year gap: reconciling item / reported revenue (limit {BASE_YEAR_TOLERANCE:.0%}, Checks sheet)")
    put("gap", base_i, f"={c(base_i)}{R['recon']}/{c(base_i)}{R['reported']}", '0.00%')
    if q_anchored(ctx):
        label("fy1_q", f"{ctx.forecast.year_labels[0]} revenue: build vs reported quarters + remaining quarters "
                       f"(lint above {FY1_LINT:.0%}; the build is used)")
        put("fy1_q", n, f"={c(n)}{R['cons']}/{q_cell('fy1_sales')}-1", F_PCT)
    xc = tpl.cross_check
    if xc is not None:
        label("xc_implied", xc.label)
        label("xc_gap", f"  Cross-check / build revenue - 1 (lint above {xc.tolerance:.0%})")
        co_hist = [col_of[y] for y in rb.hist_years if all(y in h for h in rb.company.history.values())]
        for i in co_hist + list(fc_cols):
            put("xc_implied", i, "=" + xc.excel_implied(co_cells(i)))
            put("xc_gap", i, f"={c(i)}{R['xc_implied']}/{c(i)}{R['cons']}-1", F_PCT)
    ws.freeze_panes = "B5"
