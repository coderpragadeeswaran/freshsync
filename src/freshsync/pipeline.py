"""End-to-end pipeline shared by the CLI and the web UI.

``analyze``  reads both files, runs data-quality checks and the matching engine.
             Nothing is written.
``execute``  turns AUTO decisions (plus any reviewer approvals) into cell changes,
             applies them to a copy of the catalogue, verifies integrity, writes the
             report + manifest, updates the idempotency ledger and learned aliases.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .catalogue import Catalogue
from .config import DEFAULT_STATE_DIR, Settings
from .errors import IntegrityError
from .integrity import IntegrityResult, verify
from .ledger import Ledger
from .matching import MatchEngine
from .matching.assignment import SkuConflict
from .matching.hindi import QuantityParser
from .matching.learning import LearnedAliasStore
from .matching.scorer import Candidate
from .models import CatalogueRow, Decision, FarmerRow, Issue, Severity
from .parsing import as_int_if_whole
from .quality import aggregate_duplicates, check_catalogue, check_farmer_row
from .readers import CatalogueData, FarmerData, file_sha256, read_catalogue, read_farmer
from .units import UnitRegistry
from .updater import AppliedChange, PlannedChange, apply_changes

log = logging.getLogger("freshsync")

REVIEW_CHOICES = ["Approve candidate 1", "Approve candidate 2", "Approve candidate 3", "Enter item_code", "Reject"]


# ---------------------------------------------------------------------------
# Value objects
# ---------------------------------------------------------------------------
@dataclass
class ReviewOption:
    """A concrete, serialisable proposal: which SKU, what stock delta, which prices."""

    index: int
    sku_row: int
    item_code: str
    product: str
    variant: str
    score: float | None
    fit: str
    rule: str
    stock_delta: float | None
    new_price: float | None
    new_mrp: float | None
    old_price: float | None
    old_mrp: float | None
    old_stock: float | None
    description: str
    reason: str
    proportional: bool = False
    estimated: bool = False
    duplicate_item_code: bool = False
    placeholder_stock: bool = False

    @property
    def label(self) -> str:
        return f"{self.item_code} · {self.product} [{self.variant}]"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ReviewOption":
        return cls(**d)


def _money(value: float | None, factor: float) -> float | None:
    if value is None:
        return None
    return as_int_if_whole(round(value * factor, 2))


def option_for(index: int, sku: CatalogueRow, product: str, conversion: Any, farmer: FarmerRow,
               score: float | None, reason: str) -> ReviewOption:
    """Build a :class:`ReviewOption` from a SKU and its stock conversion."""
    factor = 1.0 if conversion.applicable else conversion.price_factor
    delta = conversion.stock_delta
    return ReviewOption(
        index=index, sku_row=sku.row, item_code=sku.item_code, product=product, variant=sku.variant_label,
        score=score, fit=conversion.fit, rule=conversion.rule,
        stock_delta=None if delta is None else float(round(delta, 4)),
        new_price=_money(farmer.sale_price, factor), new_mrp=_money(farmer.mrp, factor),
        old_price=sku.price, old_mrp=sku.mrp, old_stock=sku.stock,
        description=conversion.description, reason=reason,
        proportional=not conversion.applicable and delta is not None,
        estimated=conversion.estimated, duplicate_item_code=sku.duplicate_item_code,
        placeholder_stock=sku.placeholder_stock,
    )


def option_from_candidate(index: int, cand: Candidate, farmer: FarmerRow) -> ReviewOption:
    return option_for(index, cand.sku, cand.parent.name, cand.conversion, farmer, cand.score, cand.reason)


@dataclass
class ReviewerChoice:
    action: str                 # approve | item_code | reject
    option: int | None = None   # 1-based candidate number for "approve"
    item_code: str | None = None
    note: str = ""

    @classmethod
    def parse(cls, label: Any, item_code: Any = None, note: Any = None) -> "ReviewerChoice | None":
        text = " ".join(str(label or "").strip().lower().split())
        code = None if item_code in (None, "") else str(item_code).strip()
        if isinstance(item_code, float) and item_code.is_integer():
            code = str(int(item_code))
        if not text:
            return None
        if text.startswith("approve candidate"):
            try:
                return cls("approve", option=int(text.rsplit(" ", 1)[-1]), note=str(note or ""))
            except ValueError:
                return None
        if text.startswith("enter item"):
            return cls("item_code", item_code=code, note=str(note or ""))
        if text.startswith("reject"):
            return cls("reject", note=str(note or ""))
        return None

    @property
    def label(self) -> str:
        if self.action == "approve":
            return f"Approve candidate {self.option}"
        if self.action == "item_code":
            return f"Enter item_code ({self.item_code})"
        return "Reject"


@dataclass
class RowResult:
    farmer: FarmerRow
    decision: Decision
    confidence: float
    margin: float | None
    chosen: ReviewOption | None
    options: list[ReviewOption]
    reasons: list[str]
    flags: list[str]
    profile_key: str
    profile_desc: str
    explanations: list[dict[str, Any]]
    nearest: ReviewOption | None = None
    rejection: str | None = None
    learned: bool = False
    status: str = ""
    reviewer: ReviewerChoice | None = None

    @property
    def why(self) -> str:
        return "; ".join(self.reasons) if self.reasons else "all AUTO conditions met"


@dataclass
class Analysis:
    run_id: str
    started_at: str
    settings: Settings
    products_path: Path
    farmer_path: Path
    products_sha: str
    farmer_sha: str
    catalogue_data: CatalogueData
    farmer_data: FarmerData
    farmer_rows: list[FarmerRow]
    results: list[RowResult]
    conflicts: list[SkuConflict]
    issues: list[Issue]
    engine: MatchEngine
    ledger_entry: dict[str, Any] | None = None

    @property
    def catalogue(self) -> Catalogue:
        return self.catalogue_data.catalogue

    def counts(self) -> dict[str, int]:
        out = {d.value: 0 for d in Decision}
        for r in self.results:
            out[r.decision.value] += 1
        return out


@dataclass
class RunResult:
    analysis: Analysis
    changes: list[AppliedChange]
    integrity: IntegrityResult
    output_catalogue: Path | None
    report_path: Path | None
    manifest_path: Path | None
    dry_run: bool
    force: bool
    ledger_note: str
    learned_saved: list[str] = field(default_factory=list)
    finished_at: str = ""

    @property
    def applied(self) -> list[AppliedChange]:
        return [c for c in self.changes if c.status == "applied"]

    @property
    def skipped(self) -> list[AppliedChange]:
        return [c for c in self.changes if c.status == "skipped"]

    def outcome_cells(self, farmer_key: str) -> tuple[str, str]:
        """(stock, price/MRP) as actually applied for one farmer row, for decision tables."""
        mine = {c.field: c for c in self.changes if c.farmer_key == farmer_key}
        if not mine:
            return "-", "-"

        def q(v: object) -> str:
            return "-" if v is None else (f"{v:g}" if isinstance(v, (int, float)) else str(v))

        st = mine.get("stock")
        if st is None:
            stock = "unchanged"
        elif st.status == "skipped":
            stock = f"{q(st.old)} (skipped)"
        else:
            stock = f"{q(st.old)}→{q(st.new)}"
        pr, mrp = mine.get("price"), mine.get("mrp")
        price = f"{q(pr.new) if pr else 'kept'}/{q(mrp.new) if mrp else 'kept'}"
        return stock, price


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Analyse
# ---------------------------------------------------------------------------
def _explanations(match: Any, limit: int = 5) -> list[dict[str, Any]]:
    cands: list[Candidate] = []
    if match.learned:
        cands.append(match.learned)
    cands += [pm.best for pm in match.parents if not pm.blocked][:limit]
    cands += [pm.best for pm in match.parents if pm.blocked]
    rows = []
    seen: set[int] = set()
    for rank, c in enumerate(cands, start=1):
        if c.sku.row in seen:
            continue
        seen.add(c.sku.row)
        rows.append({
            "rank": rank, "item_code": c.sku.item_code, "sku_row": c.sku.row, "product": c.parent.name,
            "variant": c.sku.variant_label, "category": c.parent.category, "score": c.score, "raw_score": c.raw_score,
            "lexical": round(c.points("lexical"), 1), "head_noun": round(c.points("head_noun"), 1),
            "category_pts": round(c.points("category"), 1), "variant_fit": round(c.points("variant_fit"), 1),
            "price": round(c.points("price"), 1), "penalties": round(c.penalty_points, 1),
            "blocked": c.blocked, "learned": c.learned, "hard_conflicts": "; ".join(c.hard_conflicts),
            "conversion": c.conversion.description, "reason": c.reason,
        })
    return rows


def analyze(products_path: Path | str, farmer_path: Path | str, settings: Settings,
            learned: LearnedAliasStore | None = None, state_dir: Path | str | None = None) -> Analysis:
    """Read, check and match. No file is written."""
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    started = _now()
    products_path, farmer_path = Path(products_path), Path(farmer_path)
    units = UnitRegistry(settings.units)
    qparser = QuantityParser(settings.lexicon, units)
    log.info("analysis started", extra={"run_id": run_id, "products": str(products_path), "farmer": str(farmer_path)})

    cat_data = read_catalogue(products_path, settings, units, qparser)
    for r in cat_data.catalogue.rows:
        r.placeholder_stock = r.stock is not None and r.stock >= settings.quality.placeholder_stock_threshold
    farmer_data = read_farmer(farmer_path, settings, units)
    if learned is None:
        learned = LearnedAliasStore(settings.learned_aliases_path)
    engine = MatchEngine(settings, cat_data.catalogue, learned)

    for f in farmer_data.rows:
        check_farmer_row(f, units.resolve(f.unit_raw) is not None, settings.quality)
    def duplicate_key(f: FarmerRow) -> str:
        # canonical, order-independent name + pack size in base units (0.25 kg == 250 g)
        base, dim = units.to_base(f.pack_size, f.unit_raw)
        pack = f"{dim}:{base:g}" if base is not None else f"{f.unit_raw}:{f.pack_size}"
        return f"{engine.profile_key(f.name)}|{pack}"

    def unit_factor(f: FarmerRow) -> float | None:
        info = units.resolve(f.unit_raw)
        return info.factor * info.embedded_size if info else None

    farmer_rows = aggregate_duplicates(farmer_data.rows, duplicate_key, unit_factor)
    outcome = engine.run(farmer_rows)

    results: list[RowResult] = []
    for d in outcome.decisions:
        farmer = d.farmer
        options = [option_from_candidate(i, c, farmer) for i, c in enumerate(d.match.options(3), start=1)]
        chosen = None
        if d.chosen is not None:
            chosen = next((o for o in options if o.sku_row == d.chosen.sku.row), None) or \
                option_from_candidate(0, d.chosen, farmer)
        nearest = d.match.nearest
        res = RowResult(
            farmer=farmer, decision=d.decision, confidence=round(d.confidence, 1), margin=d.match.margin,
            chosen=chosen, options=options, reasons=d.reasons, flags=d.flags,
            profile_key=d.match.profile.key, profile_desc=d.match.profile.describe(),
            explanations=_explanations(d.match),
            nearest=option_from_candidate(0, nearest, farmer) if nearest and d.decision == Decision.UNMATCHED else None,
            rejection=d.reasons[0] if d.decision == Decision.UNMATCHED and d.reasons else None,
            learned=bool(d.chosen and d.chosen.learned),
            status={"AUTO": "to apply", "REVIEW": "pending review", "UNMATCHED": "not applied"}[d.decision.value],
        )
        results.append(res)
        log.info("row decided", extra={"farmer_row": farmer.key, "product": farmer.name, "decision": d.decision.value,
                                       "score": res.confidence, "sku": chosen.item_code if chosen else None,
                                       "reasons": d.reasons})

    issues = list(farmer_data.issues)
    for f in farmer_rows:
        issues.extend(f.issues)
    issues.extend(cat_data.issues)
    issues.extend(check_catalogue(cat_data.catalogue, qparser, settings.quality))
    for c in outcome.conflicts:
        issues.append(Issue(Severity.WARNING, "engine", c.sku_row, "item_code", c.item_code, c.describe(),
                            "losing rows sent to review (one farmer row per SKU)", "SKU_CONFLICT"))

    ledger = Ledger(Path(state_dir or DEFAULT_STATE_DIR) / settings.io.get("ledger_name", "ledger.json"))
    farmer_sha = file_sha256(farmer_path)
    return Analysis(
        run_id=run_id, started_at=started, settings=settings, products_path=products_path, farmer_path=farmer_path,
        products_sha=file_sha256(products_path), farmer_sha=farmer_sha, catalogue_data=cat_data,
        farmer_data=farmer_data, farmer_rows=farmer_rows, results=results, conflicts=outcome.conflicts,
        issues=issues, engine=engine, ledger_entry=ledger.entry(farmer_sha),
    )


# ---------------------------------------------------------------------------
# Plan & execute
# ---------------------------------------------------------------------------
def plan_changes(option: ReviewOption, farmer: FarmerRow, source: str, confidence: float,
                 reason: str) -> list[PlannedChange]:
    """Cell changes for one accepted option (price/MRP overwrite, stock increment)."""
    out: list[PlannedChange] = []

    def add(fld: str, mode: str, value: float | None) -> None:
        if value is None:
            return
        out.append(PlannedChange(option.sku_row, option.item_code, option.product, option.variant, fld, mode,
                                 float(value), confidence, source, reason, farmer.key, farmer.name))

    add("price", "set", option.new_price)
    add("mrp", "set", option.new_mrp)
    add("stock", "add", option.stock_delta)
    return out


def resolve_choice(farmer: FarmerRow, options: list[ReviewOption], choice: ReviewerChoice,
                   catalogue: Catalogue, engine: MatchEngine) -> tuple[ReviewOption | None, str | None]:
    """Turn a reviewer's choice into a concrete option, or explain why it cannot be applied."""
    if choice.action == "reject":
        return None, None
    if choice.action == "approve":
        opt = next((o for o in options if o.index == choice.option), None)
        if opt is None:
            return None, f"candidate {choice.option} does not exist for this row"
        return opt, None
    if not choice.item_code:
        return None, "'Enter item_code' chosen but no item_code was given"
    sku = catalogue.unique_sku(choice.item_code)
    if sku is None:
        n = len(catalogue.by_item_code.get(choice.item_code, []))
        return None, (f"item_code {choice.item_code} is duplicated in the catalogue ({n} rows); ambiguous SKU not updated"
                      if n > 1 else f"item_code {choice.item_code} not found in the catalogue")
    conv = engine.scorer.variant_part(farmer, sku)[0]
    opt = option_for(0, sku, sku.parent_name, conv, farmer, None, f"reviewer entered item_code {choice.item_code}")
    return opt, None


