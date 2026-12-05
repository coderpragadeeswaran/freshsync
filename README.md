# FreshSync: explainable, unit-aware catalogue updates

Author: Pragadeeswaran  
Licence: all rights reserved, provided solely for evaluation of the author's internship application (see [LICENSE](LICENSE)).

FreshSync reads a farmer's delivery extract and updates the store catalogue: it overwrites **price** and **MRP** and adds the delivered quantity to **stock**. Every match is scored, explained and verified. Anything uncertain goes to a reviewer instead of the catalogue.

```
python -m freshsync run --products "data/input/Product Details XL.xls" \
                        --farmer   "data/input/Farmer Extract XL.xls" --out output/
```

## Live demo

Live demo: https://freshsync-praga.streamlit.app

The demo runs on Streamlit Community Cloud with `streamlit run app/streamlit_app.py` from the repo root (no editable install needed: the app adds `src/` to the import path). Each visitor session gets its own temporary config copy, ledger and output folder, so demo runs never write to the repository and can be repeated freely.

## 1. The problem

Farmer names and catalogue names never line up exactly:

| Farmer says | Catalogue has | Difficulty |
|---|---|---|
| `Palak` | `Palak / Spinach - Natural`, `Baby Spinach (Tue-Fri)`, `Malbar Spinach - Natural` | transliteration, decoys with extra modifiers |
| `Yellow Capsicum`, 2 kg in 0.25 kg packs | `Yellow Capsicum` 250 gm **and** 500 gm, `Red Capsicum` 250 gm | colour conflict, size-variant selection |
| `Papaya`, 5 kg | `Papaya`, 1 **Piece** ("950 - 1050 gm") | kg delivered, pieces sold |
| `Beetroot Ooty` | `Kanji Traditional Drink (Beetroot)` | a processed product that mentions the vegetable |
| `Rose Apple`, 0.25 kg packs | only 500 gm and 1 kg variants | no variant of the delivered pack size |

Variant names are often Hindi (`आधा किलो`, `ढाई सौ ग्राम`) and the data has duplicates, placeholders and inconsistencies. A wrong automatic update corrupts live stock, so the engine is built to be **precise first, then explainable, then automatic**.

## 2. Result on the given data

| Farmer row | Decision | Score | Catalogue SKU | Stock | Price / MRP | Note |
|---|---|---|---|---|---|---|
| Palak | **AUTO** | 100 | 22004 Palak / Spinach - Natural · 1 Bundle | 990 → 1035 | 29 / 30 | runner-ups: Malbar Spinach 85.8 (variety), Baby Spinach 79.5 (size, Not Used) |
| Yellow Capsicum | **AUTO** | 100 | 22014 Yellow Capsicum - Natural · 250 gm | 0 → 8 | 55 / 55 | 2 kg ÷ 0.25 kg = 8 packs; Red has a colour conflict |
| Raw Banana | **AUTO** | 100 | 22020 Raw Banana (For Curry) - Natural · 1 Piece | 1 → 5 | 21 / 25 | Piece ↔ Piece |
| Papaya | **AUTO** | 98 | 22016 Papaya · 1 Piece (950 - 1050 gm) | 3 → 8 | 55 / 55 | flagged *estimated conversion*: 5 kg ÷ ~1 kg per piece |
| Rose Apple | REVIEW | 83 | 22000 Rose Apple/Panneer · 500 gm (suggested) | – | – | no 0.25 kg variant; suggests 2 kg ≈ 4 × 500 gm at 90 / 100 |
| Cauliflower, 1 pc | UNMATCHED | 39 | – | – | – | no cauliflower in the catalogue |
| Lettuce Green | UNMATCHED | 42 | – | – | – | no lettuce in the catalogue |
| Mint Leaves | UNMATCHED | 47 | – | – | – | no mint in the catalogue |
| Beetroot Ooty | UNMATCHED | 73 (blocked) | – | – | – | nearest is the Kanji drink, rejected: category *Ready to Eat* is blocked for fresh produce |

