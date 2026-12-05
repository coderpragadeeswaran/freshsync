"""End-to-end acceptance on the real input files (the expected results of the assignment)."""
from __future__ import annotations

import pytest
from conftest import FARMER, PRODUCTS

from freshsync.models import Decision
from freshsync.pipeline import analyze, execute
from freshsync.readers import open_workbook


@pytest.fixture(scope="module")
def run(shared_settings, tmp_path_factory):
    tmp = tmp_path_factory.mktemp("acceptance")
    analysis = analyze(PRODUCTS, FARMER, shared_settings, state_dir=tmp / "state")
    return execute(analysis, tmp / "out", state_dir=tmp / "state")


def _row(run, name):
    return next(r for r in run.analysis.results if r.farmer.name == name)


def _cells(run, item_code):
    """price, mrp_price, stock of *item_code* in the written catalogue."""
    ws = open_workbook(run.output_catalogue)["Products"]
    for r in range(2, ws.max_row + 1):
        if str(ws.cell(r, 4).value) == item_code:
            return ws.cell(r, 5).value, ws.cell(r, 6).value, ws.cell(r, 7).value
    raise AssertionError(item_code)


@pytest.mark.parametrize("name,code,price,mrp,stock", [
    ("Palak", "22004", 29, 30, 1035),
    ("Yellow Capsicum", "22014", 55, 55, 8),
    ("Raw Banana", "22020", 21, 25, 5),
    ("Papaya", "22016", 55, 55, 8),
])
def test_auto_rows(run, name, code, price, mrp, stock):
    r = _row(run, name)
    assert r.decision == Decision.AUTO, r.reasons
    assert r.chosen.item_code == code
    assert _cells(run, code) == (price, mrp, stock)


def test_palak_not_baby_or_malabar(run):
    r = _row(run, "Palak")
    assert "Baby" not in r.chosen.product and "Malbar" not in r.chosen.product


def test_yellow_capsicum_is_250gm_not_red_or_500gm(run):
    r = _row(run, "Yellow Capsicum")
    assert r.chosen.product.startswith("Yellow") and r.chosen.variant.startswith("250 gm")


def test_papaya_flagged_as_estimated(run):
    r = _row(run, "Papaya")
    assert any("estimated conversion" in f for f in r.flags)


def test_rose_apple_review_with_suggestion(run):
    r = _row(run, "Rose Apple")
    assert r.decision == Decision.REVIEW
    assert r.options[0].product.startswith("Rose Apple") and r.options[0].proportional
    assert r.options[0].stock_delta == 4 and r.options[0].new_price == 90


@pytest.mark.parametrize("name", ["Cauliflower, 1 pc", "Lettuce Green", "Mint Leaves", "Beetroot Ooty"])
def test_unmatched(run, name):
    r = _row(run, name)
    assert r.decision == Decision.UNMATCHED and r.nearest is not None and r.rejection


def test_beetroot_not_matched_to_kanji(run):
    r = _row(run, "Beetroot Ooty")
    assert "Kanji" in r.nearest.product and "blocked" in r.rejection


def test_integrity_and_only_allowed_cells_changed(run):
    assert run.integrity.ok, run.integrity.violations
    assert run.integrity.cells_changed == 7  # 4 stock + Yellow price/MRP + Raw Banana price
    assert {c.field for c in run.applied} == {"price", "mrp", "stock"}


def test_duplicate_item_code_reported(run):
    dups = [i for i in run.analysis.issues if i.code == "DUPLICATE_ITEM_CODE"]
    assert {i.row for i in dups} == {616, 617}


def test_report_has_all_sheets(run):
    wb = open_workbook(run.report_path)
    assert wb.sheetnames == ["Summary", "Applied Updates", "Review Queue", "Unmatched Products",
                             "Data Quality Issues", "Match Explanations"]
    assert wb["Review Queue"].data_validations.dataValidation
