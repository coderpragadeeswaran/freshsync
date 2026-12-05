"""Explainable matching engine: farmer product names -> catalogue SKUs.

Modules
-------
normalizer  text clean-up and name forms (aliases)
lexicon     synonyms, compounds, head nouns, modifiers, typo correction
hindi       Hindi / English quantity parser and variant-name cross-check
profile     per-name analysis cached for scoring
signals     individual weighted signals and penalties
variants    unit-aware stock conversion
scorer      combines signals into a 0-100 candidate score
resolver    two-stage resolution (parent, then variant)
assignment  global one-to-one assignment (Hungarian algorithm)
decision    AUTO / REVIEW / UNMATCHED bands
learning    reviewer-learned aliases
engine      facade wiring everything together
"""
from .engine import MatchEngine, MatchOutcome, build_text_tools

__all__ = ["MatchEngine", "MatchOutcome", "build_text_tools"]
