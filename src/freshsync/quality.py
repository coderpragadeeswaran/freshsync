"""Data-quality checks for the catalogue and the farmer extract.

Readers already report values that had to be coerced. This module adds the semantic
checks (duplicates, placeholders, negative quantities, MRP below sale price...) and the
aggregation of duplicate farmer rows.
"""
from __future__ import annotations

from collections import OrderedDict, defaultdict
from typing import Callable

from .catalogue import Catalogue
from .config import QualityConfig
from .matching.hindi import QuantityParser
from .models import FarmerRow, Issue, Severity


# ---------------------------------------------------------------------------
# Catalogue
# ---------------------------------------------------------------------------
def check_catalogue(catalogue: Catalogue, qparser: QuantityParser, cfg: QualityConfig) -> list[Issue]:
    issues: list[Issue] = []
    for code, rows in catalogue.by_item_code.items():
        if len(rows) > 1:
            where = ", ".join(str(r.row) for r in rows)
            for r in rows:
                issues.append(Issue(Severity.ERROR, "catalogue", r.row, "item_code", code,
                                    f"item_code {code} appears on {len(rows)} rows ({where})",
                                    "SKU treated as ambiguous: never updated automatically", "DUPLICATE_ITEM_CODE"))
    for r in catalogue.rows:
        if not r.item_code:
            issues.append(Issue(Severity.ERROR, "catalogue", r.row, "item_code", None, "item_code is blank",
                                "SKU cannot be updated", "BLANK_ITEM_CODE"))
        if not r.brand:
            issues.append(Issue(Severity.WARNING, "catalogue", r.row, "Brand", None, f"brand missing for '{r.parent_name}'",
                                "reported only; cell left untouched", "MISSING_BRAND"))
        if r.stock is not None and r.stock >= cfg.placeholder_stock_threshold:
            issues.append(Issue(Severity.INFO, "catalogue", r.row, "stock", r.stock,
                                f"placeholder stock value {r.stock:,.0f}",
                                "stock is never incremented on placeholder rows", "PLACEHOLDER_STOCK"))
        if r.price is None:
            issues.append(Issue(Severity.WARNING, "catalogue", r.row, "price", None, "price missing",
                                "will be filled if this SKU is matched", "MISSING_PRICE"))
        if r.price is not None and r.mrp is not None and r.mrp < r.price:
            issues.append(Issue(Severity.WARNING, "catalogue", r.row, "mrp_price", r.mrp,
                                f"catalogue MRP {r.mrp:g} is below price {r.price:g}", "reported only", "CATALOGUE_MRP_BELOW_PRICE"))
        msg = qparser.cross_check(r.child_name, r.quantity, r.unit_raw, cfg.hindi_tolerance, cfg.range_inconsistency_tolerance)
        if msg:
            issues.append(Issue(Severity.WARNING, "catalogue", r.row, "child_product_name", r.child_name,
                                f"variant name vs size mismatch: {msg}", "reported only; matching uses quantity + unit",
                                "NAME_QUANTITY_MISMATCH"))
    return issues


def collapse_issues(issues: list[Issue], threshold: int) -> list[Issue]:
    """Collapse catalogue issue codes with more than *threshold* rows into one summary line."""
    by_code: dict[str, list[Issue]] = defaultdict(list)
    for i in issues:
        if i.source == "catalogue":
            by_code[i.code].append(i)
    out: list[Issue] = []
    done: set[str] = set()
    for i in issues:
        group = by_code.get(i.code) if i.source == "catalogue" else None
        if group is None or len(group) <= threshold:
            out.append(i)
            continue
        if i.code in done:
            continue
        done.add(i.code)
        rows = [g.row for g in group if g.row is not None]
        shown = ", ".join(str(r) for r in rows[:25]) + (" …" if len(rows) > 25 else "")
        out.append(Issue(i.severity, "catalogue", None, i.field, None, f"{len(group)} rows: {i.message} (rows {shown})",
                         i.action, i.code, rows=rows))
    return out


