"""Build submission.zip: source, config, data/input (+ samples), output, README and docs.

Excludes virtual environments, caches, .git, build artefacts, the idempotency state and
processed/failed inbox files.

    python make_submission.py               # -> submission.zip next to this file
    python make_submission.py --out X.zip
"""
from __future__ import annotations

import argparse
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INCLUDE = [
    "src", "app", ".streamlit", "config", "tests", "scripts", "docs",
    "data/input", "data/samples", "output",
    "README.md", "LICENSE", "requirements.txt", "pyproject.toml", "make_submission.py", ".gitignore",
    "data/inbox/.gitkeep",
]
EXCLUDE_PATHS = ("data/inbox/processed", "data/inbox/failed")
EXCLUDE_DIRS = {".venv", "venv", "env", "__pycache__", ".pytest_cache", "state", ".git", ".idea", ".vscode",
                "build", "dist"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo"}


def _wanted(path: Path) -> bool:
    rel = path.relative_to(ROOT)
    if rel.as_posix().startswith(EXCLUDE_PATHS):
        return False
    if any(part in EXCLUDE_DIRS or part.endswith(".egg-info") for part in rel.parts):
        return False
    if path.suffix in EXCLUDE_SUFFIXES or path.name.startswith("~$") or path.name == "submission.zip":
        return False
    return path.is_file()


def collect() -> list[Path]:
    files: list[Path] = []
    for item in INCLUDE:
        p = ROOT / item
        if p.is_file():
            files.append(p)
        elif p.is_dir():
            files.extend(sorted(f for f in p.rglob("*") if _wanted(f)))
    return files


def build(out: Path) -> Path:
    files = collect()
    missing = [i for i in INCLUDE if not (ROOT / i).exists()]
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in files:
            zf.write(f, Path("freshsync") / f.relative_to(ROOT))
    size = out.stat().st_size / 1024
    print(f"wrote {out} ({len(files)} files, {size:,.0f} KiB)")
    if missing:
        print("note: not found (skipped): " + ", ".join(missing) +
              ("  <- run the CLI first to produce output/" if "output" in missing else ""))
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "submission.zip")
    build(parser.parse_args().out)
