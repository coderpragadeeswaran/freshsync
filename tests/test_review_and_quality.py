"""Learning loop (apply-review), the edge-case sample and data-quality handling."""
from __future__ import annotations

import pytest
from conftest import EDGE, FARMER, PRODUCTS
from openpyxl import load_workbook

from freshsync.matching.learning import LearnedAliasStore
from freshsync.models import Decision
from freshsync.pipeline import ReviewerChoice, analyze, execute
from freshsync.review import apply_review


def _approve(report, product, choice="Approve candidate 1", item_code=None):
    wb = load_workbook(report)
    ws = wb["Review Queue"]
    h = {c.value: c.column for c in ws[1]}
    for r in range(2, ws.max_row + 1):
        if ws.cell(r, h["Farmer product"]).value == product:
            ws.cell(r, h["Reviewer decision"]).value = choice
            ws.cell(r, h["Reviewer item_code"]).value = item_code
    wb.save(report)


def test_apply_review_applies_and_learns(settings, tmp_path):
    state, out = tmp_path / "state", tmp_path / "out"
    res = execute(analyze(PRODUCTS, FARMER, settings, state_dir=state), out, state_dir=state)
    _approve(res.report_path, "Rose Apple")
    review = apply_review(res.report_path, settings, state_dir=state)
    assert review.integrity.ok
    applied = {c.field: c for c in review.changes if c.status == "applied"}
    assert (applied["price"].new, applied["mrp"].new, applied["stock"].new) == (90, 100, 4)
    assert review.learned_saved == ["Rose Apple → 22000"]
    assert "Reviewer Actions" in load_workbook(res.report_path).sheetnames

    # next run: the learned alias makes Rose Apple AUTO, with the reason "learned from reviewer"
    store = LearnedAliasStore(settings.learned_aliases_path)
    assert len(store) == 1
    again = analyze(PRODUCTS, FARMER, settings, state_dir=tmp_path / "fresh_state")
    rose = next(r for r in again.results if r.farmer.name == "Rose Apple")
    assert rose.decision == Decision.AUTO and rose.learned
    assert "learned from reviewer" in rose.chosen.reason


def test_apply_review_twice_does_not_double_apply(settings, tmp_path):
    state, out = tmp_path / "state", tmp_path / "out"
    res = execute(analyze(PRODUCTS, FARMER, settings, state_dir=state), out, state_dir=state)
    _approve(res.report_path, "Rose Apple")
    apply_review(res.report_path, settings, state_dir=state)
    second = apply_review(res.report_path, settings, state_dir=state)
    assert not [c for c in second.changes if c.status == "applied"]


def test_ui_style_decisions_with_item_code(settings, tmp_path):
    a = analyze(PRODUCTS, FARMER, settings, state_dir=tmp_path)
    rose = next(r for r in a.results if r.farmer.name == "Rose Apple")
    res = execute(a, tmp_path / "out", state_dir=tmp_path,
                  decisions={rose.farmer.key: ReviewerChoice("item_code", item_code="22001")}, source="ui")
    stock = next(c for c in res.applied if c.item_code == "22001" and c.field == "stock")
    assert stock.new == 12 and res.integrity.ok   # 10 + 2 kg / 1 kg


def test_reviewer_cannot_pick_ambiguous_item_code(settings, tmp_path):
    a = analyze(PRODUCTS, FARMER, settings, state_dir=tmp_path)
    rose = next(r for r in a.results if r.farmer.name == "Rose Apple")
    execute(a, tmp_path / "out", state_dir=tmp_path,
            decisions={rose.farmer.key: ReviewerChoice("item_code", item_code="SUDH1750253007448")})
    assert "duplicated" in rose.status


@pytest.fixture(scope="module")
def edge(shared_settings, tmp_path_factory):
    tmp = tmp_path_factory.mktemp("edge")
    return {r.farmer.name.strip(): r for r in analyze(PRODUCTS, EDGE, shared_settings, state_dir=tmp).results}


def test_edge_typo_synonym_and_units_aggregate(edge):
    r = edge["Shimla Mirch Yellow"]       # merged with "Yelow Capsicm" (2 kg + 1000 gm)
    assert r.decision == Decision.AUTO and r.chosen.item_code == "22014"
    assert r.chosen.stock_delta == 12 and r.chosen.new_price == 56
    assert any(i.code == "DUPLICATE_FARMER_ROW" for i in r.farmer.issues)


@pytest.mark.parametrize("name,decision,code", [
    ("Capsicum Yellow", Decision.AUTO, "22015"),
    ("Spinach Palak", Decision.AUTO, "22004"),
    ("Shimla Mirch Red", Decision.AUTO, "22012"),
    ("Raw Banana", Decision.AUTO, "22020"),
    ("Papaya", Decision.AUTO, "22016"),
    ("Broccoli", Decision.AUTO, "22011"),
    ("Bottle Gourd (Lauki)", Decision.AUTO, "22002"),
    ("Capsicum", Decision.REVIEW, None),
    ("Malabar Spinach", Decision.REVIEW, "22022"),
    ("Drumstick", Decision.REVIEW, "11000"),
    ("Ridge Gourd", Decision.REVIEW, "22010"),
    ("Banana", Decision.REVIEW, None),
    ("Beetroot", Decision.UNMATCHED, None),
    ("Dragon Fruit", Decision.UNMATCHED, None),
])
def test_edge_decisions(edge, name, decision, code):
    r = edge[name]
    assert r.decision == decision, r.reasons
    if code:
        assert r.chosen.item_code == code


def test_edge_issue_reporting(edge):
    codes = {i.code for r in edge.values() for i in r.farmer.issues}
    assert {"NEGATIVE_VALUE", "MRP_BELOW_PRICE", "MISSING_MRP", "COERCED", "OVER_DELIVERY",
            "COUNT_MISMATCH", "DUPLICATE_FARMER_ROW", "WHITESPACE"} <= codes
    assert edge["Papaya"].chosen.new_mrp is None          # missing MRP -> old MRP kept
    assert edge["Broccoli"].chosen.new_price == 70        # "₹ 70" parsed
