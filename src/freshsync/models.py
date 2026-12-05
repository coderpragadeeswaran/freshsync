"""Plain data structures shared by readers, the matching engine, the updater and the report."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Severity(str, Enum):
    ERROR = "ERROR"
    WARNING = "WARNING"
    INFO = "INFO"


class Decision(str, Enum):
    AUTO = "AUTO"
    REVIEW = "REVIEW"
    UNMATCHED = "UNMATCHED"


@dataclass
class Issue:
    """One data-quality finding."""

    severity: Severity
    source: str              # "catalogue" | "farmer" | "engine"
    row: int | None          # 1-based Excel row in the source sheet
    field: str
    value: Any
    message: str
    action: str
    code: str
    blocking: bool = False   # True -> the affected farmer row may not be applied automatically
    farmer_key: str | None = None
    rows: list[int] | None = None  # for collapsed catalogue-wide issues

    def to_dict(self) -> dict[str, Any]:
        return {
            "severity": self.severity.value,
            "source": self.source,
            "row": self.row,
            "field": self.field,
            "value": None if self.value is None else str(self.value),
            "message": self.message,
            "action": self.action,
            "code": self.code,
            "blocking": self.blocking,
            "farmer_key": self.farmer_key,
        }


@dataclass
class QuantityRange:
    """A size range parsed from a variant name, in base units (g / ml)."""

    low: float
    high: float
    dimension: str

    @property
    def midpoint(self) -> float:
        return (self.low + self.high) / 2.0


@dataclass
class CatalogueRow:
    """One sellable SKU (a size variant of a parent product)."""

    row: int
    product_id: str
    parent_name: str
    child_name: str
    item_code: str
    price: float | None
    mrp: float | None
    stock: float | None
    quantity: float | None
    unit_raw: str
    unit: str | None          # canonical unit (g, kg, piece, bundle...)
    size_base: float | None   # quantity expressed in the base unit of its dimension
    dimension: str | None     # mass | volume | count_piece | count_bundle ...
    category: str
    subcategory: str
    brand: str | None
    status: str
    type: str
    weight_range: QuantityRange | None = None
    duplicate_item_code: bool = False
    placeholder_stock: bool = False

    @property
    def size_label(self) -> str:
        """Human label of the variant size, e.g. ``250 gm`` or ``1 Piece``."""
        qty = self.quantity
        if qty is None:
            return self.unit_raw or "?"
        q = int(qty) if float(qty).is_integer() else qty
        return f"{q} {self.unit_raw}".strip()

    @property
    def variant_label(self) -> str:
        child = self.child_name.strip()
        if child and child not in {"-", ""}:
            return f"{self.size_label} ({child})"
        return self.size_label


@dataclass
class ParentProduct:
    """A parent product and its size variants."""

    key: str
    name: str
    category: str
    subcategory: str
    variants: list[CatalogueRow] = field(default_factory=list)


@dataclass
class FarmerRow:
    """One (possibly aggregated) line of the farmer delivery extract."""

    key: str                 # stable id, e.g. "F3" or "F3+F9" after aggregation
    rows: list[int]          # 1-based Excel rows it came from
    name: str
    category: str | None
    ordered: float | None
    delivered: float | None
    unit_raw: str
    unit: str | None
    cost_price: float | None
    pack_size: float | None
    pack_count: float | None
    sale_price: float | None
    mrp: float | None
    issues: list[Issue] = field(default_factory=list)

    @property
    def blocking_reasons(self) -> list[str]:
        return [i.message for i in self.issues if i.blocking]

    @property
    def rows_label(self) -> str:
        return ", ".join(str(r) for r in self.rows)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "rows": self.rows,
            "name": self.name,
            "category": self.category,
            "ordered": self.ordered,
            "delivered": self.delivered,
            "unit_raw": self.unit_raw,
            "unit": self.unit,
            "cost_price": self.cost_price,
            "pack_size": self.pack_size,
            "pack_count": self.pack_count,
            "sale_price": self.sale_price,
            "mrp": self.mrp,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FarmerRow":
        return cls(**{k: data.get(k) for k in (
            "key", "rows", "name", "category", "ordered", "delivered", "unit_raw", "unit",
            "cost_price", "pack_size", "pack_count", "sale_price", "mrp")})