Integrity check: **PASS**. 11,452 cells were compared and 7 changed, all inside the 12 cells the plan allowed. Running the same farmer file again adds no stock, because the ledger blocks it.

## 3. Architecture

```mermaid
flowchart LR
    subgraph Inputs
        P[Product Details XL<br/>xlsx with .xls name]
        F[Farmer Extract XL]
        C[(config/*.yaml<br/>settings · lexicon · learned aliases)]
    end
    P --> R[readers<br/>column mapping · coercion]
    F --> R
    R --> Q[quality<br/>checks · duplicate aggregation]
    Q --> M
    C --> M
    subgraph M[matching engine]
        N[normalizer] --> L[lexicon + profile]
        L --> S[scorer<br/>5 weighted signals + penalties]
        S --> T[two-stage resolver<br/>parent, then variant]
        T --> A[one-to-one assignment<br/>Hungarian algorithm]
        A --> D[decision bands<br/>AUTO · REVIEW · UNMATCHED]
    end
    D --> U[updater<br/>edit a copy in place]
    U --> I{integrity check<br/>cell by cell}
    I -->|PASS| O[Updated catalogue]
    I --> REP[Update Report.xlsx + manifest]
    U --> LED[(state/ledger.json)]
    REP -->|reviewer fills dropdown| AR[apply-review]
    AR --> U
    AR --> C
```

The CLI and the Streamlit UI call the same `freshsync.pipeline` functions: `analyze()` reads, checks and matches, and `execute()` plans, writes, verifies, reports and records. The UI has no matching logic of its own.

## 4. How matching works

### 4.1 Normalisation (`matching/normalizer.py`)
1. Unicode NFKC, lower-case, unified dashes.
2. Remove noise configured in `lexicon.yaml`: words (`natural`, `organic`, `desi`, `fresh`…), phrases (`naturally grown`, `day after delivery`, `discounted`) and regex patterns (`from <place>`, `(tue-fri)`, pre-order notes, refund notes, pack sizes such as `1 pc`). Place names (`ooty`, `manali`…) are noise too.
3. Split into **name forms**: the main name, slash alternatives (`Palak / Spinach` → `palak`, `spinach`) and bracketed aliases (`Chalta Fruit (Elephant Apple)` → `elephant apple`). A bracket holding only modifiers, such as `(Long)`, is not a separate form.
4. Strip punctuation using Unicode categories, so Devanagari vowel signs survive. Drop stop-words and singularise (`leaves → leaf`, `mangoes → mango`).

### 4.2 Lexicon (`config/lexicon.yaml`, `matching/lexicon.py`)
* **Synonyms and transliterations**: palak = spinach, pudina = mint, gobhi / phool gobhi = cauliflower, chukandar = beetroot, shimla mirch = capsicum, kela = banana, papita = papaya, lauki = bottle gourd, and more. Multi-word phrases are replaced longest first.
* **Compounds**: `rose apple`, `banana flower` and `elephant foot yam` each act as one noun, so *Rose Apple* is not an *apple*.
* **Head nouns**: about 80 produce nouns. **Typo correction** fuzzy-matches unknown tokens against the canonical English vocabulary (`capsicm → capsicum`, `yelow → yellow`). Transliterations are excluded from this, and a protected list stops `paneer` from becoming `panneer`.
* **Modifier groups** with conflict rules: colour, ripeness, size, variety, and processed form.
* **Hindi quantity parser** (`matching/hindi.py`): आधा 0.5, एक 1, डेढ़ 1.5, दो 2, ढाई 2.5 … पचास 50; adjusters सवा +0.25, पौने −0.25, साढ़े +0.5; multipliers सौ ×100, हज़ार ×1000, दर्जन ×12; units किलो, ग्राम, लीटर. Ranges such as `950 - 1050 gm` and `700gm to 900gm` are parsed too, and bilingual names (`ढाई सौ - Two Fifty`) are read once. The parser does two jobs:
  1. It cross-checks `child_product_name` against `quantity` + `unit`. This found 7 real inconsistencies in the catalogue, e.g. `एक किलो` on a 205 gm row.
  2. It supplies the weight ranges used for piece ↔ kg estimates.

