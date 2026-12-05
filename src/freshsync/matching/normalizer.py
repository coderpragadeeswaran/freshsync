"""Text normalisation for product names.

Pipeline: NFKC + lower-case -> remove noise patterns/phrases (config) -> split into
name *forms* (main name, slash alternatives, bracketed aliases) -> strip punctuation ->
drop noise words, places and stop-words -> singularise.

The normaliser is purely textual. Domain knowledge (synonyms, head nouns, modifiers)
is applied afterwards by :mod:`freshsync.matching.lexicon`.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

_PAREN = re.compile(r"\(([^()]*)\)")
_SPACES = re.compile(r"\s+")
_DASHES = str.maketrans({"–": "-", "—": "-", "‐": "-", "−": "-"})
_NUMERIC = re.compile(r"^\d+(?:\.\d+)?$")


@dataclass(frozen=True)
class RawForm:
    """One textual form of a name before lexicon processing."""

    text: str   # normalised, space-separated tokens
    kind: str   # "primary" | "alt" (slash alternative) | "alias" (bracketed)


def nfkc_lower(text: Any) -> str:
    """Unicode NFKC normalisation, lower-casing, dash unification and whitespace collapse."""
    if text is None:
        return ""
    t = unicodedata.normalize("NFKC", str(text)).translate(_DASHES).lower()
    return _SPACES.sub(" ", t).strip()


def strip_punctuation(text: str) -> str:
    """Replace every Unicode punctuation/symbol character with a space.

    Uses Unicode categories rather than ``\\w`` so Devanagari vowel signs survive.
    """
    out = [" " if unicodedata.category(ch)[0] in ("P", "S") else ch for ch in text]
    return _SPACES.sub(" ", "".join(out)).strip()


class Normalizer:
    """Configurable product-name normaliser (see ``noise`` in lexicon.yaml)."""

    def __init__(self, noise_cfg: dict[str, Any]):
        self._patterns = [re.compile(p, re.IGNORECASE) for p in noise_cfg.get("patterns", [])]
        phrases = sorted((nfkc_lower(p) for p in noise_cfg.get("phrases", [])), key=len, reverse=True)
        self._phrases = [re.compile(r"(?<!\w)" + re.escape(p) + r"(?!\w)") for p in phrases if p]
        self._drop_words = {nfkc_lower(w) for key in ("words", "places", "stopwords") for w in noise_cfg.get(key, [])}
        self._singular_exceptions = {nfkc_lower(w) for w in noise_cfg.get("singular_exceptions", [])}
        self._cache: dict[str, tuple[RawForm, ...]] = {}

    # -- public API -------------------------------------------------------
    def clean(self, text: Any) -> str:
        """Lower-case and remove configured noise, keeping brackets and slashes."""
        t = nfkc_lower(text)
        for pattern in self._patterns:
            t = pattern.sub(" ", t)
        for phrase in self._phrases:
            t = phrase.sub(" ", t)
        return _SPACES.sub(" ", t).strip()

    def tokens(self, text: str) -> list[str]:
        """Tokenise an already cleaned fragment: punctuation, noise words, numbers removed; singularised."""
        out: list[str] = []
        for tok in strip_punctuation(text).split():
            if tok in self._drop_words or _NUMERIC.match(tok):
                continue
            tok = self.singularize(tok)
            if tok in self._drop_words:
                continue
            out.append(tok)
        return out

    def normalize(self, text: Any) -> str:
        """Full normalisation of a whole name into one space-separated string (brackets flattened)."""
        return " ".join(self.tokens(self.clean(text)))

    def forms(self, text: Any) -> tuple[RawForm, ...]:
        """Split a name into its forms.

        ``"Palak / Spinach - Natural"`` -> primary ``"palak spinach"``, alts ``"palak"``, ``"spinach"``.
        ``"Rose Apple/Panneer"`` -> primary ``"rose apple panneer"``, alts ``"rose apple"``, ``"panneer"``.
        ``"Raw Banana (For Curry)"`` -> primary ``"raw banana"``, alias ``"curry"``.
        """
        key = str(text)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        cleaned = self.clean(text)
        aliases = _PAREN.findall(cleaned)
        main = _PAREN.sub(" ", cleaned).replace("(", " ").replace(")", " ")

        result: list[RawForm] = []
        seen: set[str] = set()

        def add(fragment: str, kind: str) -> None:
            norm = " ".join(self.tokens(fragment))
            if norm and norm not in seen:
                seen.add(norm)
                result.append(RawForm(norm, kind))

        add(main.replace("/", " "), "primary")
        if "/" in main:
            for part in main.split("/"):
                add(part, "alt")
        for alias in aliases:
            for part in alias.split("/"):
                add(part, "alias")
        if not result:  # name was pure noise: fall back to the flattened text
            fallback = " ".join(strip_punctuation(nfkc_lower(text)).split())
            if fallback:
                result.append(RawForm(fallback, "primary"))
        forms = tuple(result)
        self._cache[key] = forms
        return forms

    def singularize(self, token: str) -> str:
        """Conservative English singularisation (bananas -> banana, leaves -> leaf, mangoes -> mango)."""
        return _singularize(token, frozenset(self._singular_exceptions))


@lru_cache(maxsize=8192)
def _singularize(token: str, exceptions: frozenset[str]) -> str:
    if token in exceptions or len(token) <= 3 or not token.isascii() or not token.isalpha():
        return token
    if token.endswith("ies") and len(token) > 4:
        return token[:-3] + "y"
    if token.endswith("aves"):
        return token[:-3] + "f"
    if token.endswith("oes"):
        return token[:-2]
    if token.endswith(("ches", "shes", "sses", "xes")):
        return token[:-2]
    if token.endswith("s") and not token.endswith(("ss", "us", "is")):
        return token[:-1]
    return token
