"""Shared fixtures. Every test works on a private copy of config/ and its own state dir."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from freshsync.catalogue import Catalogue
from freshsync.config import DEFAULT_CONFIG_DIR, PROJECT_ROOT, Settings, load_settings
from freshsync.matching import MatchEngine, build_text_tools
from freshsync.matching.hindi import QuantityParser
from freshsync.matching.learning import LearnedAliasStore
from freshsync.models import CatalogueRow, FarmerRow
from freshsync.units import UnitRegistry

DATA = PROJECT_ROOT / "data"
PRODUCTS = DATA / "input" / "Product Details XL.xls"
FARMER = DATA / "input" / "Farmer Extract XL.xls"
EDGE = DATA / "samples" / "farmer_edge_cases.xlsx"


def _fresh_config(dst: Path) -> Path:
    shutil.copytree(DEFAULT_CONFIG_DIR, dst)
    (dst / "learned_aliases.yaml").write_text("aliases: {}\n", encoding="utf-8")
    return dst


@pytest.fixture()
def config_dir(tmp_path: Path) -> Path:
    return _fresh_config(tmp_path / "config")


@pytest.fixture()
def settings(config_dir: Path) -> Settings:
    return load_settings(config_dir)


@pytest.fixture(scope="session")
def shared_settings(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    return load_settings(_fresh_config(tmp_path_factory.mktemp("cfg") / "config"))


@pytest.fixture(scope="session")
def tools(shared_settings: Settings):
    normalizer, lexicon, analyzer = build_text_tools(shared_settings)
    units = UnitRegistry(shared_settings.units)
    return {"normalizer": normalizer, "lexicon": lexicon, "analyzer": analyzer, "units": units,
            "qparser": QuantityParser(shared_settings.lexicon, units)}


# ---------------------------------------------------------------------------
# Synthetic catalogue helpers
# ---------------------------------------------------------------------------
def sku(row: int, parent: str, qty: float, unit: str, price: float, *, code: str | None = None,
        category: str = "Veggies & Fruits", sub: str = "Vegetables", child: str = "", stock: float = 10,
        units: UnitRegistry | None = None, qparser: QuantityParser | None = None) -> CatalogueRow:
    base, dim = units.to_base(qty, unit) if units else (None, None)
    info = units.resolve(unit) if units else None
    r = CatalogueRow(row=row, product_id=f"P{row}", parent_name=parent, child_name=child, item_code=code or f"C{row}",
                     price=price, mrp=price, stock=stock, quantity=qty, unit_raw=unit,
                     unit=info.canonical if info else None, size_base=base, dimension=dim, category=category,
                     subcategory=sub, brand="Brand", status="Enabled", type="child_product")
    if qparser is not None:
        from freshsync.readers import _weight_range
        r.weight_range = _weight_range(child, qparser, units)
    return r


def farmer(name: str, unit: str, delivered: float, pack: float, sale: float, mrp: float | None = None,
           category: str = "Vegetables", key: str = "F2", count: float | None = None) -> FarmerRow:
    return FarmerRow(key=key, rows=[int(key[1:]) if key[1:].isdigit() else 2], name=name, category=category,
                     ordered=delivered, delivered=delivered, unit_raw=unit, unit=None, cost_price=None,
                     pack_size=pack, pack_count=count if count is not None else delivered / pack,
                     sale_price=sale, mrp=mrp if mrp is not None else sale)


@pytest.fixture()
def make_engine(shared_settings: Settings, tools):
    """Build a MatchEngine over a synthetic catalogue: make_engine(rows, learned=None)."""
    def build(rows: list[CatalogueRow], learned: LearnedAliasStore | None = None) -> MatchEngine:
        return MatchEngine(shared_settings, Catalogue.build(rows), learned)
    return build