### 4.3 Candidate score (0–100), weights in `settings.yaml`

| Signal | Weight | What it measures |
|---|---|---|
| Lexical | 45 | best `0.5·token_set_ratio + 0.5·WRatio` (rapidfuzz) over every farmer form × catalogue form, on raw and canonical text. Alias forms count ×0.95. Generic nouns ("leaves", "fruit") are ignored, so a shared "leaf" cannot make *Mint Leaves* look like *Oregano Leaves*. |
| Head noun | 20 | the product noun agrees (`capsicum = capsicum`). Neutral if the farmer name has no noun. |
| Category | 15 | farmer category group → catalogue category score: Veggies & Fruits 1.0, Mangoes 0.8, Not Used 0.4… **Blocked**: Ready to Eat, Ready to Cook, Groceries, Dairy, drinks… |
| Variant fit | 10 | exact 1.0, estimated 0.8, convertible 0.3, count mismatch 0.1, incompatible 0 |
| Price | 10 | plausibility of new vs current *pack* price: full credit within ±25 % (log ratio), zero at 3×. This is what separates a 250 gm variant from a 500 gm one. |

| Penalty | Points | Hard conflict? |
|---|---|---|
| Head-noun mismatch (two known produce nouns differ) | −40 | yes |
| Modifier conflict (yellow vs red, raw vs ripe) | −30 | yes |
| Variety on one side only (`Malbar Spinach` vs `Spinach`) | −12 | yes: picking a variety the farmer did not name is an assumption |
| Processed form on one side only (dried, juice, candy…) | −30 | yes |
| Size modifier on one side only (`Baby Spinach`) | −6 | no |

Every candidate carries a reason string, for example:
`lexical 45.0/45 ('spinach' ~ 'spinach': token_set 100, WRatio 100 [canonical]) | head_noun 20.0/20 (spinach = spinach) | category 15.0/15 (Leafy Vegetables → Veggies & Fruits (1)) | variant_fit 10.0/10 (exact: 45 Bundle delivered = 45 × 1 Bundle) | price 10.0/10 (29 → 29 (+0%))`

### 4.4 Two-stage resolution, one-to-one assignment, decision bands
* **Stage 1** ranks parent products by the score of their best variant. **Stage 2** picks the variant by unit/pack fit first and price plausibility second, so a correct pack size always beats a closer price on the wrong size.
* **Global assignment**: `scipy.optimize.linear_sum_assignment` maximises the total score so that no two farmer rows update the same SKU. A *confident* row (AUTO-grade on its own) gets priority on its best SKU, so an ambiguous row that will go to review anyway cannot take it. Any row that loses a contested SKU goes to REVIEW, and the conflict is reported.
* **Decision bands** (`matching.thresholds`):
  * **AUTO**: score ≥ 80, lead over the 2nd-best parent ≥ 8, no hard conflict, an exact or estimated unit conversion, an unambiguous SKU, and no blocking data issue.
  * **REVIEW**: score ≥ 55 but some AUTO condition fails. Every failed condition is listed.
  * **UNMATCHED**: below 55. The nearest candidate is still reported with the reason it was rejected.
* **Learning loop**: approving a REVIEW row (in the report or the UI) writes `farmer name → item_code` to `config/learned_aliases.yaml`, keyed by the canonical, order-independent name. The next run matches it directly with score 100, *"learned from reviewer"*. A reviewer-approved proportional conversion is remembered as well.

## 5. The unit-aware stock rule (key design decision)

The catalogue counts stock in **sellable packs of the variant size**. Adding "2 kg" to a 250 gm SKU's stock would be wrong by a factor of four, so:

