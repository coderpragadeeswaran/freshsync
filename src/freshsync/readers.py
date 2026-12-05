"""Workbook readers for the catalogue and the farmer extract.

* Files are sniffed by content, not extension: the inputs are ``.xls`` by name but
  ``.xlsx`` (zip) inside, so they are opened with openpyxl through a byte stream.
* Columns are located through the ``columns`` mapping in settings.yaml, so renamed
  headers can be remapped without code changes.
* Every value that has to be coerced, or cannot be read, becomes an :class:`Issue`.
"""
from __future__ import annotations

import hashlib
import io
import re
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.worksheet import Worksheet

from .catalogue import Catalogue
from .config import SheetSpec, Settings
from .errors import InputFileError
from .matching.hindi import QuantityParser
from .models import CatalogueRow, FarmerRow, Issue, QuantityRange, Severity
from .parsing import ParsedNumber, parse_number
from .units import UnitRegistry

_ZIP_MAGIC = b"PK\x03\x04"
_OLE_MAGIC = b"\xd0\xcf\x11\xe0"
_FORMULA_DIV = re.compile(r"^=\s*([A-Z]+)(\d+)\s*/\s*([A-Z]+)(\d+)\s*$")


def file_sha256(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def open_workbook(path: Path | str, *, data_only: bool = False, label: str = "workbook") -> Workbook:
    """Open an Excel workbook regardless of its extension, with a clear error when impossible."""
    p = Path(path)
    if not p.exists():
        raise InputFileError(f"{label} not found: {p}")
    if not p.is_file():
        raise InputFileError(f"{label} is not a file: {p}")
    data = p.read_bytes()
    if data[:4] == _OLE_MAGIC:
        raise InputFileError(
            f"{label} '{p.name}' is a legacy binary .xls file. Open it in Excel and save as .xlsx, then retry.")
    if data[:4] != _ZIP_MAGIC:
        raise InputFileError(f"{label} '{p.name}' is not an Excel workbook (.xlsx content expected).")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            return load_workbook(io.BytesIO(data), data_only=data_only)
    except Exception as exc:  # openpyxl raises many types for corrupt files
        raise InputFileError(f"{label} '{p.name}' could not be read as .xlsx: {exc}") from exc


def get_sheet(wb: Workbook, spec: SheetSpec, path: Path | str, label: str) -> Worksheet:
    if spec.sheet in wb.sheetnames:
        return wb[spec.sheet]
    lowered = {s.lower().strip(): s for s in wb.sheetnames}
    if spec.sheet.lower().strip() in lowered:
        return wb[lowered[spec.sheet.lower().strip()]]
    raise InputFileError(
        f"{label} '{Path(path).name}' has no sheet '{spec.sheet}'. Available sheets: {', '.join(wb.sheetnames)}. "
        f"Fix the file or change columns.*.sheet in config/settings.yaml.")


def _header_key(value: Any) -> str:
    return " ".join(str(value or "").strip().lower().split())


def resolve_columns(ws: Worksheet, spec: SheetSpec, path: Path | str, label: str) -> dict[str, int]:
    """Map logical field names to 1-based column indexes using the configured aliases."""
    headers = {_header_key(c.value): c.column for c in ws[spec.header_row] if c.value is not None}
    columns: dict[str, int] = {}
    missing: list[str] = []
    for f in spec.fields:
        col = next((headers[_header_key(a)] for a in f.aliases if _header_key(a) in headers), None)
        if col is not None:
            columns[f.name] = col
        elif f.required:
            missing.append(f"{f.name} (expected one of: {', '.join(f.aliases)})")
    if missing:
        found = ", ".join(str(c.value) for c in ws[spec.header_row] if c.value is not None)
        raise InputFileError(
            f"{label} '{Path(path).name}' sheet '{ws.title}' is missing required column(s): {'; '.join(missing)}. "
            f"Headers found: {found}. Add the header name as an alias under columns in config/settings.yaml.")
    return columns


def _text(value: Any) -> str:
    return "" if value is None else str(value)


def _item_code(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return _text(value).strip()


# ---------------------------------------------------------------------------
# Catalogue
# ---------------------------------------------------------------------------
@dataclass
class CatalogueData:
    catalogue: Catalogue
    columns: dict[str, int]
    sheet_name: str
    issues: list[Issue] = field(default_factory=list)


def read_catalogue(path: Path | str, settings: Settings, units: UnitRegistry, qparser: QuantityParser) -> CatalogueData:
    spec = settings.products_sheet
    wb = open_workbook(path, label="Products file")
    ws = get_sheet(wb, spec, path, "Products file")
    cols = resolve_columns(ws, spec, path, "Products file")
    issues: list[Issue] = []
    rows: list[CatalogueRow] = []
    header = {name: str(ws.cell(row=spec.header_row, column=c).value) for name, c in cols.items()}

    def cell(r: int, name: str) -> Any:
        c = cols.get(name)
        return ws.cell(row=r, column=c).value if c else None

    def number(r: int, name: str) -> float | None:
        parsed = parse_number(cell(r, name))
        _number_issue(parsed, issues, "catalogue", r, header.get(name, name), None)
        return parsed.value

    for r in range(spec.header_row + 1, ws.max_row + 1):
        values = [cell(r, n) for n in cols]
        if all(v is None or _text(v).strip() == "" for v in values):
            continue
        raw_parent, raw_child, raw_code = _text(cell(r, "parent_name")), _text(cell(r, "child_name")), cell(r, "item_code")
        for fname, raw in (("parent_product_name", raw_parent), ("child_product_name", raw_child)):
            if raw and raw != raw.strip():
                issues.append(Issue(Severity.INFO, "catalogue", r, fname, raw, "leading/trailing whitespace",
                                    "trimmed for matching only; cell left untouched", "WHITESPACE"))
        quantity = number(r, "quantity")
        unit_raw = _text(cell(r, "unit")).strip()
        info = units.resolve(unit_raw)
        if info is None:
            issues.append(Issue(Severity.WARNING, "catalogue", r, "unit", unit_raw, f"unit '{unit_raw}' not recognised",
                                "SKU cannot receive unit-converted stock", "UNKNOWN_UNIT"))
        elif info.embedded_size != 1:
            issues.append(Issue(Severity.WARNING, "catalogue", r, "unit", unit_raw,
                                f"unit '{unit_raw}' embeds a size", f"interpreted as {info.embedded_size:g} {info.canonical} per unit",
                                "MALFORMED_UNIT"))
        size_base, dimension = units.to_base(quantity, unit_raw)
        row = CatalogueRow(
            row=r,
            product_id=_text(cell(r, "product_id")).strip(),
            parent_name=raw_parent.strip(),
            child_name=raw_child.strip(),
            item_code=_item_code(raw_code),
            price=number(r, "price"),
            mrp=number(r, "mrp"),
            stock=number(r, "stock"),
            quantity=quantity,
            unit_raw=unit_raw,
            unit=info.canonical if info else None,
            size_base=size_base,
            dimension=dimension,
            category=_text(cell(r, "category")).strip(),
            subcategory=_text(cell(r, "subcategory")).strip(),
            brand=(_text(cell(r, "brand")).strip() or None),
            status=_text(cell(r, "status")).strip(),
            type=_text(cell(r, "type")).strip(),
        )
        row.weight_range = _weight_range(row.child_name, qparser, units)
        rows.append(row)
    if not rows:
        raise InputFileError(f"Products file '{Path(path).name}' sheet '{ws.title}' has no data rows.")
    return CatalogueData(Catalogue.build(rows), cols, ws.title, issues)


def _weight_range(child_name: str, qparser: QuantityParser, units: UnitRegistry) -> QuantityRange | None:
    parsed = qparser.parse(child_name)
    if parsed is None or not parsed.is_range or parsed.unit is None:
        return None
    low, dim = units.to_base(parsed.low, parsed.unit)
    high, _ = units.to_base(parsed.high, parsed.unit)
    if low is None or high is None or dim not in ("mass", "volume"):
        return None
    return QuantityRange(low, high, dim)


# ---------------------------------------------------------------------------
# Farmer extract
# ---------------------------------------------------------------------------
@dataclass
class FarmerData:
    rows: list[FarmerRow]
    columns: dict[str, int]
    sheet_name: str
    issues: list[Issue] = field(default_factory=list)   # issues of rows that were skipped entirely


def _number_issue(parsed: ParsedNumber, issues: list[Issue], source: str, row: int, fname: str,
                  farmer_key: str | None) -> None:
    if parsed.coerced:
        issues.append(Issue(Severity.INFO, source, row, fname, parsed.raw,
                            f"non-numeric text '{parsed.raw}' read as {parsed.value:g}", "value coerced", "COERCED",
                            farmer_key=farmer_key))
    elif parsed.invalid:
        issues.append(Issue(Severity.WARNING, source, row, fname, parsed.raw,
                            f"'{parsed.raw}' is not a number", "treated as missing", "NOT_NUMERIC", farmer_key=farmer_key))


def read_farmer(path: Path | str, settings: Settings, units: UnitRegistry) -> FarmerData:
    spec = settings.farmer_sheet
    wb_values = open_workbook(path, data_only=True, label="Farmer file")
    wb_formulas = open_workbook(path, data_only=False, label="Farmer file")
    ws = get_sheet(wb_values, spec, path, "Farmer file")
    wsf = wb_formulas[ws.title]
    cols = resolve_columns(ws, spec, path, "Farmer file")
    out: list[FarmerRow] = []
    skipped: list[Issue] = []
    header = {name: str(ws.cell(row=spec.header_row, column=c).value) for name, c in cols.items()}

    def cell(r: int, name: str) -> Any:
        c = cols.get(name)
        return ws.cell(row=r, column=c).value if c else None

    for r in range(spec.header_row + 1, ws.max_row + 1):
        if all(cell(r, n) in (None, "") for n in cols):
            continue
        key = f"F{r}"
        issues: list[Issue] = []
        raw_name = _text(cell(r, "name"))
        name = raw_name.strip()
        if not name:
            skipped.append(Issue(Severity.ERROR, "farmer", r, "Product name", None, "product name is blank",
                                 "row skipped", "BLANK_NAME", blocking=True, farmer_key=key))
            continue
        if raw_name != name:
            issues.append(Issue(Severity.INFO, "farmer", r, header["name"], raw_name, "leading/trailing whitespace",
                                "trimmed", "WHITESPACE", farmer_key=key))

        def num(fname: str) -> float | None:
            parsed = parse_number(cell(r, fname))
            _number_issue(parsed, issues, "farmer", r, header.get(fname, fname), key)
            return parsed.value

        pack_count = num("pack_count") if "pack_count" in cols else None
        if pack_count is None and "pack_count" in cols:
            pack_count = _evaluate_division(wsf.cell(row=r, column=cols["pack_count"]).value, ws, r, issues, key)
        unit_raw = _text(cell(r, "unit")).strip()
        info = units.resolve(unit_raw)
        out.append(FarmerRow(
            key=key, rows=[r], name=name,
            category=_text(cell(r, "category")).strip() or None,
            ordered=num("ordered") if "ordered" in cols else None,
            delivered=num("delivered"),
            unit_raw=unit_raw, unit=info.canonical if info else None,
            cost_price=num("cost_price") if "cost_price" in cols else None,
            pack_size=num("pack_size"),
            pack_count=pack_count,
            sale_price=num("sale_price"),
            mrp=num("mrp"),
            issues=issues,
        ))
    return FarmerData(out, cols, ws.title, skipped)


def _evaluate_division(formula: Any, ws: Worksheet, r: int, issues: list[Issue], key: str) -> float | None:
    """Evaluate a simple ``=D2/G2`` formula that has no cached value (file saved by a script)."""
    if not isinstance(formula, str) or not formula.startswith("="):
        return None
    m = _FORMULA_DIV.match(formula.replace("$", ""))
    if not m:
        return None
    num = parse_number(ws[f"{m.group(1)}{m.group(2)}"].value).value
    den = parse_number(ws[f"{m.group(3)}{m.group(4)}"].value).value
    if num is None or not den:
        return None
    issues.append(Issue(Severity.INFO, "farmer", r, "Count of Pack", formula,
                        "formula had no cached value", f"evaluated {formula} = {num / den:g}", "FORMULA_EVALUATED",
                        farmer_key=key))
    return num / den
