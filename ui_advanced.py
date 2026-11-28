"""Advanced workspaces for the PinFactor app (BOM, cost intelligence, negotiation, monitoring, review)."""
from __future__ import annotations

import io
import json
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from connector_agent import bom, certificate, history, negotiation, price_model, review, risk, volume
from connector_agent.connection import KitProvider, compare_connection, comparison_rows, to_jsonable
from connector_agent.models import Confidence
from connector_agent.report import _style_sheet, nice_time

WS_FACTOR = "Factor analysis"
WS_BOM = "BOM analysis"
WS_COST = "Cost intelligence"
WS_NEGO = "Supplier negotiation"
WS_MON = "Monitoring & alerts"
WS_REVIEW = "Review & certificates"
WORKSPACES = [WS_FACTOR, WS_BOM, WS_COST, WS_NEGO, WS_MON, WS_REVIEW]
WS_ICONS = {WS_FACTOR: ":material/analytics:", WS_BOM: ":material/upload_file:", WS_COST: ":material/insights:",
            WS_NEGO: ":material/handshake:", WS_MON: ":material/notifications_active:",
            WS_REVIEW: ":material/verified:"}

AXIS = dict(labelColor="#94A3B8", titleColor="#CBD5E1", gridColor="#1E293B", domainColor="#334155",
            tickColor="#334155", labelFont="Inter", titleFont="Inter")
PALETTE = ["#3B82F6", "#22D3EE", "#F59E0B", "#A78BFA", "#34D399", "#F472B6"]


def _chart(c: alt.Chart, height: int = 300):
    c = (c.properties(height=height, background="transparent")
         .configure_axis(**AXIS).configure_view(strokeWidth=0)
         .configure_legend(labelColor="#CBD5E1", titleColor="#94A3B8", orient="bottom")
         .configure_title(color="#E2E8F0", font="Inter", fontSize=13, anchor="start"))
    st.altair_chart(c, width="stretch")


def _excel(sheets: list[tuple[str, pd.DataFrame, str]], subtitle: str) -> bytes:
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        for name, df, title in sheets:
            df.to_excel(xw, sheet_name=name[:31], index=False)
            _style_sheet(xw.book[name[:31]], title, subtitle)
    return buf.getvalue()


def section(title: str, text: str):
    st.markdown(f'<div class="pf-section"><div class="pf-section-title">{title}</div>'
                f'<div class="pf-section-text">{text}</div></div>', unsafe_allow_html=True)


def nav() -> str:
    with st.container(key="wsnav"):
        choice = st.radio("Workspace", WORKSPACES, key="workspace", horizontal=True, label_visibility="collapsed",
                          format_func=lambda w: f"{WS_ICONS.get(w, '')} {w}")
    return choice or WS_FACTOR


def needs_run(name: str):
    st.info(f"**{name}** uses the results of an analysis. Choose the inputs in the sidebar and select **Run agent**.")