def filter_changes(planned: list[PlannedChange], catalogue: Catalogue, farmer_sha: str, ledger: Ledger,
                   force: bool) -> tuple[list[PlannedChange], list[AppliedChange]]:
    """Drop stock increments on placeholder rows and those the ledger says were already applied."""
    keep: list[PlannedChange] = []
    skipped: list[AppliedChange] = []
    rows = catalogue.by_row
    for ch in planned:
        sku = rows.get(ch.sku_row)
        old = getattr(sku, ch.field) if sku else None
        if ch.field == "stock" and sku is not None and sku.placeholder_stock:
            skipped.append(AppliedChange.skipped(ch, old, "placeholder stock (≥ threshold): stock not incremented"))
            continue
        if ch.field == "stock" and not force:
            prior = ledger.stock_applied(farmer_sha, ch.sku_row, ch.item_code)
            if prior:
                skipped.append(AppliedChange.skipped(
                    ch, old, f"stock from this farmer file already applied on {prior.get('at', '?')[:19]} "
                             f"(run {prior.get('run_id')}); use --force to apply again"))
                continue
        keep.append(ch)
    return keep, skipped


def _expected_cells(changes: list[AppliedChange], columns: dict[str, int]) -> dict[tuple[int, int], Any]:
    return {(c.sku_row, columns[c.field]): c.new for c in changes if c.status == "applied"}


