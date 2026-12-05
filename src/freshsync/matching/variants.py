"""Unit-aware stock conversion: how many sellable packs of a variant did the farmer deliver?

The catalogue counts stock in packs of the variant size. Rules, in order:

1. Same dimension and pack size == variant size (Bundle↔Bundle, 0.25 kg ↔ 250 gm)
   -> exact: add Count of Pack (cross-checked against Delivered ÷ Pack Size).
2. Weight delivered against a *Piece* whose name gives a weight range ("950 - 1050 gm")
   and the pack weight falls inside it -> estimated: Delivered ÷ range midpoint, flagged.
3. Same dimension but no variant of the pack size -> convertible: never applied
   automatically; a proportional conversion is *suggested* for the reviewer.
4. Different count kinds (Bundle vs Piece) -> count_mismatch; weight vs volume -> incompatible.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..models import CatalogueRow, FarmerRow
from ..units import UnitRegistry, format_base

EXACT, ESTIMATED, CONVERTIBLE, COUNT_MISMATCH, INCOMPATIBLE = (
    "exact", "estimated", "convertible", "count_mismatch", "incompatible")
FIT_RANK = {EXACT: 4, ESTIMATED: 3, CONVERTIBLE: 2, COUNT_MISMATCH: 1, INCOMPATIBLE: 0}


@dataclass
class StockConversion:
    """How a farmer delivery maps onto one catalogue variant."""

    fit: str                        # exact | estimated | convertible | count_mismatch | incompatible
    rule: str                       # SAME_UNIT | PACK_SIZE | RANGE_ESTIMATE | PROPORTIONAL | NONE
    description: str
    packs: float | None = None      # stock delta when the rule may be applied automatically
    suggested_packs: float | None = None  # proportional suggestion for a reviewer
    price_factor: float = 1.0       # farmer price per pack x factor = price for this variant
    estimated: bool = False
    cross_check: str | None = None  # Delivered ÷ Pack Size ≠ Count of Pack
    fractional: bool = False        # pack count is not a whole number

    @property
    def applicable(self) -> bool:
        """True when this conversion may update stock without a reviewer."""
        return self.fit in (EXACT, ESTIMATED)

    @property
    def stock_delta(self) -> float | None:
        """Packs to add: exact/estimated packs, else the proportional suggestion."""
        return self.packs if self.applicable else self.suggested_packs

    @property
    def rank(self) -> int:
        return FIT_RANK[self.fit]


def _close(a: float, b: float, tol: float) -> bool:
    return abs(a - b) <= tol * max(abs(a), abs(b), 1e-9)


def _whole(x: float) -> bool:
    return abs(x - round(x)) < 1e-6


def _fmt(x: float | None) -> str:
    return "?" if x is None else f"{x:g}"


def compute_conversion(farmer: FarmerRow, variant: CatalogueRow, units: UnitRegistry,
                       size_tolerance: float = 0.01, range_tolerance: float = 0.05,
                       count_tolerance: float = 0.01) -> StockConversion:
    """Work out how *farmer*'s delivery converts into packs of *variant*."""
    fu = units.resolve(farmer.unit_raw)
    if fu is None:
        return StockConversion(INCOMPATIBLE, "NONE", f"unknown farmer unit '{farmer.unit_raw}'")
    if variant.dimension is None or variant.size_base is None:
        return StockConversion(INCOMPATIBLE, "NONE", f"catalogue unit '{variant.unit_raw}' not understood")

    pack = farmer.pack_size if farmer.pack_size and farmer.pack_size > 0 else None
    if pack is None and UnitRegistry.is_count(fu.dimension):
        pack = 1.0  # count units default to packs of one
    if pack is None:
        return StockConversion(INCOMPATIBLE, "NONE", "pack size missing")
    pack_base = pack * fu.factor * fu.embedded_size
    delivered = farmer.delivered
    delivered_base = None if delivered is None else delivered * fu.factor * fu.embedded_size
    pack_label = f"{_fmt(pack)} {farmer.unit_raw}"

    # 1. same dimension -------------------------------------------------------
    if fu.dimension == variant.dimension:
        if _close(pack_base, variant.size_base, size_tolerance):
            expected = None if delivered is None else delivered / pack
            packs = farmer.pack_count if farmer.pack_count is not None else expected
            cross = None
            if expected is not None and farmer.pack_count is not None and not _close(expected, farmer.pack_count, count_tolerance):
                cross = (f"Delivered ÷ Pack Size = {_fmt(delivered)} ÷ {_fmt(pack)} = {expected:g}, "
                         f"but Count of Pack = {_fmt(farmer.pack_count)}")
            count_unit = UnitRegistry.is_count(fu.dimension)
            rule = "SAME_UNIT" if count_unit else "PACK_SIZE"
            if packs is None:
                desc = f"pack {pack_label} = variant {variant.size_label}; delivered quantity missing"
            elif count_unit and pack == 1:
                desc = f"{_fmt(delivered)} {farmer.unit_raw} delivered = {packs:g} × {variant.size_label}"
            else:
                desc = f"{_fmt(delivered)} {farmer.unit_raw} in {pack_label} packs = {packs:g} × {variant.size_label}"
            return StockConversion(EXACT, rule, desc, packs=packs, cross_check=cross,
                                   fractional=packs is not None and not _whole(packs))
        suggested = None if delivered_base is None else delivered_base / variant.size_base
        desc = (f"no {pack_label} variant; "
                + (f"{_fmt(delivered)} {farmer.unit_raw} ≈ {suggested:g} × {variant.size_label}" if suggested is not None
                   else f"variant is {variant.size_label}"))
        return StockConversion(CONVERTIBLE, "PROPORTIONAL", desc, suggested_packs=suggested,
                               price_factor=variant.size_base / pack_base,
                               fractional=suggested is not None and not _whole(suggested))

    # 2. weight delivered vs a piece with a weight range in its name -----------
    rng = variant.weight_range
    if rng is not None and fu.dimension == rng.dimension and UnitRegistry.is_count(variant.dimension):
        mid = rng.midpoint
        range_label = f"{format_base(rng.low, rng.dimension)}–{format_base(rng.high, rng.dimension)}"
        inside = rng.low * (1 - range_tolerance) <= pack_base <= rng.high * (1 + range_tolerance)
        raw = None if delivered_base is None else delivered_base / mid
        if inside:
            packs = None if raw is None else float(round(raw))
            desc = (f"estimated conversion: {_fmt(delivered)} {farmer.unit_raw} ÷ ~{format_base(mid, rng.dimension)} "
                    f"per {variant.unit_raw} (midpoint of {range_label}) ≈ {_fmt(packs)} × {variant.size_label}")
            return StockConversion(ESTIMATED, "RANGE_ESTIMATE", desc, packs=packs, estimated=True)
        desc = (f"pack {pack_label} outside {range_label} per {variant.unit_raw}; "
                f"≈ {_fmt(None if raw is None else round(raw, 2))} × {variant.size_label}")
        return StockConversion(CONVERTIBLE, "PROPORTIONAL", desc,
                               suggested_packs=None if raw is None else float(round(raw)),
                               price_factor=mid / pack_base, estimated=True)

    # 3. no sensible conversion ----------------------------------------------
    if UnitRegistry.is_count(fu.dimension) and UnitRegistry.is_count(variant.dimension):
        return StockConversion(COUNT_MISMATCH, "NONE", f"farmer unit {farmer.unit_raw} vs variant {variant.size_label}")
    return StockConversion(INCOMPATIBLE, "NONE", f"farmer unit {farmer.unit_raw} cannot convert to {variant.size_label}")
