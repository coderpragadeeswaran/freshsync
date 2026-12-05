"""Global one-to-one assignment of farmer rows to SKUs (Hungarian algorithm).

Two farmer rows must never update the same SKU. Each row offers its eligible SKU
candidates; ``scipy.optimize.linear_sum_assignment`` maximises the total score. A row
that loses its preferred SKU is *displaced* and always goes to review.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import linear_sum_assignment

from .resolver import RowMatch
from .scorer import Candidate

_NO_EDGE = 1e6
_PRIORITY = 100.0  # bonus on a confident row's own best SKU (see assign_one_to_one)


@dataclass
class SkuConflict:
    sku_row: int
    item_code: str
    product: str
    contenders: list[tuple[str, str, float]]   # (farmer key, farmer name, score)
    winner: str | None

    def describe(self) -> str:
        who = ", ".join(f"{k} '{n}' ({s:.1f})" for k, n, s in self.contenders)
        return f"SKU {self.item_code} ({self.product}) wanted by {who}; assigned to {self.winner or 'nobody'}"


@dataclass
class Assignment:
    chosen: dict[str, Candidate | None] = field(default_factory=dict)
    displaced: dict[str, str] = field(default_factory=dict)
    conflicts: list[SkuConflict] = field(default_factory=list)


def _confident(m: RowMatch, auto: float, min_margin: float) -> bool:
    top = m.top
    if top is None:
        return False
    if top.learned:
        return True
    return top.score >= auto and (m.margin is None or m.margin >= min_margin) and not top.hard_conflicts


def assign_one_to_one(matches: list[RowMatch], min_score: float, top_k: int,
                      auto: float = 101.0, min_margin: float = 0.0) -> Assignment:
    """Assign each farmer row at most one SKU and each SKU at most one farmer row.

    Maximises the total score. A *confident* row (individually AUTO-grade: score >= auto,
    margin >= min_margin, no hard conflict) gets a priority bonus on its own best SKU, so an
    ambiguous row that will go to review anyway can never take a SKU from a confident one.
    """
    result = Assignment()
    options: dict[str, list[Candidate]] = {}
    for m in matches:
        opts = [c for c in m.assignment_options(top_k) if c.score >= min_score]
        options[m.farmer.key] = opts
        result.chosen[m.farmer.key] = None

    keys = [k for k, opts in options.items() if opts]
    skus = sorted({c.sku.row for k in keys for c in options[k]})
    if not keys:
        return result
    col = {row: j for j, row in enumerate(skus)}
    cost = np.full((len(keys), len(skus)), _NO_EDGE)
    best_cand: dict[tuple[int, int], Candidate] = {}
    by_key = {m.farmer.key: m for m in matches}
    for i, k in enumerate(keys):
        m = by_key[k]
        priority_row = m.top.sku.row if m.top is not None and _confident(m, auto, min_margin) else None
        for c in options[k]:
            j = col[c.sku.row]
            value = c.score + (_PRIORITY if c.sku.row == priority_row else 0.0)
            if -value < cost[i, j]:
                cost[i, j] = -value
                best_cand[(i, j)] = c
    rows, cols = linear_sum_assignment(cost)
    for i, j in zip(rows, cols):
        if cost[i, j] < _NO_EDGE / 2:
            result.chosen[keys[i]] = best_cand[(i, j)]

    # conflicts: several rows whose individually-best SKU is the same
    names = {m.farmer.key: m.farmer.name for m in matches}
    wanted: dict[int, list[tuple[str, Candidate]]] = defaultdict(list)
    for m in matches:
        top = m.top
        if top is not None and top.score >= min_score:
            wanted[top.sku.row].append((m.farmer.key, top))
    for sku_row, claims in wanted.items():
        if len(claims) < 2:
            continue
        winner = next((k for k, _ in claims if (c := result.chosen.get(k)) and c.sku.row == sku_row), None)
        sample = claims[0][1]
        result.conflicts.append(SkuConflict(
            sku_row=sku_row, item_code=sample.sku.item_code, product=sample.label,
            contenders=[(k, names[k], c.score) for k, c in claims], winner=winner))
        for k, c in claims:
            if k != winner:
                alt = result.chosen.get(k)
                alt_txt = f"; alternative offered: {alt.label}" if alt else ""
                result.displaced[k] = (f"SKU {c.sku.item_code} ({c.label}) is also claimed by farmer row "
                                       f"{winner or 'another row'} with a better global fit{alt_txt}")
    return result
