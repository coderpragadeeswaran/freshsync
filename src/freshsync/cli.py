"""Command-line interface.

    python -m freshsync run --products P --farmer F --out output/ [--dry-run] [--force]
    python -m freshsync apply-review --review "output/Update Report.xlsx" [--force]
    python -m freshsync watch --inbox data/inbox --products P --out output/ [--interval 5]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import __version__
from .config import DEFAULT_STATE_DIR, load_settings
from .errors import FreshSyncError
from .logging_setup import setup_logging
from .pipeline import analyze, execute
from .presentation import decision_table, run_summary
from .review import apply_review
from .watch import watch


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="freshsync", description="Explainable catalogue update engine.")
    p.add_argument("--version", action="version", version=f"freshsync {__version__}")
    p.add_argument("--config-dir", type=Path, default=None, help="directory with settings.yaml / lexicon.yaml")
    p.add_argument("--state-dir", type=Path, default=None, help=f"idempotency ledger directory (default {DEFAULT_STATE_DIR})")
    p.add_argument("-v", "--verbose", action="store_true", help="echo log events to the console")
    sub = p.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="match a farmer extract and update the catalogue")
    run.add_argument("--products", required=True, type=Path, help="catalogue workbook (Product Details XL)")
    run.add_argument("--farmer", required=True, type=Path, help="farmer delivery extract")
    run.add_argument("--out", default=Path("output"), type=Path, help="output directory (default: output/)")
    run.add_argument("--dry-run", action="store_true", help="match and report, but do not write the catalogue or ledger")
    run.add_argument("--force", action="store_true", help="apply stock again even if the ledger says it was applied")

    rv = sub.add_parser("apply-review", help="apply reviewer decisions from the Update Report")
    rv.add_argument("--review", required=True, type=Path, help="the Update Report.xlsx with reviewer decisions")
    rv.add_argument("--force", action="store_true", help="re-apply rows already applied by a previous apply-review")

    wt = sub.add_parser("watch", help="hands-free mode: process every farmer file dropped into an inbox folder")
    wt.add_argument("--inbox", default=Path("data/inbox"), type=Path, help="folder to watch (default: data/inbox)")
    wt.add_argument("--products", required=True, type=Path, help="catalogue for the first run")
    wt.add_argument("--out", default=Path("output"), type=Path, help="output directory (default: output/)")
    wt.add_argument("--interval", default=5.0, type=float, help="seconds between inbox polls (default: 5)")
    return p


def _cmd_run(args: argparse.Namespace) -> int:
    settings = load_settings(args.config_dir)
    setup_logging(args.out / settings.io.get("log_name", "run.log"), args.verbose)
    analysis = analyze(args.products, args.farmer, settings, state_dir=args.state_dir)
    result = execute(analysis, args.out, dry_run=args.dry_run, force=args.force, state_dir=args.state_dir)
    print(decision_table(result))
    print()
    print(run_summary(result))
    return 0


def _cmd_apply_review(args: argparse.Namespace) -> int:
    settings = load_settings(args.config_dir)
    setup_logging(args.review.parent / settings.io.get("log_name", "run.log"), args.verbose)
    res = apply_review(args.review, settings, state_dir=args.state_dir, force=args.force)
    for a in res.actions:
        detail = f"{a.get('field')}: {a.get('old')} → {a.get('new')}" if a.get("field") else a.get("note", "")
        print(f"{a['status']:<9} {a['review_id']:<8} {a['farmer_name'][:24]:<24} {a.get('item_code') or '':<18} {detail}")
    print(f"Integrity check: {res.integrity.summary()}")
    if res.learned_saved:
        print("Learned aliases saved: " + ", ".join(res.learned_saved))
    return 0


def _cmd_watch(args: argparse.Namespace) -> int:
    settings = load_settings(args.config_dir)
    setup_logging(args.out / settings.io.get("log_name", "run.log"), args.verbose)
    return watch(args.inbox, args.products, args.out, settings, state_dir=args.state_dir, interval=args.interval)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")  # Hindi names and arrows on Windows consoles
        except (ValueError, OSError):
            pass
    args = _parser().parse_args(argv)
    try:
        if args.command == "run":
            return _cmd_run(args)
        if args.command == "watch":
            return _cmd_watch(args)
        return _cmd_apply_review(args)
    except FreshSyncError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return exc.exit_code
    except ValueError as exc:  # e.g. corrupt ledger
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
