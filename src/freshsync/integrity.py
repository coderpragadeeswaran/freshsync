"""Post-write integrity check.

Re-opens the written catalogue and compares it cell by cell with the original input.
Only the price / mrp_price / stock cells of matched rows may differ, and they must hold
exactly the values that were planned. Sheet names and order, dimensions, column widths,
freeze panes, filters, merged ranges and every cell's style are compared as well.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openpyxl.styles.cell_style import StyleArray

from .readers import open_workbook

_DEFAULT_STYLE = StyleArray()

@dataclass
class IntegrityResult:
    ok: bool
    cells_compared: int = 0
    cells_changed: int = 0
    allowed_cells: int = 0
    violations: list[str] = field(default_factory=list)
    note: str = ""

    @property
    def label(self) -> str:
        return "PASS" if self.ok else "FAIL"

    def summary(self) -> str:
        text = (f"{self.label}: {self.cells_compared:,} cells compared, {self.cells_changed} changed "
                f"(all within {self.allowed_cells} allowed cells)" if self.ok else
                f"{self.label}: {len(self.violations)} violation(s); first: {self.violations[0] if self.violations else '?'}")
        return text + (f" [{self.note}]" if self.note else "")

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "label": self.label, "cells_compared": self.cells_compared,
                "cells_changed": self.cells_changed, "allowed_cells": self.allowed_cells,
                "violations": self.violations[:50], "note": self.note, "summary": self.summary()}


class _StyleResolver:
    """Resolves a cell's style indexes to the workbook's real style objects, with caching.

    openpyxl's ``cell.font`` etc. are proxies whose ``__eq__`` never matches another proxy, and
    copying them is slow and deprecated. Comparing the resolved objects once per distinct
    (style A, style B) pair keeps the full cell-by-cell check fast.
    """

    def __init__(self, a: Any, b: Any):
        self.a, self.b = a, b
        self._cache: dict[tuple[tuple[int, ...], tuple[int, ...]], list[str]] = {}

    @staticmethod
    def _objects(wb: Any, style: Any) -> dict[str, Any]:
        return {
            "font": wb._fonts[style.fontId], "fill": wb._fills[style.fillId], "border": wb._borders[style.borderId],
            "alignment": wb._alignments[style.alignmentId], "protection": wb._protections[style.protectionId],
        }

    def differences(self, ca: Any, cb: Any) -> list[str]:
        sa, sb = ca._style or _DEFAULT_STYLE, cb._style or _DEFAULT_STYLE  # blank cells may carry no style
        key = (tuple(sa), tuple(sb))
        cached = self._cache.get(key)
        if cached is None:
            oa, ob = self._objects(self.a, sa), self._objects(self.b, sb)
            cached = [attr for attr in oa if oa[attr] != ob[attr]]
            if ca.number_format != cb.number_format:
                cached.append("number_format")
            self._cache[key] = cached
        return cached


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return float(a) == float(b)
    return a == b


def verify(original: Path | str, output: Path | str, sheet: str, expected: dict[tuple[int, int], Any],
           allowed_columns: set[int] | None = None, max_violations: int = 200) -> IntegrityResult:
    """Compare *output* with *original*.

    *expected* maps (row, col) of *sheet* to the planned new value; only those cells may differ,
    and only inside *allowed_columns* (the price / mrp_price / stock columns) when given.
    """
    a = open_workbook(original, label="original catalogue")
    b = open_workbook(output, label="updated catalogue")
    res = IntegrityResult(ok=True, allowed_cells=len(expected))
    v = res.violations
    styles = _StyleResolver(a, b)
    if allowed_columns is not None:
        for (row, col) in sorted(expected):
            if col not in allowed_columns:
                v.append(f"[{sheet}] planned change at row {row}, column {col} is outside the allowed columns")

    if a.sheetnames != b.sheetnames:
        v.append(f"sheet names/order differ: {a.sheetnames} vs {b.sheetnames}")
    for name in a.sheetnames:
        if name not in b.sheetnames:
            continue
        wa, wb = a[name], b[name]
        if (wa.max_row, wa.max_column) != (wb.max_row, wb.max_column):
            v.append(f"[{name}] dimensions differ: {wa.dimensions} vs {wb.dimensions}")
        if wa.freeze_panes != wb.freeze_panes:
            v.append(f"[{name}] freeze panes differ")
        if wa.auto_filter.ref != wb.auto_filter.ref:
            v.append(f"[{name}] auto-filter differs")
        if {str(r) for r in wa.merged_cells.ranges} != {str(r) for r in wb.merged_cells.ranges}:
            v.append(f"[{name}] merged ranges differ")
        widths_a = {k: d.width for k, d in wa.column_dimensions.items()}
        widths_b = {k: d.width for k, d in wb.column_dimensions.items()}
        if widths_a != widths_b:
            v.append(f"[{name}] column widths differ")
        for row_a, row_b in zip(wa.iter_rows(), wb.iter_rows()):
            for ca, cb in zip(row_a, row_b):
                res.cells_compared += 1
                key = (ca.row, ca.column)
                is_allowed = name == sheet and key in expected
                if not _same(ca.value, cb.value):
                    res.cells_changed += 1
                    if not is_allowed:
                        v.append(f"[{name}] {ca.coordinate} changed without permission: {ca.value!r} -> {cb.value!r}")
                if is_allowed and not _same(cb.value, expected[key]):
                    v.append(f"[{name}] {ca.coordinate} expected {expected[key]!r} but found {cb.value!r}")
                for attr in styles.differences(ca, cb):
                    v.append(f"[{name}] {ca.coordinate} {attr} changed")
                if len(v) >= max_violations:
                    break
    res.ok = not v
    return res
