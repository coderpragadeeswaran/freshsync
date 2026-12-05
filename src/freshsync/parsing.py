"""Lenient numeric parsing for spreadsheet cells ("₹55", "45 kg", "1,200", " 29 ")."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

_NUMBER = re.compile(r"[-+]?\d+(?:\.\d+)?")
_CURRENCY = re.compile(r"(₹|rs\.?|inr)", re.IGNORECASE)


@dataclass(frozen=True)
class ParsedNumber:
    value: float | None
    raw: Any
    coerced: bool          # True when a string had to be cleaned to get the number
    invalid: bool          # True when a non-blank value could not be parsed

    @property
    def missing(self) -> bool:
        return self.value is None


def parse_number(raw: Any) -> ParsedNumber:
    """Parse a cell value into a float.

    * ``None`` / blank strings -> missing
    * numbers -> as is (NaN counts as missing)
    * strings -> currency symbols, thousands separators and trailing units are removed
    """
    if raw is None:
        return ParsedNumber(None, raw, False, False)
    if isinstance(raw, bool):
        return ParsedNumber(None, raw, False, True)
    if isinstance(raw, (int, float)):
        if isinstance(raw, float) and math.isnan(raw):
            return ParsedNumber(None, raw, False, False)
        return ParsedNumber(float(raw), raw, False, False)
    text = str(raw).strip()
    if not text:
        return ParsedNumber(None, raw, False, False)
    cleaned = _CURRENCY.sub("", text).replace(",", "").strip()
    try:
        return ParsedNumber(float(cleaned), raw, cleaned != text, False)
    except ValueError:
        pass
    m = _NUMBER.search(cleaned)
    if m:
        return ParsedNumber(float(m.group(0)), raw, True, False)
    return ParsedNumber(None, raw, False, True)


def as_int_if_whole(value: float | None) -> int | float | None:
    """Return an ``int`` for whole numbers so Excel cells keep their integer look."""
    if value is None:
        return None
    if float(value).is_integer():
        return int(value)
    return round(float(value), 4)
