"""Plain-text rendering of run results for the terminal."""
from __future__ import annotations

from .models import Decision
from .pipeline import RunResult


def _clip(text: str, width: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= width else text[: width - 1] + "…"


def decision_table(res: RunResult) -> str:
    """Fixed-width decision table: one line per farmer product."""
    cols = [("Row", 6), ("Farmer product", 22), ("Decision", 9), ("Score", 5), ("SKU", 18),
            ("Catalogue product [variant]", 44), ("Stock", 12), ("Price/MRP", 11), ("Notes", 70)]
    header = "  ".join(t.ljust(w) for t, w in cols)
    lines = [header, "  ".join("-" * w for _, w in cols)]
    for r in res.analysis.results:
        o = r.chosen or r.nearest
        stock, price = res.outcome_cells(r.farmer.key)
        notes = "; ".join(r.flags) if r.decision == Decision.AUTO else r.why
        if r.status and r.status not in ("applied", "to apply", "pending review", "not applied"):
            notes = f"[{r.status}] " + notes
        values = [r.farmer.rows_label, r.farmer.name, r.decision.value, f"{r.confidence:.0f}",
                  o.item_code if o else "-", f"{o.product} [{o.variant}]" if o else "-", stock, price, notes or ""]
        lines.append("  ".join(_clip(v, w).ljust(w) for v, (_, w) in zip(values, cols)))
    return "\n".join(lines)


def run_summary(res: RunResult) -> str:
    a = res.analysis
    c = a.counts()
    lines = [
        f"Run {a.run_id}{'  (DRY RUN)' if res.dry_run else ''}",
        f"Decisions: AUTO {c['AUTO']} · REVIEW {c['REVIEW']} · UNMATCHED {c['UNMATCHED']}"
        f" · SKU conflicts {len(a.conflicts)}",
        f"Cells updated: {len(res.applied)} · skipped: {len(res.skipped)}",
        f"Integrity check: {res.integrity.summary()}",
        f"Ledger: {res.ledger_note}",
    ]
    if res.output_catalogue:
        lines.append(f"Updated catalogue: {res.output_catalogue}")
    if res.report_path:
        lines.append(f"Report: {res.report_path}")
    for c in res.skipped:
        lines.append(f"  skipped {c.field} of {c.item_code}: {c.note}")
    return "\n".join(lines)
