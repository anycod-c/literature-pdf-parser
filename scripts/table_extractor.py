#!/usr/bin/env python3
"""Table extractor (improved B): column-aware rows, merged headers, cross-page continuation.

Root cause of the shipped bug: the fallback grouped words into lines across the
whole page width, so the left column's prose lines interleaved with the right
column's table rows.  This version first detects the central gutter, then builds
rows inside each column band, so interleaving cannot happen.  Header cells that
overlap several inferred columns become colspan=2/3 cells; a caption containing
"continued" (or a table at the very top of a page with the same shape) is flagged
as a continuation of the previous page's table.
"""

import sys

sys.dont_write_bytecode = True

import argparse  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
from pathlib import Path  # noqa: E402

from bboxlib import cells_from_line, extract_pages, median  # noqa: E402

CAPTION_RE = re.compile(r"^(?:Table|Tab\.?|Figure|Fig\.?)\s*\d+", re.IGNORECASE)
FIGURE_RE = re.compile(r"^(?:Figure|Fig\.?)\s*\d+", re.IGNORECASE)
NUM_RE = re.compile(r"[-+]?\d+(?:[.,]\d+)?%?")


def find_gutter(words, page_w, page_h):
    """Find the central column gutter as the widest very-low-coverage x band.

    Uses an absolute low-coverage threshold instead of requiring a perfectly
    empty gap, so a few cross-column headings or figures do not defeat it.
    """
    body = [w for w in words if page_h * 0.22 < w.y0 < page_h * 0.92]
    if len(body) < 40:
        return None
    lo, hi = int(page_w * 0.28), int(page_w * 0.72)
    cov = [0] * (hi + 2)
    for w in body:
        a = max(lo, int(w.x0))
        b = min(hi, int(w.x1) + 1)
        for k in range(a, b):
            cov[k] += 1
    if max(cov[lo:hi + 1]) == 0:
        return None
    best, start = (0, None), None
    for k in range(lo, hi + 2):
        if cov[k] <= 3:
            if start is None:
                start = k
        else:
            if start is not None and k - start > best[0]:
                best = (k - start, (start, k))
            start = None
    if start is not None and hi + 1 - start > best[0]:
        best = (hi + 1 - start, (start, hi + 1))
    if best[0] < 8:
        return None
    gx0, gx1 = best[1]
    left_n = sum(1 for w in body if w.x1 <= gx0)
    right_n = sum(1 for w in body if w.x0 >= gx1)
    if left_n < len(body) * 0.2 or right_n < len(body) * 0.2:
        return None
    return (gx0, gx1)


def bands_for(words, page_w, page_h):
    gutter = find_gutter(words, page_w, page_h)
    if not gutter:
        return {"full": words}
    gx0, gx1 = gutter
    left, right, span = [], [], []
    for w in words:
        if w.x0 < gx0 - 2 and w.x1 > gx1 + 2:
            span.append(w)
        elif (w.x0 + w.x1) / 2 < (gx0 + gx1) / 2:
            left.append(w)
        else:
            right.append(w)
    out = {}
    if left:
        out["left"] = left
    if right:
        out["right"] = right
    if span:
        out["span"] = span
    return out


def rows_in_band(words):
    """Cluster words into rows (y) then cells (x gap)."""
    if not words:
        return []
    words = sorted(words, key=lambda w: (w.y0, w.x0))
    rows, cur = [], [words[0]]
    for w in words[1:]:
        if abs(w.y0 - cur[0].y0) <= 3.0:
            cur.append(w)
        else:
            rows.append(sorted(cur, key=lambda z: z.x0))
            cur = [w]
    rows.append(sorted(cur, key=lambda z: z.x0))
    return [{"y0": min(w.y0 for w in r), "y1": max(w.y1 for w in r),
             "cells": cells_from_line(r, gap=6.5)} for r in rows]


