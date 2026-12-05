"""Quantity parser for variant names, Hindi first.

Understands the way the catalogue names its size variants::

    "आधा किलो"            -> 0.5 kg
    "ढाई सौ ग्राम"         -> 250 g
    "सवा लीटर"            -> 1.25 l
    "पौने दो किलो"         -> 1.75 kg
    "साढ़े सात सौ ग्राम"     -> 750 g
    "दो सौ पचास ग्राम"      -> 250 g
    "एक"                 -> 1 (no unit)
    "950 - 1050 gm"      -> range 950..1050 g
    "Twofifty Gm"        -> 250 g

All words come from ``quantity_words`` in lexicon.yaml. The parsed value is used to
cross-check ``child_product_name`` against the ``quantity`` + ``unit`` columns, and
weight ranges are used for piece <-> kg stock estimates.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from ..units import UnitRegistry
from .normalizer import nfkc_lower, strip_punctuation

_RANGE = re.compile(
    r"(\d+(?:\.\d+)?)\s*([a-z\u0900-\u097f]+)?\s*(?:-|to)\s*(\d+(?:\.\d+)?)\s*([a-z\u0900-\u097f]+)?", re.IGNORECASE
)
_MONEY = re.compile(r"(?:rs\.?|₹)\s*\d+(?:\.\d+)?|\d+(?:\.\d+)?\s*(?:rs\.?|₹)", re.IGNORECASE)
_NUMBER = re.compile(r"^\d+(?:\.\d+)?$")


@dataclass(frozen=True)
class ParsedQuantity:
    """Result of parsing a variant name."""

    value: float | None          # single value in ``unit`` (None for ranges)
    unit: str | None             # canonical unit or None when the name has none
    low: float | None = None     # range bounds in ``unit``
    high: float | None = None
    method: str = "words"        # words (number words used) | digits | range

    @property
    def is_range(self) -> bool:
        return self.low is not None and self.high is not None

    def describe(self) -> str:
        unit = f" {self.unit}" if self.unit else ""
        if self.is_range:
            return f"{self.low:g}-{self.high:g}{unit}"
        return f"{self.value:g}{unit}" if self.value is not None else "?"


def _nfkc_keys(mapping: dict[Any, Any] | None) -> dict[str, Any]:
    return {unicodedata.normalize("NFKC", str(k)).lower(): v for k, v in (mapping or {}).items()}


class QuantityParser:
    """Parses Hindi / English quantity phrases using the lexicon's ``quantity_words``."""

    def __init__(self, lexicon_cfg: dict[str, Any], units: UnitRegistry):
        words = lexicon_cfg.get("quantity_words", {}) or {}
        self.numbers: dict[str, float] = {k: float(v) for k, v in _nfkc_keys(words.get("numbers")).items()}
        self.adjusters: dict[str, float] = {k: float(v) for k, v in _nfkc_keys(words.get("adjusters")).items()}
        self.multipliers: dict[str, float] = {k: float(v) for k, v in _nfkc_keys(words.get("multipliers")).items()}
        self.unit_words: dict[str, str] = {k: str(v) for k, v in _nfkc_keys(words.get("units")).items()}
        self.units = units

    def _unit(self, token: str | None) -> str | None:
        if not token:
            return None
        token = token.lower()
        if token in self.unit_words:
            return self.unit_words[token]
        info = self.units.resolve(token)
        return info.canonical if info and info.embedded_size == 1 else None

    def parse(self, text: Any) -> ParsedQuantity | None:
        """Parse *text*; returns ``None`` when it holds no quantity."""
        if text is None:
            return None
        t = _MONEY.sub(" ", nfkc_lower(text))
        if not t:
            return None
        m = _RANGE.search(t)
        if m:
            low, high = float(m.group(1)), float(m.group(3))
            if low < high:  # "450-550 gm", "700gm to 900gm"
                return ParsedQuantity(None, self._unit(m.group(4) or m.group(2)), low, high, "range")
        return self._parse_words(_tokens(t))

    def _parse_words(self, tokens: list[str]) -> ParsedQuantity | None:
        """Accumulate one quantity phrase; it ends at the first non-number word (the unit, if any).

        The phrase also ends when the script changes, so a bilingual name such as
        "ढाई सौ - Two Fifty" is read once (250), not twice (302).
        """
        total = 0.0
        current: float | None = None
        adjust = 0.0
        started = False
        words = False
        script: str | None = None
        unit: str | None = None
        for tok in tokens:
            tok_script = _script(tok)
            if started and script and tok_script and tok_script != script:
                break
            if tok in self.adjusters:
                adjust += self.adjusters[tok]
                started = words = True
            elif tok in self.numbers or _NUMBER.match(tok):
                n = self.numbers.get(tok)
                words = words or n is not None
                n = float(tok) if n is None else n
                current = (current or 0.0) + n + adjust
                adjust = 0.0
                started = True
            elif tok in self.multipliers:
                base = current if current is not None else 1.0 + adjust
                total += base * self.multipliers[tok]
                current, adjust, started, words = None, 0.0, True, True
            elif started:
                unit = self._unit(tok)
                break
            else:
                continue
            script = script or tok_script
        if not started:
            return None
        if current is None and adjust:
            current = 1.0 + adjust
        value = total + (current or 0.0)
        return ParsedQuantity(value, unit, method="words" if words else "digits") if value > 0 else None

    # -- cross-check -------------------------------------------------------
    def cross_check(self, child_name: Any, quantity: float | None, unit_raw: Any, tolerance: float, range_tolerance: float) -> str | None:
        """Return a message when *child_name* contradicts ``quantity`` + ``unit``, else ``None``."""
        parsed = self.parse(child_name)
        if parsed is None or quantity is None:
            return None
        cat_base, cat_dim = self.units.to_base(quantity, unit_raw)
        if cat_base is None:
            return None
        label = f"{quantity:g} {unit_raw}"
        if parsed.is_range:
            if parsed.unit is None:
                return None
            low, rdim = self.units.to_base(parsed.low, parsed.unit)
            high, _ = self.units.to_base(parsed.high, parsed.unit)
            if rdim != cat_dim or low is None or high is None:
                return None  # e.g. a weight range on a Piece: per-piece weight, used for estimates
            if not (low * (1 - range_tolerance) <= cat_base <= high * (1 + range_tolerance)):
                return f"name says {parsed.describe()} but quantity/unit is {label}"
            return None
        assert parsed.value is not None
        if parsed.unit is None:
            if parsed.method == "digits":
                return None  # "3 ft tall", "Each 5 Millets": a bare number is not a size claim
            if _close(parsed.value, quantity, tolerance) or _close(parsed.value, cat_base, tolerance):
                return None
            return f"name says {parsed.value:g} but quantity/unit is {label}"
        p_base, p_dim = self.units.to_base(parsed.value, parsed.unit)
        if p_base is None or p_dim is None:
            return None
        if p_dim != cat_dim:
            if UnitRegistry.is_count(cat_dim) or UnitRegistry.is_count(p_dim):
                return None  # "एक किलो" on a 1 Piece listing is a description, not a contradiction
            return f"name says {parsed.describe()} ({p_dim}) but unit is {unit_raw} ({cat_dim})"
        if not _close(p_base, cat_base, tolerance):
            return f"name says {parsed.describe()} but quantity/unit is {label}"
        return None


_DECIMAL = re.compile(r"(?<=\d)\.(?=\d)")
_MASK = "\ue000"  # private-use char: survives punctuation stripping, restored to "." afterwards
_GLUED = re.compile(r"^(\d+(?:\ue000\d+)?)(\D.*)$")
_DEVANAGARI = ("\u0900", "\u097f")


def _tokens(text: str) -> list[str]:
    """Split on punctuation but keep decimals ("1.25") and split glued units ("250gm" -> "250", "gm")."""
    masked = _DECIMAL.sub(_MASK, text)
    out: list[str] = []
    for tok in strip_punctuation(masked).split():
        m = _GLUED.match(tok)
        parts = [m.group(1), m.group(2)] if m else [tok]
        out.extend(part.replace(_MASK, ".") for part in parts)
    return out


def _script(token: str) -> str | None:
    """'deva' for Devanagari words, 'latin' for Latin words, None for digits (script-neutral)."""
    if any(_DEVANAGARI[0] <= ch <= _DEVANAGARI[1] for ch in token):
        return "deva"
    if any(ch.isalpha() for ch in token):
        return "latin"
    return None


def _close(a: float, b: float, tolerance: float) -> bool:
    return abs(a - b) <= tolerance * max(abs(a), abs(b), 1e-9)
