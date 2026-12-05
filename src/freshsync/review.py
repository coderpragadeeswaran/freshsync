"""apply-review: apply reviewer decisions from the Update Report to the updated catalogue.

The reviewer fills the "Reviewer decision" dropdown (and optionally "Reviewer item_code")
in the Review Queue sheet. This module

1. reads those decisions and the run manifest written next to the report,
2. turns approved rows into cell changes on the already-updated catalogue,
3. re-runs the integrity check against the *original* products file,
4. records the changes in the ledger and saves learned aliases for the next run,
5. adds a "Reviewer Actions" sheet to the report.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from .config import DEFAULT_STATE_DIR, Settings
from .errors import IntegrityError, ReviewError
from .integrity import IntegrityResult, verify
from .ledger import Ledger
from .matching import MatchEngine
from .matching.hindi import QuantityParser
from .matching.learning import LearnedAliasStore
from .models import FarmerRow
from .pipeline import ReviewerChoice, ReviewOption, filter_changes, plan_changes, resolve_choice, save_json
from .readers import file_sha256, read_catalogue
from .report import append_reviewer_actions, manifest_path_for
from .units import UnitRegistry
from .updater import AppliedChange, PlannedChange, apply_changes

log = logging.getLogger("freshsync")


@dataclass
class ReviewApplyResult:
    actions: list[dict[str, Any]]
    changes: list[AppliedChange]
    integrity: IntegrityResult
    learned_saved: list[str] = field(default_factory=list)
    catalogue_path: Path | None = None


def read_review_decisions(report_path: Path) -> dict[str, ReviewerChoice]:
    """Reviewer choices keyed by Review ID, read from the Review Queue sheet."""
    wb = load_workbook(report_path, data_only=True)
    if "Review Queue" not in wb.sheetnames:
        raise ReviewError(f"'{report_path.name}' has no 'Review Queue' sheet.")
    ws = wb["Review Queue"]
    headers = {str(c.value).strip(): c.column for c in ws[1] if c.value}
    need = ("Review ID", "Reviewer decision")
    missing = [h for h in need if h not in headers]
    if missing:
        raise ReviewError(f"Review Queue is missing column(s): {', '.join(missing)}")
    out: dict[str, ReviewerChoice] = {}
    for r in range(2, ws.max_row + 1):
        rid = ws.cell(row=r, column=headers["Review ID"]).value
        if not rid:
            continue
        choice = ReviewerChoice.parse(
            ws.cell(row=r, column=headers["Reviewer decision"]).value,
            ws.cell(row=r, column=headers["Reviewer item_code"]).value if "Reviewer item_code" in headers else None,
            ws.cell(row=r, column=headers["Reviewer note"]).value if "Reviewer note" in headers else None,
        )
        if choice:
            out[str(rid)] = choice
    return out


def apply_review(report_path: Path | str, settings: Settings, state_dir: Path | str | None = None,
                 force: bool = False) -> ReviewApplyResult:
    report_path = Path(report_path)
    if not report_path.exists():
        raise ReviewError(f"Review report not found: {report_path}")
    mpath = manifest_path_for(report_path, settings.io.get("manifest_suffix", ".manifest.json"))
    if not mpath.exists():
        raise ReviewError(f"Run manifest not found next to the report: {mpath.name}. Re-run 'run' to regenerate it.")
    manifest = json.loads(mpath.read_text(encoding="utf-8"))
    if manifest.get("dry_run"):
        raise ReviewError("This report comes from a dry run; nothing was written. Run without --dry-run first.")
    out_cat = Path(manifest["output_catalogue"] or "")
    if not out_cat.exists():
        raise ReviewError(f"Updated catalogue not found: {out_cat}")
    original = Path(manifest["products_path"])
    if not original.exists() or file_sha256(original) != manifest["products_sha256"]:
        raise ReviewError(f"Original products file {original} is missing or changed since the run; "
                          f"the integrity baseline is gone. Re-run 'run' on the current files.")

    choices = read_review_decisions(report_path)
    if not choices:
        raise ReviewError("No reviewer decisions found in the Review Queue (fill the 'Reviewer decision' column).")

    units = UnitRegistry(settings.units)
    cat_data = read_catalogue(out_cat, settings, units, QuantityParser(settings.lexicon, units))
    catalogue = cat_data.catalogue
    for r in catalogue.rows:
        r.placeholder_stock = r.stock is not None and r.stock >= settings.quality.placeholder_stock_threshold
    engine = MatchEngine(settings, catalogue, None)
    columns = manifest["columns"]
    used = {row: "an AUTO row" for row, _col, _new in manifest["applied_cells"]}

    planned: list[PlannedChange] = []
    actions: list[dict[str, Any]] = []
    approvals: list[tuple[dict[str, Any], FarmerRow, ReviewOption]] = []
    for item in manifest["review_items"]:
        farmer = FarmerRow.from_dict(item["farmer"])
        choice = choices.get(farmer.key)
        if choice is None:
            continue
        base = {"review_id": farmer.key, "farmer_name": farmer.name, "decision": choice.label}
        if item.get("status") == "approved by reviewer" and not force:
            actions.append({**base, "status": "skipped", "note": "already applied by a previous apply-review"})
            continue
        options = [ReviewOption.from_dict(o) for o in item["options"]]
        opt, err = resolve_choice(farmer, options, choice, catalogue, engine)
        if err:
            actions.append({**base, "status": "error", "note": err})
            continue
        if opt is None:
            item["status"] = "rejected by reviewer"
            actions.append({**base, "status": "rejected", "note": choice.note or "rejected by reviewer"})
            continue
        if opt.sku_row in used and used[opt.sku_row] != farmer.key:
            actions.append({**base, "status": "error", "item_code": opt.item_code,
                            "note": f"SKU {opt.item_code} already updated by {used[opt.sku_row]} in this run"})
            continue
        used[opt.sku_row] = farmer.key
        sku = catalogue.by_row.get(opt.sku_row)
        if sku is not None:  # old values come from the live (updated) workbook
            opt.old_price, opt.old_mrp, opt.old_stock = sku.price, sku.mrp, sku.stock
        planned += plan_changes(opt, farmer, "REVIEWER", opt.score or 100.0, f"reviewer: {choice.label}. {opt.reason}")
        approvals.append((item, farmer, opt))

    ledger = Ledger(Path(state_dir or DEFAULT_STATE_DIR) / settings.io.get("ledger_name", "ledger.json"))
    keep, skipped = filter_changes(planned, catalogue, manifest["farmer_sha256"], ledger, force)
    applied = apply_changes(out_cat, out_cat, manifest["sheet"], columns, keep) if keep else []
    changes = applied + skipped
    for ch in changes:
        actions.append({"status": ch.status, "review_id": ch.farmer_key, "farmer_name": ch.farmer_name,
                        "decision": "approved", "item_code": ch.item_code, "product": f"{ch.product} [{ch.variant}]",
                        "field": {"mrp": "mrp_price"}.get(ch.field, ch.field), "old": ch.old, "new": ch.new,
                        "delta": ch.delta, "note": ch.note or ch.reason})

    expected = {(row, col): new for row, col, new in manifest["applied_cells"]}
    expected.update({(c.sku_row, columns[c.field]): c.new for c in applied})
    integrity = verify(original, out_cat, manifest["sheet"], expected, allowed_columns=set(columns.values()))

    ledger.record(manifest["farmer_sha256"], Path(manifest["farmer_path"]).name, manifest["products_sha256"],
                  manifest["run_id"] + "-review", "review", changes)
    ledger.save()
    learned: list[str] = []
    if approvals:
        store = LearnedAliasStore(settings.learned_aliases_path)
        for item, farmer, opt in approvals:
            store.add(item["profile_key"], opt.item_code, farmer.name, opt.product, opt.variant,
                      allow_proportional=opt.proportional, source="apply-review")
            item["status"] = "approved by reviewer"
            learned.append(f"{farmer.name} → {opt.item_code}")
        store.save()

    manifest["applied_cells"] = [[r, c, v] for (r, c), v in expected.items()]
    manifest["integrity"] = integrity.to_dict()
    save_json(mpath, manifest)
    append_reviewer_actions(report_path, actions, integrity.label, integrity.summary())
    log.info("review applied", extra={"report": str(report_path), "applied": len(applied), "skipped": len(skipped),
                                      "integrity": integrity.label, "learned": learned})
    if not integrity.ok:
        raise IntegrityError(f"Integrity check FAILED after apply-review. {integrity.summary()}")
    return ReviewApplyResult(actions, changes, integrity, learned, out_cat)
