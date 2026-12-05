"""Build docs/Approach.pdf: a two-page summary of the README for submission.

Run:  python docs/build_approach_pdf.py
Uses only built-in PDF fonts, so text is kept to Latin-1 (no arrows, rupee sign or Devanagari).
"""
from __future__ import annotations

from pathlib import Path

from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ACCENT = colors.HexColor("#1F5E46")
INK = colors.HexColor("#1F2328")
MUTED = colors.HexColor("#6B7280")
LINE = colors.HexColor("#D9DCD6")
SOFT = colors.HexColor("#F1F2EE")

H1 = ParagraphStyle("h1", fontName="Helvetica-Bold", fontSize=15, leading=18, textColor=INK, spaceAfter=1)
SUB = ParagraphStyle("sub", fontName="Helvetica", fontSize=8.5, leading=11, textColor=MUTED, spaceAfter=5)
H2 = ParagraphStyle("h2", fontName="Helvetica-Bold", fontSize=8, leading=10, textColor=ACCENT, spaceBefore=6,
                    spaceAfter=2.5)
BODY = ParagraphStyle("body", fontName="Helvetica", fontSize=8, leading=10.2, textColor=INK, alignment=TA_LEFT)
CELL = ParagraphStyle("cell", parent=BODY, fontSize=7.2, leading=8.8)
CELLB = ParagraphStyle("cellb", parent=CELL, fontName="Helvetica-Bold")


def h2(text: str) -> Paragraph:
    return Paragraph(text.upper(), H2)


def p(text: str) -> Paragraph:
    return Paragraph(text, BODY)


def table(rows: list[list[str]], widths: list[float], header: bool = True) -> Table:
    data = [[Paragraph(c, CELLB if (header and i == 0) else CELL) for c in r] for i, r in enumerate(rows)]
    t = Table(data, colWidths=[w * mm for w in widths], repeatRows=1 if header else 0)
    style = [("GRID", (0, 0), (-1, -1), 0.4, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
             ("TOPPADDING", (0, 0), (-1, -1), 1.6), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.6)]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), SOFT)]
    t.setStyle(TableStyle(style))
    return t


def pipeline_diagram(width: float) -> Drawing:
    steps = ["Read + map\ncolumns", "Quality checks\n+ de-duplicate", "Normalise +\nlexicon", "Score 5 signals\n- penalties",
             "Parent, then\nvariant", "One-to-one\nassignment", "AUTO / REVIEW /\nUNMATCHED", "Edit copy +\nintegrity check"]
    h = 17 * mm
    d = Drawing(width, h)
    n = len(steps)
    gap = 3.2 * mm
    box_w = (width - gap * (n - 1)) / n
    for i, label in enumerate(steps):
        x = i * (box_w + gap)
        highlight = i in (3, 4, 5, 6)
        d.add(Rect(x, 2 * mm, box_w, 12 * mm, rx=1.5, ry=1.5, strokeColor=ACCENT if highlight else LINE,
                   fillColor=colors.HexColor("#E4F1EA") if highlight else colors.white, strokeWidth=0.7))
        for j, part in enumerate(label.split("\n")):
            d.add(String(x + box_w / 2, 2 * mm + 7.4 * mm - j * 3.4 * mm, part, fontName="Helvetica", fontSize=6.3,
                         fillColor=INK, textAnchor="middle"))
        if i < n - 1:
            ax = x + box_w + 0.4 * mm
            ay = 8 * mm
            d.add(Line(ax, ay, ax + gap - 1.4 * mm, ay, strokeColor=MUTED, strokeWidth=0.6))
            d.add(Polygon([ax + gap - 0.8 * mm, ay, ax + gap - 1.8 * mm, ay + 0.9 * mm, ax + gap - 1.8 * mm, ay - 0.9 * mm],
                          fillColor=MUTED, strokeColor=MUTED))
    d.add(String(0, 15 * mm, "matching engine (highlighted) - same code behind the CLI and the Streamlit UI",
                 fontName="Helvetica-Oblique", fontSize=6.3, fillColor=MUTED))
    return d


