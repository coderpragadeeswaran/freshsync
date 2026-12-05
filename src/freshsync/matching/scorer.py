"""Candidate scoring: combines the signals into one explainable 0-100 score per SKU."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..config import MatchingConfig
from ..models import CatalogueRow, FarmerRow, ParentProduct
from ..units import UnitRegistry
from .lexicon import Lexicon
from .profile import NameAnalyzer, NameProfile
from .signals import (
    CategoryRules,
    Signal,
    category_signal,
    head_mismatch_penalty,
    head_noun_signal,
    lexical_signal,
    modifier_signals,
    price_signal,
    variant_fit_signal,
)
from .variants import StockConversion, compute_conversion

SIGNAL_ORDER = ("lexical", "head_noun", "category", "variant_fit", "price")


@dataclass
class Candidate:
    """One scored catalogue SKU for one farmer row."""

    sku: CatalogueRow
    parent: ParentProduct
    signals: list[Signal]
    penalties: list[Signal]
    conversion: StockConversion
    blocked: bool = False
    block_reason: str | None = None
    learned: bool = False
    learned_note: str = ""
    allow_proportional: bool = False   # reviewer approved a proportional conversion for this SKU
    notes: list[str] = field(default_factory=list)

    @property
    def raw_score(self) -> float:
        total = sum(s.points for s in self.signals) + sum(p.points for p in self.penalties)
        return round(max(0.0, min(100.0, total)), 1)

    @property
    def score(self) -> float:
        """Final score: 100 for a reviewer-learned alias, else the raw score (0 when blocked)."""
        if self.learned:
            return 100.0
        return 0.0 if self.blocked else self.raw_score

    @property
    def hard_conflicts(self) -> list[str]:
        return [p.detail for p in self.penalties if p.hard]

    def signal(self, name: str) -> Signal | None:
        return next((s for s in self.signals if s.name == name), None)

    def points(self, name: str) -> float:
        s = self.signal(name)
        return s.points if s else 0.0

    @property
    def penalty_points(self) -> float:
        return sum(p.points for p in self.penalties)

    @property
    def reason(self) -> str:
        parts = []
        if self.learned:
            parts.append(f"learned from reviewer ({self.learned_note})")
        if self.blocked:
            parts.append(f"BLOCKED: {self.block_reason}")
        parts.extend(s.short() for s in self.signals)
        parts.extend(p.short() for p in self.penalties)
        return " | ".join(parts)

    @property
    def label(self) -> str:
        return f"{self.parent.name} [{self.sku.size_label}]"


class CandidateScorer:
    """Scores (farmer row, catalogue SKU) pairs. Parent-level signals are cached per parent."""

    def __init__(self, cfg: MatchingConfig, lexicon: Lexicon, analyzer: NameAnalyzer,
                 categories: CategoryRules, units: UnitRegistry, count_tolerance: float = 0.01):
        self.cfg = cfg
        self.lexicon = lexicon
        self.analyzer = analyzer
        self.categories = categories
        self.units = units
        self.count_tolerance = count_tolerance

    def parent_part(self, farmer: FarmerRow, fprofile: NameProfile, parent: ParentProduct,
                    pprofile: NameProfile) -> tuple[list[Signal], list[Signal], bool, str | None]:
        """Signals that depend only on the parent product: name, noun, modifiers, category."""
        lex = lexical_signal(fprofile, pprofile, self.cfg)
        head = head_noun_signal(fprofile, pprofile, self.cfg)
        verdict = self.categories.verdict(farmer.category, parent.category, parent.subcategory)
        cat = category_signal(verdict, self.cfg)
        penalties: list[Signal] = []
        hm = head_mismatch_penalty(head, self.cfg)
        if hm:
            penalties.append(hm)
        penalties.extend(modifier_signals(fprofile, pprofile, self.lexicon, self.cfg))
        return [lex, head, cat], penalties, verdict.blocked, verdict.detail if verdict.blocked else None

    def variant_part(self, farmer: FarmerRow, variant: CatalogueRow) -> tuple[StockConversion, list[Signal]]:
        """Signals that depend on the size variant: unit/pack fit and price plausibility."""
        conv = compute_conversion(farmer, variant, self.units, self.cfg.size_tolerance,
                                  self.cfg.range_tolerance, self.count_tolerance)
        fit = variant_fit_signal(conv, self.cfg)
        # The farmer's sale price is per pack. Comparing it with the variant's *pack* price (not a
        # per-kg price) is deliberate: it is what separates a 250 gm variant from a 500 gm one.
        price = price_signal(farmer.sale_price, variant.price, self.cfg)
        return conv, [fit, price]

    def score(self, farmer: FarmerRow, fprofile: NameProfile, parent: ParentProduct, pprofile: NameProfile,
              variant: CatalogueRow, parent_part: tuple[list[Signal], list[Signal], bool, str | None] | None = None
              ) -> Candidate:
        signals, penalties, blocked, block_reason = parent_part or self.parent_part(farmer, fprofile, parent, pprofile)
        conv, vsignals = self.variant_part(farmer, variant)
        all_signals = sorted(signals + vsignals, key=lambda s: SIGNAL_ORDER.index(s.name))
        return Candidate(sku=variant, parent=parent, signals=all_signals, penalties=list(penalties),
                         conversion=conv, blocked=blocked, block_reason=block_reason)
