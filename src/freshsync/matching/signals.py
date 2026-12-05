"""Individual, explainable matching signals.

Every signal returns a :class:`Signal` with a value in [0, 1], the points it contributes
(value x weight) and a short human-readable detail. Penalties are signals with negative
points. The scorer simply adds them up.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from rapidfuzz import fuzz

from ..config import MatchingConfig
from .lexicon import Lexicon
from .profile import NameProfile
from .variants import StockConversion


@dataclass
class Signal:
    name: str
    value: float          # 0..1 for weighted signals; 0 for pure penalties
    weight: float         # max points (0 for penalties)
    points: float         # contribution to the 0-100 score (negative for penalties)
    detail: str
    hard: bool = False    # a hard conflict: prevents an automatic update
    extra: dict[str, Any] = field(default_factory=dict)

    def short(self) -> str:
        if self.weight:
            return f"{self.name} {self.points:.1f}/{self.weight:g} ({self.detail})"
        return f"{self.name} {self.points:+.1f} ({self.detail})"


def _blend(a: str, b: str, cfg: MatchingConfig) -> tuple[float, float, float]:
    ts = fuzz.token_set_ratio(a, b)
    wr = fuzz.WRatio(a, b)
    return cfg.token_set_weight * ts + cfg.wratio_weight * wr, ts, wr


def lexical_signal(farmer: NameProfile, cand: NameProfile, cfg: MatchingConfig) -> Signal:
    """Best fuzzy similarity over every (farmer form, candidate form) pair, raw and canonical."""
    best = (0.0, 0.0, 0.0, "", "", "")
    for f in farmer.forms:
        for c in cand.forms:
            factor = cfg.alias_form_factor if "alias" in (f.kind, c.kind) else 1.0
            for fa, ca, label in ((f.text, c.text, "text"), (f.canonical, c.canonical, "canonical")):
                if not fa or not ca:
                    continue
                score, ts, wr = _blend(fa, ca, cfg)
                score *= factor
                if score > best[0]:
                    best = (score, ts, wr, fa, ca, label + (", alias form" if factor < 1 else ""))
    value = best[0] / 100.0
    w = cfg.weights.lexical
    detail = (f"'{best[3].replace('_', ' ')}' ~ '{best[4].replace('_', ' ')}': token_set {best[1]:.0f}, "
              f"WRatio {best[2]:.0f} [{best[5]}]") if best[3] else "no comparable name"
    return Signal("lexical", value, w, value * w, detail)


def head_noun_signal(farmer: NameProfile, cand: NameProfile, cfg: MatchingConfig) -> Signal:
    """Head-noun agreement; a disagreement between two *known* produce nouns is a hard conflict."""
    w = cfg.weights.head_noun
    fh, ch = farmer.heads, cand.heads
    if not fh:
        return Signal("head_noun", 0.5, w, 0.5 * w, "farmer name has no recognisable noun (neutral)")
    common = fh & ch
    if not common:  # tolerate a residual spelling difference between unknown heads
        for a in fh:
            for b in ch:
                if fuzz.ratio(a, b) >= 90:
                    common = {a}
    if common:
        head = sorted(common)[0].replace("_", " ")
        return Signal("head_noun", 1.0, w, w, f"{head} = {head}")
    f_desc = "/".join(sorted(h.replace("_", " ") for h in fh))
    c_desc = "/".join(sorted(h.replace("_", " ") for h in ch)) or "none"
    if farmer.known_heads and cand.known_heads:
        return Signal("head_noun", 0.0, w, 0.0, f"{f_desc} ≠ {c_desc}", hard=True)
    return Signal("head_noun", 0.0, w, 0.0, f"{f_desc} vs {c_desc}")


def head_mismatch_penalty(head: Signal, cfg: MatchingConfig) -> Signal | None:
    if not head.hard:
        return None
    p = cfg.penalties.head_mismatch
    return Signal("head_mismatch", 0.0, 0.0, -p, f"different product noun: {head.detail}", hard=True)


def modifier_signals(farmer: NameProfile, cand: NameProfile, lexicon: Lexicon, cfg: MatchingConfig) -> list[Signal]:
    """Conflicting or one-sided modifiers (yellow vs red, raw vs ripe, baby/malabar vs plain)."""
    out: list[Signal] = []
    missing_total = 0.0
    groups = set(farmer.modifiers) | set(cand.modifiers)
    for group in sorted(groups):
        spec = lexicon.modifier_groups.get(group)
        if spec is None:
            continue
        fv = farmer.modifiers.get(group, set())
        cv = cand.modifiers.get(group, set())
        if fv and cv:
            if not (fv & cv):
                out.append(Signal("modifier_conflict", 0.0, 0.0, -cfg.penalties.modifier_conflict,
                                  f"{group}: {'/'.join(sorted(fv))} vs {'/'.join(sorted(cv))}", hard=spec.conflict_hard))
            continue
        only = fv or cv
        side = "farmer" if fv else "catalogue"
        label = "/".join(sorted(v.replace("_", " ") for v in only))
        if spec.missing_hard:
            penalty = spec.missing_penalty if spec.missing_penalty is not None else cfg.penalties.modifier_conflict
            out.append(Signal("modifier_conflict", 0.0, 0.0, -penalty, f"{group} '{label}' only on {side} side", hard=True))
            continue
        base = spec.missing_penalty if spec.missing_penalty is not None else cfg.penalties.modifier_missing
        penalty = min(base, cfg.penalties.modifier_missing_cap - missing_total)
        if penalty <= 0:
            continue
        missing_total += penalty
        out.append(Signal("modifier_missing", 0.0, 0.0, -penalty, f"{group} '{label}' only on {side} side"))
    return out


@dataclass(frozen=True)
class CategoryVerdict:
    value: float
    blocked: bool
    detail: str


class CategoryRules:
    """Farmer-category -> catalogue-category compatibility, from settings.yaml."""

    def __init__(self, categories_cfg: dict[str, Any]):
        def key(s: Any) -> str:
            return " ".join(str(s or "").lower().split())

        self._key = key
        self.groups: dict[str, str] = {}
        for group, names in (categories_cfg.get("farmer_groups") or {}).items():
            for n in names:
                self.groups[key(n)] = group
        self.rules: dict[str, dict[str, Any]] = {}
        for group, spec in (categories_cfg.get("compatibility") or {}).items():
            self.rules[group] = {
                "scores": {key(k): float(v) for k, v in (spec.get("scores") or {}).items()},
                "blocked": {key(b) for b in spec.get("blocked_categories", [])},
                "blocked_sub": [key(b) for b in spec.get("blocked_subcategory_keywords", [])],
            }
        self.default_score = float(categories_cfg.get("default_score", 0.3))
        self.unknown_score = float(categories_cfg.get("unknown_farmer_category_score", 0.5))

    def verdict(self, farmer_category: str | None, category: str, subcategory: str) -> CategoryVerdict:
        fkey, ckey, skey = self._key(farmer_category), self._key(category), self._key(subcategory)
        group = self.groups.get(fkey)
        if group is None or group not in self.rules:
            return CategoryVerdict(self.unknown_score, False, f"farmer category '{farmer_category or '-'}' not mapped (neutral)")
        rule = self.rules[group]
        if ckey in rule["blocked"]:
            return CategoryVerdict(0.0, True, f"'{category}' is blocked for {group.replace('_', ' ')}")
        for kw in rule["blocked_sub"]:
            if kw and kw in skey:
                return CategoryVerdict(0.0, True, f"sub-category '{subcategory}' is blocked for {group.replace('_', ' ')}")
        score = rule["scores"].get(ckey, self.default_score)
        return CategoryVerdict(score, False, f"{farmer_category} → {category} ({score:g})")


def category_signal(verdict: CategoryVerdict, cfg: MatchingConfig) -> Signal:
    w = cfg.weights.category
    return Signal("category", verdict.value, w, verdict.value * w, verdict.detail, hard=verdict.blocked)


def variant_fit_signal(conv: StockConversion, cfg: MatchingConfig) -> Signal:
    value = cfg.variant_fit.get(conv.fit, 0.0)
    w = cfg.weights.variant_fit
    return Signal("variant_fit", value, w, value * w, f"{conv.fit}: {conv.description}")


def price_signal(new_price: float | None, old_price: float | None, cfg: MatchingConfig) -> Signal:
    """Plausibility of the new sale price against the variant's current price (log-ratio)."""
    w = cfg.weights.price
    if not new_price or not old_price or new_price <= 0 or old_price <= 0:
        v = cfg.price_missing_score
        return Signal("price", v, w, v * w, "price missing (neutral)")
    dev = abs(math.log(new_price / old_price))
    lo, hi = math.log(cfg.price_full_credit_ratio), math.log(cfg.price_zero_credit_ratio)
    value = 1.0 if dev <= lo else max(0.0, 1.0 - (dev - lo) / (hi - lo))
    change = (new_price / old_price - 1.0) * 100
    return Signal("price", value, w, value * w, f"{old_price:g} → {new_price:g} ({change:+.0f}%)")