def column_starts(rows):
    """Derive column starts from *data* rows (rows containing a pure number).

    Header rows in real papers often sit on slightly different x positions than
    the body cells, so they must not define the grid.
    """
    def has_number(r):
        return any(NUM_RE.fullmatch(c["text"].strip()) for c in r["cells"])

    digit_rows = [r for r in rows if has_number(r)]
    if not digit_rows:
        digit_rows = rows
    counts = [len(r["cells"]) for r in digit_rows]
    if not counts:
        return []
    mode = max(set(counts), key=counts.count)
    starts = []
    for r in digit_rows:
        if len(r["cells"]) == mode:
            for c in r["cells"]:
                starts.append(round(c["x0"], 1))
    if not starts:
        return []
    starts.sort()
    clusters = [[starts[0]]]
    for s in starts[1:]:
        if s - clusters[-1][-1] <= 4.0:
            clusters[-1].append(s)
        else:
            clusters.append([s])
    return [median(c) for c in clusters]


def assign_cells(row, edges):
    out = []
    for c in row["cells"]:
        lo, hi = c["x0"], c["x1"]
        hits = [i for i in range(len(edges) - 1) if min(hi, edges[i + 1]) - max(lo, edges[i]) > 1.0]
        if not hits:
            cen = (lo + hi) / 2
            hits = [min(range(len(edges) - 1), key=lambda i: abs(cen - (edges[i] + edges[i + 1]) / 2))]
        out.append({"col": hits[0], "colspan": len(hits), "text": c["text"],
                    "bbox": [round(lo, 2), round(c["y0"], 2), round(hi, 2), round(c["y1"], 2)]})
    return out


def extract_band(rows, page_idx, page_h, prev_table, band_name):
    tables = []
    i = 0
    t_idx = 0
    while i < len(rows):
        if len(rows[i]["cells"]) < 2:
            i += 1
            continue
        j = i
        while j < len(rows) and len(rows[j]["cells"]) >= 2:
            j += 1
        run = rows[i:j]
        enough = len(run) >= 2 and sum(1 for r in run if len(r["cells"]) >= 3) >= 1
        if not enough:
            i = j
            continue
        starts = column_starts(run)
        if len(starts) < 2:
            i = j
            continue
        xs = [c["x1"] for r in run for c in r["cells"]]
        edges = starts + [max(xs) + 4]
        n_cols = len(edges) - 1
        grid, flat = [], []
        for r in run:
            if len(r["cells"]) == n_cols:
                # a full-width header row: map cells 1:1 left-to-right
                cells = [{"col": i, "colspan": 1, "text": c["text"],
                          "bbox": [round(c["x0"], 2), round(c["y0"], 2),
                                   round(c["x1"], 2), round(c["y1"], 2)]}
                         for i, c in enumerate(r["cells"])]
            else:
                cells = assign_cells(r, edges)
            for c in cells:
                flat.append(c)
            grid.append(cells)
        n_cols = len(edges) - 1
        top = min(r["y0"] for r in run)

        # Caption must be resolved before the precision gates: a figure region is
        # never a table, and that check needs the caption above the block.
        caption = ""
        for r in rows:
            if r["y1"] < top - 2 and top - r["y1"] < 34 and len(r["cells"]) == 1:
                if CAPTION_RE.match(r["cells"][0]["text"]):
                    caption = r["cells"][0]["text"]
        if FIGURE_RE.match(caption.strip()):
            i = j
            continue

        # Precision gate: a real numeric table needs >= 2 data rows that each carry
        # >= 2 pure numbers.  Two-cell prose lines and figure labels fail this.
        numeric_rows = sum(
            1 for r in grid if sum(1 for c in r if NUM_RE.fullmatch(c["text"].strip())) >= 2)
        if len(grid) < 2 or numeric_rows < 2:
            i = j
            continue
        header_rows = 0
        for r in grid:
            has_number = any(re.fullmatch(r"[-+]?\d+(?:\.\d+)?%?", c["text"].strip()) for c in r)
            if len(r) < n_cols or not has_number:
                header_rows += 1
            else:
                break
        columns = []
        for c in range(n_cols):
            parts = []
            for ri in range(min(header_rows, len(grid))):
                for cell in grid[ri]:
                    if cell["col"] <= c < cell["col"] + cell["colspan"]:
                        t = cell["text"].strip()
                        if t and t not in parts:
                            parts.append(t)
            columns.append(" ".join(parts) if parts else "col_%d" % (c + 1))
        seen = {}
        for ci, nm in enumerate(columns):
            if nm in seen:
                seen[nm] += 1
                columns[ci] = "%s #%d" % (nm, seen[nm])
            else:
                seen[nm] = 1
        records = []
        for ri in range(header_rows, len(grid)):
            rec = {}
            for cell in grid[ri]:
                if cell["col"] < len(columns):
                    rec[columns[cell["col"]]] = cell["text"]
            if rec:
                records.append({"row": ri - header_rows, "values": rec})
        x0 = min(c["bbox"][0] for c in flat)
        x1 = max(c["bbox"][2] for c in flat)
        bbox = [round(x0, 2), round(top, 2), round(x1, 2), round(max(r["y1"] for r in run), 2)]

        is_cont = False
        if re.search(r"continu", caption, re.IGNORECASE):
            is_cont = True
        elif prev_table and top < page_h * 0.30 and prev_table["n_cols"] == n_cols:
            is_cont = True

        t_idx += 1
        tables.append({
            "table_id": f"p{page_idx}_{band_name}_t{t_idx}",
            "page": page_idx,
            "bbox": bbox,
            "caption": caption,
            "n_rows": len(grid),
            "n_cols": n_cols,
            "header_rows": header_rows,
            "is_continuation": is_cont,
            "columns": columns,
            "records": records,
            "cells": [
                {"row": ri, "col": c["col"], "rowspan": 1, "colspan": c["colspan"],
                 "text": c["text"], "bbox": c["bbox"]}
                for ri, r in enumerate(grid) for c in r
            ],
        })
        i = j
    return tables