# ---------------------------------------------------------------------------
# Farmer extract
# ---------------------------------------------------------------------------
def check_farmer_row(f: FarmerRow, known_unit: bool, cfg: QualityConfig) -> None:
    """Append semantic issues to ``f.issues``. Blocking issues prevent an automatic update."""
    def add(sev: Severity, fld: str, value: object, msg: str, action: str, code: str, blocking: bool = False) -> None:
        f.issues.append(Issue(sev, "farmer", f.rows[0], fld, value, msg, action, code, blocking, f.key))

    for fld, value in (("Delivered Qnty", f.delivered), ("Ordered Quantity", f.ordered), ("Pack Size", f.pack_size),
                       ("Count of Pack", f.pack_count), ("Sale Price", f.sale_price), ("MRP", f.mrp)):
        if value is not None and value < 0:
            add(Severity.ERROR, fld, value, f"negative {fld} ({value:g})", "row rejected: nothing applied automatically",
                "NEGATIVE_VALUE", blocking=True)
    if f.delivered is None:
        add(Severity.WARNING, "Delivered Qnty", None, "delivered quantity missing", "stock left unchanged", "MISSING_QTY")
    if f.pack_size is not None and f.pack_size == 0:
        add(Severity.ERROR, "Pack Size", 0, "pack size is zero", "row needs review", "ZERO_PACK", blocking=True)
    if f.sale_price is None:
        add(Severity.WARNING, "Sale Price", None, "sale price missing", "old price kept", "MISSING_PRICE")
    if f.mrp is None:
        add(Severity.WARNING, "MRP", None, "MRP missing", "old MRP kept", "MISSING_MRP")
    if f.sale_price is not None and f.mrp is not None and 0 <= f.mrp < f.sale_price:
        add(Severity.ERROR, "MRP", f.mrp, f"MRP {f.mrp:g} is below sale price {f.sale_price:g}",
            "row sent to review: selling above MRP is not allowed", "MRP_BELOW_PRICE", blocking=True)
    if f.delivered is not None and f.ordered is not None and f.delivered > f.ordered:
        add(Severity.WARNING, "Delivered Qnty", f.delivered, f"delivered {f.delivered:g} > ordered {f.ordered:g}",
            "applied as delivered; please confirm with the farmer", "OVER_DELIVERY")
    if (f.delivered is not None and f.pack_size and f.pack_size > 0 and f.pack_count is not None
            and abs(f.delivered / f.pack_size - f.pack_count) > cfg.count_of_pack_tolerance * max(1.0, f.pack_count)):
        add(Severity.WARNING, "Count of Pack", f.pack_count,
            f"Delivered ÷ Pack Size = {f.delivered:g} ÷ {f.pack_size:g} = {f.delivered / f.pack_size:g} ≠ Count of Pack {f.pack_count:g}",
            "row sent to review: stock quantity ambiguous", "COUNT_MISMATCH", blocking=True)
    if not known_unit:
        add(Severity.WARNING, "Unit", f.unit_raw, f"unit '{f.unit_raw}' not recognised",
            "row sent to review: add the unit to settings.yaml units.aliases", "UNKNOWN_UNIT", blocking=True)
    if not f.category:
        add(Severity.INFO, "Product Category", None, "category missing", "category signal neutral; no blocking applied",
            "MISSING_CATEGORY")


def aggregate_duplicates(rows: list[FarmerRow], key_fn: Callable[[FarmerRow], str],
                         unit_factor: Callable[[FarmerRow], float | None] | None = None) -> list[FarmerRow]:
    """Merge rows describing the same product: same canonical name and same pack (see *key_fn*).

    Quantities are converted to the last row's unit (via *unit_factor*, the factor of a row's
    unit to its base unit) and summed; pack counts are summed; the last row's prices are used.
    """
    groups: "OrderedDict[str, list[FarmerRow]]" = OrderedDict()
    for f in rows:
        k = key_fn(f)
        groups.setdefault(k, []).append(f)
    out: list[FarmerRow] = []
    for group in groups.values():
        if len(group) == 1:
            out.append(group[0])
            continue
        last = group[-1]

        last_factor = unit_factor(last) if unit_factor else None

        def total(attr: str) -> float | None:
            known = [(getattr(g, attr), unit_factor(g) if unit_factor else None) for g in group
                     if getattr(g, attr) is not None]
            if not known:
                return None
            if attr == "pack_count" or last_factor is None or any(f is None for _, f in known):
                return sum(v for v, _ in known)
            return round(sum(v * f for v, f in known) / last_factor, 6)  # e.g. 2 kg + 1000 gm -> 3000 gm

        merged = FarmerRow(
            key="+".join(g.key for g in group),
            rows=[r for g in group for r in g.rows],
            name=last.name, category=last.category,
            ordered=total("ordered"), delivered=total("delivered"),
            unit_raw=last.unit_raw, unit=last.unit, cost_price=last.cost_price,
            pack_size=last.pack_size, pack_count=total("pack_count"),
            sale_price=last.sale_price if last.sale_price is not None else next(
                (g.sale_price for g in reversed(group) if g.sale_price is not None), None),
            mrp=last.mrp if last.mrp is not None else next((g.mrp for g in reversed(group) if g.mrp is not None), None),
            issues=[i for g in group for i in g.issues],
        )
        names = " / ".join(sorted({g.name for g in group}))
        merged.issues.append(Issue(
            Severity.WARNING, "farmer", group[0].rows[0], "Product name", names,
            f"duplicate rows {', '.join(str(r) for r in merged.rows)} describe the same product",
            f"quantities summed (delivered {merged.delivered if merged.delivered is not None else '-'}), "
            f"last price used", "DUPLICATE_FARMER_ROW", farmer_key=merged.key))
        for i in merged.issues:
            i.farmer_key = merged.key
        out.append(merged)
    return out
