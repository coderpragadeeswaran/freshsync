"""Two-stage resolution: choose the parent product first, then its size variant.

Stage 1 ranks parent products by the score of their best variant. Stage 2 picks that
variant by unit/pack-size fit first and price plausibility second, so a correct pack
size always beats a closer price on the wrong size.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..catalogue import Catalogue
from ..models import FarmerRow, ParentProduct
from .learning import LearnedAliasStore
from .profile import NameAnalyzer, NameProfile
from .scorer import Candidate, CandidateScorer


@dataclass
class ParentMatch:
    parent: ParentProduct
    variants: list[Candidate]   # stage-2 order, best first

    @property
    def best(self) -> Candidate:
        return self.variants[0]

    @property
    def blocked(self) -> bool:
        return self.best.blocked


@dataclass
class RowMatch:
    farmer: FarmerRow
    profile: NameProfile
    parents: list[ParentMatch]           # eligible (score order) then blocked (raw-score order)
    learned: Candidate | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def eligible(self) -> list[ParentMatch]:
        return [p for p in self.parents if not p.blocked]

    @property
    def top(self) -> Candidate | None:
        """Individually best SKU (before the global one-to-one assignment)."""
        if self.learned:
            return self.learned
        return self.eligible[0].best if self.eligible else None

    @property
    def runner_up(self) -> ParentMatch | None:
        top = self.top
        for pm in self.eligible:
            if top is None or pm.parent.key != top.parent.key:
                return pm
        return None

    @property
    def margin(self) -> float | None:
        """Lead of the best parent over the second-best parent (None when there is no candidate)."""
        top = self.top
        if top is None:
            return None
        ru = self.runner_up
        return round(top.score - (ru.best.score if ru else 0.0), 1)

    @property
    def nearest(self) -> Candidate | None:
        """Highest raw-scoring SKU including blocked ones: shown for UNMATCHED rows."""
        cands = [pm.best for pm in self.parents]
        return max(cands, key=lambda c: c.raw_score) if cands else None

    def options(self, k: int = 3) -> list[Candidate]:
        """Top-*k* SKU options for a reviewer: learned SKU, other variants of the best parent, next parents."""
        out: list[Candidate] = []
        seen: set[int] = set()

        def push(c: Candidate) -> None:
            if c.sku.row not in seen and len(out) < k:
                seen.add(c.sku.row)
                out.append(c)

        if self.learned:
            push(self.learned)
        eligible = self.eligible
        if eligible:
            for c in eligible[0].variants:
                push(c)
            for pm in eligible[1:]:
                push(pm.best)
        return out

    def assignment_options(self, k: int) -> list[Candidate]:
        """Candidates offered to the global assignment (every variant of the top-*k* parents)."""
        out: list[Candidate] = [self.learned] if self.learned else []
        for pm in self.eligible[:k]:
            out.extend(pm.variants)
        return out


class TwoStageResolver:
    def __init__(self, scorer: CandidateScorer, analyzer: NameAnalyzer, catalogue: Catalogue,
                 learned: LearnedAliasStore | None, keep: int = 5):
        self.scorer = scorer
        self.analyzer = analyzer
        self.catalogue = catalogue
        self.learned = learned
        self.keep = keep
        self._parents = [(p, analyzer.analyze(p.name)) for p in catalogue.parents]

    @staticmethod
    def _variant_key(c: Candidate) -> tuple[float, float, float]:
        price = c.signal("price")
        return (c.conversion.rank, price.value if price else 0.0, c.raw_score)

    def resolve(self, farmer: FarmerRow) -> RowMatch:
        fprofile = self.analyzer.analyze(farmer.name)
        matches: list[ParentMatch] = []
        for parent, pprofile in self._parents:
            part = self.scorer.parent_part(farmer, fprofile, parent, pprofile)
            variants = [self.scorer.score(farmer, fprofile, parent, pprofile, v, part) for v in parent.variants]
            variants.sort(key=self._variant_key, reverse=True)
            matches.append(ParentMatch(parent, variants))
        eligible = sorted((m for m in matches if not m.blocked), key=lambda m: (m.best.score, m.best.raw_score), reverse=True)
        blocked = sorted((m for m in matches if m.blocked), key=lambda m: m.best.raw_score, reverse=True)
        row = RowMatch(farmer=farmer, profile=fprofile, parents=eligible[: self.keep] + blocked[:2])
        self._apply_learned(row)
        return row

    def _apply_learned(self, row: RowMatch) -> None:
        if not self.learned or not row.profile.key:
            return
        alias = self.learned.get(row.profile.key)
        if alias is None:
            return
        sku = self.catalogue.unique_sku(alias.item_code)
        if sku is None:
            row.notes.append(f"learned alias → {alias.item_code} ignored: item_code missing or duplicated in catalogue")
            return
        parent = self.catalogue.parent_of(sku)
        cand = self.scorer.score(row.farmer, row.profile, parent, self.analyzer.analyze(parent.name), sku)
        cand.learned = True
        cand.learned_note = alias.note
        cand.allow_proportional = alias.allow_proportional
        if alias.allow_proportional and not cand.conversion.applicable and cand.conversion.suggested_packs is not None:
            cand.notes.append(f"reviewer-approved proportional conversion: {cand.conversion.description}")
        row.learned = cand
