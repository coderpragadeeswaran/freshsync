"""The catalogue as a domain object: SKUs grouped into parent products, with indexes."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from .models import CatalogueRow, ParentProduct


@dataclass
class Catalogue:
    rows: list[CatalogueRow]
    parents: list[ParentProduct] = field(default_factory=list)
    by_item_code: dict[str, list[CatalogueRow]] = field(default_factory=dict)
    by_row: dict[int, CatalogueRow] = field(default_factory=dict)

    @classmethod
    def build(cls, rows: list[CatalogueRow]) -> "Catalogue":
        """Group SKUs by (parent name, category) and index them by item_code and Excel row."""
        groups: dict[str, ParentProduct] = {}
        by_code: dict[str, list[CatalogueRow]] = defaultdict(list)
        for row in rows:
            key = f"{row.parent_name}||{row.category}"
            parent = groups.get(key)
            if parent is None:
                parent = ParentProduct(key=key, name=row.parent_name, category=row.category, subcategory=row.subcategory)
                groups[key] = parent
            parent.variants.append(row)
            by_code[row.item_code].append(row)
        for code, matches in by_code.items():
            if len(matches) > 1:
                for r in matches:
                    r.duplicate_item_code = True
        return cls(rows=rows, parents=list(groups.values()), by_item_code=dict(by_code), by_row={r.row: r for r in rows})

    def unique_sku(self, item_code: str) -> CatalogueRow | None:
        """The SKU for *item_code*, or ``None`` when it is missing or ambiguous (duplicated)."""
        matches = self.by_item_code.get(str(item_code).strip(), [])
        return matches[0] if len(matches) == 1 else None

    def parent_of(self, sku: CatalogueRow) -> ParentProduct:
        key = f"{sku.parent_name}||{sku.category}"
        return next(p for p in self.parents if p.key == key)
