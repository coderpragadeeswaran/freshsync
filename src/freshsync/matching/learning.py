"""Learning loop: reviewer decisions become farmer-name -> item_code aliases.

Stored in ``config/learned_aliases.yaml`` keyed by the farmer name's canonical,
order-independent key, so "Capsicum Yellow" and "Yellow Capsicum" share one alias.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

HEADER = (
    "# Learned aliases: farmer product name -> catalogue item_code.\n"
    "# Written automatically when a reviewer approves a match (apply-review or the UI).\n"
    "# The next run matches these names directly with the reason \"learned from reviewer\".\n"
)


@dataclass(frozen=True)
class LearnedAlias:
    key: str
    item_code: str
    farmer_name: str
    product: str
    variant: str
    allow_proportional: bool
    approved_at: str
    source: str

    @property
    def note(self) -> str:
        return f"'{self.farmer_name}' → {self.item_code}, approved {self.approved_at[:10]} via {self.source}"


class LearnedAliasStore:
    """Read/write access to ``learned_aliases.yaml``."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._aliases: dict[str, LearnedAlias] = {}
        self.load()

    def load(self) -> None:
        self._aliases = {}
        if not self.path.exists():
            return
        with self.path.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        for key, entry in (data.get("aliases") or {}).items():
            if not isinstance(entry, dict) or "item_code" not in entry:
                continue
            self._aliases[str(key)] = LearnedAlias(
                key=str(key),
                item_code=str(entry["item_code"]),
                farmer_name=str(entry.get("farmer_name", key)),
                product=str(entry.get("product", "")),
                variant=str(entry.get("variant", "")),
                allow_proportional=bool(entry.get("allow_proportional", False)),
                approved_at=str(entry.get("approved_at", "")),
                source=str(entry.get("source", "reviewer")),
            )

    def get(self, key: str) -> LearnedAlias | None:
        return self._aliases.get(key)

    def __len__(self) -> int:
        return len(self._aliases)

    def add(self, key: str, item_code: str, farmer_name: str, product: str, variant: str,
            allow_proportional: bool, source: str) -> LearnedAlias:
        alias = LearnedAlias(key=key, item_code=str(item_code), farmer_name=farmer_name, product=product,
                             variant=variant, allow_proportional=allow_proportional,
                             approved_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), source=source)
        self._aliases[key] = alias
        return alias

    def remove(self, key: str) -> None:
        self._aliases.pop(key, None)

    def save(self) -> None:
        payload: dict[str, Any] = {"aliases": {
            a.key: {
                "item_code": a.item_code,
                "farmer_name": a.farmer_name,
                "product": a.product,
                "variant": a.variant,
                "allow_proportional": a.allow_proportional,
                "approved_at": a.approved_at,
                "source": a.source,
            } for a in sorted(self._aliases.values(), key=lambda x: x.key)
        }}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as fh:
            fh.write(HEADER)
            yaml.safe_dump(payload, fh, allow_unicode=True, sort_keys=False)
