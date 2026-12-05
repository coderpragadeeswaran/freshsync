"""Unit normalisation and size arithmetic.

Units map to a canonical name (``g``, ``kg``, ``piece``...). Each canonical unit has a
*dimension* (mass, volume, or a specific count kind) and a factor to the dimension's
base unit, so 0.25 kg and 250 gm compare equal.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

_EMBEDDED = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([^\d\s].*)$")


@dataclass(frozen=True)
class UnitInfo:
    canonical: str
    dimension: str
    factor: float          # multiply a quantity in this unit by factor -> base unit
    embedded_size: float   # >1 when the unit string itself carries a size ("250gm")


class UnitRegistry:
    """Resolves raw unit strings using the ``units`` section of settings.yaml."""

    def __init__(self, units_cfg: dict[str, Any]):
        self._alias: dict[str, str] = {}
        for canonical, aliases in units_cfg.get("aliases", {}).items():
            self._alias[self._key(canonical)] = canonical
            for alias in aliases:
                self._alias[self._key(str(alias))] = canonical
        self._defs: dict[str, tuple[str, float]] = {
            name: (str(d["dimension"]), float(d["factor"]))
            for name, d in units_cfg.get("definitions", {}).items()
        }

    @staticmethod
    def _key(text: str) -> str:
        return unicodedata.normalize("NFKC", text).strip().lower().rstrip(".")

    def resolve(self, raw: Any) -> UnitInfo | None:
        """Return unit info for *raw*, or ``None`` when it is not recognised.

        A unit carrying its own size such as ``"250gm"`` resolves to ``g`` with
        ``embedded_size=250``.
        """
        if raw is None:
            return None
        key = self._key(str(raw))
        if not key:
            return None
        canonical = self._alias.get(key)
        embedded = 1.0
        if canonical is None:
            m = _EMBEDDED.match(key)
            if not m:
                return None
            canonical = self._alias.get(m.group(2).strip())
            if canonical is None:
                return None
            embedded = float(m.group(1))
        if canonical not in self._defs:
            return None
        dimension, factor = self._defs[canonical]
        return UnitInfo(canonical=canonical, dimension=dimension, factor=factor, embedded_size=embedded)

    def to_base(self, quantity: float | None, raw_unit: Any) -> tuple[float | None, str | None]:
        """Convert ``quantity`` of ``raw_unit`` to (base quantity, dimension)."""
        info = self.resolve(raw_unit)
        if info is None or quantity is None:
            return None, info.dimension if info else None
        return float(quantity) * info.embedded_size * info.factor, info.dimension

    @staticmethod
    def is_count(dimension: str | None) -> bool:
        return bool(dimension) and dimension.startswith("count")

    @staticmethod
    def base_label(dimension: str | None) -> str:
        return {"mass": "g", "volume": "ml"}.get(dimension or "", "unit")


def format_base(qty: float, dimension: str | None) -> str:
    """Pretty-print a base quantity: 1000 g -> '1 kg', 250 g -> '250 g'."""
    if dimension == "mass":
        return f"{qty / 1000:g} kg" if qty >= 1000 else f"{qty:g} g"
    if dimension == "volume":
        return f"{qty / 1000:g} l" if qty >= 1000 else f"{qty:g} ml"
    return f"{qty:g}"
