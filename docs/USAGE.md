# Literature PDF Parser — Usage Guide

## 1. Overview
`literature-pdf-parser` turns a scientific PDF into an evidence-backed structured result
(`sections` / `tables` / `formulas` / `qa`). It handles single-, double- and multi-column layouts
(gutter detection + full-width band segmentation), merged table headers (`colspan`), cross-page
continuations, formula sub/superscripts, and scanned pages, while every element keeps its
`page` and `bbox` provenance.

## 2. One-command pipeline (`scripts/run_all.py`)

```bash
python -B /skills/weekly-skill/scripts/run_all.py \
  --case /input/case.json --pdf /input/paper.pdf \
  --work /app/work --out /app/output/result.json
```

`-B` is recommended: it keeps the skill directory free of `__pycache__`.

### What it writes
| Path | Content |
|---|---|
| `/app/work/triage.json` | encryption, page count, per-page char density, `scanned_pages`, available tools |
| `/app/work/layout.json` | reading-order blocks with `page`/`bbox` |
| `/app/work/tables.json` | tables with `columns`, `records`, `colspan`, `continuation` |
| `/app/work/formulas.json` | formulas with `_{...}` / `^{...}` and equation numbers |
| `/app/work/pages_text.json` | per-page concatenated text (used for snippet checks) |
| `/app/output/result.json` | draft result: structure filled, `qa` still empty |

### Failure behaviour
* Missing / corrupt / encrypted PDF: `run_all.py` never raises an uncaught exception. It writes
  `result.json` with `status: "failed"`, the concrete reason in `uncertainties`, and exits 2 or 3.
  Whatever steps did succeed stay in `--work`.
* `table_extractor.py` / `formula_extractor.py` failing is non-fatal: the pipeline keeps going,
  records a warning in `uncertainties` / `limitations`, and still writes the result.

## 3. What the agent does next (about 3–5 steps)

1. Read `/app/work/layout.json` and answer every `case.json` question:
   `{id, question, answer, evidence: {page, snippet}}`; `snippet` must be **contiguous original
   text of that page**.
2. Cross-check tables with `/app/work/tables.json`. Every table carries `columns` (merged headers
   already expanded, e.g. `"400 K Conv."`) and `records` (`{column: value}` per row) — quote
   `records` instead of counting numbers by position. `colspan` and `continuation`
   (`continued_from` / `continued_to`) are already resolved.
3. Cross-check formulas with `/app/work/formulas.json`; `_{...}` is a subscript, `^{...}` a superscript.
4. Pages listed in `triage.json` → `scanned_pages` have no text layer: render with
   `pdftoppm -r 200 -png -f <p> -l <p> in.pdf out/` (or `scripts/ocr_fallback.py`) and transcribe
   visually; mark anything transcribed that way in `uncertainties` ("visual transcription"). Do not
   present it as text-verifiable evidence.
5. Re-run the validator; when it passes, set `status` to `success` or keep `partial` and state the gap.

## 4. Individual steps (optional)

```bash
python -B scripts/pdf_triage.py       /input/paper.pdf --out /app/work/triage.json
python -B scripts/layout_parser.py    /input/paper.pdf --out /app/work/layout.json
python -B scripts/table_extractor.py  /input/paper.pdf --out /app/work/tables.json
python -B scripts/formula_extractor.py /input/paper.pdf --out /app/work/formulas.json
python -B scripts/ocr_fallback.py     /input/paper.pdf --pages 1,3-4 --out-dir /app/work/ocr --dpi 200
```

### Validation

```bash
python -B scripts/validate_result.py /app/output/result.json \
  --case /input/case.json --triage /app/work/triage.json --layout /app/work/layout.json
```

`--pages-text /app/work/pages_text.json` is accepted as an alias of `--layout` for older scripts.

The validator checks: contract fields present, every case question answered, `evidence.page` inside
the page range, `snippet` a contiguous substring of that page's text (image-only pages only warn),
table cells inside declared dimensions, formulas carrying a number and a page. Exit code 1 lists
the exact problems.

## 5. Examples

| File | Note |
|---|---|
| `examples/sample_case.json` | dict-shaped `output_contract` (`{"required_fields": [...]}`) |
| `examples/sample_result.json` | **示例输出（示意，非正式案例结果）** — trimmed from a real `run_all.py` run so the key set matches production output |

## 6. Known limitations

* No embedded OCR engine: scanned pages must be transcribed visually by the agent.
* `rowspan` is not inferred from ruling lines; only `colspan` and `header_rows` are recovered.
* Formula detection requires the equation number to sit on the right margin (`x > 55%` of page
  width); numbered equations inside a narrow left column can be missed. Unnumbered display
  equations are not emitted.
* Real-paper table precision is not calibrated yet. On `bert.pdf` the extractor yields 13 candidate
  tables and on `transformer.pdf` 5 (down from 27 / 9 after the precision gates); figure labels and
  two-column label grids still produce false positives, and vertically-typeset table headers are
  merged crudely. Every table is therefore reported with `confidence: "medium"`.
* Chinese / bilingual documents and rotated or low-resolution scans are untested.

## 7. Regression

```bash
# attack case: expect 2 tables, 2 formulas, 15 sections, exit 2 (qa pending)
python -B scripts/run_all.py --case samples/case.json --pdf samples/attack.pdf \
  --work work/fix_a --out work/fix_a.json

# corrupt PDF: expect result.json with status=failed and no traceback
python -B scripts/run_all.py --case samples/case.json \
  --pdf samples/gpt3.pdf \
  --work work/fix_gpt3 --out work/fix_gpt3.json
```
