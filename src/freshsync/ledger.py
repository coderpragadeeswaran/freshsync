"""Idempotency ledger (``state/ledger.json``).

Keyed by the SHA-256 of the farmer file. Records which SKUs received stock from that
file, so re-running the same delivery never adds stock twice unless ``--force`` is given.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .updater import AppliedChange


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Ledger:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.data: dict[str, Any] = {"version": 1, "farmer_files": {}}
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                raise ValueError(f"Ledger {self.path} is corrupt ({exc}); move it aside to start a new one.") from exc
            self.data.setdefault("farmer_files", {})

    @staticmethod
    def sku_key(sku_row: int, item_code: str) -> str:
        return f"{sku_row}|{item_code}"

    def entry(self, farmer_sha: str) -> dict[str, Any] | None:
        return self.data["farmer_files"].get(farmer_sha)

    def stock_applied(self, farmer_sha: str, sku_row: int, item_code: str) -> dict[str, Any] | None:
        e = self.entry(farmer_sha)
        if not e:
            return None
        return e.get("applied", {}).get(self.sku_key(sku_row, item_code))

    def record(self, farmer_sha: str, farmer_file: str, products_sha: str, run_id: str, mode: str,
               changes: list[AppliedChange]) -> None:
        e = self.data["farmer_files"].setdefault(farmer_sha, {"farmer_file": farmer_file, "first_applied": _now(),
                                                               "runs": [], "applied": {}})
        e["runs"].append({"run_id": run_id, "at": _now(), "products_sha256": products_sha, "mode": mode})
        for ch in changes:
            if ch.field != "stock" or ch.status != "applied":
                continue
            e["applied"][self.sku_key(ch.sku_row, ch.item_code)] = {
                "farmer_key": ch.farmer_key, "farmer_name": ch.farmer_name, "stock_delta": ch.delta,
                "run_id": run_id, "at": _now(), "source": ch.source,
            }

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(suffix=".json", dir=self.path.parent)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, self.path)
