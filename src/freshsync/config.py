"""Configuration loading.

All tunable behaviour (weights, thresholds, column names, category rules, lexicon)
lives in YAML files under ``config/``. This module turns them into small typed
objects so the rest of the code never indexes raw dictionaries.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .errors import ConfigError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_DIR = PROJECT_ROOT / "config"
DEFAULT_STATE_DIR = PROJECT_ROOT / "state"


@dataclass(frozen=True)
class Weights:
    """Points (out of 100) awarded to each matching signal."""

    lexical: float
    head_noun: float
    category: float
    variant_fit: float
    price: float

    @property
    def total(self) -> float:
        return self.lexical + self.head_noun + self.category + self.variant_fit + self.price


@dataclass(frozen=True)
class Thresholds:
    """Decision bands."""

    auto: float
    review: float
    min_margin: float


@dataclass(frozen=True)
class Penalties:
    head_mismatch: float
    modifier_conflict: float
    modifier_missing: float
    modifier_missing_cap: float


@dataclass(frozen=True)
class MatchingConfig:
    weights: Weights
    thresholds: Thresholds
    penalties: Penalties
    token_set_weight: float
    wratio_weight: float
    alias_form_factor: float
    variant_fit: dict[str, float]
    price_full_credit_ratio: float
    price_zero_credit_ratio: float
    price_missing_score: float
    allow_estimated_auto: bool
    top_k: int
    size_tolerance: float
    range_tolerance: float
    fuzzy_cutoff: float
    fuzzy_min_len: int


@dataclass(frozen=True)
class QualityConfig:
    placeholder_stock_threshold: float
    hindi_tolerance: float
    range_inconsistency_tolerance: float
    collapse_over: int
    count_of_pack_tolerance: float


@dataclass(frozen=True)
class FieldSpec:
    """One logical column: the header aliases accepted for it and whether it is required."""

    name: str
    aliases: tuple[str, ...]
    required: bool


@dataclass(frozen=True)
class SheetSpec:
    sheet: str
    header_row: int
    fields: tuple[FieldSpec, ...]


@dataclass
class Settings:
    """Everything the engine needs to know, loaded from ``config/``."""

    config_dir: Path
    engine_name: str
    engine_version: str
    io: dict[str, str]
    products_sheet: SheetSpec
    farmer_sheet: SheetSpec
    matching: MatchingConfig
    categories: dict[str, Any]
    units: dict[str, Any]
    quality: QualityConfig
    lexicon: dict[str, Any]
    raw: dict[str, Any] = field(repr=False, default_factory=dict)

    @property
    def learned_aliases_path(self) -> Path:
        return self.config_dir / "learned_aliases.yaml"


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ConfigError(f"Configuration file not found: {path}")
    try:
        with path.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
    except yaml.YAMLError as exc:  # pragma: no cover - defensive
        raise ConfigError(f"Invalid YAML in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a mapping at the top level")
    return data


def _sheet_spec(raw: dict[str, Any], key: str) -> SheetSpec:
    try:
        section = raw["columns"][key]
        fields = tuple(
            FieldSpec(name=name, aliases=tuple(str(a) for a in spec["aliases"]), required=bool(spec.get("required", False)))
            for name, spec in section["fields"].items()
        )
        return SheetSpec(sheet=str(section["sheet"]), header_row=int(section.get("header_row", 1)), fields=fields)
    except (KeyError, TypeError) as exc:
        raise ConfigError(f"settings.yaml: invalid columns.{key} section ({exc})") from exc


def _matching(raw: dict[str, Any]) -> MatchingConfig:
    m = raw["matching"]
    return MatchingConfig(
        weights=Weights(**{k: float(v) for k, v in m["weights"].items()}),
        thresholds=Thresholds(
            auto=float(m["thresholds"]["auto"]),
            review=float(m["thresholds"]["review"]),
            min_margin=float(m["thresholds"]["min_margin"]),
        ),
        penalties=Penalties(**{k: float(v) for k, v in m["penalties"].items()}),
        token_set_weight=float(m["lexical"]["token_set_weight"]),
        wratio_weight=float(m["lexical"]["wratio_weight"]),
        alias_form_factor=float(m["lexical"]["alias_form_factor"]),
        variant_fit={k: float(v) for k, v in m["variant_fit"].items()},
        price_full_credit_ratio=float(m["price"]["full_credit_ratio"]),
        price_zero_credit_ratio=float(m["price"]["zero_credit_ratio"]),
        price_missing_score=float(m["price"]["missing_score"]),
        allow_estimated_auto=bool(m.get("allow_estimated_auto", True)),
        top_k=int(m.get("top_k_candidates", 5)),
        size_tolerance=float(m.get("size_tolerance", 0.01)),
        range_tolerance=float(m.get("range_tolerance", 0.05)),
        fuzzy_cutoff=float(m.get("fuzzy_correction_cutoff", 85)),
        fuzzy_min_len=int(m.get("fuzzy_correction_min_len", 5)),
    )


def _quality(raw: dict[str, Any]) -> QualityConfig:
    q = raw.get("quality", {})
    return QualityConfig(
        placeholder_stock_threshold=float(q.get("placeholder_stock_threshold", 9_000_000)),
        hindi_tolerance=float(q.get("hindi_tolerance", 0.02)),
        range_inconsistency_tolerance=float(q.get("range_inconsistency_tolerance", 0.10)),
        collapse_over=int(q.get("collapse_catalogue_issues_over", 10)),
        count_of_pack_tolerance=float(q.get("count_of_pack_tolerance", 0.01)),
    )


def load_settings(config_dir: Path | str | None = None) -> Settings:
    """Load ``settings.yaml`` and ``lexicon.yaml`` from *config_dir* (default: ``<project>/config``)."""
    cdir = Path(config_dir) if config_dir else DEFAULT_CONFIG_DIR
    raw = _read_yaml(cdir / "settings.yaml")
    lexicon = _read_yaml(cdir / "lexicon.yaml")
    try:
        matching = _matching(raw)
    except (KeyError, TypeError, ValueError) as exc:
        raise ConfigError(f"settings.yaml: invalid matching section ({exc})") from exc
    if abs(matching.weights.total - 100.0) > 1e-6:
        raise ConfigError(f"settings.yaml: matching.weights must sum to 100 (got {matching.weights.total})")
    engine = raw.get("engine", {})
    return Settings(
        config_dir=cdir,
        engine_name=str(engine.get("name", "FreshSync")),
        engine_version=str(engine.get("version", "0")),
        io={k: str(v) for k, v in raw.get("io", {}).items()},
        products_sheet=_sheet_spec(raw, "products"),
        farmer_sheet=_sheet_spec(raw, "farmer"),
        matching=matching,
        categories=raw.get("categories", {}),
        units=raw.get("units", {}),
        quality=_quality(raw),
        lexicon=lexicon,
        raw=raw,
    )
