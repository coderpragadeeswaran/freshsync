"""Matching engine facade: wires normaliser, lexicon, scorer, resolver, assignment and decisions."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..catalogue import Catalogue
from ..config import Settings
from ..models import FarmerRow
from ..units import UnitRegistry
from .assignment import SkuConflict, assign_one_to_one
from .decision import RowDecision, decide
from .learning import LearnedAliasStore
from .lexicon import Lexicon
from .normalizer import Normalizer
from .profile import NameAnalyzer
from .resolver import RowMatch, TwoStageResolver
from .scorer import CandidateScorer
from .signals import CategoryRules


@dataclass
class MatchOutcome:
    decisions: list[RowDecision]
    conflicts: list[SkuConflict] = field(default_factory=list)


def build_text_tools(settings: Settings) -> tuple[Normalizer, Lexicon, NameAnalyzer]:
    """Normaliser, lexicon and analyser configured from *settings* (shared by engine, readers, UI)."""
    normalizer = Normalizer(settings.lexicon.get("noise", {}) or {})
    lexicon = Lexicon(settings.lexicon, normalizer, settings.matching.fuzzy_cutoff, settings.matching.fuzzy_min_len)
    return normalizer, lexicon, NameAnalyzer(normalizer, lexicon)


class MatchEngine:
    """Matches farmer rows to catalogue SKUs and decides what may be applied automatically."""

    def __init__(self, settings: Settings, catalogue: Catalogue, learned: LearnedAliasStore | None = None):
        self.settings = settings
        self.catalogue = catalogue
        self.units = UnitRegistry(settings.units)
        self.normalizer, self.lexicon, self.analyzer = build_text_tools(settings)
        self.categories = CategoryRules(settings.categories)
        self.scorer = CandidateScorer(settings.matching, self.lexicon, self.analyzer, self.categories,
                                      self.units, settings.quality.count_of_pack_tolerance)
        self.resolver = TwoStageResolver(self.scorer, self.analyzer, catalogue, learned, keep=settings.matching.top_k)

    def profile_key(self, name: str) -> str:
        return self.analyzer.analyze(name).key

    def match_row(self, farmer: FarmerRow) -> RowMatch:
        return self.resolver.resolve(farmer)

    def run(self, farmer_rows: list[FarmerRow]) -> MatchOutcome:
        cfg = self.settings.matching
        matches = [self.match_row(f) for f in farmer_rows]
        assignment = assign_one_to_one(matches, cfg.thresholds.review, cfg.top_k,
                                       cfg.thresholds.auto, cfg.thresholds.min_margin)
        decisions = [
            decide(m, assignment.chosen.get(m.farmer.key), assignment.displaced.get(m.farmer.key),
                   cfg.thresholds, cfg.allow_estimated_auto)
            for m in matches
        ]
        return MatchOutcome(decisions=decisions, conflicts=assignment.conflicts)
