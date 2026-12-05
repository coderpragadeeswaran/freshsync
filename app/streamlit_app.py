"""FreshSync web UI: results first.

    streamlit run app/streamlit_app.py

On first load the bundled sample is matched automatically and the results are shown
straight away. Own files can be run from the sidebar. The UI is a thin layer over
``freshsync.pipeline``: all matching, review resolution, writing and verification happen
in the engine; this file only renders results and collects reviewer decisions.
"""
from __future__ import annotations

import copy
import re
import shutil
import sys
import tempfile
from datetime import datetime
from html import escape
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:  # works without `pip install -e .`
    sys.path.insert(0, str(ROOT / "src"))

from freshsync.config import load_settings  # noqa: E402
from freshsync.errors import FreshSyncError, IntegrityError  # noqa: E402
from freshsync.models import Decision, Severity  # noqa: E402
from freshsync.pipeline import ReviewerChoice, RowResult, RunResult, analyze, execute  # noqa: E402
from freshsync.quality import collapse_issues  # noqa: E402

SAMPLE_PRODUCTS = ROOT / "data" / "input" / "Product Details XL.xls"
SAMPLES = {
    "given": ("Given farmer extract", ROOT / "data" / "input" / "Farmer Extract XL.xls"),
    "edge": ("Edge cases (typos, duplicates, bad values)", ROOT / "data" / "samples" / "farmer_edge_cases.xlsx"),
}
TAGLINE = ("Matches farmer deliveries to the catalogue — even when names differ — and updates price, MRP "
           "and stock with a verified audit trail.")
REJECT = "Reject (do not apply)"

