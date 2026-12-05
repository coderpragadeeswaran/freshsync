"""FreshSync web UI: a thin Streamlit layer over the same engine the CLI uses.

    streamlit run app/streamlit_app.py

Three steps: Upload -> Review matches -> Apply & download. All matching, review
resolution, writing and verification happen in ``freshsync.pipeline``; this file
only collects input and renders results.
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from html import escape
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:  # works without `pip install -e .`
    sys.path.insert(0, str(ROOT / "src"))

from freshsync.config import load_settings  # noqa: E402
from freshsync.errors import FreshSyncError, IntegrityError  # noqa: E402
from freshsync.models import Decision  # noqa: E402
from freshsync.pipeline import REVIEW_CHOICES, Analysis, ReviewerChoice, analyze, execute  # noqa: E402

SAMPLE_PRODUCTS = ROOT / "data" / "input" / "Product Details XL.xls"
SAMPLES = {
    "Farmer extract (given)": ROOT / "data" / "input" / "Farmer Extract XL.xls",
    "Edge cases (typos, duplicates, bad values)": ROOT / "data" / "samples" / "farmer_edge_cases.xlsx",
}
PENDING = "Leave pending"
STEPS = ["Upload", "Review matches", "Apply & download"]

st.set_page_config(page_title="FreshSync", layout="wide", initial_sidebar_state="collapsed")
st.markdown(f"<style>{(Path(__file__).parent / 'style.css').read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
ss = st.session_state
ss.setdefault("step", 0)


# ---------------------------------------------------------------------------
# small render helpers
# ---------------------------------------------------------------------------
def label(text: str, note: str | None = None) -> None:
    st.markdown(f'<div class="fs-label">{escape(text)}</div>', unsafe_allow_html=True)
    if note:
        st.markdown(f'<div class="fs-note">{escape(note)}</div>', unsafe_allow_html=True)


def chip(decision: str) -> str:
    return f'<span class="fs-chip {decision.lower()}">{escape(decision)}</span>'


def header(analysis: Analysis | None) -> None:
    kpis = ""
    if analysis is not None:
        c = analysis.counts()
        issues = sum(1 for i in analysis.issues if i.severity.value != "INFO")
        items = [("Farmer rows", len(analysis.results), ""), ("Auto", c["AUTO"], "auto"),
                 ("Review", c["REVIEW"], "review"), ("Unmatched", c["UNMATCHED"], "unmatched"),
                 ("Issues", issues, "")]
        kpis = "".join(f'<div class="fs-kpi {cls}"><div class="v">{v}</div><div class="l">{escape(k)}</div></div>'
                       for k, v, cls in items)
    st.markdown(
        f'<div class="fs-header"><div class="fs-brand"><div class="fs-wordmark">Fresh<span>Sync</span></div>'
        f'<div class="fs-tagline">Catalogue update engine</div></div><div class="fs-kpis">{kpis}</div></div>',
        unsafe_allow_html=True)


def stepper(active: int) -> None:
    parts = []
    for i, name in enumerate(STEPS):
        cls = "active" if i == active else ("done" if i < active else "")
        parts.append(f'<div class="fs-step {cls}"><b>{i + 1}</b>{escape(name)}</div>')
    st.markdown(f'<div class="fs-steps">{"".join(parts)}</div>', unsafe_allow_html=True)


def decision_style(value: str) -> str:
    colours = {"AUTO": ("#E4F1EA", "#1F5E46"), "REVIEW": ("#FBF0DA", "#8A6D1F"), "UNMATCHED": ("#F4E4E2", "#8E3B33")}
    if value in colours:
        bg, fg = colours[value]
        return f"background-color: {bg}; color: {fg}; font-weight: 600"
    return ""


def go(step: int) -> None:
    ss.step = step


def session_dir(name: str) -> Path:
    """Per-session temporary workspace (config copy, ledger, uploads, outputs): never writes to the repo,
    so repeated demo runs by different visitors always start clean."""
    if "workdir" not in ss:
        base = Path(tempfile.mkdtemp(prefix="freshsync_session_"))
        shutil.copytree(ROOT / "config", base / "config")   # learned aliases stay in this session
        for sub in ("state", "uploads", "out"):
            (base / sub).mkdir()
        ss.workdir = base
    return ss.workdir / name


# ---------------------------------------------------------------------------
# step 1: upload
# ---------------------------------------------------------------------------
def save_upload(upload, folder: Path) -> Path:
    path = folder / Path(upload.name).name
    path.write_bytes(upload.getvalue())
    return path


def step_upload() -> None:
    label("Input files", "Upload the catalogue and a farmer delivery extract, or use the bundled sample data.")
    c1, c2 = st.columns(2)
    with c1:
        products = st.file_uploader("Catalogue (Product Details)", type=["xlsx", "xls"], key="up_products")
    with c2:
        farmer = st.file_uploader("Farmer extract", type=["xlsx", "xls"], key="up_farmer")
    use_sample = st.checkbox("Use bundled sample data", value=products is None and farmer is None)
    sample = st.radio("Sample farmer file", list(SAMPLES), horizontal=True, disabled=not use_sample,
                      label_visibility="collapsed")

    if st.button("Analyze", type="primary", key="analyze"):
        folder = Path(tempfile.mkdtemp(dir=session_dir("uploads")))
        if use_sample:
            p_path, f_path = SAMPLE_PRODUCTS, SAMPLES[sample]
        elif products is None or farmer is None:
            st.error("Upload both files, or tick 'Use bundled sample data'.")
            return
        else:
            p_path, f_path = save_upload(products, folder), save_upload(farmer, folder)
        try:
            with st.spinner("Matching…"):
                ss.analysis = analyze(p_path, f_path, load_settings(session_dir("config")),
                                      state_dir=session_dir("state"))
        except FreshSyncError as exc:
            st.error(str(exc))
            return
        ss.pop("review_df", None)
        ss.pop("result", None)
        go(1)
        st.rerun()


# ---------------------------------------------------------------------------
# step 2: review
# ---------------------------------------------------------------------------
def matches_frame(a: Analysis) -> pd.DataFrame:
    rows = []
    for r in a.results:
        o = r.chosen or r.nearest
        delta = "-"
        if o is not None and o.stock_delta is not None and r.decision != Decision.UNMATCHED:
            delta = ("+" if r.decision == Decision.AUTO else "suggest +") + f"{o.stock_delta:g}"
        prices = f"{o.new_price if o.new_price is not None else 'kept'} / {o.new_mrp if o.new_mrp is not None else 'kept'}" \
            if o is not None and r.decision != Decision.UNMATCHED else "-"
        rows.append({
            "Row": r.farmer.rows_label, "Decision": r.decision.value, "Farmer product": r.farmer.name,
            "SKU": o.item_code if o else "-", "Catalogue product": f"{o.product} [{o.variant}]" if o else "-",
            "Confidence": float(r.confidence), "Stock": delta, "Price / MRP": prices,
            "Why": "; ".join(r.flags) if r.decision == Decision.AUTO else r.why,
        })
    return pd.DataFrame(rows)


def option_text(o) -> str:
    stock = f"+{o.stock_delta:g}" if o.stock_delta is not None else "stock unchanged"
    kind = " (proportional)" if o.proportional else (" (estimated)" if o.estimated else "")
    return f"{o.item_code} · {o.product} [{o.variant}] · score {o.score or 0:.0f} · {stock}{kind}, price {o.new_price}"


def review_frame(a: Analysis) -> pd.DataFrame:
    rows = []
    for r in a.results:
        if r.decision != Decision.REVIEW:
            continue
        opts = [option_text(o) for o in r.options] + ["-"] * (3 - len(r.options))
        rows.append({"ID": r.farmer.key, "Farmer product": r.farmer.name, "Why review": r.why,
                     "Candidate 1": opts[0], "Candidate 2": opts[1], "Candidate 3": opts[2],
                     "Decision": PENDING, "item_code": ""})
    return pd.DataFrame(rows)


def explanation_frame(r) -> pd.DataFrame:
    cols = {"rank": "#", "item_code": "item_code", "product": "Product", "variant": "Variant", "score": "Score",
            "lexical": "Lexical", "head_noun": "Head", "category_pts": "Category", "variant_fit": "Fit",
            "price": "Price", "penalties": "Penalties", "blocked": "Blocked", "conversion": "Stock conversion"}
    df = pd.DataFrame(r.explanations)[list(cols)].rename(columns=cols)
    df["Blocked"] = df["Blocked"].map({True: "blocked", False: ""})
    return df


def step_review() -> None:
    a: Analysis = ss.analysis
    label("Matches", f"{a.farmer_path.name} against {a.products_path.name} · "
                     f"{len(a.catalogue.rows)} SKUs in {len(a.catalogue.parents)} parent products")
    df = matches_frame(a)
    st.dataframe(
        df.style.map(decision_style, subset=["Decision"]), hide_index=True, width="stretch",
        column_config={
            "Confidence": st.column_config.ProgressColumn("Confidence", min_value=0, max_value=100, format="%.0f"),
            "Why": st.column_config.TextColumn("Why", width="large"),
            "Catalogue product": st.column_config.TextColumn("Catalogue product", width="medium"),
        })

    review = review_frame(a)
    if not review.empty:
        label("Review queue", "Approve a candidate, enter an item_code, or reject. Approved matches are "
                              "remembered for the next run.")
        base = ss.get("review_df")
        if base is not None and list(base["ID"]) == list(review["ID"]):
            review = base
        ss.review_df = st.data_editor(
            review, hide_index=True, width="stretch", key="review_editor",
            disabled=["ID", "Farmer product", "Why review", "Candidate 1", "Candidate 2", "Candidate 3"],
            column_config={
                "Decision": st.column_config.SelectboxColumn("Decision", options=[PENDING] + REVIEW_CHOICES,
                                                             required=True, width="medium"),
                "item_code": st.column_config.TextColumn("item_code", help="Used with 'Enter item_code'"),
                "Why review": st.column_config.TextColumn("Why review", width="large"),
            })

    label("Signal breakdown", "Every candidate's score is the sum of weighted signals minus penalties.")
    for r in a.results:
        title = f"{r.farmer.key} · {r.farmer.name} — {r.decision.value} {r.confidence:.0f}"
        with st.expander(title):
            st.markdown(f"{chip(r.decision.value)} &nbsp; <span class='fs-note'>{escape(r.why)}</span>",
                        unsafe_allow_html=True)
            st.markdown(f"<div class='fs-mono'>normalised: {escape(r.profile_desc)}</div>", unsafe_allow_html=True)
            if r.explanations:
                st.dataframe(explanation_frame(r), hide_index=True, width="stretch")
                st.caption(r.explanations[0]["reason"])

    issues = [i for i in a.issues if i.severity.value != "INFO" or i.source == "farmer"]
    with st.expander(f"Data quality issues ({len(issues)} shown, INFO catalogue items in the report)"):
        st.dataframe(pd.DataFrame([{"Severity": i.severity.value, "Source": i.source, "Row": i.row, "Field": i.field,
                                    "Issue": i.message, "Action": i.action} for i in issues]),
                     hide_index=True, width="stretch")

    b1, b2, _ = st.columns([1, 1.4, 6])
    b1.button("Back", on_click=go, args=(0,))
    b2.button("Continue to apply", type="primary", on_click=go, args=(2,))


# ---------------------------------------------------------------------------
# step 3: apply
# ---------------------------------------------------------------------------
def reviewer_decisions() -> dict[str, ReviewerChoice]:
    df = ss.get("review_df")
    out: dict[str, ReviewerChoice] = {}
    if df is None:
        return out
    for _, row in df.iterrows():
        choice = ReviewerChoice.parse(row["Decision"] if row["Decision"] != PENDING else None, row.get("item_code"))
        if choice:
            out[row["ID"]] = choice
    return out


def _num(v: object) -> str:
    return f"{v:g}" if isinstance(v, (int, float)) and not isinstance(v, bool) else escape(str(v))


def diff_view(res) -> None:  # noqa: ANN001 - RunResult
    """Before/after table of the cells that actually changed, next to the integrity result."""
    changed = [c for c in res.applied if c.old != c.new]
    label("Before / after", "Only cells whose value changed. Every other cell of the workbook is byte-identical.")
    left, right = st.columns([3, 1])
    with left:
        if not changed:
            st.markdown('<div class="fs-note">No cell values changed.</div>', unsafe_allow_html=True)
        else:
            names = {"mrp": "mrp_price"}
            rows = "".join(
                f"<tr><td class='fs-mono'>{escape(c.item_code)}</td><td>{escape(c.product)}</td>"
                f"<td>{escape(c.variant)}</td><td>{names.get(c.field, c.field)}</td>"
                f"<td><span class='fs-old'>{_num(c.old)}</span> → <span class='fs-new'>{_num(c.new)}</span></td>"
                f"<td class='fs-num'>{'' if c.delta is None else f'{c.delta:+g}'}</td></tr>"
                for c in changed)
            st.markdown("<table class='fs-diff'><thead><tr><th>item_code</th><th>Product</th><th>Variant</th>"
                        f"<th>Field</th><th>Old → new</th><th>Delta</th></tr></thead><tbody>{rows}</tbody></table>",
                        unsafe_allow_html=True)
    with right:
        i = res.integrity
        badge = "pass" if i.ok else "fail"
        st.markdown(
            f'<div class="fs-panel"><div class="k">Integrity check</div>'
            f'<div class="vv"><span class="fs-chip {badge}">{i.label}</span></div>'
            f'<div class="k" style="margin-top:10px">Cells compared</div><div class="vv">{i.cells_compared:,}</div>'
            f'<div class="k" style="margin-top:10px">Cells changed</div><div class="vv">{i.cells_changed}</div></div>',
            unsafe_allow_html=True)


def step_apply() -> None:
    a: Analysis = ss.analysis
    decisions = reviewer_decisions()
    auto = sum(1 for r in a.results if r.decision == Decision.AUTO)
    label("Apply", f"{auto} automatic update(s) and {len(decisions)} reviewer decision(s) will be applied to a copy "
                   "of the catalogue. Only price, mrp_price and stock of matched rows change.")
    c1, c2 = st.columns(2)
    dry = c1.checkbox("Dry run (verify only, write nothing)")
    force = c2.checkbox("Force: re-apply stock already recorded in the ledger")
    b1, b2, _ = st.columns([1, 1.4, 6])
    b1.button("Back", on_click=go, args=(1,))
    if b2.button("Apply updates", type="primary"):
        out = Path(tempfile.mkdtemp(dir=session_dir("out")))
        try:
            with st.spinner("Writing and verifying…"):
                ss.result = execute(a, out, dry_run=dry, force=force, decisions=decisions, source="ui",
                                    state_dir=session_dir("state"))
            ss.result_error = None
        except IntegrityError as exc:
            ss.result, ss.result_error = None, str(exc)
        except FreshSyncError as exc:
            st.error(str(exc))
            return

    if ss.get("result_error"):
        st.markdown(f'<span class="fs-chip fail">INTEGRITY FAIL</span> &nbsp; {escape(ss.result_error)}',
                    unsafe_allow_html=True)
    res = ss.get("result")
    if res is None:
        return
    label("Result")
    badge = "pass" if res.integrity.ok else "fail"
    st.markdown(f'<span class="fs-chip {badge}">INTEGRITY {res.integrity.label}</span> &nbsp; '
                f'<span class="fs-note">{escape(res.integrity.summary())}</span>', unsafe_allow_html=True)
    k1, k2, k3, k4 = st.columns(4)
    for col, (k, v) in zip((k1, k2, k3, k4), [("Cells updated", len(res.applied)), ("Skipped", len(res.skipped)),
                                              ("Stock units added", f"{sum((c.delta or 0) for c in res.applied if c.field == 'stock'):g}"),
                                              ("Aliases learned", len(res.learned_saved))]):
        col.markdown(f'<div class="fs-panel"><div class="k">{k}</div><div class="vv">{v}</div></div>',
                     unsafe_allow_html=True)
    if res.changes:
        st.dataframe(pd.DataFrame([{"Status": c.status, "Source": c.source, "item_code": c.item_code,
                                    "Product": f"{c.product} [{c.variant}]", "Field": c.field, "Old": c.old,
                                    "New": c.new, "Delta": c.delta, "Note": c.note} for c in res.changes]),
                     hide_index=True, width="stretch")
    st.caption(res.ledger_note)

    diff_view(res)

    label("Download")
    d1, d2, _ = st.columns([1.4, 1.2, 5])
    if res.output_catalogue and res.output_catalogue.exists():
        d1.download_button("Updated catalogue (.xlsx)", res.output_catalogue.read_bytes(),
                           file_name=res.output_catalogue.name, type="primary")
    if res.report_path and res.report_path.exists():
        d2.download_button("Update report (.xlsx)", res.report_path.read_bytes(), file_name=res.report_path.name)


# ---------------------------------------------------------------------------
header(ss.get("analysis"))
stepper(ss.step)
if ss.step == 0 or "analysis" not in ss:
    step_upload()
elif ss.step == 1:
    step_review()
else:
    step_apply()
st.markdown('<div class="fs-footer">Built by Pragadeeswaran</div>', unsafe_allow_html=True)
