"""Idempotency ledger, integrity check, dry run and input validation."""
from __future__ import annotations

import shutil

import pytest
from conftest import FARMER, PRODUCTS

from freshsync.errors import InputFileError
from freshsync.integrity import verify
from freshsync.pipeline import analyze, execute
from freshsync.readers import file_sha256, open_workbook


def _stock_changes(res):
    return {c.item_code: c for c in res.changes if c.field == "stock"}


def test_rerun_same_file_does_not_add_stock_twice(settings, tmp_path):
    state = tmp_path / "state"
    first = execute(analyze(PRODUCTS, FARMER, settings, state_dir=state), tmp_path / "o1", state_dir=state)
    assert all(c.status == "applied" for c in _stock_changes(first).values())
    second = execute(analyze(PRODUCTS, FARMER, settings, state_dir=state), tmp_path / "o2", state_dir=state)
    assert second.analysis.ledger_entry is not None
    assert all(c.status == "skipped" and "already applied" in c.note for c in _stock_changes(second).values())
    forced = execute(analyze(PRODUCTS, FARMER, settings, state_dir=state), tmp_path / "o3", state_dir=state, force=True)
    assert all(c.status == "applied" for c in _stock_changes(forced).values())


def test_dry_run_writes_no_catalogue_and_no_ledger(settings, tmp_path):
    state = tmp_path / "state"
    res = execute(analyze(PRODUCTS, FARMER, settings, state_dir=state), tmp_path / "out", dry_run=True, state_dir=state)
    assert res.integrity.ok and res.output_catalogue is None
    assert not (tmp_path / "out" / "Product Details XL - Updated.xlsx").exists()
    assert not (state / "ledger.json").exists()
    assert (tmp_path / "out" / "Update Report.xlsx").exists()


def test_input_file_is_never_modified(settings, tmp_path):
    before = file_sha256(PRODUCTS)
    execute(analyze(PRODUCTS, FARMER, settings, state_dir=tmp_path), tmp_path / "out", state_dir=tmp_path)
    assert file_sha256(PRODUCTS) == before


def test_integrity_detects_unauthorised_change(tmp_path):
    out = tmp_path / "copy.xlsx"
    wb = open_workbook(PRODUCTS)
    ws = wb["Products"]
    ws["E89"] = 31          # allowed: price of the Palak row
    ws["B10"] = "tampered"  # NOT allowed
    wb.save(out)
    res = verify(PRODUCTS, out, "Products", {(89, 5): 31})
    assert not res.ok and any("B10" in v for v in res.violations)
    # even if a bug "planned" the change, column B is not one of price / mrp_price / stock
    res = verify(PRODUCTS, out, "Products", {(89, 5): 31, (10, 2): "tampered"}, allowed_columns={5, 6, 7})
    assert not res.ok and "outside the allowed columns" in res.violations[0]


def test_integrity_detects_wrong_value_in_allowed_cell(tmp_path):
    out = tmp_path / "copy.xlsx"
    wb = open_workbook(PRODUCTS)
    wb["Products"]["G89"] = 999
    wb.save(out)
    res = verify(PRODUCTS, out, "Products", {(89, 7): 1035})
    assert not res.ok and "expected 1035" in res.violations[0]


def test_clear_errors(settings, tmp_path):
    with pytest.raises(InputFileError, match="not found"):
        analyze(tmp_path / "missing.xlsx", FARMER, settings, state_dir=tmp_path)
    bad_sheet = tmp_path / "bad.xlsx"
    wb = open_workbook(FARMER)
    wb["Product Orders"].title = "Sheet1"
    wb.save(bad_sheet)
    with pytest.raises(InputFileError, match="no sheet 'Product Orders'.*Sheet1"):
        analyze(PRODUCTS, bad_sheet, settings, state_dir=tmp_path)
    bad_cols = tmp_path / "cols.xlsx"
    wb = open_workbook(FARMER)
    wb["Product Orders"]["I1"] = "Selling Rate"
    wb.save(bad_cols)
    with pytest.raises(InputFileError, match="missing required column.*sale_price"):
        analyze(PRODUCTS, bad_cols, settings, state_dir=tmp_path)


def test_renamed_header_can_be_remapped_in_config(config_dir, tmp_path):
    from freshsync.config import load_settings
    renamed = tmp_path / "renamed.xlsx"
    wb = open_workbook(FARMER)
    wb["Product Orders"]["I1"] = "Selling Rate"
    wb.save(renamed)
    cfg = config_dir / "settings.yaml"
    cfg.write_text(cfg.read_text(encoding="utf-8").replace(
        "sale_price:  {aliases: [sale price,", "sale_price:  {aliases: [selling rate, sale price,"), encoding="utf-8")
    a = analyze(PRODUCTS, renamed, load_settings(config_dir), state_dir=tmp_path)
    assert next(r for r in a.results if r.farmer.name == "Palak").chosen.new_price == 29


def test_genuine_legacy_xls_rejected_with_hint(tmp_path):
    fake = tmp_path / "legacy.xls"
    fake.write_bytes(b"\xd0\xcf\x11\xe0" + b"\x00" * 100)
    with pytest.raises(InputFileError, match="legacy binary .xls"):
        open_workbook(fake)


def test_xls_named_xlsx_content_opens(tmp_path):
    copy = tmp_path / "x.xls"
    shutil.copy(PRODUCTS, copy)
    assert open_workbook(copy).sheetnames == ["Products"]