| Situation | Rule | Example |
|---|---|---|
| Farmer unit = variant unit (Bundle↔Bundle, Piece↔Piece) | add **Delivered Qnty** (= Count of Pack for packs of 1) | Palak 45 Bundles → +45 |
| Weight, Pack Size = variant size | add **Count of Pack**, cross-checked against Delivered ÷ Pack Size; a mismatch goes to review | Yellow Capsicum 2 kg in 0.25 kg packs → +8 × 250 gm |
| kg delivered vs a *Piece* whose name gives a weight range, pack weight inside the range | Delivered ÷ range midpoint, rounded, **flagged "estimated conversion"** | Papaya 5 kg ÷ ~1 kg (950–1050 gm) → +5 pieces |
| No variant of the pack size | **not applied**: REVIEW with a proportional suggestion, price scaled to the variant size | Rose Apple 2 kg ≈ 4 × 500 gm at 90 / 100 (45 per 250 g × 2) |
| Bundle vs Piece, weight vs volume | incompatible: no stock change | |

Why: price and stock are per sellable pack, and the farmer's sale price is per farmer pack (Yellow Capsicum: ₹150/kg cost, ₹55 per 250 g pack). Matching on pack size keeps price and stock consistent. Estimates are allowed but always visible (`allow_estimated_auto`). Anything that would need an invented conversion goes to a person.

## 6. Robustness and data quality

All issues appear in the *Data Quality Issues* sheet with severity, row, field, value, message and action taken.

| Check | Handling |
|---|---|
| Blank / missing sale price, MRP or quantity | keep the old value, WARNING |
| Non-numeric text (`₹55`, `Rs. 75`, `1.4 kg`) | coerced, INFO |
| Negative quantity or price | ERROR: row rejected for automatic update (REVIEW) |
| MRP < sale price | ERROR: REVIEW (selling above MRP is not allowed) |
| Delivered > Ordered | WARNING: applied as delivered |
| Delivered ÷ Pack Size ≠ Count of Pack | WARNING, blocks AUTO |
| Duplicate farmer rows (same canonical name and same pack in base units, e.g. `Yelow Capsicm` 0.25 kg + `Shimla Mirch Yellow` 250 gm) | aggregated: quantities converted to one unit and summed, last price used, WARNING |
| Duplicate `item_code` in the catalogue (`SUDH1750253007448`, rows 616–617) | ERROR: SKU is ambiguous and never updated automatically; reviewers cannot pick it by item_code |
| Missing Brand, malformed unit (`250gm`), catalogue MRP < price | WARNING, reported only |
| Placeholder stock ≥ 9,000,000 (24 rows) | INFO; stock is never incremented on such rows |
| Hindi name vs quantity/unit inconsistency | WARNING (7 found) |
| Leading/trailing whitespace (355 catalogue cells) | INFO; trimmed for matching only. Large groups are collapsed into one report line. |
| Formula cells without cached values (`=D2/G2`) | evaluated, INFO |
| Renamed headers | remap via `columns.*.fields.*.aliases` in `settings.yaml`, no code change |
| Missing file / wrong sheet / missing columns / genuine legacy .xls | clear error naming the file, the available sheets or headers, and the fix |

## 7. Safety

* **The catalogue is edited in place**: openpyxl edits a copy of the workbook and touches only the value of price / mrp_price / stock cells of matched rows. It is never rebuilt via pandas. Sheet name, column order, widths, filter, styles and row order are preserved. The input file is never written.
* **Post-write integrity check** (`integrity.py`): reopens the output and compares every cell with the input. It checks value, number format, font, fill, border, alignment and protection, plus sheet names, dimensions, freeze panes, filter, merged cells and column widths. Only planned cells may differ, they must hold exactly the planned value, and they must lie in the price / mrp_price / stock columns. The result goes into the report, and a failure quarantines the file (`… - INTEGRITY FAILED.xlsx`) and exits with code 3.
* **Idempotency ledger** (`state/ledger.json`): keyed by the SHA-256 of the farmer file. It records every SKU that received stock. Re-running the same file skips those stock increments and says why; `--force` overrides. Prices are idempotent anyway.
* **Dry run** (`--dry-run`): matches, writes the report and verifies the planned edits on a temporary copy. No catalogue and no ledger are written.
* **Structured logging**: JSON lines in `output/run.log`.