def extract_tables_pdftotext(pdf_path):
    pages = extract_pages(pdf_path)
    tables, prev = [], None
    for page in pages:
        if not page.words:
            continue
        bands = bands_for(page.words, page.width, page.height)
        page_tables = []
        for name, words in bands.items():
            rows = rows_in_band(words)
            page_tables.extend(extract_band(rows, page.num, page.height, prev, name))
        page_tables.sort(key=lambda t: t["bbox"][1])
        for t in page_tables:
            prev = t
        tables.extend(page_tables)
    return {"engine": "pdftotext_bbox", "tables": tables}


def extract_tables_pdfplumber(pdf_path):
    import pdfplumber

    tables_out = []
    prev_page = prev_cols = None
    with pdfplumber.open(str(pdf_path)) as pdf:
        for page_idx, page in enumerate(pdf.pages, start=1):
            for t_idx, tbl in enumerate(page.find_tables(), start=1):
                rows = [[(c or "").strip() for c in r] for r in tbl.extract() if r]
                if not rows:
                    continue
                col_count = max(len(r) for r in rows)
                bbox = [round(v, 2) for v in tbl.bbox]
                cells = []
                for ri, row in enumerate(rows):
                    for ci, txt in enumerate(row):
                        if txt:
                            cells.append({"row": ri, "col": ci, "rowspan": 1, "colspan": 1, "text": txt})
                tables_out.append({
                    "table_id": f"p{page_idx}_t{t_idx}", "page": page_idx, "bbox": bbox,
                    "caption": "", "n_rows": len(rows), "n_cols": col_count,
                    "header_rows": 1, "is_continuation": False, "cells": cells,
                })
                prev_page, prev_cols = page_idx, col_count
    return {"engine": "pdfplumber", "tables": tables_out}


def extract_tables(pdf_path):
    try:
        import pdfplumber  # noqa: F401
        return extract_tables_pdfplumber(pdf_path)
    except ImportError:
        return extract_tables_pdftotext(pdf_path)


def main():
    parser = argparse.ArgumentParser(description="Extract tables from PDF (improved).")
    parser.add_argument("pdf", help="Input PDF path")
    parser.add_argument("--out", default="/app/work/tables.json", help="Output JSON path")
    args = parser.parse_args()
    pdf_path = Path(args.pdf)
    if not pdf_path.exists():
        print(json.dumps({"error": f"File not found: {pdf_path}"}), file=sys.stderr)
        sys.exit(1)
    result = extract_tables(pdf_path)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Tables written to {out_path} ({len(result['tables'])} found)")


if __name__ == "__main__":
    sys.exit(main())
