"""Domain lexicon: synonyms/transliterations, compound nouns, head nouns and modifiers.

Everything is loaded from ``config/lexicon.yaml``; the code holds no product names.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from rapidfuzz import fuzz, process

from .normalizer import Normalizer


@dataclass(frozen=True)
class ModifierGroup:
    name: str
    conflict_hard: bool   # different values on both sides -> hard conflict
    missing_hard: bool    # value on one side only -> hard conflict (else soft penalty)
    missing_penalty: float | None = None  # group-specific soft penalty (None -> settings default)


class Lexicon:
    """Canonicalises normalised token streams and answers head-noun / modifier questions."""

    def __init__(self, lexicon_cfg: dict[str, Any], normalizer: Normalizer, fuzzy_cutoff: float = 85, fuzzy_min_len: int = 5):
        self._norm = normalizer
        self.fuzzy_cutoff = fuzzy_cutoff
        self.fuzzy_min_len = fuzzy_min_len

        # synonyms: variant phrase -> canonical phrase (both normalised)
        self.synonyms: dict[str, str] = {}
        for canonical, variants in (lexicon_cfg.get("synonyms") or {}).items():
            canon = self._n(canonical)
            for variant in variants or []:
                v = self._n(variant)
                if v and v != canon:
                    self.synonyms[v] = canon
        self._synonym_patterns = [
            (re.compile(r"(?<!\S)" + re.escape(v) + r"(?!\S)"), c)
            for v, c in sorted(self.synonyms.items(), key=lambda kv: len(kv[0]), reverse=True)
        ]

        # modifiers (single tokens, or multi-word phrases joined with "_")
        self.modifier_groups: dict[str, ModifierGroup] = {}
        self.modifiers: dict[str, str] = {}  # token -> group
        multiword: list[str] = []
        for group, spec in (lexicon_cfg.get("modifiers") or {}).items():
            self.modifier_groups[group] = ModifierGroup(
                name=group,
                conflict_hard=str(spec.get("conflict", "soft")) == "hard",
                missing_hard=str(spec.get("missing", "soft")) == "hard",
                missing_penalty=float(spec["missing_penalty"]) if "missing_penalty" in spec else None,
            )
            for value in spec.get("values", []):
                v = self._n(value)
                if " " in v:
                    multiword.append(v)
                self.modifiers[v.replace(" ", "_")] = group

        # compounds: multi-word nouns that act as one head noun
        compounds = [self._n(c) for c in lexicon_cfg.get("compounds", []) or []]
        self.compounds = {c.replace(" ", "_") for c in compounds if c}
        joinable = sorted(set(compounds + multiword), key=len, reverse=True)
        self._join_patterns = [
            (re.compile(r"(?<!\S)" + re.escape(p) + r"(?!\S)"), p.replace(" ", "_")) for p in joinable if " " in p
        ]

        self.head_nouns = {self._n(h) for h in lexicon_cfg.get("head_nouns", []) or []} | self.compounds
        noise = lexicon_cfg.get("noise", {}) or {}
        self.generic_nouns = {self._n(g) for g in noise.get("generic_nouns", [])}

        # Typo-correction vocabulary: canonical English words only. Transliterated variants
        # are deliberately excluded (correcting "paneer" towards "panneer" would be a disaster).
        vocab: set[str] = set()
        for phrase in list(self.synonyms.values()) + compounds + list(self.head_nouns):
            vocab.update(phrase.replace("_", " ").split())
        vocab.update(t for m in self.modifiers for t in m.split("_"))
        self.vocabulary = sorted(w for w in vocab if w.isascii() and w.isalpha())
        known = set(self.vocabulary) | {t for v in self.synonyms for t in v.split()}
        self.protected = {self._n(w) for w in lexicon_cfg.get("protected_words", []) or []}
        self._vocab_set = known | self.protected
        self._correction_cache: dict[str, str] = {}

    def _n(self, text: Any) -> str:
        return self._norm.normalize(text)

    # -- canonicalisation -------------------------------------------------
    def correct_token(self, token: str) -> str:
        """Fix a likely typo against the lexicon vocabulary ("capsicm" -> "capsicum")."""
        if token in self._vocab_set or len(token) < self.fuzzy_min_len or not (token.isascii() and token.isalpha()):
            return token
        cached = self._correction_cache.get(token)
        if cached is not None:
            return cached
        best = process.extractOne(token, self.vocabulary, scorer=fuzz.ratio, score_cutoff=self.fuzzy_cutoff)
        fixed = best[0] if best else token
        self._correction_cache[token] = fixed
        return fixed

    def canonical_tokens(self, text: str) -> list[str]:
        """Typo-correct, apply synonyms, then join compounds. Input is normalised text."""
        corrected = " ".join(self.correct_token(t) for t in text.split())
        for pattern, canonical in self._synonym_patterns:
            corrected = pattern.sub(canonical, corrected)
        for pattern, joined in self._join_patterns:
            corrected = pattern.sub(joined, corrected)
        tokens: list[str] = []
        for tok in corrected.split():
            if not tokens or tokens[-1] != tok:  # "palak spinach" -> "spinach spinach" -> "spinach"
                tokens.append(tok)
        return tokens

    # -- semantics ---------------------------------------------------------
    def head_of(self, tokens: list[str]) -> tuple[str | None, bool]:
        """Return (head noun, is_known). Known = listed head noun or compound."""
        for tok in reversed(tokens):
            if tok in self.head_nouns:
                return tok, True
        for tok in reversed(tokens):
            if tok not in self.modifiers and tok not in self.generic_nouns and len(tok) >= 3:
                return tok, False
        return None, False

    def modifiers_of(self, tokens: list[str], exclude: set[str] | None = None) -> dict[str, set[str]]:
        """Group -> set of modifier values present in *tokens* (head nouns excluded)."""
        found: dict[str, set[str]] = {}
        for tok in tokens:
            if exclude and tok in exclude:
                continue
            group = self.modifiers.get(tok)
            if group:
                found.setdefault(group, set()).add(tok)
        return found

    def is_content_token(self, token: str) -> bool:
        """A token that can carry a product identity (not a modifier / generic word)."""
        if token in self.modifiers or token in self.generic_nouns:
            return False
        return len(token) >= 3 or not token.isascii()