## 8. Outputs

* `output/Product Details XL - Updated.xlsx`: the updated catalogue.
* `output/Update Report.xlsx`: styled headers, frozen panes, filters, number formats and subtle status colours, in these sheets:
  * **Summary**: run metadata, SHA-256 hashes, counts by decision, changes, ledger, data-quality counts, integrity result, configuration, decision table.
  * **Applied Updates**: item_code, product, variant, field, old, new, delta, confidence, source (AUTO / LEARNED / REVIEWER), note, reason.
  * **Review Queue**: why the row needs review, then the reviewer columns: a **dropdown** (Approve candidate 1/2/3, Enter item_code, Reject), an item_code field and a note. Then the top 3 candidates with score, proposal (stock Δ, new price/MRP, conversion) and reason.
  * **Unmatched Products**: nearest candidate, its raw score, and why it was rejected.
  * **Data Quality Issues**.
  * **Match Explanations**: the signal breakdown of the top candidates for every farmer row.
* `output/Update Report.manifest.json`: what `apply-review` needs (run hashes, applied cells, review options).
* `output/run.log`

## 9. Setup and running

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows  (source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt
pip install -e .                  # makes `python -m freshsync` available
```

**CLI**
```bash
# update the catalogue
python -m freshsync run --products "data/input/Product Details XL.xls" --farmer "data/input/Farmer Extract XL.xls" --out output/

# options: --dry-run (verify, write nothing) · --force (ignore the ledger) · -v (log to console)
#          --config-dir DIR · --state-dir DIR

# reviewer workflow: open "output/Update Report.xlsx", pick a value in the Review Queue
# "Reviewer decision" dropdown, save, then:
python -m freshsync apply-review --review "output/Update Report.xlsx"
```
`apply-review` applies approved rows to the updated catalogue and re-runs the integrity check against the original input. It records the changes in the ledger, saves learned aliases, and adds a *Reviewer Actions* sheet to the report.

**Edge-case demo**
```bash
python scripts/make_edge_cases.py     # (re)creates data/samples/farmer_edge_cases.xlsx
python -m freshsync run --products "data/input/Product Details XL.xls" --farmer data/samples/farmer_edge_cases.xlsx --out output/edge_cases
```
The demo covers typos, reordered words, synonyms, gram/kg duplicates, a contested SKU, a negative quantity, MRP < sale price, ₹ strings, a missing MRP, over-delivery, a count mismatch, a piece/kg estimate, an ambiguous generic name, a decoy and an unknown product.

### Hands-free mode

Watch an inbox folder and process every farmer file dropped into it:

```bash
python -m freshsync watch --inbox data/inbox --products "data/input/Product Details XL.xls" --out output/ --interval 5
```

* It polls the inbox using only the standard library. Each new `.xls`/`.xlsx` file is processed once its size has stopped changing.
* Each file runs through the normal pipeline. The updated catalogue goes to `output/`, plus a timestamped report (`Update Report <timestamp>.xlsx` and its manifest).
* The file then moves to `data/inbox/processed/`, or to `data/inbox/failed/` with the error logged.
* The updated catalogue from each run is the input of the next, so consecutive deliveries accumulate. Each chained run reads a snapshot in `output/watch_inputs/`. On restart, the watcher resumes from `output/Product Details XL - Updated.xlsx` if it exists.
* The idempotency ledger stops a re-delivered file from adding stock twice.
* Every event is logged to `output/run.log`. Press Ctrl+C to stop.

**Web UI**
```bash
streamlit run app/streamlit_app.py
```
1. **Upload** both files, or use the bundled samples.
2. **Review matches**: decision chips, confidence bars, reasons and an expandable signal breakdown. REVIEW rows get a candidate dropdown or an item_code override.
3. **Apply & download**: the integrity badge, the change table, and downloads of the updated catalogue and the report.

**Tests**: `pytest` (91 tests, about 35 s). They cover the normaliser, Hindi parser, synonyms, decoy blocking, modifier conflicts, variant selection, one-to-one assignment, idempotency, integrity, input errors, header remapping, apply-review with learning, the edge-case file, and end-to-end acceptance on the real files.

**Submission bundle**: `python make_submission.py` writes `submission.zip`.

## 10. Configuration map

| Want to… | Edit |
|---|---|
| change weights, thresholds, penalties | `config/settings.yaml` → `matching` |
| teach a new synonym / transliteration / noise word | `config/lexicon.yaml` |
| allow / block a catalogue category | `config/settings.yaml` → `categories` |
| accept a renamed column header | `config/settings.yaml` → `columns` |
| add a unit alias | `config/settings.yaml` → `units` |
| undo a learned alias | delete it from `config/learned_aliases.yaml` |

## 11. Project layout

```
src/freshsync/
  cli.py · pipeline.py · readers.py · quality.py · catalogue.py · units.py · parsing.py
  updater.py · integrity.py · ledger.py · report.py · review.py · presentation.py · logging_setup.py · watch.py
  matching/  normalizer · lexicon · profile · hindi · signals · variants · scorer
             resolver · assignment · decision · learning · engine
app/            Streamlit UI (streamlit_app.py, style.css) + .streamlit/config.toml
config/         settings.yaml · lexicon.yaml · learned_aliases.yaml
data/input/     the two given workbooks;  data/samples/  edge-case extract
scripts/        make_edge_cases.py;  docs/  Approach.pdf + its generator
tests/          pytest suite
```

## 12. Assumptions

* The `.xls` inputs are `.xlsx` inside. Files are recognised by content (zip signature); a genuine legacy `.xls` gets a clear "save as .xlsx" error.
* Farmer **Sale Price and MRP are per farmer pack** (Pack Size × Unit).
* Catalogue stock is counted in packs of the variant (`quantity` + `unit`).
* When Count of Pack is consistent with Delivered ÷ Pack Size it is the pack count. When it is not, the row goes to review.
* Range-based piece estimates round to the nearest whole piece.
* Rows in *Not Used* (retired listings) can match, with a lower category score.
* A generic farmer name (`Banana`) is never auto-matched to a specific variety (`Karpooravalli Banana`). A reviewer approves it once and the alias is learned.
* Prices are written with two decimals at most, and whole numbers stay integers, as in the source.
* The ledger guards **stock** (the non-idempotent field). Re-running a file re-sets the same prices, which is harmless.

## 13. Limitations

* The lexicon is curated. An unseen transliteration falls back to fuzzy matching and then to review; the learning loop narrows this gap over time.
* openpyxl preserves values, styles, widths, filters and validation, but it drops workbook features it does not model (e.g. some extensions, charts, images). The integrity check compares everything openpyxl can read. The given catalogue uses none of the unsupported features.
* The ledger is a JSON file and does not handle concurrent runs.
* Thresholds were set from the given data and the edge cases. A larger labelled history should be used to recalibrate them.

## 14. Future work

* **Optional embedding / LLM tie-breaker plugin** for the REVIEW band only. It would re-rank the top candidates with a semantic model, but it could never override hard blocks, the unit rules or the integrity check, and its rationale would be added to the reason string.
* **Read and write directly through the store API** instead of spreadsheets, using the same pipeline with a different reader/updater pair.
* Threshold calibration from reviewer decisions (precision/recall per band), and per-farmer alias namespaces.
* A cost-price margin check, plus alerts on unusual price swings.

## 15. Tools

Python 3.10+, **openpyxl** (read/write in place, report formatting), **rapidfuzz** (token_set_ratio, WRatio, typo correction), **scipy** (Hungarian assignment), **pandas** (UI tables), **PyYAML** (configuration), **Streamlit** (UI), **pytest**, **reportlab** (docs/Approach.pdf).