def execute(analysis: Analysis, out_dir: Path | str, *, dry_run: bool = False, force: bool = False,
            state_dir: Path | str | None = None, decisions: dict[str, ReviewerChoice] | None = None,
            source: str = "cli", write_report_files: bool = True) -> RunResult:
    """Apply AUTO rows (and reviewer approvals in *decisions*), verify, report."""
    from .report import write_manifest, write_report  # local import: report depends on this module

    settings = analysis.settings
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ledger = Ledger(Path(state_dir or DEFAULT_STATE_DIR) / settings.io.get("ledger_name", "ledger.json"))
    decisions = decisions or {}

    planned: list[PlannedChange] = []
    used: dict[int, str] = {}
    approvals: list[tuple[RowResult, ReviewOption]] = []
    for r in analysis.results:
        if r.decision == Decision.AUTO and r.chosen:
            src = "LEARNED" if r.learned else "AUTO"
            planned += plan_changes(r.chosen, r.farmer, src, r.confidence, r.chosen.reason)
            used[r.chosen.sku_row] = r.farmer.key
            r.status = "applied"
    for r in analysis.results:
        choice = decisions.get(r.farmer.key)
        if r.decision != Decision.REVIEW or choice is None:
            continue
        r.reviewer = choice
        opt, err = resolve_choice(r.farmer, r.options, choice, analysis.catalogue, analysis.engine)
        if err:
            r.status = f"reviewer choice not applied: {err}"
            continue
        if opt is None:
            r.status = "rejected by reviewer"
            continue
        if opt.sku_row in used:
            r.status = f"reviewer choice not applied: SKU {opt.item_code} already updated by farmer row {used[opt.sku_row]}"
            continue
        used[opt.sku_row] = r.farmer.key
        planned += plan_changes(opt, r.farmer, "REVIEWER", opt.score or 100.0, f"reviewer: {choice.label}. {opt.reason}")
        approvals.append((r, opt))
        r.status = "approved by reviewer"

    keep, skipped = filter_changes(planned, analysis.catalogue, analysis.farmer_sha, ledger, force)
    sheet = analysis.catalogue_data.sheet_name
    columns = {"price": analysis.catalogue_data.columns["price"], "mrp": analysis.catalogue_data.columns["mrp"],
               "stock": analysis.catalogue_data.columns["stock"]}
    out_name = settings.io.get("output_catalogue_name", "Product Details XL - Updated.xlsx")
    if dry_run:
        fd, tmp = tempfile.mkstemp(suffix=".xlsx")
        os.close(fd)
        target = Path(tmp)
    else:
        target = out_dir / out_name
    try:
        applied = apply_changes(analysis.products_path, target, sheet, columns, keep)
        integrity = verify(analysis.products_path, target, sheet, _expected_cells(applied, columns),
                           allowed_columns=set(columns.values()))
        if dry_run:
            integrity.note = "dry run: verified on a temporary copy, no catalogue written"
    finally:
        if dry_run and target.exists():
            target.unlink()
    changes = applied + skipped
    for r in analysis.results:
        if r.status == "applied" and any(c.farmer_key == r.farmer.key and c.status == "skipped" for c in changes):
            r.status = "applied (some fields skipped)"

    ledger_note = "dry run: ledger not updated"
    learned_saved: list[str] = []
    if not dry_run:
        mode = "force" if force else "normal"
        ledger.record(analysis.farmer_sha, analysis.farmer_path.name, analysis.products_sha, analysis.run_id, mode, changes)
        ledger.save()
        n_skip = sum(1 for c in skipped if "already applied" in c.note)
        ledger_note = (f"ledger updated ({ledger.path}); {n_skip} stock change(s) skipped as already applied"
                       if n_skip else f"ledger updated ({ledger.path})")
        if approvals:
            store = LearnedAliasStore(settings.learned_aliases_path)
            for r, opt in approvals:
                store.add(r.profile_key, opt.item_code, r.farmer.name, opt.product, opt.variant,
                          allow_proportional=opt.proportional, source=source)
                learned_saved.append(f"{r.farmer.name} → {opt.item_code}")
            store.save()
    if not integrity.ok and target.exists() and not dry_run:
        bad = target.with_name(target.stem + " - INTEGRITY FAILED.xlsx")
        os.replace(target, bad)

    result = RunResult(analysis=analysis, changes=changes, integrity=integrity,
                       output_catalogue=None if dry_run or not integrity.ok else target,
                       report_path=None, manifest_path=None, dry_run=dry_run, force=force,
                       ledger_note=ledger_note, learned_saved=learned_saved, finished_at=_now())
    if write_report_files:
        result.report_path = out_dir / settings.io.get("report_name", "Update Report.xlsx")
        write_report(result.report_path, result)
        result.manifest_path = write_manifest(result)
    log.info("run finished", extra={"run_id": analysis.run_id, "integrity": integrity.label,
                                    "applied": len(result.applied), "skipped": len(result.skipped),
                                    "counts": analysis.counts(), "dry_run": dry_run})
    if not integrity.ok:
        raise IntegrityError(f"Integrity check FAILED - output quarantined. {integrity.summary()}")
    return result


def manifest_payload(result: RunResult) -> dict[str, Any]:
    a = result.analysis
    cols = a.catalogue_data.columns
    return {
        "run_id": a.run_id, "created_at": result.finished_at, "engine_version": a.settings.engine_version,
        "dry_run": result.dry_run, "products_path": str(a.products_path.resolve()), "products_sha256": a.products_sha,
        "farmer_path": str(a.farmer_path.resolve()), "farmer_sha256": a.farmer_sha,
        "output_catalogue": str(result.output_catalogue.resolve()) if result.output_catalogue else None,
        "sheet": a.catalogue_data.sheet_name,
        "columns": {"price": cols["price"], "mrp": cols["mrp"], "stock": cols["stock"]},
        "applied_cells": [[c.sku_row, cols[c.field], c.new] for c in result.applied],
        "review_items": [
            {"farmer": r.farmer.to_dict(), "profile_key": r.profile_key, "reasons": r.reasons,
             "options": [o.to_dict() for o in r.options], "status": r.status}
            for r in a.results if r.decision == Decision.REVIEW
        ],
        "integrity": result.integrity.to_dict(),
    }


def save_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