# ============================================================================ BOM
def render_bom(ctx):
    grid, md = ctx["grid"], ctx["md"]
    section("BOM analysis",
            "Upload a parts list. For every line the agent finds the part on Digi-Key, identifies its connector "
            "category and position count, searches each comparison manufacturer for a must-match equivalent and "
            "prices both at the line quantity. Savings count only equivalents at or above the minimum confidence.")
    c1, c2, c3 = st.columns([2, 1, 1])
    with c1:
        up = st.file_uploader("BOM file (CSV or Excel)", type=["csv", "xlsx"],
                              help="Needs a part number column (MPN). Optional: Manufacturer, Quantity. "
                                   f"Up to {bom.MAX_LINES} lines.")
    with c2:
        st.download_button("Download BOM template", bom.template_csv(), "pinfactor_bom_template.csv", "text/csv",
                           icon=":material/download:", width="stretch")
        sample = ctx["root"] / "data" / "demo" / "sample_bom.csv"
        use_sample = sample.exists() and st.button("Use sample BOM (15 lines)", icon=":material/table_view:",
                                                   width="stretch")
    with c3:
        go = st.button("Analyse BOM", type="primary", icon=":material/play_arrow:", width="stretch",
                       disabled=up is None and not st.session_state.get("bom_file"))
    if use_sample:
        st.session_state["bom_file"] = (sample.read_bytes(), "sample_bom.csv")
        go = True
    if up is not None:
        st.session_state["bom_file"] = (up.getvalue(), up.name)
    if go and st.session_state.get("bom_file"):
        data, name = st.session_state["bom_file"]
        lines, warnings = bom.parse(data, name)
        if not lines:
            for w in warnings:
                st.error(w)
            return
        comps = ctx["comparisons"]
        if not comps:
            st.error("Choose at least one manufacturer to compare in the sidebar.")
            return
        try:
            source = ctx["make_source"]()
        except Exception as e:  # noqa: BLE001
            st.error(ctx["friendly_error"](e))
            return
        bar = st.progress(0.0, text="Reading BOM…")
        try:
            rows = bom.analyse(source, lines, comps, Confidence(ctx["min_conf"]),
                               progress=lambda f, m: bar.progress(min(f, 1.0), text=m))
        except Exception as e:  # noqa: BLE001
            bar.empty()
            st.error(ctx["friendly_error"](e))
            return
        bar.empty()
        st.session_state["bom_result"] = (rows, warnings, name)
    res = st.session_state.get("bom_result")
    if not res:
        st.caption("Tip: start with the sample BOM to see the output, then upload your own list.")
        return
    rows, warnings, name = res
    t = bom.totals(rows)
    k = st.columns(5)
    k[0].metric("BOM lines", t["lines"])
    k[1].metric("Analysed", t["analysed"])
    k[2].metric("Cheaper equivalents", t["cheaper"])
    k[3].metric("Current spend (USD)", f"{t['spend']:,.0f}")
    k[4].metric("Potential savings (USD)", f"{t['savings']:,.0f}", f"-{t['savings_pct']:.1f}% of spend",
                delta_color="inverse")
    for w in warnings[:5]:
        st.caption("⚑ " + md(w))
    lt = bom.lines_table(rows)
    grid(lt, pin=2, config={"Equivalent link": st.column_config.LinkColumn(display_text="open", width=90),
                            "Saving (USD)": st.column_config.NumberColumn(format="%.2f"),
                            "Match %": st.column_config.NumberColumn(format="%.1f%%")})
    with st.expander("Every manufacturer considered per line"):
        grid(bom.options_table(rows), pin=2)
    sub = f"{name} · {len(rows)} lines · compared with {', '.join(ctx['comparisons'])} · USD"
    st.download_button("Excel: BOM cross-reference", _excel([
        ("BOM cross-reference", lt, "BOM cross-reference and savings"),
        ("All options", bom.options_table(rows), "Every manufacturer considered per line")], sub),
        "pinfactor_bom_analysis.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        icon=":material/download:")


# ============================================================================ cost intelligence
def _connection_items(res, ctx):
    key = ("conn", res.started_at)
    if st.session_state.get("conn_key") == key:
        return st.session_state["conn_items"]
    provider = KitProvider(ctx["root"] / "data" / "demo" / "connection_kits.json",
                           ctx["make_client"]() if ctx["live"] else None)
    items = [it for it in (compare_connection(pr, provider, res.config.target_qty) for pr in res.pairs) if it]
    if ctx["live"]:
        try:
            provider.save()
        except OSError:
            pass
    st.session_state["conn_key"], st.session_state["conn_items"] = key, items
    return items


def render_cost(res, ctx):
    grid, md = ctx["grid"], ctx["md"]
    t1, t2, t3, t4 = st.tabs(["Full connection cost", "Volume curve", "Supply risk", "Price DNA & fair price"])

    with t1:
        section("Full connection cost",
                "Housing + one terminal per position + wire seals (sealed) + mating half, each priced at the "
                "Digi-Key break closest to the quantity actually needed. Terminals come from Digi-Key associated "
                "products or the same product family; board-mount, IDC and FPC parts have contacts built in. "
                "Components are compared like-for-like (same plating, 20 AWG range) and never estimated.")
        if ctx["live"] and not st.session_state.get("conn_key") == ("conn", res.started_at):
            st.caption("Live mode: components are retrieved from Digi-Key (about 2–4 calls per housing, cached).")
        with st.spinner("Pricing full connections…"):
            items = _connection_items(res, ctx)
        if not items:
            st.info("No matched pairs in this run.")
        else:
            rows = pd.DataFrame(comparison_rows(items))
            done = rows["Full-connection factor"].notna().sum()
            rev = rows["Verdict"].str.startswith("Reverses").sum()
            k = st.columns(3)
            k[0].metric("Pairs with a complete connection cost", f"{done} of {len(rows)}")
            k[1].metric("Verdict reversed by terminals and seals", int(rev))
            diff = (rows["Full-connection factor"] - rows["Housing-only factor"]).abs()
            k[2].metric("Largest factor change", "—" if diff.dropna().empty else f"{diff.max():.3f}")
            grid(rows, pin=3, config={"Notes": st.column_config.TextColumn(width=420)})
            labels = [f"{i.category_label} · {i.pins} pins · {i.manufacturer}" for i in items]
            pick = st.selectbox("Component breakdown", labels)
            it = items[labels.index(pick)]
            a, b = st.container(key="conncards").columns(2)
            for col, side, title in ((a, it.baseline, "Baseline connection"), (b, it.comparison, "Comparison connection")):
                with col:
                    st.markdown(f"**{title}** · total "
                                + (f"**{side.total:.4f} USD**" if side.total is not None else "_incomplete_"))
                    grid(pd.DataFrame([{
                        "Role": c.role, "Part": c.mpn, "Description": c.description, "Per connector": c.qty_per_connector,
                        "Unit price (USD)": c.unit_price, "Line cost (USD)": None if c.line_cost is None else round(c.line_cost, 5),
                        "Priced at": None if c.price_qty is None else f"{c.price_qty:,}", "Basis": c.note,
                        "Link": c.url} for c in side.components]), pin=1,
                        config={"Link": st.column_config.LinkColumn(display_text="open", width=80)})
            for n in dict.fromkeys(it.notes):
                st.caption("• " + md(n))
            st.download_button("Excel: full connection cost", _excel([
                ("Connection cost", rows, "Full connection cost: housing + terminals + seals + mating half")],
                f"Target {res.config.target_qty:,} connectors · USD"),
                "pinfactor_connection_cost.xlsx",
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", icon=":material/download:")
            st.download_button("JSON: component evidence", json.dumps(to_jsonable(items), indent=1, default=str),
                               "pinfactor_connection_cost.json", "application/json", icon=":material/data_object:")

    with t2:
        section("Volume curve",
                "The factor at every quantity, using the Digi-Key price tier a buyer actually pays at that quantity "
                "(largest listed break at or below it). Shows where the cheaper supplier changes.")
        pairs = [p for p in res.pairs if p.comparison is not None and p.baseline is not None]
        if not pairs:
            st.info("No matched pairs in this run.")
        else:
            labels = [f"{p.category_label} · {p.pins} pins · {p.manufacturer} ({p.comparison.mpn})" for p in pairs]
            pr = pairs[labels.index(st.selectbox("Pair", labels, key="vol_pair"))]
            df = volume.pair_curve(pr)
            for line in volume.crossovers(df, pr.manufacturer, res.config.baseline):
                st.success(line)
            long = df.melt("Quantity", ["Baseline unit price", "Comparison unit price"], "Series", "Unit price").dropna()
            long["Series"] = long["Series"].map({"Baseline unit price": f"{res.config.baseline} {pr.baseline.mpn}",
                                                 "Comparison unit price": f"{pr.manufacturer} {pr.comparison.mpn}"})
            c1, c2 = st.columns(2)
            with c1:
                _chart(alt.Chart(long, title="Unit price by quantity (USD)").mark_line(point=True, strokeWidth=2.5)
                       .encode(x=alt.X("Quantity:Q", scale=alt.Scale(type="log"), title="Quantity (log scale)"),
                               y=alt.Y("Unit price:Q", title="USD per unit"),
                               color=alt.Color("Series:N", scale=alt.Scale(range=PALETTE), title=None),
                               tooltip=["Series", alt.Tooltip("Quantity:Q", format=","),
                                        alt.Tooltip("Unit price:Q", format=".4f")]))
            with c2:
                fd = df.dropna(subset=["Factor"])
                line = alt.Chart(fd, title="Factor by quantity").mark_line(point=True, color="#22D3EE", strokeWidth=2.5) \
                    .encode(x=alt.X("Quantity:Q", scale=alt.Scale(type="log"), title="Quantity (log scale)"),
                            y=alt.Y("Factor:Q", scale=alt.Scale(zero=False)),
                            tooltip=[alt.Tooltip("Quantity:Q", format=","), alt.Tooltip("Factor:Q", format=".3f")])
                rule = alt.Chart(pd.DataFrame({"y": [1.0]})).mark_rule(color="#F59E0B", strokeDash=[5, 4]).encode(y="y:Q")
                _chart(alt.layer(line, rule))
            grid(df.assign(**{"Quantity": df["Quantity"].map(lambda q: f"{q:,}")}), pin=1,
                 config={"Factor": st.column_config.NumberColumn(format="%.3f")})
            mc = volume.manufacturer_curves(res.pairs)
            if not mc.empty:
                st.markdown("##### Median factor by quantity, per category")
                _chart(alt.Chart(mc).mark_line(point=True, strokeWidth=2)
                       .encode(x=alt.X("Quantity:Q", scale=alt.Scale(type="log"), title="Quantity (log scale)"),
                               y=alt.Y("Median factor:Q", scale=alt.Scale(zero=False)),
                               color=alt.Color("Category:N", scale=alt.Scale(range=PALETTE)),
                               strokeDash="Manufacturer:N",
                               tooltip=["Category", "Manufacturer", alt.Tooltip("Quantity:Q", format=","),
                                        alt.Tooltip("Median factor:Q", format=".3f"), "Pairs"]), height=320)

    with t3:
        section("Supply risk",
                "A 0–100 score per part from lifecycle status, Digi-Key stock against the quantity needed, "
                "manufacturer lead time and the number of manufacturers offering a must-match equivalent. "
                "Low < 20 · Medium < 45 · High ≥ 45. Every driver is listed.")
        rt = pd.DataFrame(risk.risk_table(res))
        if rt.empty:
            st.info("No parts in this run.")
        else:
            lvl = lambda col: rt[col].astype(str).str.split(" ").str[0]
            k = st.columns(3)
            k[0].metric("High-risk equivalents", int((lvl("Comparison risk") == "High").sum()))
            k[1].metric("High-risk baseline parts", int((lvl("Baseline risk") == "High").sum()))
            k[2].metric("Low-risk equivalents", int((lvl("Comparison risk") == "Low").sum()))
            grid(rt, pin=3, config={"Baseline risk drivers": st.column_config.TextColumn(width=360),
                                    "Comparison risk drivers": st.column_config.TextColumn(width=360)})

    with t4:
        section("Price DNA & fair price",
                "An explainable model fitted on every priced part the agent evaluated shows what drives connector "
                "price, and the price a part with the same characteristics typically has.")
        pm = st.session_state.get("pm") if st.session_state.get("pm_key") == res.started_at else None
        if pm is None:
            pm = price_model.fit(res)
            st.session_state["pm"], st.session_state["pm_key"] = pm, res.started_at
        st.caption(md(pm.note))
        if pm.effects:
            ef = pd.DataFrame([{"Characteristic": e.feature, "Effect %": round(e.effect_pct, 1),
                                "Low %": round(e.low_pct, 1), "High %": round(e.high_pct, 1),
                                "Parts": e.parts_with, "Reliable": "Yes" if e.reliable else "No"} for e in pm.effects])
            for e in [e for e in pm.effects if e.reliable][:4]:
                st.markdown(f"- **{md(e.feature)}** → price {'+' if e.effect_pct >= 0 else ''}{e.effect_pct:.0f}% "
                            f"(90% interval {e.low_pct:+.0f}% to {e.high_pct:+.0f}%, {e.parts_with:,} parts)")
            bars = alt.Chart(ef, title="Effect on price (90% interval)").mark_bar(cornerRadius=3).encode(
                y=alt.Y("Characteristic:N", sort="-x", title=None),
                x=alt.X("Effect %:Q", title="Change in price (%)"),
                color=alt.condition("datum['Effect %'] > 0", alt.value("#F59E0B"), alt.value("#22D3EE")),
                opacity=alt.condition("datum.Reliable == 'Yes'", alt.value(1.0), alt.value(0.35)),
                tooltip=["Characteristic", "Effect %", "Low %", "High %", "Parts", "Reliable"])
            ticks = alt.Chart(ef).mark_rule(color="#E2E8F0").encode(y="Characteristic:N", x="Low %:Q", x2="High %:Q")
            _chart(alt.layer(bars, ticks), height=max(220, 34 * len(ef)))
            st.markdown("##### Fair price check")
            f1, f2 = st.columns([1, 2])
            with f1:
                show = st.selectbox("Show", ["Above fair price", "Below fair price", "Within fair range", "All parts"])
            fair = pm.fair if show == "All parts" else pm.fair[pm.fair["Assessment"] == show]
            with f2:
                st.caption(f"{len(fair):,} part(s). Fair price = typical price for the same listed characteristics.")
            grid(fair, pin=2, config={"Digi-Key link": st.column_config.LinkColumn(display_text="open", width=80),
                                      "Description": st.column_config.TextColumn(width=300)})


# ============================================================================ negotiation
def render_negotiation(res, ctx):
    grid = ctx["grid"]
    section("Supplier negotiation pack",
            "For every pair included in the averages: when the equivalent is cheaper, the baseline supplier is "
            "asked to meet its listed price, with the specification evidence attached. Leverage reflects match "
            "confidence and the alternative's supply risk.")
    df = negotiation.pack(res)
    if df.empty:
        st.info("No pairs are included in the averages for this run.")
        return
    s = negotiation.summary(res, df)
    k = st.columns(4)
    k[0].metric("Price-reduction requests", s["opportunities"])
    k[1].metric(f"Savings at {res.config.target_qty:,} units", f"{s['savings']:,.0f} USD")
    k[2].metric("Strong leverage", s["strong"])
    k[3].metric("Parts benchmarked", s["lines"])
    grid(df, pin=2, config={
        "Talking point": st.column_config.TextColumn(width=520),
        **{c: st.column_config.LinkColumn(display_text="open", width=80)
           for c in ("Baseline Digi-Key link", "Evidence Digi-Key link", "Evidence datasheet")}})
    text = negotiation.email_text(res, df)
    st.markdown("##### Supplier brief")
    st.text_area("Ready to paste into an e-mail or meeting notes", text, height=220)
    c1, c2 = st.columns(2)
    sub = f"Baseline {res.config.baseline} · target {res.config.target_qty:,} units · USD · {nice_time(res.source_description)}"
    with c1:
        st.download_button("Excel: negotiation pack", _excel([("Negotiation pack", df, "Supplier negotiation pack")], sub),
                           "pinfactor_negotiation_pack.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           icon=":material/download:", width="stretch")
    with c2:
        st.download_button("Text: supplier brief", text, "pinfactor_supplier_brief.txt", "text/plain",
                           icon=":material/description:", width="stretch")


# ============================================================================ monitoring
def render_monitoring(res, ctx):
    grid = ctx["grid"]
    folder = ctx["root"] / "data" / "history"
    section("Monitoring & alerts",
            "Every recorded run is kept as a dated price record. A weekly GitHub Actions job records live Digi-Key "
            "prices automatically. Alerts compare this run with the most recent earlier record: price changes of 5% "
            "or more, stock drops, lifecycle changes and factor movements.")
    records = history.load(folder)
    cur = history.record(res)
    prev = history.latest_before(records, cur)
    k = st.columns(3)
    k[0].metric("Price records", len(records))
    k[1].metric("Latest record", nice_time(records[-1]["recorded_at"]) if records else "—")
    k[2].metric("Compared with", nice_time(prev["recorded_at"]) if prev else "—")
    if prev is None:
        st.info("No earlier record to compare with. Alerts appear when this run is compared with an older record "
                "(for example a live run, or after the next weekly recording).")
    else:
        al = history.alerts(prev, cur)
        if al.empty:
            st.success("No alerts: prices, stock, lifecycle and factors are unchanged beyond the thresholds.")
        else:
            a = st.columns(3)
            for i, sev in enumerate(("High", "Medium", "Info")):
                a[i].metric(f"{sev} alerts", int((al["Severity"] == sev).sum()))
            grid(al, pin=1)
    series = history.factor_series(records + ([cur] if prev is not None else []))
    if series["Date"].nunique() >= 2:
        st.markdown("##### Mean factor over time")
        _chart(alt.Chart(series).mark_line(point=True, strokeWidth=2).encode(
            x=alt.X("Date:T", title=None), y=alt.Y("Mean factor:Q", scale=alt.Scale(zero=False)),
            color=alt.Color("Category:N", scale=alt.Scale(range=PALETTE)), strokeDash="Manufacturer:N",
            tooltip=["Date:T", "Category", "Manufacturer", alt.Tooltip("Mean factor:Q", format=".3f")]))
    else:
        st.caption("The factor trend chart appears once two or more dated records exist.")
    with st.expander("Weekly automatic recording (GitHub Actions)"):
        st.markdown("The workflow `.github/workflows/weekly-price-history.yml` runs every Monday 06:00 UTC. "
                    "Add the repository secrets **DIGIKEY_CLIENT_ID** and **DIGIKEY_CLIENT_SECRET** "
                    "(Settings → Secrets and variables → Actions). Each run commits a new dated record and refreshes "
                    "the dataset; the app picks it up on its next deploy.")
    c1, c2 = st.columns(2)
    with c1:
        st.download_button("JSON: this run's price record", json.dumps(cur, indent=1), f"pinfactor_record_{cur['date']}.json",
                           "application/json", icon=":material/download:", width="stretch")
    with c2:
        if ctx["live"] and st.button("Save this run to history", icon=":material/save:", width="stretch"):
            try:
                st.success(f"Saved {history.save(res, folder).name}")
            except OSError:
                st.warning("This deployment cannot write files; download the record instead.")


# ============================================================================ review & certificates
def _log(ctx) -> review.ReviewLog:
    if "review_log" not in st.session_state:
        st.session_state["review_log"] = review.ReviewLog(ctx["root"] / "data" / "reviews.csv")
    return st.session_state["review_log"]


def render_review(res, ctx):
    grid, md = ctx["grid"], ctx["md"]
    section("Engineering review & certificates",
            "Engineers approve or reject each proposed equivalent. Every decision is an audit record (who, when, "
            "why, and the status of every characteristic). The matcher learns which characteristics really decide "
            "approval and shows a learned score next to the standard score. Each pair has a one-page PDF certificate.")
    log = _log(ctx)
    pairs = [p for p in res.pairs if p.comparison is not None and p.match is not None]
    if not pairs:
        st.info("No matched pairs in this run.")
        return
    mult, learned = review.learn(log.records)
    labels = [f"{p.category_label} · {p.pins} pins · {p.manufacturer} — {p.comparison.mpn} "
              f"({p.match.score_pct:.0f}% {p.match.confidence.value})" for p in pairs]
    pr = pairs[labels.index(st.selectbox("Pair to review", labels, key="rev_pair"))]
    pid = review.pair_id(pr)
    last = log.latest(pid)
    n = risk.cell_sources(res.pairs, pr.category, pr.pins)
    rb, rc = risk.assess(pr.baseline, res.config.target_qty, n), risk.assess(pr.comparison, res.config.target_qty, n)
    k = st.columns(4)
    k[0].metric("Standard score", f"{pr.match.score_pct:.1f}%")
    k[1].metric("Learned score", f"{review.learned_score(pr.match, mult):.1f}%")
    k[2].metric("Factor", "—" if pr.factor is None else f"{pr.factor:.3f}")
    k[3].metric("Decision", last["decision"] if last else "Pending")
    left, right = st.container(key="revcards").columns(2)
    with left:
        st.markdown(f"**{md(pr.baseline.manufacturer)} {md(pr.baseline.mpn)}** → "
                    f"**{md(pr.comparison.manufacturer)} {md(pr.comparison.mpn)}**")
        issues = [f"{f.label}: {f.status.value}" for f in pr.match.issues() if f.status.value != "Match"]
        st.caption("Open points: " + md("; ".join(issues) if issues else "none"))
        st.caption(f"Supply risk: baseline {rb.label}, equivalent {rc.label}")
        if last:
            st.caption(md(f"Last decision: {last['decision']} by {last['reviewer']} on {last['time_utc']} UTC — "
                          f"{last['reason'] or 'no reason given'}"))
    with right:
        with st.form(f"review_{pid}", clear_on_submit=True, border=True):
            who = st.text_input("Reviewer name", max_chars=80)
            decision = st.radio("Decision", ["Approved", "Rejected"], horizontal=True)
            why = st.text_area("Reason", max_chars=500, height=80,
                               placeholder="e.g. Housing material difference acceptable for this application")
            if st.form_submit_button("Record decision", type="primary", icon=":material/how_to_reg:"):
                if not who.strip():
                    st.error("Enter the reviewer name.")
                else:
                    log.add(review.make_record(pr, who, decision, why))
                    st.rerun()
    pdf = certificate.build(pr, res, log.latest(pid), rb, rc)
    st.download_button("PDF: replacement certificate", pdf, f"pinfactor_certificate_{pid}.pdf", "application/pdf",
                       type="primary", icon=":material/picture_as_pdf:")

    st.markdown("##### Audit trail")
    if log.records:
        grid(log.table().iloc[::-1], pin=1)
    else:
        st.caption("No decisions recorded yet.")
    c1, c2 = st.columns(2)
    with c1:
        st.download_button("CSV: audit trail", log.to_csv(), "pinfactor_review_audit.csv", "text/csv",
                           icon=":material/download:", width="stretch", disabled=not log.records)
    with c2:
        upl = st.file_uploader("Import an audit trail (CSV)", type=["csv"], key="audit_up",
                               help="Merge decisions recorded in another session.")
        if upl is not None and st.session_state.get("audit_merged") != upl.file_id:
            log.merge(review.ReviewLog.parse(upl.getvalue().decode("utf-8-sig", errors="replace")))
            st.session_state["audit_merged"] = upl.file_id
            st.rerun()
    st.markdown("##### What the matcher has learned")
    if learned.empty:
        st.caption("Learning starts after the first decisions: characteristics whose mismatch leads to rejection "
                   "gain weight, ones engineers accept lose weight (0.5x–2.0x, after 3 decisions each).")
    else:
        grid(learned, pin=1)
        grid(pd.DataFrame([{"Pair": f"{p.category_label} · {p.pins} pins · {p.manufacturer} {p.comparison.mpn}",
                            "Standard score": round(p.match.score_pct, 1),
                            "Learned score": review.learned_score(p.match, mult),
                            "Decision": (log.latest(review.pair_id(p)) or {}).get("decision", "Pending")}
                           for p in pairs]), pin=1)