def build(path: Path) -> Path:
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=13 * mm,
                            bottomMargin=12 * mm, title="FreshSync - Approach", author="FreshSync")
    W = A4[0] / mm - 30
    s: list = []
    s += [Paragraph("FreshSync - Approach", H1),
          Paragraph("Explainable, unit-aware catalogue update engine for a fresh-produce store - two-page summary of "
                    "README.md", SUB)]

    s += [h2("Problem"),
          p("A farmer extract (9 rows) must update price, MRP and stock in an 814-row catalogue whose names are "
            "transliterated (Palak / Spinach), carry size variants named in Hindi (aadha kilo, dhai sau gram), "
            "decoys (Baby / Malabar Spinach, Red vs Yellow Capsicum, a beetroot <i>drink</i>) and units that do "
            "not line up (kg delivered, Pieces sold). A wrong automatic update corrupts live stock, so the engine "
            "is designed to be precise first, explainable second and automatic third.")]

    s += [h2("Architecture"), pipeline_diagram(W * mm),
          p("<b>analyze()</b> reads both workbooks (sniffed by content: the .xls files are xlsx), maps columns "
            "through config, runs data-quality checks and matching; <b>execute()</b> plans cell changes, edits a "
            "copy of the workbook in place with openpyxl, verifies it cell by cell, writes the report and "
            "manifest, and records the ledger. apply-review and the UI reuse the same functions.")]

    s += [h2("Matching: signals, penalties, decisions"),
          table([["Signal (points)", "How it is measured"],
                 ["Lexical (45)", "best 0.5 token_set_ratio + 0.5 WRatio (rapidfuzz) over all name forms (main, slash "
                                  "alternatives, bracket aliases), raw and canonical; generic nouns (leaf, fruit) ignored"],
                 ["Head noun (20)", "product noun agrees after synonyms, compounds (rose apple) and typo correction"],
                 ["Category (15)", "farmer group to catalogue category: Veggies & Fruits 1.0, Not Used 0.4; Ready to "
                                   "Eat / Ready to Cook / Groceries / Dairy / drinks are <b>blocked</b>"],
                 ["Variant fit (10)", "exact 1.0 - estimated 0.8 - convertible 0.3 - count mismatch 0.1 - incompatible 0"],
                 ["Price (10)", "new vs current <i>pack</i> price; full within +/-25% (log ratio), zero at 3x"],
                 ["Penalties", "head-noun mismatch -40 (hard); colour/ripeness conflict -30 (hard); variety on one "
                               "side only -12 (hard); processed form -30 (hard); size modifier on one side -6"]],
                [30, W - 30]),
          Spacer(1, 3),
          p("<b>Two stages:</b> parents are ranked by their best variant; the variant is chosen by unit/pack fit, then "
            "price. <b>One-to-one:</b> scipy linear_sum_assignment gives each SKU to at most one farmer row (confident "
            "rows keep their best SKU); losers go to review. <b>Bands:</b> AUTO if score &gt;= 80, margin over the "
            "2nd-best parent &gt;= 8, no hard conflict, an exact or estimated conversion, an unambiguous SKU and no "
            "blocking data issue; REVIEW from 55; UNMATCHED below, still showing the nearest candidate and why it "
            "was rejected. Every candidate keeps a reason string with each signal's contribution. "
            "<b>Learning loop:</b> reviewer approvals become farmer-name to item_code aliases "
            "(config/learned_aliases.yaml) matched next time as 'learned from reviewer'.")]

    s += [h2("Unit-aware stock rule"),
          table([["Situation", "Rule", "Example"],
                 ["same count unit (Bundle, Piece)", "add Delivered Qnty", "Palak 45 Bundles: 990 to 1035"],
                 ["weight, pack size = variant size", "add Count of Pack (checked vs Delivered / Pack)",
                  "2 kg in 0.25 kg packs = 8 x 250 gm"],
                 ["kg vs a Piece named with a weight range", "Delivered / range midpoint, flagged estimated",
                  "Papaya 5 kg / ~1 kg (950-1050 gm) = 5"],
                 ["no variant of the pack size", "not applied: REVIEW with proportional suggestion, price scaled",
                  "Rose Apple 2 kg = 4 x 500 gm at 90 / 100"]],
                [52, 66, W - 118]),
          Spacer(1, 2),
          p("Stock is counted in sellable packs of the variant, and the farmer's sale price is per farmer pack, so "
            "matching on pack size keeps stock and price consistent; anything needing an invented conversion goes "
            "to a person.")]

    s += [h2("Result on the given data")]
    s += [KeepTogether(table([
        ["Farmer row", "Decision", "Score", "SKU / product", "Stock", "Price / MRP"],
        ["Palak", "AUTO", "100", "22004 Palak / Spinach - Natural, 1 Bundle", "990 to 1035", "29 / 30"],
        ["Yellow Capsicum", "AUTO", "100", "22014 Yellow Capsicum - Natural, 250 gm", "0 to 8", "55 / 55"],
        ["Raw Banana", "AUTO", "100", "22020 Raw Banana (For Curry) - Natural, 1 Piece", "1 to 5", "21 / 25"],
        ["Papaya", "AUTO (estimated)", "98", "22016 Papaya, 1 Piece (950 - 1050 gm)", "3 to 8", "55 / 55"],
        ["Rose Apple", "REVIEW", "83", "suggest 22000 Rose Apple/Panneer 500 gm: 4 packs, 90 / 100", "-", "-"],
        ["Cauliflower 1 pc, Lettuce Green, Mint Leaves", "UNMATCHED", "39-47", "not in catalogue; nearest shown "
                                                                             "with reason", "-", "-"],
        ["Beetroot Ooty", "UNMATCHED", "blocked", "Kanji drink rejected: Ready to Eat blocked for produce", "-", "-"],
    ], [38, 22, 13, W - 38 - 22 - 13 - 20 - 18, 20, 18]))]
    s += [Spacer(1, 2), p("Integrity check PASS: 11,452 cells compared, 7 changed, all within the 12 planned cells. "
                          "Re-running the same file adds no stock (ledger).")]

    s += [h2("Robustness, safety, outputs"),
          table([["Area", "What the engine does"],
                 ["Data quality", "missing or blank values keep old values; '45 kg' / Rs strings coerced; negative "
                                  "quantities rejected; MRP &lt; sale price, Delivered/Pack != Count go to review; "
                                  "Delivered &gt; Ordered flagged; duplicate farmer rows aggregated (units converted, "
                                  "last price); duplicate item_code never auto-updated; missing Brand, placeholder "
                                  "stock (&gt;= 9,000,000, never incremented), Hindi-name vs size mismatches (7 "
                                  "found), whitespace, formula cells without cache"],
                 ["Inputs", "column mapping in settings.yaml (renamed headers remapped without code); clear errors "
                            "for a missing file, wrong sheet, missing columns or a genuine legacy .xls"],
                 ["Safety", "only price / mrp_price / stock cells of matched rows are written; post-write cell-by-cell "
                            "check of values, styles, widths, filters, sheet names (fails loudly, quarantines output); "
                            "SHA-256 idempotency ledger with --force; --dry-run; JSON-lines log"],
                 ["Outputs", "updated catalogue; Update Report.xlsx (Summary, Applied Updates, Review Queue with "
                             "dropdown, Unmatched Products, Data Quality Issues, Match Explanations); manifest for "
                             "apply-review; run.log"],
                 ["Interfaces", "CLI: run / apply-review. Streamlit UI: upload, review (chips, confidence bars, "
                                "signal breakdown, candidate overrides), apply and download with integrity badge"],
                 ["Quality", "src/ package, type hints, small modules; 91 pytest tests incl. end-to-end acceptance"]],
                [24, W - 24])]

    s += [h2("Edge-case demo (data/samples/farmer_edge_cases.xlsx, 18 rows)"),
          table([["Input", "Outcome"],
                 ["Yelow Capsicm (0.25 kg) + Shimla Mirch Yellow (250 gm)", "typo + synonym + gram units recognised as one "
                  "product: aggregated, AUTO 22014, +12 packs, last price 56 / 58"],
                 ["Capsicum Yellow (0.5 kg), Spinach Palak, Shimla Mirch Red", "reordered words and synonyms: AUTO to the "
                  "500 gm yellow, Palak and red 250 gm SKUs"],
                 ["Capsicum (no colour)", "REVIEW: yellow and red tie (margin 0) and the SKU is contested; the confident "
                                          "rows keep their SKUs"],
                 ["Raw Banana twice (one with a trailing space)", "aggregated 4 + 3 = 7, last price; whitespace reported"],
                 ["Papaya with a rupee-prefixed price string and no MRP", "price coerced; old MRP kept; "
                  "estimated piece conversion flagged"],
                 ["Malabar Spinach -3 / Drumstick MRP 40 &lt; 45 / Ridge Gourd 2/0.5 != 3", "REVIEW with the exact reason "
                  "(negative quantity, MRP below price, count mismatch)"],
                 ["Banana (generic)", "REVIEW: variety 'karpooravalli' only on the catalogue side"],
                 ["Beetroot, Dragon Fruit", "UNMATCHED: drink blocked by category; dragon fruit not in catalogue"]],
                [70, W - 70])]

    s += [h2("How to run"),
          Paragraph("pip install -r requirements.txt &amp;&amp; pip install -e .<br/>"
                    "python -m freshsync run --products \"data/input/Product Details XL.xls\" --farmer \"data/input/"
                    "Farmer Extract XL.xls\" --out output/ [--dry-run] [--force]<br/>"
                    "python -m freshsync apply-review --review \"output/Update Report.xlsx\"<br/>"
                    "streamlit run app/streamlit_app.py &nbsp;&nbsp;&nbsp; pytest &nbsp;&nbsp;&nbsp; "
                    "python make_submission.py",
                    ParagraphStyle("code", parent=BODY, fontName="Courier", fontSize=7.2, leading=9.4,
                                   backColor=SOFT, borderPadding=4, leftIndent=2, rightIndent=2)),
          Spacer(1, 4)]

    s += [h2("Assumptions, limitations, future work"),
          p("<b>Assumptions:</b> sale price and MRP are per farmer pack; catalogue stock counts variant packs; Count "
            "of Pack is authoritative when consistent; a generic name (Banana) is never auto-matched to a specific "
            "variety. <b>Limitations:</b> the lexicon is curated (the learning loop narrows the gap); openpyxl drops "
            "workbook features it does not model (none used here); the JSON ledger is single-writer; thresholds "
            "were calibrated on small data. <b>Future work:</b> an optional embedding/LLM tie-breaker plugin for "
            "the REVIEW band only (never overriding blocks, unit rules or integrity checks); reading and writing "
            "the store API directly; threshold calibration from reviewer history.")]

    def footer(canvas, doc_) -> None:  # noqa: ANN001
        canvas.saveState()
        canvas.setFont("Helvetica", 6.5)
        canvas.setFillColor(MUTED)
        canvas.drawString(15 * mm, 7 * mm, "FreshSync - Approach")
        canvas.drawRightString(A4[0] - 15 * mm, 7 * mm, f"page {doc_.page}")
        canvas.restoreState()

    path.parent.mkdir(parents=True, exist_ok=True)
    doc.build(s, onFirstPage=footer, onLaterPages=footer)
    return path


if __name__ == "__main__":
    out = build(Path(__file__).resolve().parent / "Approach.pdf")
    pages = out.read_bytes().count(b"/Type /Page\n") or out.read_bytes().count(b"/Type /Page")
    print(f"wrote {out}")
