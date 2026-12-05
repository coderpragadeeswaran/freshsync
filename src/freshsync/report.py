"""The Update Report workbook (openpyxl, professionally formatted) and the run manifest.

Sheets: Summary · Applied Updates · Review Queue · Unmatched Products ·
Data Quality Issues · Match Explanations.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.worksheet import Worksheet

from .models import Decision, Severity
from .pipeline import REVIEW_CHOICES, RunResult, manifest_payload, save_json
from .quality import collapse_issues

ACCENT = "1F5E46"
INK = "1F2328"
MUTED = "6B7280"
GRID = "D9DCD6"
FILLS = {
    "AUTO": "E4F1EA", "REVIEW": "FBF0DA", "UNMATCHED": "F4E4E2",
    "ERROR": "F4E4E2", "WARNING": "FBF0DA", "INFO": "EAF0F5",
    "PASS": "E4F1EA", "FAIL": "F4E4E2", "applied": "FFFFFF", "skipped": "F3F3F0",
    "input": "FFF9E6", "band": "F6F7F4",
}
MONEY = "#,##0.00"
INT = "#,##0"
SCORE = "0.0"

_thin = Side(style="thin", color=GRID)
BORDER = Border(left=_thin, right=_thin, top=_thin, bottom=_thin)
HEADER_FONT = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", fgColor=ACCENT)
BODY_FONT = Font(name="Calibri", size=10, color=INK)
BOLD_FONT = Font(name="Calibri", size=10, color=INK, bold=True)
WRAP = Alignment(wrap_text=True, vertical="top")
TOP = Alignment(vertical="top")


def _fill(key: str) -> PatternFill:
    return PatternFill("solid", fgColor=FILLS[key])


class Col:
    """Column spec: title, width, number format, wrap."""

    def __init__(self, title: str, width: float = 14, fmt: str | None = None, wrap: bool = False):
        self.title, self.width, self.fmt, self.wrap = title, width, fmt, wrap


def write_table(ws: Worksheet, cols: list[Col], rows: Iterable[list[Any]], start_row: int = 1,
                status_col: int | None = None, freeze_col: int = 1) -> int:
    """Write a styled table; returns the last row written."""
    for j, c in enumerate(cols, start=1):
        cell = ws.cell(row=start_row, column=j, value=c.title)
        cell.font, cell.fill, cell.border = HEADER_FONT, HEADER_FILL, BORDER
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(j)].width = c.width
    ws.row_dimensions[start_row].height = 30
    r = start_row
    for values in rows:
        r += 1
        for j, (c, v) in enumerate(zip(cols, values), start=1):
            cell = ws.cell(row=r, column=j, value=v)
            cell.font, cell.border = BODY_FONT, BORDER
            cell.alignment = WRAP if c.wrap else TOP
            if c.fmt and isinstance(v, (int, float)) and not isinstance(v, bool):
                cell.number_format = c.fmt
        if status_col is not None:
            key = str(ws.cell(row=r, column=status_col).value or "")
            if key in FILLS:
                ws.cell(row=r, column=status_col).fill = _fill(key)
                ws.cell(row=r, column=status_col).font = BOLD_FONT
    ws.freeze_panes = ws.cell(row=start_row + 1, column=freeze_col)
    if r > start_row:
        ws.auto_filter.ref = f"A{start_row}:{get_column_letter(len(cols))}{r}"
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 100
    return r


def _num(v: Any) -> Any:
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


def _fmt_qty(v: float | None) -> str:
    return "-" if v is None else f"{v:g}"


# ---------------------------------------------------------------------------
# Sheets
# ---------------------------------------------------------------------------
def _summary(ws: Worksheet, res: RunResult) -> None:
    a = res.analysis
    s = a.settings
    ws.title = "Summary"
    ws.sheet_view.showGridLines = False
    ws.column_dimensions["A"].width = 30
    ws.column_dimensions["B"].width = 26
    for col in "CDEFGHI":
        ws.column_dimensions[col].width = 16
    ws["A1"] = f"{s.engine_name} · Catalogue Update Report"
    ws["A1"].font = Font(name="Calibri", size=16, bold=True, color=INK)
    ws["A2"] = f"Run {a.run_id} · {res.finished_at} · engine v{s.engine_version}" + (" · DRY RUN" if res.dry_run else "")
    ws["A2"].font = Font(name="Calibri", size=10, color=MUTED)

    row = 4

    def section(title: str) -> None:
        nonlocal row
        c = ws.cell(row=row, column=1, value=title.upper())
        c.font = Font(name="Calibri", size=9, bold=True, color=ACCENT)
        c.border = Border(bottom=Side(style="thin", color=ACCENT))
        for j in range(2, 10):
            ws.cell(row=row, column=j).border = Border(bottom=Side(style="thin", color=ACCENT))
        row += 1

    def kv(label: str, value: Any, fill: str | None = None, fmt: str | None = None) -> None:
        nonlocal row
        ws.cell(row=row, column=1, value=label).font = Font(name="Calibri", size=10, color=MUTED)
        c = ws.cell(row=row, column=2, value=value)
        c.font = BOLD_FONT if fill else BODY_FONT
        c.alignment = Alignment(horizontal="left")
        if fill:
            c.fill = _fill(fill)
        if fmt:
            c.number_format = fmt
        row += 1

    counts = a.counts()
    section("Run")
    kv("Author", "Pragadeeswaran")
    kv("Mode", "dry run (nothing written)" if res.dry_run else ("forced re-apply" if res.force else "normal"))
    kv("Started / finished (UTC)", f"{a.started_at} → {res.finished_at}")
    kv("Output catalogue", str(res.output_catalogue) if res.output_catalogue else "— (not written)")
    row += 1
    section("Inputs")
    kv("Products file", a.products_path.name)
    kv("Products SHA-256", a.products_sha)
    kv("Products rows / parents", f"{len(a.catalogue.rows)} SKUs · {len(a.catalogue.parents)} parent products")
    kv("Farmer file", a.farmer_path.name)
    kv("Farmer SHA-256", a.farmer_sha)
    kv("Farmer rows", f"{sum(len(f.rows) for f in a.farmer_rows)} rows → {len(a.farmer_rows)} products after de-duplication")
    row += 1
    section("Decisions")
    for d in Decision:
        kv(d.value, counts[d.value], fill=d.value)
    kv("SKU conflicts (one-to-one)", len(a.conflicts))
    row += 1
    section("Changes")
    kv("Cells updated", len(res.applied))
    kv("Changes skipped", len(res.skipped))
    kv("Stock units added", sum((c.delta or 0) for c in res.applied if c.field == "stock"), fmt=INT)
    kv("Learned aliases saved", ", ".join(res.learned_saved) or "none")
    kv("Idempotency ledger", res.ledger_note)
    if a.ledger_entry and not res.force:
        kv("Ledger notice", f"farmer file already seen (first applied {a.ledger_entry.get('first_applied', '?')})", fill="WARNING")
    row += 1
    section("Data quality")
    for sev in Severity:
        n = sum(1 for i in a.issues if i.severity == sev)
        kv(sev.value, n, fill=sev.value if n else None)
    row += 1
    section("Integrity check")
    kv("Result", res.integrity.label, fill=res.integrity.label)
    kv("Detail", res.integrity.summary())
    for v in res.integrity.violations[:10]:
        kv("Violation", v, fill="FAIL")
    row += 1
    section("Configuration")
    m = s.matching
    kv("Thresholds", f"AUTO ≥ {m.thresholds.auto:g} and margin ≥ {m.thresholds.min_margin:g}; REVIEW ≥ {m.thresholds.review:g}")
    w = m.weights
    kv("Weights", f"lexical {w.lexical:g} · head noun {w.head_noun:g} · category {w.category:g} · "
                  f"variant fit {w.variant_fit:g} · price {w.price:g}")
    row += 1
    section("Decision table")
    cols = [Col("Farmer row", 12), Col("Farmer product", 26, wrap=True), Col("Decision", 12), Col("Score", 9, SCORE),
            Col("Matched SKU", 16), Col("Catalogue product · variant", 40, wrap=True), Col("Stock", 14),
            Col("Price / MRP", 16), Col("Status / why", 60, wrap=True)]
    table = []
    for r in a.results:
        o = r.chosen or r.nearest
        stock, price = res.outcome_cells(r.farmer.key)
        why = r.status + ("" if r.decision == Decision.AUTO else f" — {r.why}")
        table.append([r.farmer.rows_label, r.farmer.name, r.decision.value, r.confidence,
                      o.item_code if o else "-", f"{o.product} [{o.variant}]" if o else "-", stock, price, why])
    widths_backup = {get_column_letter(j): ws.column_dimensions[get_column_letter(j)].width for j in range(1, 10)}
    write_table(ws, cols, table, start_row=row, status_col=3)
    for k, v in widths_backup.items():  # keep the key/value layout readable
        ws.column_dimensions[k].width = max(v or 10, ws.column_dimensions[k].width or 10)
    ws.freeze_panes = None
    ws.auto_filter.ref = None


def _applied(ws: Worksheet, res: RunResult) -> None:
    cols = [Col("Status", 10), Col("Source", 11), Col("Farmer row", 11), Col("Farmer product", 22, wrap=True),
            Col("item_code", 18), Col("Catalogue product", 34, wrap=True), Col("Variant", 22, wrap=True),
            Col("Field", 11), Col("Old", 11), Col("New", 11), Col("Delta", 10), Col("Confidence", 11, SCORE),
            Col("Note", 36, wrap=True), Col("Reason (signal contributions)", 90, wrap=True)]
    rows = []
    order = {"price": 0, "mrp": 1, "stock": 2}
    for c in sorted(res.changes, key=lambda c: (c.farmer_key, order[c.field])):
        rows.append([c.status, c.source, c.farmer_key, c.farmer_name, c.item_code, c.product, c.variant,
                     {"mrp": "mrp_price"}.get(c.field, c.field), _num(c.old), _num(c.new), _num(c.delta),
                     c.confidence, c.note, c.reason])
    last = write_table(ws, cols, rows, status_col=1, freeze_col=5)
    for r in range(2, last + 1):
        fmt = INT if ws.cell(row=r, column=8).value == "stock" else MONEY
        for j in (9, 10, 11):
            ws.cell(row=r, column=j).number_format = fmt
        if ws.cell(row=r, column=1).value == "skipped":
            for j in range(2, len(cols) + 1):
                ws.cell(row=r, column=j).fill = _fill("skipped")


def _proposal(o: Any) -> str:
    parts = []
    if o.stock_delta is not None:
        parts.append(f"stock +{o.stock_delta:g}" + (" (proportional)" if o.proportional else "")
                     + (" (estimated)" if o.estimated else ""))
    else:
        parts.append("stock unchanged")
    parts.append(f"price {_fmt_qty(o.new_price)} (was {_fmt_qty(o.old_price)})")
    parts.append(f"MRP {_fmt_qty(o.new_mrp)} (was {_fmt_qty(o.old_mrp)})")
    return "; ".join(parts) + f". {o.description}"


def _review(ws: Worksheet, res: RunResult) -> None:
    cols = [Col("Review ID", 11), Col("Farmer product", 22, wrap=True), Col("Unit", 8), Col("Delivered", 10, "0.##"),
            Col("Pack size", 9, "0.##"), Col("Sale price", 10, MONEY), Col("MRP", 10, MONEY),
            Col("Why review", 48, wrap=True),
            Col("Reviewer decision", 22), Col("Reviewer item_code", 18), Col("Reviewer note", 22, wrap=True)]
    for k in (1, 2, 3):
        cols += [Col(f"Candidate {k} item_code", 16), Col(f"Candidate {k} product · variant", 34, wrap=True),
                 Col(f"Candidate {k} score", 10, SCORE), Col(f"Candidate {k} proposal", 46, wrap=True),
                 Col(f"Candidate {k} reason", 70, wrap=True)]
    rows = []
    for r in res.analysis.results:
        if r.decision != Decision.REVIEW:
            continue
        f = r.farmer
        prior = r.reviewer.label if r.reviewer else None
        row = [f.key, f.name, f.unit_raw, f.delivered, f.pack_size, f.sale_price, f.mrp, r.why,
               prior, r.reviewer.item_code if r.reviewer else None, r.reviewer.note if r.reviewer else None]
        for k in range(3):
            if k < len(r.options):
                o = r.options[k]
                row += [o.item_code, f"{o.product} [{o.variant}]", o.score, _proposal(o), o.reason]
            else:
                row += [None] * 5
        rows.append(row)
    last = write_table(ws, cols, rows, freeze_col=3)
    dv = DataValidation(type="list", formula1='"' + ",".join(REVIEW_CHOICES) + '"', allow_blank=True,
                        showDropDown=False)
    dv.promptTitle, dv.prompt = "Reviewer decision", "Approve a candidate, enter an item_code, or reject."
    dv.errorTitle, dv.error = "Invalid choice", "Pick a value from the list."
    ws.add_data_validation(dv)
    end = max(last, 2) + 50
    dv.add(f"I2:I{end}")
    for r in range(2, max(last, 1) + 1):
        for j in (9, 10, 11):
            ws.cell(row=r, column=j).fill = _fill("input")
    ws.cell(row=1, column=9).fill = PatternFill("solid", fgColor="8A6D1F")
    ws.cell(row=1, column=10).fill = PatternFill("solid", fgColor="8A6D1F")
    ws.cell(row=1, column=11).fill = PatternFill("solid", fgColor="8A6D1F")


def _unmatched(ws: Worksheet, res: RunResult) -> None:
    cols = [Col("Farmer row", 11), Col("Farmer product", 24, wrap=True), Col("Category", 16), Col("Delivered", 10, "0.##"),
            Col("Unit", 8), Col("Pack size", 9, "0.##"), Col("Sale price", 10, MONEY), Col("MRP", 10, MONEY),
            Col("Nearest candidate", 44, wrap=True), Col("Nearest raw score", 10, SCORE),
            Col("Why rejected", 70, wrap=True), Col("Normalised name", 30, wrap=True)]
    rows = []
    for r in res.analysis.results:
        if r.decision != Decision.UNMATCHED:
            continue
        f, n = r.farmer, r.nearest
        rows.append([f.key, f.name, f.category, f.delivered, f.unit_raw, f.pack_size, f.sale_price, f.mrp,
                     f"{n.item_code} · {n.product} [{n.variant}]" if n else "-",
                     r.confidence, r.rejection or r.why, r.profile_desc])
    write_table(ws, cols, rows, freeze_col=3)


def _issues(ws: Worksheet, res: RunResult) -> None:
    a = res.analysis
    cols = [Col("Severity", 10), Col("Source", 11), Col("Row", 7), Col("Field", 18), Col("Value", 22, wrap=True),
            Col("Issue", 60, wrap=True), Col("Action taken", 44, wrap=True), Col("Farmer row", 11), Col("Blocks AUTO", 10)]
    rank = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}
    src_rank = {"farmer": 0, "engine": 1, "catalogue": 2}
    issues = collapse_issues(a.issues, a.settings.quality.collapse_over)
    issues.sort(key=lambda i: (rank[i.severity], src_rank.get(i.source, 3), i.row or 0))
    rows = [[i.severity.value, i.source, i.row, i.field, None if i.value is None else str(i.value), i.message,
             i.action, i.farmer_key, "yes" if i.blocking else ""] for i in issues]
    write_table(ws, cols, rows, status_col=1, freeze_col=2)


def _explanations(ws: Worksheet, res: RunResult) -> None:
    cols = [Col("Farmer row", 11), Col("Farmer product", 22, wrap=True), Col("Decision", 11), Col("Rank", 6),
            Col("item_code", 17), Col("Catalogue product", 32, wrap=True), Col("Variant", 20, wrap=True),
            Col("Category", 16, wrap=True), Col("Score", 8, SCORE), Col("Raw score", 8, SCORE),
            Col("Lexical", 8, SCORE), Col("Head noun", 8, SCORE), Col("Category pts", 9, SCORE),
            Col("Variant fit", 8, SCORE), Col("Price", 8, SCORE), Col("Penalties", 9, SCORE),
            Col("Blocked", 8), Col("Hard conflicts", 28, wrap=True), Col("Stock conversion", 40, wrap=True),
            Col("Normalised farmer name", 30, wrap=True), Col("Full reason", 100, wrap=True)]
    rows = []
    starts = []
    for r in res.analysis.results:
        for i, e in enumerate(r.explanations):
            if i == 0:
                starts.append(len(rows) + 2)
            rows.append([r.farmer.key, r.farmer.name, r.decision.value if i == 0 else None, e["rank"], e["item_code"],
                         e["product"], e["variant"], e["category"], e["score"], e["raw_score"], e["lexical"],
                         e["head_noun"], e["category_pts"], e["variant_fit"], e["price"], e["penalties"],
                         "yes" if e["blocked"] else ("learned" if e["learned"] else ""), e["hard_conflicts"],
                         e["conversion"], r.profile_desc if i == 0 else None, e["reason"]])
    write_table(ws, cols, rows, status_col=3, freeze_col=3)
    for start in starts:
        for j in range(1, len(cols) + 1):
            c = ws.cell(row=start, column=j)
            c.border = Border(left=_thin, right=_thin, bottom=_thin, top=Side(style="medium", color=ACCENT))
            if j not in (3,):
                c.font = BOLD_FONT


def write_report(path: Path, res: RunResult) -> Path:
    wb = Workbook()
    _summary(wb.active, res)
    builders = [("Applied Updates", _applied), ("Review Queue", _review), ("Unmatched Products", _unmatched),
                ("Data Quality Issues", _issues), ("Match Explanations", _explanations)]
    for title, fn in builders:
        fn(wb.create_sheet(title), res)
    for ws in wb.worksheets:
        ws.sheet_properties.tabColor = ACCENT if ws.title == "Summary" else None
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def manifest_path_for(report_path: Path, suffix: str) -> Path:
    return report_path.with_name(report_path.stem + suffix)


def write_manifest(res: RunResult) -> Path:
    assert res.report_path is not None
    path = manifest_path_for(res.report_path, res.analysis.settings.io.get("manifest_suffix", ".manifest.json"))
    save_json(path, manifest_payload(res))
    return path


# ---------------------------------------------------------------------------
# Updating a report after apply-review
# ---------------------------------------------------------------------------
def append_reviewer_actions(report_path: Path, actions: list[dict[str, Any]], integrity_label: str,
                            integrity_summary: str) -> None:
    """Add/replace a 'Reviewer Actions' sheet and refresh the integrity line in Summary."""
    wb = load_workbook(report_path)
    if "Reviewer Actions" in wb.sheetnames:
        del wb["Reviewer Actions"]
    ws = wb.create_sheet("Reviewer Actions")
    cols = [Col("Status", 12), Col("Review ID", 11), Col("Farmer product", 22, wrap=True), Col("Decision", 24),
            Col("item_code", 18), Col("Catalogue product · variant", 40, wrap=True), Col("Field", 11),
            Col("Old", 11), Col("New", 11), Col("Delta", 10), Col("Note", 70, wrap=True)]
    rows = [[a["status"], a["review_id"], a["farmer_name"], a["decision"], a.get("item_code"), a.get("product"),
             a.get("field"), _num(a.get("old")), _num(a.get("new")), _num(a.get("delta")), a.get("note")] for a in actions]
    write_table(ws, cols, rows, status_col=1, freeze_col=3)
    summary = wb["Summary"]
    for row in summary.iter_rows(min_col=1, max_col=2):
        label = row[0].value
        if label == "Result" and row[1].value in ("PASS", "FAIL"):
            row[1].value = integrity_label
            row[1].fill = _fill(integrity_label)
        elif label == "Detail" and isinstance(row[1].value, str) and row[1].value.startswith(("PASS", "FAIL")):
            row[1].value = integrity_summary + " (after apply-review)"
    wb.save(report_path)
