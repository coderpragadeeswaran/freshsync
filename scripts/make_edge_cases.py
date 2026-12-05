"""Generate data/samples/farmer_edge_cases.xlsx: a farmer extract full of tricky rows.

Run:  python scripts/make_edge_cases.py
"""
from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

HEADERS = ["Product name", "Product Category", "Ordered Quantity", "Delivered Qnty", "Unit", "Cost Price",
           "Pack Size", "Count of Pack", "Sale Price", "MRP"]

# (name, category, ordered, delivered, unit, cost, pack size, count of pack, sale price, MRP)  # what it exercises
ROWS = [
    ("Yelow Capsicm", "Vegetables", 2, 2, "kg", 150, 0.25, 8, 55, 55),            # typos
    ("Shimla Mirch Yellow", "Vegetables", 1000, 1000, "gm", 150, 250, 4, 56, 58),  # synonym + grams; duplicate of row above
    ("Capsicum Yellow", "Vegetables", 1, 1, "kg", 150, 0.5, 2, 120, 130),         # reordered words, 500 gm variant
    ("Capsicum", "Vegetables", 1, 1, "kg", 140, 0.25, 4, 60, 62),                 # no colour: competes for the same SKUs
    ("Spinach Palak", "Leafy Vegetables", 20, 20, "Bundle", 25, 1, 20, 29, 30),   # synonym + reorder
    ("Shimla Mirch Red", "Vegetables", 1, 1, "kg", 140, 0.25, 4, 62, 65),         # synonym, colour must stay red
    ("Raw Banana", "Vegetables", 4, 4, "Piece", 16, 1, 4, 21, 25),                # duplicate row ...
    ("Raw Banana ", "Vegetables", 3, 3, "Piece", 16, 1, 3, 22, 25),               # ... with trailing space, newer price
    ("Papaya", "Fruits", 3, 3, "kg", 45, 1, 3, "₹55", None),                      # ₹ price string, missing MRP, estimate
    ("Malabar Spinach", "Leafy Vegetables", 5, -3, "Bundle", 20, 1, -3, 26, 29),  # negative quantity
    ("Drumstick", "Vegetables", 1, 1, "kg", 120, 0.25, 4, 45, 40),                # MRP below sale price
    ("Broccoli", "Vegetables", 1.4, "1.4 kg", "kg", 160, 0.35, 4, "₹ 70", "Rs. 75"),  # numbers as text
    ("Thai Guava", "Fruits", 2, 2.5, "kg", 50, 0.5, 5, 72, 80),                   # delivered > ordered
    ("Ridge Gourd", "Vegetables", 2, 2, "kg", 60, 0.5, 3, 49, 50),                # 2 / 0.5 != 3 count mismatch
    ("Bottle Gourd (Lauki)", "Vegetables", 2.2, 2.2, "kg", 30, 0.55, 4, 39, 40),  # kg vs Piece with a weight range
    ("Banana", "Fruits", 2, 2, "kg", 50, 0.5, 4, 60, 65),                         # ambiguous: several banana varieties
    ("Beetroot", "Vegetables", 2, 2, "kg", 60, 0.5, 4, 59, 60),                   # decoy: only a beetroot drink exists
    ("Dragon Fruit", "Fruits", 2, 2, "Piece", 80, 1, 2, 120, 130),                # not in the catalogue
]


def build(path: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Product Orders"
    ws.append(HEADERS)
    for c in ws[1]:
        c.font = Font(bold=True)
        c.fill = PatternFill("solid", fgColor="DDEBF7")
    for row in ROWS:
        ws.append(list(row))
    ws.freeze_panes = "A2"
    for col, width in zip("ABCDEFGHIJ", (24, 18, 16, 14, 8, 10, 10, 13, 10, 10)):
        ws.column_dimensions[col].width = width
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


if __name__ == "__main__":
    out = build(Path(__file__).resolve().parents[1] / "data" / "samples" / "farmer_edge_cases.xlsx")
    print(f"wrote {out}")
