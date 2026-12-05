"""Applies planned changes to a copy of the catalogue workbook, in place, with openpyxl.

The workbook is never rebuilt (no ``pandas.to_excel``): only the value of the
price / mrp_price / stock cells of matched rows is touched, so every other cell,
style, column width, sheet name and row order is preserved.
"""
from __future__ import annotations

import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .parsing import as_int_if_whole, parse_number
from .readers import open_workbook

FIELDS = ("price", "mrp", "stock")
FIELD_LABELS = {"price": "price", "mrp": "mrp_price", "stock": "stock"}


@dataclass
class PlannedChange:
    sku_row: int
    item_code: str
    product: str
    variant: str
    field: str          # price | mrp | stock
    mode: str           # set | add
    value: float
    confidence: float
    source: str         # AUTO | REVIEWER | LEARNED
    reason: str
    farmer_key: str
    farmer_name: str


@dataclass
class AppliedChange:
    sku_row: int
    item_code: str
    product: str
    variant: str
    field: str
    old: Any
    new: Any
    delta: float | None
    confidence: float
    source: str
    reason: str
    farmer_key: str
    farmer_name: str
    status: str = "applied"   # applied | skipped
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def skipped(cls, change: PlannedChange, old: Any, note: str) -> "AppliedChange":
        return cls(change.sku_row, change.item_code, change.product, change.variant, change.field, old, old, 0.0,
                   change.confidence, change.source, change.reason, change.farmer_key, change.farmer_name,
                   status="skipped", note=note)


def _round_money(value: float) -> int | float | None:
    return as_int_if_whole(round(value, 2))


def apply_changes(src: Path | str, dst: Path | str, sheet: str, columns: dict[str, int],
                  changes: list[PlannedChange]) -> list[AppliedChange]:
    """Open *src*, apply *changes* to *sheet*, save atomically to *dst* (always .xlsx)."""
    wb = open_workbook(src, label="Products file")
    ws = wb[sheet]
    applied: list[AppliedChange] = []
    for ch in changes:
        cell = ws.cell(row=ch.sku_row, column=columns[ch.field])
        old = cell.value
        old_num = parse_number(old).value
        if ch.mode == "add":
            new_num = (old_num or 0.0) + ch.value
        else:
            new_num = ch.value
        new = as_int_if_whole(new_num) if ch.field == "stock" else _round_money(new_num)
        cell.value = new
        delta = None if old_num is None else round(float(new_num) - old_num, 4)
        applied.append(AppliedChange(ch.sku_row, ch.item_code, ch.product, ch.variant, ch.field, old, new, delta,
                                     ch.confidence, ch.source, ch.reason, ch.farmer_key, ch.farmer_name))
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(suffix=".xlsx", dir=dst.parent)
    os.close(fd)
    try:
        wb.save(tmp)
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)
    return applied