st.set_page_config(page_title="FreshSync", layout="wide", initial_sidebar_state="expanded")
st.markdown(f"<style>{(Path(__file__).parent / 'style.css').read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)
ss = st.session_state


# ---------------------------------------------------------------------------
# workspace and runs (per session: never writes to the repository)
# ---------------------------------------------------------------------------
def session_dir(name: str) -> Path:
    """Per-session temporary workspace: config copy (learned aliases), uploads, run folders."""
    if "workdir" not in ss:
        base = Path(tempfile.mkdtemp(prefix="freshsync_session_"))
        shutil.copytree(ROOT / "config", base / "config")
        for sub in ("uploads", "runs"):
            (base / sub).mkdir()
        ss.workdir = base
    return ss.workdir / name


def fresh_run_dirs() -> tuple[Path, Path]:
    """New output + ledger folders. Every run rebuilds the catalogue from the original input,
    so each gets its own ledger and stock is never counted twice."""
    base = Path(tempfile.mkdtemp(dir=session_dir("runs")))
    return base / "out", base / "state"


@st.cache_resource(show_spinner=False)
def cached_sample_run(sample: str) -> RunResult:
    """Run the bundled sample once per server. The engine object holds a local function and
    cannot be pickled, so it is cached as a resource and every session works on a deep copy."""
    base = Path(tempfile.mkdtemp(prefix="freshsync_sample_"))
    shutil.copytree(ROOT / "config", base / "config")
    settings = load_settings(base / "config")
    analysis = analyze(SAMPLE_PRODUCTS, SAMPLES[sample][1], settings, state_dir=base / "state")
    return execute(analysis, base / "out", state_dir=base / "state", source="ui")


def adopt(result: RunResult) -> RunResult:
    """Session-private copy of a cached run (the read-only engine and catalogue are shared)."""
    a = result.analysis
    mine = copy.deepcopy(result, {id(a.engine): a.engine, id(a.catalogue_data): a.catalogue_data})
    mine.analysis.settings.config_dir = session_dir("config")  # learned aliases stay in this session
    return mine


def load_sample(sample: str) -> None:
    ss.run = adopt(cached_sample_run(sample))
    ss.decisions, ss.run_error = {}, None


def load_uploads(products, farmer) -> None:  # noqa: ANN001 - Streamlit UploadedFile
    folder = Path(tempfile.mkdtemp(dir=session_dir("uploads")))
    paths = []
    for up in (products, farmer):
        path = folder / Path(up.name).name
        path.write_bytes(up.getvalue())
        paths.append(path)
    out, state = fresh_run_dirs()
    analysis = analyze(paths[0], paths[1], load_settings(session_dir("config")), state_dir=state)
    ss.run = execute(analysis, out, state_dir=state, source="ui")
    ss.decisions, ss.run_error = {}, None


def approve(key: str, labels: list[str], indexes: list[int]) -> None:
    """Apply a reviewer decision: rebuild the catalogue with AUTO rows + all decisions so far."""
    pick = ss.get(f"pick_{css_key(key)}")
    if pick is None:
        return
    choice = ReviewerChoice("reject") if pick == REJECT else ReviewerChoice("approve", option=indexes[labels.index(pick)])
    ss.decisions[key] = choice
    out, state = fresh_run_dirs()
    try:
        ss.run = execute(ss.run.analysis, out, state_dir=state, decisions=dict(ss.decisions), source="ui")
        ss.run_error = None
    except (IntegrityError, FreshSyncError) as exc:
        ss.run_error = str(exc)


if "run" not in ss:
    load_sample("given")


# ---------------------------------------------------------------------------
# formatting helpers
# ---------------------------------------------------------------------------
def q(v: object) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return f"{v:,}" if isinstance(v, int) else f"{v:,.2f}".rstrip("0").rstrip(".")
    return "–" if v is None else escape(str(v))


def css_key(key: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", key)


def chip(text: str, kind: str) -> str:
    return f'<span class="fs-chip {kind}">{escape(text)}</span>'


def label(text: str) -> None:
    st.markdown(f'<div class="fs-label">{escape(text)}</div>', unsafe_allow_html=True)


def html(markup: str) -> None:
    st.markdown(markup, unsafe_allow_html=True)


_SEG = re.compile(r"^(\w+) ([-+]?\d+(?:\.\d+)?)(?:/(\d+(?:\.\d+)?))? \((.*)\)$")


def parse_reason(reason: str) -> dict:
    """Split the engine's reason string into weighted signals, penalties and block/learned notes."""
    out: dict = {"signals": {}, "penalties": [], "blocked": None, "learned": None}
    for part in (reason or "").split(" | "):
        if part.startswith("BLOCKED: "):
            out["blocked"] = part[len("BLOCKED: "):]
            continue
        if part.startswith("learned from reviewer"):
            out["learned"] = part[len("learned from reviewer ("):-1]
            continue
        m = _SEG.match(part)
        if not m:
            continue
        name, pts, weight, detail = m.group(1), float(m.group(2)), m.group(3), m.group(4)
        if weight:
            out["signals"][name] = (pts, float(weight), detail)
        else:
            out["penalties"].append((name, pts, detail))
    return out


SEGMENTS = [  # legend order requested: lexical, synonym, head noun, modifier, category, variant fit, price
    ("lexical", "Lexical", "s1"), ("synonym", "Synonym", "s2"), ("head_noun", "Head noun", "s3"),
    ("modifier", "Modifier", "pen"), ("category", "Category", "s4"), ("variant_fit", "Variant fit", "s5"),
    ("price", "Price", "s6"),
]


def contributions(p: dict) -> dict[str, tuple[float, str]]:
    sig = p["signals"]
    lex = sig.get("lexical", (0.0, 45.0, ""))
    via_synonym = "[canonical" in lex[2]
    pen = sum(v for _, v, _ in p["penalties"])
    pen_detail = "; ".join(f"{d} ({v:+.0f})" for _, v, d in p["penalties"]) or "no conflicting modifiers"

    def get(name: str) -> tuple[float, str]:
        pts, _w, detail = sig.get(name, (0.0, 0.0, "-"))
        return pts, detail

    return {
        "lexical": (0.0 if via_synonym else lex[0], lex[2] or "-"),
        "synonym": (lex[0] if via_synonym else 0.0,
                    lex[2] + " — matched through the synonym / typo lexicon" if via_synonym else "not needed"),
        "head_noun": get("head_noun"),
        "modifier": (pen, pen_detail),
        "category": get("category"),
        "variant_fit": get("variant_fit"),
        "price": get("price"),
    }


def signal_bar(p: dict) -> str:
    c = contributions(p)
    segs = ""
    for key, name, cls in SEGMENTS:
        val, detail = c[key]
        if key == "modifier" or val <= 0:
            continue
        segs += (f'<span class="fs-seg {cls}" style="width:{val:.1f}%" '
                 f'title="{escape(name)} +{val:.1f} — {escape(detail)}"></span>')
    pen, pen_detail = c["modifier"]
    if pen < 0:
        w = min(-pen, 100.0)
        segs += (f'<span class="fs-seg pen" style="width:{w:.1f}%;margin-left:-{w:.1f}%" '
                 f'title="Modifier penalty {pen:.1f} — {escape(pen_detail)}"></span>')
    legend = ""
    for key, name, cls in SEGMENTS:
        val, detail = c[key]
        shown = f"{val:+.1f}" if key == "modifier" and val else f"{val:.1f}"
        legend += (f'<span class="fs-leg{" zero" if not val else ""}" title="{escape(detail)}">'
                   f'<i class="{cls}"></i>{name} <b>{shown}</b></span>')
    return f'<div class="fs-bar" aria-label="signal contributions">{segs}</div><div class="fs-legend">{legend}</div>'


def plain_reason(p: dict) -> str:
    """One readable sentence built from the signal details."""
    parts: list[str] = []
    sig = p["signals"]
    if "lexical" in sig:
        pts, w, d = sig["lexical"]
        m = re.match(r"'(.*)' ~ '(.*)': token_set \d+, WRatio \d+ \[(.*)\]", d)
        if m:
            a, b, kind = m.group(1), m.group(2), m.group(3)
            pct = round(pts / w * 100) if w else 0
            if "canonical" in kind:
                parts.append(f"name read through the synonym/typo lexicon as “{a}” and matched “{b}” ({pct}%)")
            elif "alias" in kind:
                parts.append(f"name matched a bracketed alias “{b}” ({pct}%)")
            else:
                parts.append(f"name “{a}” vs “{b}” is {pct}% similar")
    if "head_noun" in sig:
        d = sig["head_noun"][2]
        if " = " in d:
            parts.append(f"same product noun ({d.split(' = ')[0]})")
        elif "≠" in d:
            parts.append(f"different product noun ({d.replace('≠', 'vs')})")
        elif "neutral" not in d:
            parts.append(f"product noun not confirmed ({d})")
    if p["blocked"]:
        parts.append(f"category blocked: {p['blocked']}")
    elif "category" in sig:
        parts.append("category " + re.sub(r" \([\d.]+\)$", "", sig["category"][2]))
    if "variant_fit" in sig:
        kind, _, d = sig["variant_fit"][2].partition(": ")
        prefix = {"exact": "pack fits", "estimated": "pack estimated", "convertible": "no variant of this pack size",
                  "count_mismatch": "count units differ", "incompatible": "units incompatible"}.get(kind, kind)
        parts.append(f"{prefix}: {d.replace('estimated conversion: ', '')}")
    if "price" in sig:
        parts.append(f"price {sig['price'][2]}")
    for _, v, d in p["penalties"]:
        parts.append(f"penalty {v:+.0f}: {d}")
    text = "; ".join(parts)
    return escape(text[:1].upper() + text[1:]) if text else ""


# ---------------------------------------------------------------------------
# header, KPI strip
# ---------------------------------------------------------------------------
def header(res: RunResult) -> None:
    a = res.analysis
    try:
        when = datetime.fromisoformat(res.finished_at).strftime("%d %b %Y, %H:%M UTC")
    except ValueError:
        when = res.finished_at
    html(f"""
<div class="fs-header">
  <div class="fs-brandblock">
    <div class="fs-wordmark">Fresh<span>Sync</span></div>
    <div class="fs-tagline">{escape(TAGLINE)}</div>
  </div>
  <div class="fs-runmeta">
    <div><span>Catalogue</span>{escape(a.products_path.name)}</div>
    <div><span>Delivery</span>{escape(a.farmer_path.name)}</div>
    <div><span>Run</span>{escape(when)}</div>
    <div><span>Engine</span>v{escape(a.settings.engine_version)}</div>
  </div>
</div>""")


def kpis(res: RunResult) -> None:
    a = res.analysis
    c = a.counts()
    total = max(len(a.results), 1)
    approved = sum(1 for r in a.results if r.status == "approved by reviewer")
    stock = [ch for ch in res.applied if ch.field == "stock"]
    added = sum((ch.delta or 0) for ch in stock)
    i = res.integrity
    source_rows = sum(len(f.rows) for f in a.farmer_rows)
    tiles = [
        ("Farmer rows", f"{len(a.results)}",
         f"{source_rows} source rows" if source_rows != len(a.results) else "products delivered", ""),
        ("Auto-applied", f"{c['AUTO']}", f"+{approved} approved by reviewer" if approved else "no human needed", "auto"),
        ("Needs review", f"{c['REVIEW']}", f"{approved} resolved" if approved else "in the review queue", "review"),
        ("Unmatched", f"{c['UNMATCHED']}", "nearest candidate explained", "unmatched"),
        ("Stock units added", f"+{added:g}", f"across {len(stock)} SKUs", ""),
        ("Integrity", i.label, f"{i.cells_compared:,} cells checked · {i.cells_changed} changed", "pass" if i.ok else "fail"),
    ]
    cells = "".join(f'<div class="fs-kpi {cls}"><div class="l">{escape(k)}</div><div class="v">{escape(v)}</div>'
                    f'<div class="s">{escape(s)}</div></div>' for k, v, s, cls in tiles)
    seg = "".join(f'<span class="{d.value.lower()}" style="width:{c[d.value] / total * 100:.2f}%" '
                  f'title="{d.value} {c[d.value]}"></span>' for d in Decision if c[d.value])
    legend = "".join(f'<span class="fs-proplabel {d.value.lower()}"><i></i>{d.value.title()} {c[d.value]}</span>'
                     for d in Decision)
    html(f'<div class="fs-kpis">{cells}</div><div class="fs-prop">{seg}</div><div class="fs-proplegend">{legend}</div>')


# ---------------------------------------------------------------------------
# Matches tab
# ---------------------------------------------------------------------------
def stock_note(r: RowResult, res: RunResult) -> str | None:
    o = r.chosen
    if r.decision == Decision.UNMATCHED or o is None:
        return None
    change = next((c for c in res.changes if c.farmer_key == r.farmer.key and c.field == "stock"), None)
    desc = escape(o.description.replace("estimated conversion: ", ""))
    tag = chip("estimated conversion", "est") + " " if o.estimated else ""
    if change is not None and change.status == "applied":
        return (f"{tag}{desc} → <b>+{change.delta:g} stock</b> "
                f"<span class='fs-muted'>({q(change.old)} → {q(change.new)})</span>")
    if change is not None:
        return f"{tag}{desc} — stock not changed: {escape(change.note)}"
    if o.stock_delta is None:
        return f"{desc} — stock unchanged"
    if r.decision == Decision.REVIEW:
        kind = "suggested proportional conversion" if o.proportional else "proposed"
        return f"{tag}{kind}: {desc} → +{o.stock_delta:g} stock, applied only after approval"
    return f"{tag}{desc} → +{o.stock_delta:g} stock"


def farmer_side(r: RowResult) -> str:
    f = r.farmer
    meta = " · ".join([escape(f.category or "no category"), escape(f.unit_raw or "?"),
                       f"pack {q(f.pack_size)}", f"delivered {q(f.delivered)}"])
    rows = f"rows {f.rows_label}" if len(f.rows) > 1 else f"row {f.rows_label}"
    return (f'<div class="fs-side"><div class="fs-k">Farmer delivery · {rows}</div>'
            f'<div class="fs-name">{escape(f.name)}</div><div class="fs-meta">{meta}</div></div>')


def sku_side(r: RowResult) -> str:
    o = r.chosen or r.nearest
    title = {"AUTO": "Catalogue SKU", "REVIEW": "Suggested SKU",
             "UNMATCHED": "Nearest candidate · rejected"}[r.decision.value]
    if o is None:
        return f'<div class="fs-side"><div class="fs-k">{title}</div><div class="fs-name fs-muted">none</div></div>'
    rejected = " rejected" if r.decision == Decision.UNMATCHED else ""
    return (f'<div class="fs-side{rejected}"><div class="fs-k">{title}</div>'
            f'<div class="fs-name">{escape(o.product)}</div>'
            f'<div class="fs-meta">{escape(o.variant)} · <span class="fs-mono">{escape(o.item_code)}</span></div></div>')


def match_card(r: RowResult, res: RunResult) -> None:
    target = r.chosen or r.nearest
    p = parse_reason(target.reason if target else "")
    dec = r.decision.value
    score = r.confidence
    score_label = f"{score:.0f}" + (" blocked" if p["blocked"] else "")
    learned = chip("learned from reviewer", "est") if p["learned"] else ""
    head = (f'<div class="fs-cardhead">{chip(dec, dec.lower())}{learned}'
            f'<span class="fs-score"><span class="fs-scorebar"><i style="width:{min(score, 100):.0f}%"></i></span>'
            f'<b>{escape(score_label)}</b><span class="fs-muted">/100</span></span></div>')
    body = f'<div class="fs-match">{farmer_side(r)}<div class="fs-arrow">→</div>{sku_side(r)}</div>'
    bar = signal_bar(p) if target else ""
    reason = f'<div class="fs-reason">{plain_reason(p)}</div>' if target else ""
    note = stock_note(r, res)
    note_html = f'<div class="fs-note-line"><span class="fs-k">Unit-aware stock</span>{note}</div>' if note else ""
    callout = ""
    if r.decision == Decision.UNMATCHED:
        if p["blocked"] and r.nearest is not None:
            blocked = p["blocked"]
            blocked = ("category " + blocked) if blocked.startswith("'") else blocked
            callout = (f'<div class="fs-callout decoy"><b>Decoy blocked</b> {escape(r.farmer.name)} → '
                       f'{escape(r.nearest.product)}: {escape(blocked)}.</div>')
    elif r.decision == Decision.REVIEW:
        callout = f'<div class="fs-callout review"><b>Why review</b> {escape(r.why)}</div>'
    else:
        other = [fl for fl in r.flags if "estimated conversion" not in fl]
        if other:
            callout = f'<div class="fs-callout plain"><b>Flags</b> {escape("; ".join(other))}</div>'

    with st.container(key=f"card_{css_key(r.farmer.key)}"):
        html(head + body + bar + reason + note_html + callout)
        if r.decision == Decision.REVIEW:
            review_controls(r)


def review_controls(r: RowResult) -> None:
    cands = ""
    for o in r.options:
        if o.stock_delta is not None:
            stock = f"stock +{o.stock_delta:g}" + (" (proportional)" if o.proportional else "")
        else:
            stock = "stock unchanged"
        cands += (f'<div class="fs-cand"><span class="fs-candidx">{o.index}</span>'
                  f'<span class="fs-mono">{escape(o.item_code)}</span>'
                  f'<span class="fs-candname">{escape(o.product)} <span class="fs-muted">[{escape(o.variant)}]</span></span>'
                  f'<span class="fs-candprop">{stock} · price {q(o.new_price)} · MRP {q(o.new_mrp)}</span>'
                  f'<span class="fs-candscore">{(o.score or 0):.0f}</span></div>')
    html(f'<div class="fs-k" style="margin-top:12px">Top candidates</div><div class="fs-cands">{cands}</div>')
    labels = [f"Candidate {o.index}: {o.item_code} · {o.product} [{o.variant}]" for o in r.options] + [REJECT]
    indexes = [o.index for o in r.options] + [0]
    status = r.status or ""
    if status == "approved by reviewer" and r.reviewer:
        html(f'<div class="fs-done">{chip("APPROVED", "auto")} {escape(r.reviewer.label)} applied to the catalogue; '
             f'the alias is saved for the next run in this session.</div>')
    elif status == "rejected by reviewer":
        html(f'<div class="fs-done">{chip("REJECTED", "unmatched")} Nothing applied for this row.</div>')
    elif status.startswith("reviewer choice not applied"):
        html(f'<div class="fs-callout review">{escape(status)}</div>')
    c1, c2 = st.columns([4, 1], vertical_alignment="bottom")
    c1.selectbox("Reviewer decision", labels, key=f"pick_{css_key(r.farmer.key)}")
    c2.button("Approve", key=f"approve_{css_key(r.farmer.key)}", type="primary", width="stretch",
              on_click=approve, args=(r.farmer.key, labels, indexes))


def matches_tab(res: RunResult) -> None:
    legend = "".join(f'<span class="fs-leg"><i class="{cls}"></i>{name}</span>' for _, name, cls in SEGMENTS)
    html(f'<div class="fs-tabnote">Each card shows how its score was built. Bar segments are the weighted signals '
         f'(hover for detail); the amber overlay is a modifier penalty taken back from the score.'
         f'<div class="fs-legend">{legend}</div></div>')
    for r in sorted(res.analysis.results, key=card_order):
        match_card(r, res)


def card_order(r: RowResult) -> tuple[int, int]:
    """AUTO, then REVIEW, then UNMATCHED (decoy-blocked first); farmer row order within a group."""
    group = {Decision.AUTO: 0, Decision.REVIEW: 1, Decision.UNMATCHED: 2}[r.decision]
    decoy = r.decision == Decision.UNMATCHED and r.nearest is not None and bool(parse_reason(r.nearest.reason)["blocked"])
    return (group * 2 + (0 if decoy or r.decision != Decision.UNMATCHED else 1), min(r.farmer.rows))


# ---------------------------------------------------------------------------
# Changes, Data quality, Downloads tabs
# ---------------------------------------------------------------------------
def integrity_panel(res: RunResult) -> str:
    i = res.integrity
    kind = "pass" if i.ok else "fail"
    note = f'<div class="fs-meta" style="margin-top:8px">{escape(i.note)}</div>' if i.note else ""
    return (f'<div class="fs-panel"><div class="fs-k">Integrity check</div><div class="fs-big">{chip(i.label, kind)}</div>'
            f'<div class="fs-k">Cells compared</div><div class="fs-big">{i.cells_compared:,}</div>'
            f'<div class="fs-k">Cells changed</div><div class="fs-big">{i.cells_changed}</div>'
            f'<div class="fs-k">Allowed cells</div><div class="fs-big">{i.allowed_cells}</div>'
            f'<div class="fs-meta">Every cell of the written workbook was compared with the input: values, styles, '
            f'widths and sheet layout. Only price, mrp_price and stock of matched rows may differ.</div>{note}</div>')


def changes_tab(res: RunResult) -> None:
    changed = [c for c in res.applied if c.old != c.new]
    left, right = st.columns([3, 1])
    with left:
        label("Before / after · changed cells only")
        if not changed:
            html('<div class="fs-meta">No cell values changed.</div>')
        else:
            names = {"mrp": "mrp_price"}
            rows = "".join(
                f"<tr><td class='fs-mono'>{escape(c.item_code)}</td><td>{escape(c.product)}</td>"
                f"<td>{escape(c.variant)}</td><td>{names.get(c.field, c.field)}</td>"
                f"<td class='fs-num'><span class='fs-old'>{q(c.old)}</span> → <span class='fs-new'>{q(c.new)}</span></td>"
                f"<td class='fs-num'>{'' if c.delta is None else f'{c.delta:+g}'}</td></tr>" for c in changed)
            html("<table class='fs-table'><thead><tr><th>item_code</th><th>Product</th><th>Variant</th><th>Field</th>"
                 f"<th class='fs-num'>Old → new</th><th class='fs-num'>Delta</th></tr></thead><tbody>{rows}</tbody></table>")
        stock = [c for c in res.applied if c.field == "stock"]
        if stock:
            label("Stock per SKU")
            top = max(abs(c.delta or 0) for c in stock) or 1
            bars = "".join(
                f"<div class='fs-stockrow'><span class='fs-mono'>{escape(c.item_code)}</span>"
                f"<span class='fs-stockname'>{escape(c.product)} <span class='fs-muted'>[{escape(c.variant)}]</span></span>"
                f"<span class='fs-num'><span class='fs-old'>{q(c.old)}</span> → <span class='fs-new'>{q(c.new)}</span></span>"
                f"<span class='fs-deltabar'><i style='width:{abs(c.delta or 0) / top * 100:.0f}%'></i></span>"
                f"<span class='fs-num fs-delta'>{(c.delta or 0):+g}</span></div>" for c in stock)
            html(f"<div class='fs-stock'>{bars}</div>")
        if res.skipped:
            html("<div class='fs-meta' style='margin-top:10px'>Skipped: " + escape("; ".join(
                f"{c.item_code} {c.field}: {c.note}" for c in res.skipped)) + "</div>")
    with right:
        label("Verification")
        html(integrity_panel(res))


def quality_tab(res: RunResult) -> None:
    a = res.analysis
    issues = collapse_issues(a.issues, a.settings.quality.collapse_over)
    rank = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}
    issues.sort(key=lambda i: (rank[i.severity], {"farmer": 0, "engine": 1}.get(i.source, 2), i.row or 0))
    counts = {s: sum(1 for i in a.issues if i.severity == s) for s in Severity}
    html("<div class='fs-tabnote'>" + " ".join(
        f"{chip(s.value.lower(), 'sev-' + s.value.lower())} {counts[s]} &nbsp;" for s in Severity) +
        " Large groups of identical catalogue findings are collapsed into one line.</div>")
    rows = "".join(
        f"<tr><td>{chip(i.severity.value.lower(), 'sev-' + i.severity.value.lower())}</td><td>{escape(i.source)}</td>"
        f"<td class='fs-num'>{'' if i.row is None else i.row}</td><td>{escape(str(i.field))}</td>"
        f"<td>{escape(i.message)}</td><td class='fs-muted'>{escape(i.action)}</td></tr>" for i in issues)
    html("<table class='fs-table'><thead><tr><th>Severity</th><th>Source</th><th class='fs-num'>Row</th><th>Field</th>"
         f"<th>Issue</th><th>Action taken</th></tr></thead><tbody>{rows}</tbody></table>")


def downloads_tab(res: RunResult) -> None:
    xlsx = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    items = [
        (res.output_catalogue, "Updated catalogue", "A copy of the input workbook. Only price, mrp_price and stock of "
         "matched rows changed; layout, styles and every other cell are identical.", xlsx),
        (res.report_path, "Update report", "Summary, applied updates, review queue with reviewer dropdown, unmatched "
         "products, data-quality issues and full match explanations.", xlsx),
        (res.manifest_path, "Run manifest", "JSON with file hashes, applied cells and review options, used by "
         "apply-review and for auditing.", "application/json"),
    ]
    for path, title, desc, mime in items:
        with st.container(key=f"dl_{css_key(title)}"):
            c1, c2 = st.columns([5, 1.3], vertical_alignment="center")
            if path is None or not Path(path).exists():
                c1.markdown(f"<div class='fs-name'>{escape(title)}</div>"
                            f"<div class='fs-meta'>Not available for this run.</div>", unsafe_allow_html=True)
                continue
            size = Path(path).stat().st_size
            c1.markdown(f"<div class='fs-name'>{escape(title)} <span class='fs-mono fs-muted'>{escape(Path(path).name)}"
                        f"</span></div><div class='fs-meta'>{escape(desc)} · {size / 1024:,.1f} KB</div>",
                        unsafe_allow_html=True)
            c2.download_button("Download", Path(path).read_bytes(), file_name=Path(path).name, mime=mime,
                               key=f"dlb_{css_key(title)}", width="stretch")


# ---------------------------------------------------------------------------
# sidebar: run on your own files
# ---------------------------------------------------------------------------
with st.sidebar:
    html('<div class="fs-sidetitle">Run on your own files</div>'
         '<div class="fs-sidenote">Upload a catalogue and a farmer extract, or pick a bundled sample. '
         'Everything runs in a private temporary workspace.</div>')
    up_products = st.file_uploader("Catalogue (Product Details)", type=["xlsx", "xls"], key="up_products")
    up_farmer = st.file_uploader("Farmer extract", type=["xlsx", "xls"], key="up_farmer")
    sample = st.radio("Sample (used when no files are uploaded)", list(SAMPLES),
                      format_func=lambda k: SAMPLES[k][0], key="sample_pick")
    if st.button("Run", type="primary", width="stretch", key="run_btn"):
        try:
            if up_products is not None and up_farmer is not None:
                with st.spinner("Matching…"):
                    load_uploads(up_products, up_farmer)
            elif up_products is not None or up_farmer is not None:
                st.error("Upload both files, or clear them to run a sample.")
            else:
                with st.spinner("Matching…"):
                    load_sample(sample)
        except (IntegrityError, FreshSyncError) as exc:
            st.error(str(exc))
    a_now = ss.run.analysis
    html(f'<div class="fs-sidenote" style="margin-top:14px">Showing <b>{escape(a_now.farmer_path.name)}</b> against '
         f'<b>{escape(a_now.products_path.name)}</b>.</div>')


# ---------------------------------------------------------------------------
# page
# ---------------------------------------------------------------------------
res: RunResult = ss.run
header(res)
if ss.get("run_error"):
    html(f'<div class="fs-callout decoy"><b>Not applied</b> {escape(ss.run_error)}</div>')
kpis(res)
t1, t2, t3, t4 = st.tabs(["Matches", "Changes", "Data quality", "Downloads"])
with t1:
    matches_tab(res)
with t2:
    changes_tab(res)
with t3:
    quality_tab(res)
with t4:
    downloads_tab(res)
html('<div class="fs-footer">Built by Pragadeeswaran</div>')
