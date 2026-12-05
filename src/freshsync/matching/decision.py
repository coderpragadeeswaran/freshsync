"""Decision bands: AUTO / REVIEW / UNMATCHED, with the reasons that led there."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..config import Thresholds
from ..models import Decision
from .resolver import RowMatch
from .scorer import Candidate


@dataclass
class RowDecision:
    match: RowMatch
    decision: Decision
    chosen: Candidate | None           # the SKU this row maps to (AUTO) or the leading suggestion (REVIEW)
    reasons: list[str] = field(default_factory=list)  # why it is not AUTO
    flags: list[str] = field(default_factory=list)    # informational flags shown even for AUTO

    @property
    def farmer(self):  # noqa: ANN201 - convenience accessor
        return self.match.farmer

    @property
    def confidence(self) -> float:
        return self.chosen.score if self.chosen else (self.match.nearest.raw_score if self.match.nearest else 0.0)


def _rejection(match: RowMatch, review: float) -> str:
    nearest = match.nearest
    if nearest is None:
        return "catalogue is empty"
    label = f"nearest candidate '{nearest.label}' ({nearest.sku.item_code})"
    if nearest.blocked:
        return f"{label} scored {nearest.raw_score:.1f} but was rejected: {nearest.block_reason}"
    why = nearest.hard_conflicts[:2]
    weakest = sorted((s for s in nearest.signals if s.weight), key=lambda s: s.value)[:2]
    why += [f"weak {s.name} ({s.detail})" for s in weakest if s.value < 0.6]
    tail = "; ".join(why) if why else "overall evidence too weak"
    return f"{label} scored {nearest.raw_score:.1f} < review threshold {review:g}: {tail}"


def decide(match: RowMatch, assigned: Candidate | None, displaced: str | None,
           thresholds: Thresholds, allow_estimated_auto: bool) -> RowDecision:
    """Apply the decision bands to one farmer row after global assignment."""
    farmer = match.farmer
    top = match.top
    flags = [i.message for i in farmer.issues if not i.blocking and i.severity.value != "INFO"]
    flags.extend(match.notes)

    if top is None or top.score < thresholds.review:
        return RowDecision(match, Decision.UNMATCHED, None, [_rejection(match, thresholds.review)], flags)

    chosen = assigned or top
    reasons: list[str] = []
    if displaced or assigned is None or assigned.sku.row != top.sku.row:
        reasons.append(displaced or f"SKU {top.sku.item_code} was assigned to another farmer row")
    if not chosen.learned:
        if chosen.score < thresholds.auto:
            reasons.append(f"score {chosen.score:.1f} below auto threshold {thresholds.auto:g}")
        margin = match.margin
        if margin is not None and margin < thresholds.min_margin and match.runner_up is not None:
            reasons.append(f"margin {margin:.1f} over 2nd-best parent '{match.runner_up.parent.name}' "
                           f"is below {thresholds.min_margin:g}")
        reasons.extend(f"hard conflict: {c}" for c in chosen.hard_conflicts)

    conv = chosen.conversion
    learned_proportional = chosen.learned and chosen.allow_proportional and conv.suggested_packs is not None
    if not conv.applicable and not learned_proportional:
        suggestion = f" (suggestion: {conv.description})" if conv.suggested_packs is not None else f" ({conv.description})"
        reasons.append(f"no variant matches the pack size{suggestion}")
    if conv.estimated:
        flags.append(conv.description)
        if not allow_estimated_auto:
            reasons.append("estimated conversions require review (allow_estimated_auto: false)")
    if conv.cross_check and not any(i.code == "COUNT_MISMATCH" for i in farmer.issues):
        reasons.append(f"quantity cross-check failed: {conv.cross_check}")
    if conv.fractional and conv.stock_delta is not None:
        reasons.append(f"pack count {conv.stock_delta:g} is not a whole number")
    if chosen.sku.duplicate_item_code:
        reasons.append(f"item_code {chosen.sku.item_code} is duplicated in the catalogue (ambiguous SKU, never auto-updated)")
    reasons.extend(farmer.blocking_reasons)

    decision = Decision.REVIEW if reasons else Decision.AUTO
    return RowDecision(match, decision, chosen, reasons, flags)
