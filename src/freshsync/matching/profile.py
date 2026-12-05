"""Name profiles: everything the scorer needs to know about one product name.

A profile bundles the lexical forms (raw + canonical), the head nouns and the
modifiers, computed once per name and cached.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .lexicon import Lexicon
from .normalizer import Normalizer


@dataclass(frozen=True)
class NameForm:
    text: str          # normalised text ("palak")
    canonical: str     # after typo fixes, synonyms and compounds ("spinach")
    kind: str          # primary | alt | alias
    head: str | None
    head_known: bool


@dataclass
class NameProfile:
    original: str
    forms: list[NameForm]
    modifiers: dict[str, set[str]] = field(default_factory=dict)

    @property
    def primary(self) -> NameForm | None:
        return self.forms[0] if self.forms else None

    @property
    def heads(self) -> set[str]:
        return {f.head for f in self.forms if f.head}

    @property
    def known_heads(self) -> set[str]:
        return {f.head for f in self.forms if f.head and f.head_known}

    @property
    def key(self) -> str:
        """Order-independent canonical key, used to detect duplicate farmer rows."""
        if not self.primary:
            return ""
        return " ".join(sorted(set(self.primary.canonical.split())))

    def describe(self) -> str:
        parts = [f"{f.kind}:'{f.text}'" + (f"->'{f.canonical}'" if f.canonical != f.text else "") for f in self.forms]
        mods = ", ".join(sorted(v for vals in self.modifiers.values() for v in vals))
        return "; ".join(parts) + (f" | modifiers: {mods}" if mods else "")


class NameAnalyzer:
    """Builds and caches :class:`NameProfile` objects."""

    def __init__(self, normalizer: Normalizer, lexicon: Lexicon):
        self.normalizer = normalizer
        self.lexicon = lexicon
        self._cache: dict[str, NameProfile] = {}

    def analyze(self, name: str) -> NameProfile:
        cached = self._cache.get(name)
        if cached is not None:
            return cached
        forms: list[NameForm] = []
        modifiers: dict[str, set[str]] = {}
        heads: set[str] = set()
        for raw in self.normalizer.forms(name):
            tokens = self.lexicon.canonical_tokens(raw.text)
            head, known = self.lexicon.head_of(tokens)
            if head:
                heads.add(head)
            for group, values in self.lexicon.modifiers_of(tokens).items():
                modifiers.setdefault(group, set()).update(values)
            has_content = any(self.lexicon.is_content_token(t) for t in tokens)
            if raw.kind == "alias" and not has_content:
                continue  # "(Long)", "(Bigger)": modifiers only, not a name of its own
            # Generic nouns ("leaves", "fruit", "bunch") carry no identity; sharing one must not
            # make "Mint Leaves" look like "Oregano Leaves". Kept only if nothing else is left.
            generic = self.lexicon.generic_nouns
            text = " ".join(t for t in raw.text.split() if t not in generic) or raw.text
            canonical = " ".join(t for t in tokens if t not in generic) or " ".join(tokens)
            forms.append(NameForm(text, canonical, raw.kind, head, known))
        # a head noun is never also a modifier ("orange" the fruit is not the colour)
        for group in list(modifiers):
            modifiers[group] -= heads
            if not modifiers[group]:
                del modifiers[group]
        profile = NameProfile(original=str(name), forms=forms, modifiers=modifiers)
        self._cache[name] = profile
        return profile
