# Equity Research Agent (NSE/BSE)

[![Architecture: Enterprise Showcase](https://img.shields.io/badge/Architecture-Enterprise%20Showcase-purple.svg)](https://siddheshumrigar.vercel.app)
[![Financial Modeling: 3--Stage DCF](https://img.shields.io/badge/Modeling-3--Stage%20DCF%20%40%2011.5%25-blue.svg)](https://siddheshumrigar.vercel.app)
[![Author: Siddhesh Umrigar](https://img.shields.io/badge/Author-Siddhesh%20Umrigar%20(CA%20Finalist)-darkgreen.svg)](https://linkedin.com/in/siddheshumrigar)

> 🔒 **Proprietary Institutional Architecture Showcase**  
> This repository is a public architectural showcase, feature specification, and visual demonstration of the **Autonomous Equity Research & Valuation Engine**.  
> The underlying execution engine, data ingestion pipelines, and proprietary financial models are privately maintained.  
> **Contact for Institutional Access / Licensing:** [ca.siddheshumrigar@gmail.com](mailto:ca.siddheshumrigar@gmail.com) &nbsp;|&nbsp; [Portfolio: siddheshumrigar.vercel.app](https://siddheshumrigar.vercel.app)

---

**Turn an NSE ticker into a broker-style equity research report, a live Excel valuation model and a DCF, built on reported Screener.in financials and live market data.**

<table>
  <tr>
    <td width="50%"><img src="docs/assets/screenshots/maruti_report_page1.png" alt="Maruti Suzuki (MARUTI) research report, page 1"></td>
    <td width="50%"><img src="docs/assets/screenshots/tcs_report_page1.png" alt="Tata Consultancy Services (TCS) research report, page 1"></td>
  </tr>
  <tr>
    <td align="center"><sub>Maruti Suzuki (MARUTI), page 1</sub></td>
    <td align="center"><sub>Tata Consultancy Services (TCS), page 1</sub></td>
  </tr>
</table>

<sub>Real-data snapshots from an institutional valuation run. Figures dynamically calibrate with each execution.</sub>

---

## 🏛️ Executive Deliverables

Give it an NSE symbol and the engine autonomously generates, built from **reported statutory company financials**:

1. **An Institutional Excel Financial Model** with a Tesla-style executive Dashboard in the company's own brand color, a 3-statement model (reported actuals + 5-year forecast formulas), a 3-stage DCF, valuation summary, peers and scenarios. Every valuation item is a live, audit-ready Excel formula.
2. **A 16-Page Broker-Style PDF Research Report** (front page with rating, target and data sidebar, story in charts, quarterly results, financial analysis, multi-year peer comparison, valuation with scenarios, technical view, financial statements, sources and disclosures) that uses the same numbers.
3. **Structured Machine-Readable Telemetry (`summary.json` & `research_pack.json`)** enabling automated consumption by multi-agent reasoning orchestrators (Claude, Hermes, Codex, Cursor).

---

## 📊 Live Interactive Excel Model

![TCS Excel dashboard, FY26](docs/assets/screenshots/tcs_excel_dashboard.png)

<sub>Dashboard tab of the TCS model from a live valuation run, exported from Excel. Every figure is a live formula matching the institutional PDF report.</sub>

| Tab | Architecture & Contents |
|---|---|
| **Cover Page** | Executive summary, statutory data sources, contents index, data hygiene warnings |
| **Dashboard** | Header banner with extracted logo, **Financial Year** selector (E6), 7 KPI cards (Revenue, COGS, OPEX, Gross Profit, Net Profit, ROA, ROE) with YoY changes, share-info card (sector, market cap, traded price, intrinsic fair value, STATUS) and 8 dynamic charts: Revenue Growth, Expense Breakup, Margin Progression, P&L Waterfall, Working Capital Cycle, Liquidity Ratios, and Free Cash Flow |
| **Drivers** | 3-year historical average drivers, Base / Bull / Bear scenarios, scenario switch in C4, dynamic per-year forecast columns G:K, and CAPM inputs |
| **Analyst Inputs** | Audit-traceable analyst overrides with pre-override values, rationale, and cited regulatory sources |
| **Cost Breakdown** | Granular expense schedule with COGS and operational expenditure classification |
| **3-Statements** | Income Statement, PP&E Schedule, Working Capital, Cash Flow, and Balance Sheet (Actuals in blue, Forecasts in black, self-balancing cash loop with zero plug) |
| **CAPM & DCF Valuation** | Cost of capital (WACC @ 11.5%), 3-stage FCFF DCF (5 explicit + 5 fade years + value-driver terminal value), equity bridge, roll-forward, formula-driven WACC x g sensitivity matrix |
| **Valuation Summary** | Multi-method valuation: DCF, Historical P/E multiple, Peer EV/EBITDA, blended target, expected total return (ETR), and investment verdict |
| **Peers Matrix** | Snapshot on standardized metric definitions with live medians, 5-year CAGR, EBITDA margins, and DuPont ROE/ROCE comparisons |
| **Scenarios** | Probability-weighted bull, base, and bear case distributions |

---

## ⚙️ How the Autonomous Pipeline Operates

The Equity Research Agent pairs a deterministic quantitative financial modeler with a senior reasoning orchestrator:

```mermaid
flowchart LR
    A["Screener.in & Live Exchange Data"] --> B["Step 1: Automated Ingestion & Model Draft"]
    B --> C["Host AI Agent: Primary Source Research & Thesis Synthesis"]
    C --> D["Step 2: Final Deterministic Render"]
    D --> E["10-Tab Excel Model, 16-Page PDF, summary.json"]
```

### Stage 1: Data Ingestion & Valuation Engine
* Ingests 10+ years of audited consolidated balance sheets, P&L statements, cash flows, and schedule notes.
* Performs statutory data validation; stops with strict exit codes if balance sheets or schedules fail to reconcile.
* Calculates 3-year trailing operational drivers (Revenue CAGR, Gross Margin, EBITDA Margin, Capex intensity, Working capital days).
* Generates 5-year forecasts across Base, Bull, and Bear macroeconomic scenarios.
* Values the entity using a 3-Stage DCF model (5 explicit years, 5 fade years, and Gordon Growth terminal value).
* Executes rigorous sanity checks (e.g. flagging terminal value exceeding 75% of EV or target price variance > 40%).

### Stage 2: Qualitative Forensics & Primary Research
The reasoning agent ingests the raw research pack and cross-examines primary sources (Annual Reports, Earnings Call Transcripts, Investor Presentations, SEBI exchange filings). It synthesizes:
* **Core Investment Thesis & Catalysts**
* **Porter's 5 Forces Competitive Moat Analysis**
* **SWOT, PESTLE & ESG Governance Audits**
* **Key Downside Risks & Mitigants**

### Stage 3: Institutional Publication
The engine merges the quantitative financial engine with the qualitative thesis, generating the audit-ready Excel workbook and PDF research package.

---

## 📐 Quantitative Valuation Methodology

* **Cost of Capital (CAPM / WACC):**  
  $$K_e = R_f + \beta_{\text{Blume}} \times \text{ERP}$$  
  WACC dynamically weights debt and equity based on current market enterprise value.
* **3-Stage Discounted Cash Flow (DCF):**  
  Explicit Free Cash Flow to Firm (FCFF) forecasted for 5 years, followed by a 5-year competitive fade towards terminal growth ($g$) and long-term ROIC.
* **Reverse DCF (Expectations Investing):**  
  Solves backwards from the current stock price to compute the exact implied revenue growth and operating margin priced in by the market.
* **DuPont 3-Stage Ratio Analysis:**  
  $$\text{ROE} = \text{Net Profit Margin} \times \text{Asset Turnover} \times \text{Financial Leverage}$$
* **Credibility Guardrails:**  
  Hardcoded checks flag negative cash flows, terminal value clustering, unreasonable revenue ramps, or stale market inputs.

---

## 🏛️ About the Architect

**Siddhesh Umrigar**  
*Chartered Accountancy Finalist | FinTech & AI Systems Engineer*  
* Surat, Gujarat, India  
* **Email:** [ca.siddheshumrigar@gmail.com](mailto:ca.siddheshumrigar@gmail.com)  
* **LinkedIn:** [linkedin.com/in/siddheshumrigar](https://linkedin.com/in/siddheshumrigar)  
* **Portfolio:** [siddheshumrigar.vercel.app](https://siddheshumrigar.vercel.app)  
* **Other Projects:** [AuditApply.com](https://auditapply.com) & [ScrutinyMitra.in](https://scrutinymitra.in)

---

## 📄 Legal & Compliance Notice

*This repository is published as an architectural showcase and educational framework for algorithmic financial modeling. It does not constitute investment advice, research analysis under SEBI (Research Analysts) Regulations 2014, or financial solicitation. All financial data is sourced from public statutory disclosures.*
