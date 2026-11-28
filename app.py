"""Streamlit UI for the Digi-Key connector manufacturer price-factor agent."""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from connector_agent import brand, report
from connector_agent.agent import ConnectorFactorAgent, RunConfig
from connector_agent.categories import CATEGORIES
from connector_agent.datasheet import DatasheetReader
from connector_agent.digikey import DigiKeyClient, DigiKeyError, budget_from_env, daily_cap_from_env
from connector_agent.models import Confidence, Status
from connector_agent.sources import LiveSource, SnapshotSource
import ui_advanced as ux

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
SNAPSHOT = ROOT / "data" / "demo" / "live_snapshot.json.gz"

st.set_page_config(page_title=f"{brand.NAME} · {brand.TAGLINE}", page_icon=str(ROOT / "assets" / "pinfactor.png"),
                   layout="wide")

st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
html, body, [class*="css"], .stMarkdown, .stText { font-family: 'Inter', sans-serif; }
.stApp { background: radial-gradient(1200px 600px at 10% -10%, #13203d 0%, #0A0F1C 55%) fixed; }
[data-testid="stSidebar"] { background: #0D1424; border-right: 1px solid #1E293B; }
[data-testid="stSidebar"] h2 { font-size: 0.8rem; letter-spacing: .12em; text-transform: uppercase; color: #94A3B8; }
.block-container { padding-top: 1.6rem; max-width: 1500px; }
.hero { padding: 22px 26px; border: 1px solid #1E293B; border-radius: 14px; margin-bottom: 18px;
        background: linear-gradient(135deg, rgba(59,130,246,.16), rgba(14,165,233,.05) 60%, rgba(17,24,39,.4)); }
.hero h1 { font-size: 1.7rem; font-weight: 700; margin: 0 0 4px 0; color: #F1F5F9; }
.hero p { color: #94A3B8; margin: 0; font-size: .95rem; }
.hero .pill { display: inline-block; margin: 10px 8px 0 0; padding: 3px 10px; border-radius: 999px; font-size: .75rem;
              background: rgba(59,130,246,.14); border: 1px solid rgba(59,130,246,.35); color: #BFDBFE; }
[data-testid="stMetric"] { background: #111827; border: 1px solid #1E293B; border-radius: 12px; padding: 14px 16px; }
[data-testid="stMetricLabel"] p { color: #94A3B8 !important; font-size: .78rem; text-transform: uppercase; letter-spacing: .05em; }
[data-testid="stMetricValue"] { color: #F8FAFC; font-weight: 700; }
.stTabs [data-baseweb="tab-list"] { gap: 6px; border-bottom: 1px solid #1E293B; }
.stTabs [data-baseweb="tab"] { background: #111827; border: 1px solid #1E293B; border-bottom: none;
                               border-radius: 10px 10px 0 0; padding: 8px 16px; color: #CBD5E1; }
.stTabs [aria-selected="true"] { background: #1E293B; color: #FFFFFF; border-color: #3B82F6; }
[data-testid="stDataFrame"] { border: 1px solid #1E293B; border-radius: 10px; }
.stButton > button[kind="primary"] { background: linear-gradient(135deg, #2563EB, #0EA5E9); border: 0; font-weight: 600;
                                     border-radius: 10px; padding: .6rem 1rem; }
.stDownloadButton > button { border-radius: 10px; border: 1px solid #334155; }
[data-testid="stExpander"] { border: 1px solid #1E293B; border-radius: 10px; background: #0F172A; }
/* ---- responsive layout ---- */
[data-testid="stHorizontalBlock"] { flex-wrap: wrap; gap: 12px; }
[data-testid="stHorizontalBlock"] > [data-testid="stColumn"] { min-width: min(100%, 150px); flex: 1 1 150px; }
.st-key-partcards [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] { flex: 1 1 360px; min-width: min(100%, 360px); }
[data-testid="stMetricValue"] { font-size: clamp(1.3rem, 2.4vw, 2rem); }
[data-testid="stMetricLabel"] p { white-space: normal !important; line-height: 1.25; }
.stTabs [data-baseweb="tab-list"] { overflow-x: auto; overflow-y: hidden; flex-wrap: nowrap; scrollbar-width: thin; }
.stTabs [data-baseweb="tab"] { white-space: nowrap; flex: 0 0 auto; }
[data-testid="stDataFrame"] { overflow: hidden; }
[data-testid="stDataFrame"] > div { max-width: 100%; }
.stMarkdown, .stCaption, [data-testid="stCaptionContainer"] { overflow-wrap: anywhere; word-break: break-word; }
.stDownloadButton > button { width: 100%; }
.hero h1 { font-size: clamp(1.2rem, 3.2vw, 1.7rem); }
@media (max-width: 760px) {
  .block-container { padding: 1rem 0.75rem 2rem 0.75rem; }
  .hero { padding: 16px 16px; }
  .hero p { font-size: .88rem; }
  .stTabs [data-baseweb="tab"] { padding: 6px 12px; font-size: .85rem; }
  [data-testid="stMetric"] { padding: 10px 12px; }
}
/* ---- workspaces ---- */
.st-key-wsnav { margin: 2px 0 12px 0; }
.st-key-wsnav [role="radiogroup"] { flex-wrap: wrap; gap: 8px; }
.st-key-wsnav [role="radiogroup"] > label { margin: 0 !important; padding: 7px 14px 7px 12px; border-radius: 999px;
    border: 1px solid #1E293B; background: #0F172A; transition: all .15s ease; cursor: pointer; }
.st-key-wsnav [role="radiogroup"] > label:hover { border-color: #3B82F6; }
.st-key-wsnav [role="radiogroup"] > label > div:first-child { display: none; }
.st-key-wsnav [role="radiogroup"] > label p { font-size: .87rem; color: #CBD5E1; white-space: nowrap; }
.st-key-wsnav [role="radiogroup"] > label:has(input:checked) {
    background: linear-gradient(135deg, rgba(37,99,235,.38), rgba(14,165,233,.22)); border-color: #3B82F6; }
.st-key-wsnav [role="radiogroup"] > label:has(input:checked) p { color: #FFFFFF; font-weight: 600; }
.pf-section { border: 1px solid #1E293B; border-left: 3px solid #3B82F6; border-radius: 10px; padding: 12px 16px;
              margin: 4px 0 14px 0; background: rgba(15,23,42,.65); }
.pf-section-title { font-weight: 700; color: #F1F5F9; font-size: 1.02rem; margin-bottom: 3px; }
.pf-section-text { color: #94A3B8; font-size: .88rem; line-height: 1.5; }
.st-key-conncards [data-testid="stHorizontalBlock"] > [data-testid="stColumn"],
.st-key-revcards [data-testid="stHorizontalBlock"] > [data-testid="stColumn"] { flex: 1 1 380px; min-width: min(100%, 380px); }
[data-testid="stForm"] { border-color: #1E293B !important; border-radius: 12px; background: #0F172A; }
[data-testid="stFileUploaderDropzone"] { background: #0F172A; border: 1px dashed #334155; border-radius: 12px; }
""" + brand.CSS + """</style>
""", unsafe_allow_html=True)

if not st.session_state.get("splash_shown"):  # animated splash once per browser session
    st.session_state["splash_shown"] = True
    st.markdown(brand.splash_html(), unsafe_allow_html=True)

STATUS_COLORS = {
    "Match": "background-color: rgba(34,197,94,0.18)",
    "Match (inferred)": "background-color: rgba(34,139,34,0.07)",
    "Partial": "background-color: rgba(245,158,11,0.22)",
    "Conflict": "background-color: rgba(239,68,68,0.24)",
    "Unknown": "background-color: rgba(128,128,128,0.18)",
}
CONF_BADGE = {"High": ":green-badge[High]", "Medium": ":orange-badge[Medium]", "Low": ":red-badge[Low]",
              "Rejected": ":gray-badge[Rejected]"}


def md(text) -> str:
    """Escape Markdown in text that comes from external listings (prevents link/image injection)."""
    s = "" if text is None else str(text)
    for ch in "\\`*_{}[]()#+-.!|<>~":  # backslash first
        s = s.replace(ch, "\\" + ch)
    return s


def grid(df: pd.DataFrame, height: int | None = None, pin: int = 1, config: dict | None = None,
         max_rows_visible: int = 14, style=None):
    """Render a table with a fixed width per column (no squeezed or overlapping columns).

    Columns are sized from their header and content, key columns are pinned on the left, and the grid scrolls
    horizontally and vertically inside its own frame when it is larger than the screen.
    """
    config = dict(config or {})
    for i, col in enumerate(df.columns):
        vals = df[col].astype(str) if len(df) else pd.Series([], dtype=str)
        content = int(vals.str.len().quantile(0.9)) if len(vals) else 0
        words = max((len(w) for w in str(col).split()), default=4)
        chars = max(content, min(len(str(col)), 22), words)
        width = int(min(max(chars * 7.6 + 30, 80), 440))
        cfg = dict(config.get(col) or st.column_config.Column(col))
        if not isinstance(cfg.get("width"), int):
            cfg["width"] = width
        if i < pin:
            cfg["pinned"] = True
        config[col] = cfg
    if height is None:
        height = min(36 * (len(df) + 1) + 4, 36 * (max_rows_visible + 1) + 4)
    st.dataframe(style(df) if style else df, width="stretch", hide_index=True, height=height, column_config=config)


def env_creds() -> tuple[str, str]:
    """Server credentials from environment variables or Streamlit secrets (never displayed)."""
    cid = os.environ.get("DIGIKEY_CLIENT_ID", "").strip()
    sec = os.environ.get("DIGIKEY_CLIENT_SECRET", "").strip()
    if not (cid and sec):
        try:
            cid = cid or str(st.secrets.get("DIGIKEY_CLIENT_ID", "")).strip()
            sec = sec or str(st.secrets.get("DIGIKEY_CLIENT_SECRET", "")).strip()
        except Exception:  # no secrets file configured
            pass
    return cid, sec


# ----------------------------------------------------------------------------- sidebar
with st.sidebar:
    st.markdown(brand.sidebar_html(), unsafe_allow_html=True)
    st.header("Inputs")
    DATASET = "Digi-Key dataset (retrieved)"
    modes = ([DATASET] if SNAPSHOT.exists() else []) + ["Live Digi-Key API"]
    mode = st.radio("Price source", modes,
                    help="Dataset: Digi-Key listings and prices retrieved through the Product Information API v4. "
                         "Live: queries the API now for current prices.")

    cid, csec = env_creds()
    server_keys = bool(cid and csec)
    if mode == "Live Digi-Key API":
        if cid and csec:
            st.success("Connected to Digi-Key (secure server credentials)")
        else:
            st.info("Enter your Digi-Key Production app credentials. They are used for this session only "
                    "and are never stored or displayed.")
            cid = st.text_input("Client ID", type="password")
            csec = st.text_input("Client Secret", type="password")

    baseline = st.text_input("Baseline manufacturer", "TE Connectivity")
    default_cmp = ["Molex", "Hirschmann", "Lear"]
    comparisons = st.multiselect("Manufacturers to compare", default_cmp + ["Amphenol", "JST", "Samtec", "Hirose",
                                                                             "Würth Elektronik", "Phoenix Contact"],
                                 default=default_cmp, accept_new_options=True)
    cats = st.multiselect("Connector categories", list(CATEGORIES), default=list(CATEGORIES),
                          format_func=lambda k: CATEGORIES[k].label)
    pins = st.multiselect("Pin / position counts", list(range(1, 41)), default=[2, 3, 4, 5])
    qty = st.number_input("Price selection target (units)", min_value=1, max_value=1_000_000, value=2500, step=100)
    min_conf = st.selectbox("Minimum confidence included in averages", ["Medium", "High", "Low"], index=0)
    max_results = 100
    if mode == "Live Digi-Key API":
        max_results = st.slider("Max results per search term", 50, 300, 100, step=50,
                                help="Each 50 results is one API call per search term.")
        budget = budget_from_env()
        terms = sum(len(CATEGORIES[c].search_terms) for c in cats) if cats else 0
        est = terms * len(pins) * (1 + len(comparisons)) * -(-max_results // 50) + 1
        st.caption(f"Up to ~{est:,} Digi-Key calls (cached results are free). Per-run budget: {budget:,} calls."
                   + (" ⚠ This run may stop early at the budget; results so far are kept." if est > budget else ""))
    run = st.button("Run agent", type="primary", width="stretch")

# ----------------------------------------------------------------------------- header
st.markdown(brand.hero_html(["30+ characteristics · must / important / secondary", "Unknown is never a match",
                              "Authorized Digi-Key pricing · USD", "Every value sourced"]), unsafe_allow_html=True)
workspace = ux.nav()

if run:
    comparisons = [c.strip() for c in comparisons if c and c.strip()]
    if not cats or not pins or not comparisons or not baseline.strip():
        st.error("Choose a baseline, at least one comparison manufacturer, one category and one pin count.")
        st.stop()
    try:
        if mode == "Live Digi-Key API":
            client = DigiKeyClient(cid, csec, cache_dir=ROOT / "data" / "cache", call_budget=budget_from_env(),
                                   daily_cap=daily_cap_from_env() if server_keys else None)
            source = LiveSource(client)
        else:
            source = SnapshotSource(SNAPSHOT)
        cfg = RunConfig(baseline=baseline.strip(), comparisons=[c.strip() for c in comparisons if c.strip()],
                        categories=cats, pins=sorted(pins), target_qty=int(qty),
                        min_confidence=Confidence(min_conf), max_results_per_search=max_results)
        bar = st.progress(0.0, text="Starting…")
        reader = DatasheetReader(ROOT / "data" / "demo" / "datasheet_extracts.json", ROOT / "data" / "spec_overrides.csv",
                                 allow_download=(mode == "Live Digi-Key API"))
        agent = ConnectorFactorAgent(source, progress=lambda f, m: bar.progress(min(f, 1.0), text=m),
                                     datasheets=reader)
        with st.spinner("Analysing connectors…"):
            st.session_state["result"] = agent.run(cfg)
        reader.save()
        bar.empty()
    except DigiKeyError as e:
        st.error(f"Digi-Key: {e}")
        st.stop()
    except Exception as e:  # never show a raw traceback to visitors
        st.error("The analysis could not be completed. Please adjust the inputs and run it again.")
        st.stop()

def _make_client():
    return DigiKeyClient(cid, csec, cache_dir=ROOT / "data" / "cache", call_budget=budget_from_env(),
                         daily_cap=daily_cap_from_env() if server_keys else None)


def _make_source():
    if mode == "Live Digi-Key API":
        if not (cid and csec):
            raise DigiKeyError("Enter Digi-Key credentials in the sidebar to use live data.")
        return LiveSource(_make_client())
    return SnapshotSource(SNAPSHOT)


def _friendly_error(e: Exception) -> str:
    if isinstance(e, DigiKeyError):
        return f"Digi-Key: {e}"
    return "The analysis could not be completed. Please adjust the inputs and run it again."


ctx = {"grid": grid, "md": md, "root": ROOT, "live": mode == "Live Digi-Key API", "make_client": _make_client,
       "make_source": _make_source, "friendly_error": _friendly_error,
       "comparisons": [c.strip() for c in comparisons if c and c.strip() and c.strip().lower() != baseline.strip().lower()],
       "min_conf": min_conf}

if workspace == ux.WS_BOM:
    ux.render_bom(ctx)
    st.stop()

res = st.session_state.get("result")
if res is None and workspace != ux.WS_FACTOR:
    ux.needs_run(workspace)
if res is None:
    st.info("Choose the baseline, manufacturers, categories and pin counts in the sidebar, then select **Run agent**.")
    with st.expander("How the agent decides", expanded=True):
        st.markdown(
            "1. **Find** each manufacturer's parts per category and pin count (active parts only).\n"
            "2. **Match** on up to 30+ characteristics. *Must-match* fields (positions, rows, application, "
            "connector type, gender, mounting, orientation, termination, pitch, row spacing, FPC contact side "
            "and thickness, B2B stacking height) reject a pair on any conflict.\n"
            "3. **Score**: weighted match % (must ×3, important ×2, secondary ×1). Unknown is never a match.\n"
            "4. **Select** the highest-confidence pair; list close alternatives.\n"
            "5. **Price** at the Digi-Key break closest to the target (ties → lower quantity, flagged; "
            "no estimates).\n"
            "6. **Factor** = comparison ÷ baseline unit price; mean, median and range across valid pin counts.")
    st.stop()

ROUTES = {ux.WS_COST: ux.render_cost, ux.WS_NEGO: ux.render_negotiation, ux.WS_MON: ux.render_monitoring,
          ux.WS_REVIEW: ux.render_review}
if workspace in ROUTES:
    try:
        ROUTES[workspace](res, ctx)
    except Exception as e:  # never show a raw traceback to visitors
        st.error(_friendly_error(e))
    st.stop()

# ----------------------------------------------------------------------------- results
if res.origin == "snapshot":
    when = report.nice_time(res.source_description.split("(")[-1].split(",")[0])
    st.info(f"**Source:** Digi-Key Product Information API v4 · retrieved {when} · USD. "
            "Prices are as listed on the retrieval date; select *Live Digi-Key API* for current prices.")

valid = sum(p.included for p in res.pairs)
low = sum(1 for p in res.pairs if p.match and p.match.confidence == Confidence.LOW)
no_part = sum(1 for p in res.pairs if p.comparison is None)
no_price = sum(1 for p in res.pairs if p.comparison is not None and p.factor is None)
c1, c2, c3, c4, c5 = st.columns(5)
c1.metric("Comparisons", len(res.pairs))
c2.metric("Valid factors (in averages)", valid)
c3.metric("No comparable part", no_part)
c4.metric("Price unavailable", no_price)
c5.metric("Low-confidence matches", low)
st.caption(md(f"Baseline {res.config.baseline} vs {', '.join(res.config.comparisons)} · "
              f"Source: {report.nice_time(res.source_description)} · Currency {res.currency} · "
              f"Target {res.config.target_qty:,} units · Run {report.nice_time(res.started_at)}"))

tab_sum, tab_pairs, tab_ev, tab_trace, tab_dl = st.tabs(
    ["Manufacturer summary", "Spec match & pricing", "Evidence per pair", "Agent trace", "Downloads"])

with tab_sum:
    grid(report.summary_table(res), pin=1)
    st.markdown("##### Exploratory pin-count trends")
    any_trend = False
    for s in res.summaries:
        if s.summary.n == 0:
            continue
        any_trend = True
        with st.expander(f"{s.category_label} · {s.manufacturer}: mean {s.summary.mean:.3f}, "
                         f"median {s.summary.median:.3f} ({s.summary.n} pin counts)"):
            st.caption(md(s.trend_note))
            if s.trend and s.trend.r_squared is not None:
                st.code(s.trend.formula() + f"    (R² = {s.trend.r_squared:.2f}, exploratory)")
            pts = pd.DataFrame({"Pins": list(s.factors_by_pin), "Factor": list(s.factors_by_pin.values())})
            grid(pts, pin=1)
            if s.excluded:
                st.caption("Excluded: " + md("; ".join(f"{p} pins — {r}" for p, r in s.excluded.items())))
    if not any_trend:
        st.caption("No valid factors to analyse.")

with tab_pairs:
    df = report.pairs_table(res)
    link_cols = {c: st.column_config.LinkColumn(c, display_text="open", width=110) for c in df.columns
                 if ("link" in c or "datasheet" in c) and "status" not in c}
    grid(df, pin=1, max_rows_visible=16, config={
        **link_cols,
        "Match %": st.column_config.NumberColumn(format="%.1f%%"),
        "Factor": st.column_config.NumberColumn(format="%.3f"),
        "Differences or unknowns": st.column_config.TextColumn(width=420),
    })
    st.caption("Factor = comparison unit price ÷ baseline unit price at each part's break closest to the target. "
               "Rows with 'In average = No' are excluded from the summary for the stated reason.")

with tab_ev:
    if not res.pairs:
        st.info("No comparisons were produced for these inputs.")
    else:
        def label(i):
            p = res.pairs[i]
            tail = f"{p.comparison.mpn} · {p.match.score_pct:.0f}% {p.match.confidence.value}" if p.match else "no match"
            return f"#{i + 1} · {p.category_label} · {p.pins} pins · {p.manufacturer} — {tail}"
        labels = [label(i) for i in range(len(res.pairs))]
        idx = labels.index(st.selectbox("Comparison", labels))
        pr = res.pairs[idx]

        def part_card(col, title, part, price, price_reason):
            with col:
                st.markdown(f"**{md(title)}**")
                if part is None:
                    st.write("—")
                    return
                dk_pn = md(price.digikey_pn if price else part.digikey_pn) or "—"
                st.markdown(f"**{md(part.manufacturer)} {md(part.mpn)}**  \nDigi-Key PN: {dk_pn}"
                            f"  \n{md(part.description)}  \nStatus: {md(part.status)} · retrieved {md(report.nice_time(part.retrieved_at))}")
                links = []
                if part.product_url:
                    links.append(f"[Digi-Key listing]({part.product_url})")
                if part.datasheet_url:
                    links.append(f"[Datasheet]({part.datasheet_url})")
                st.markdown(" · ".join(links) if links else "_No Digi-Key or datasheet link listed_")
                st.caption("Datasheet: " + md(part.datasheet_status))
                if price:
                    st.markdown(f"**{price.unit_price:.4f} {price.currency}** at **{price.quantity:,}** units "
                                f"({md(price.package)})")
                    for n in price.notes:
                        st.caption("• " + md(n))
                    with st.expander("All listed price breaks"):
                        grid(report.price_breaks_table(price), pin=1)
                else:
                    st.error(md(price_reason or "Price unavailable"))

        a, b = st.container(key="partcards").columns(2)
        part_card(a, "Baseline", pr.baseline, pr.baseline_price, pr.baseline_price_reason)
        part_card(b, f"Comparison — {pr.manufacturer}", pr.comparison, pr.comparison_price, pr.comparison_price_reason)

        if pr.factor is not None:
            st.success(f"Factor **{pr.factor:.3f}** — {md(pr.manufacturer)} is "
                       f"{abs(pr.factor - 1) * 100:.1f}% {'more' if pr.factor > 1 else 'less'} expensive"
                       + ("" if pr.included else f" · ⚠ {md(pr.reason)}"))
        elif pr.reason:
            st.warning(md(pr.reason))
        for f in pr.flags:
            st.caption("⚑ " + md(f))

        if pr.baseline_reason:
            st.markdown(f"**Why this baseline part:** {md(pr.baseline_reason)}")
        if pr.match:
            st.markdown(f"**Match:** {pr.match.score_pct:.1f}% · {CONF_BADGE[pr.match.confidence.value]} — "
                        f"{md(pr.match.confidence_reason)}")
            st.markdown(f"**Why this comparison part:** {md(pr.selection_reason)}")
            st.caption(f"Candidates: {pr.candidates_found} found · {pr.candidates_eligible} eligible · "
                       f"{pr.candidates_accepted} passed must-match")
            if pr.rejection_reasons:
                st.caption("Rejected on must-match: " + md(", ".join(f"{k} ({v})" for k, v in pr.rejection_reasons)))
            spec = report.spec_table(pr)
            grid(spec, pin=2, max_rows_visible=18,
                 style=lambda d: d.style.map(lambda v: STATUS_COLORS.get(v, ""), subset=["Status"]))
            if pr.alternatives:
                st.markdown("**Similar alternatives considered**")
                grid(pd.DataFrame([{
                    "Part": f"{c.part.manufacturer} {c.part.mpn}", "Match %": c.match.score_pct,
                    "Confidence": c.match.confidence.value,
                    "Price": None if c.price is None else f"{c.price.unit_price:.4f} @ {c.price.quantity:,}",
                    "Issues": "; ".join(f"{f.label} ({f.status.value})" for f in c.match.issues()
                                        if f.status != Status.MATCH) or "—",
                } for c in pr.alternatives]), pin=1)
        elif pr.rejection_reasons:
            st.caption("Rejected on must-match: " + md(", ".join(f"{k} ({v})" for k, v in pr.rejection_reasons)))

with tab_trace:
    grid(report.trace_table(res), pin=0, height=600,
         config={"Message": st.column_config.TextColumn(width=760)})

with tab_dl:
    st.download_button("Excel workbook (all tables + evidence + trace)", report.to_excel(res),
                       "connector_factors.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    st.download_button("Markdown report", report.to_markdown(res), "connector_factors.md", "text/markdown")
    st.download_button("Full JSON (machine-readable)", report.to_json(res), "connector_factors.json",
                       "application/json")
