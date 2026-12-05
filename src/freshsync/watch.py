"""Hands-free mode: watch an inbox folder and process every farmer file that lands in it.

    python -m freshsync watch --inbox data/inbox --products "<catalogue>" --out output/ [--interval 5]

Standard library only (polling). For each new .xls/.xlsx file the watcher waits until its
size is stable, runs the normal pipeline (``analyze`` + ``execute``), writes the updated
catalogue and a timestamped report to the output folder, and moves the file to
``processed/`` (or ``failed/``, with the error logged). The updated catalogue of each run
is the input of the next, so consecutive deliveries accumulate; the idempotency ledger
stops a re-delivered file from adding stock twice. Ctrl+C stops it cleanly.
"""
from __future__ import annotations

import logging
import os
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import Settings
from .errors import FreshSyncError, InputFileError
from .pipeline import RunResult, analyze, execute
from .report import manifest_path_for

log = logging.getLogger("freshsync")
SUFFIXES = {".xls", ".xlsx"}


def _event(message: str, level: int = logging.INFO, **fields: Any) -> None:
    """Log to run.log (JSON line) and echo one readable line to the console."""
    log.log(level, message, extra={"watch": True, **fields})
    detail = " ".join(f"{k}={v}" for k, v in fields.items())
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S} {message}" + (f" | {detail}" if detail else ""), flush=True)


def pending_files(inbox: Path) -> list[Path]:
    """Spreadsheets waiting in the inbox (sub-folders and Office lock files ignored), oldest first."""
    files = [p for p in inbox.iterdir()
             if p.is_file() and p.suffix.lower() in SUFFIXES and not p.name.startswith(("~$", "."))]
    return sorted(files, key=lambda p: p.stat().st_mtime)


def wait_until_stable(path: Path, delay: float = 1.0, timeout: float = 120.0) -> bool:
    """True once the file size is non-zero, unchanged over two checks and the file can be opened."""
    deadline = time.monotonic() + timeout
    last = -1
    while time.monotonic() < deadline:
        try:
            size = path.stat().st_size
            if size > 0 and size == last:
                with path.open("rb"):
                    return True
            last = size
        except OSError:  # still being written / locked by the copier
            last = -1
        time.sleep(delay)
    return False


def _move(path: Path, folder: Path) -> Path:
    """Move *path* into *folder*, never overwriting an earlier file of the same name."""
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / path.name
    if dest.exists():
        dest = folder / f"{path.stem} {datetime.now():%Y%m%d-%H%M%S}{path.suffix}"
    shutil.move(str(path), str(dest))
    return dest


def process_file(farmer: Path, catalogue: Path, out_dir: Path, settings: Settings,
                 state_dir: Path | None) -> tuple[Path, RunResult, Path]:
    """Run the pipeline for one delivery. Returns (catalogue for the next run, result, stamped report)."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_cat = out_dir / settings.io.get("output_catalogue_name", "Product Details XL - Updated.xlsx")
    source = catalogue
    if catalogue.resolve() == out_cat.resolve():
        # chained run: the output file is about to be replaced, so this run reads a snapshot of it
        # (kept next to the reports so each report's integrity baseline and apply-review keep working)
        source = out_dir / "watch_inputs" / f"{stamp} {catalogue.name}"
        source.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(catalogue, source)
    try:
        result = execute(analyze(source, farmer, settings, state_dir=state_dir), out_dir, state_dir=state_dir)
    except Exception:
        if source != catalogue and not out_cat.exists():  # integrity failure quarantined the output: restore
            shutil.copy2(source, out_cat)
        raise
    report = result.report_path
    stamped = report.with_name(f"{report.stem} {stamp}{report.suffix}")
    os.replace(report, stamped)
    suffix = settings.io.get("manifest_suffix", ".manifest.json")
    if result.manifest_path and result.manifest_path.exists():
        os.replace(result.manifest_path, manifest_path_for(stamped, suffix))
    return out_cat, result, stamped


def watch(inbox: Path, products: Path, out_dir: Path, settings: Settings, state_dir: Path | None = None,
          interval: float = 5.0, max_cycles: int | None = None) -> int:
    """Poll *inbox* every *interval* seconds until Ctrl+C (or *max_cycles* polls)."""
    inbox, out_dir = Path(inbox), Path(out_dir)
    processed, failed = inbox / "processed", inbox / "failed"
    inbox.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_cat = out_dir / settings.io.get("output_catalogue_name", "Product Details XL - Updated.xlsx")
    current = out_cat if out_cat.exists() else Path(products)
    if not current.exists():
        raise InputFileError(f"Products file not found: {current}")
    _event("watch started", inbox=str(inbox), catalogue=str(current), out=str(out_dir), interval=interval,
           resumed=current == out_cat)
    cycles = 0
    try:
        while max_cycles is None or cycles < max_cycles:
            cycles += 1
            for path in pending_files(inbox):
                _event("file detected", file=path.name)
                if not wait_until_stable(path):
                    dest = _move(path, failed)
                    _event("file never became stable; moved to failed", logging.ERROR, file=path.name, moved_to=str(dest))
                    continue
                try:
                    current, result, report = process_file(path, current, out_dir, settings, state_dir)
                except FreshSyncError as exc:
                    dest = _move(path, failed)
                    _event("run failed; moved to failed", logging.ERROR, file=path.name, error=str(exc), moved_to=str(dest))
                    continue
                except Exception as exc:  # noqa: BLE001 - a bad file must never stop the watcher
                    log.error("unexpected error", exc_info=True, extra={"file": path.name})
                    dest = _move(path, failed)
                    _event("run failed; moved to failed", logging.ERROR, file=path.name,
                           error=f"{type(exc).__name__}: {exc}", moved_to=str(dest))
                    continue
                c = result.analysis.counts()
                ledger_skips = sum(1 for ch in result.skipped if "already applied" in ch.note)
                _event("run finished", file=path.name, auto=c["AUTO"], review=c["REVIEW"], unmatched=c["UNMATCHED"],
                       cells_updated=len(result.applied), stock_added=f"{sum((ch.delta or 0) for ch in result.applied if ch.field == 'stock'):g}",
                       stock_skipped_by_ledger=ledger_skips, integrity=result.integrity.label, report=report.name)
                dest = _move(path, processed)
                _event("file moved to processed", file=path.name, moved_to=str(dest))
            time.sleep(interval)
    except KeyboardInterrupt:
        _event("watch stopped (Ctrl+C)")
    return 0
