#!/usr/bin/env python3
"""Formula assembler (new in improved B).

Uses word bboxes to keep Greek glyphs and to recover sub/superscript semantics:
a word whose glyph height is < 80% of the line's median height and whose baseline
is lower/higher than the line's main baseline is emitted as `_{...}` / `^{...}`.
"""

import sys

sys.dont_write_bytecode = True

import argparse  # noqa: E402
import json  # noqa: E402
import re  # noqa: E402
from pathlib import Path  # noqa: E402

from bboxlib import extract_pages, median  # noqa: E402

MATH_CHARS = set("αβγδεζηθικλμνξοπρστυφχψωΣΔΠΩ≤≥√±·×−∑∏∫≈≠∝∂∞")
OPERATORS = {"=", "+", "-", "≤", "≥", "√", "Σ", "±", "≈", "≠"}
NUMBER_RE = re.compile(r"^\((\d+(?:\.\d+)?)\)$")


def is_prose(tok):
    return bool(re.match(r"^[A-Za-z\u4e00-\u9fff][A-Za-z\u4e00-\u9fff\-]{2,}$", tok))


def join_tokens(tokens):
    """tokens: [(x0,x1,text,kind)] kind in main/sub/sup."""
    out = ""
    prev_x1 = None
    for x0, x1, text, kind in tokens:
        if kind == "sub":
            out += "_{%s}" % text
        elif kind == "sup":
            out += "^{%s}" % text
        else:
            if out and prev_x1 is not None and x0 - prev_x1 > 1.2:
                out += " "
            out += text
        prev_x1 = x1
    return out


def page_lines(words):
    if not words:
        return []
    heights = [w.h for w in words if w.h > 0]
    med = median(heights)
    big = [w for w in words if w.h >= 0.8 * med]
    small = [w for w in words if w.h < 0.8 * med]
    if not big:
        return []
    big.sort(key=lambda w: (w.y1, w.x0))
    lines, cur = [], [big[0]]
    for w in big[1:]:
        if abs(w.y1 - cur[0].y1) <= 2.2:
            cur.append(w)
        else:
            lines.append(sorted(cur, key=lambda z: z.x0))
            cur = [w]
    lines.append(sorted(cur, key=lambda z: z.x0))
    for w in small:
        best, best_d = None, 6.0
        for ln in lines:
            d = abs(w.y1 - ln[0].y1)
            if d < best_d:
                best, best_d = ln, d
        if best is not None:
            best.append(w)
    return lines


def classify_small(word, main_y):
    # pdftotext y grows downward: a subscript sits lower on the page (bigger y).
    if word.y1 > main_y + 0.8:
        return "sub"
    if word.y1 < main_y - 0.8:
        return "sup"
    return "main"


def extract_formulas(pdf_path):
    pages = extract_pages(pdf_path)
    formulas = []
    for page in pages:
        if not page.words:
            continue
        lines = page_lines(page.words)
        candidates = []
        for ln in lines:
            if len(ln) < 2:
                continue
            tokens = [w.text for w in sorted(ln, key=lambda z: z.x0)]
            text = " ".join(tokens)
            nums = [w for w in ln if NUMBER_RE.match(w.text)]
            has_number = any(float(NUMBER_RE.match(w.text).group(1)) <= 99 for w in nums)
            right_edge = any(float(NUMBER_RE.match(w.text).group(1)) <= 99
                             and w.x0 > page.width * 0.55 for w in nums)
            math_hits = sum(1 for ch in text if ch in MATH_CHARS)
            op_hits = sum(1 for t in tokens if t in OPERATORS)
            prose = sum(1 for t in tokens if is_prose(t))
            prose_ratio = prose / max(1, len(tokens))
            reference_like = bool(re.search(r"\b(?:19|20)\d{2}\b|et al\.|pp\.", text))
            looks_math = has_number and right_edge and (math_hits >= 1 or op_hits >= 2)
            if looks_math and not reference_like and prose_ratio <= 0.35:
                candidates.append(ln)
        for ln in candidates:
            ordered = sorted(ln, key=lambda z: z.x0)
            main_y = median([w.y1 for w in ordered if w.h >= 0.8 * median([z.h for z in ordered])])
            tokens = []
            for w in ordered:
                kind = "main"
                if w.h < 0.8 * median([z.h for z in ordered]):
                    kind = classify_small(w, main_y)
                tokens.append((w.x0, w.x1, w.text, kind))
            number = ""
            for w in ordered:
                m = NUMBER_RE.match(w.text)
                if m and float(m.group(1)) <= 99:
                    number = "(%s)" % m.group(1)
            text = join_tokens(tokens)
            if not number:
                continue
            formulas.append({
                "formula_id": "f%d" % (len(formulas) + 1),
                "page": page.num,
                "number": number,
                "text": text,
                "bbox": [round(min(w.x0 for w in ordered), 2), round(min(w.y0 for w in ordered), 2),
                         round(max(w.x1 for w in ordered), 2), round(max(w.y1 for w in ordered), 2)],
            })
    return {"engine": "pdftotext_words", "formulas": formulas}


def main():
    parser = argparse.ArgumentParser(description="Assemble formulas with sub/superscripts.")
    parser.add_argument("pdf", help="Input PDF path")
    parser.add_argument("--out", default="/app/work/formulas.json", help="Output JSON path")
    args = parser.parse_args()
    pdf_path = Path(args.pdf)
    if not pdf_path.exists():
        print(json.dumps({"error": f"File not found: {pdf_path}"}), file=sys.stderr)
        sys.exit(1)
    result = extract_formulas(pdf_path)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Formulas written to {out_path} ({len(result['formulas'])} found)")


if __name__ == "__main__":
    sys.exit(main())
