#!/usr/bin/env python3
"""Layout-aware parser (improved B): multi-column reading order + header/footer filter.

Improvements over the shipped version:
  * explicit utf-8 decoding of pdftotext output (was GBK-dependent on Windows);
  * section heading regex no longer swallows affiliations / "400 K" header rows;
  * reading order uses a column gutter derived from narrow blocks plus horizontal
    bands anchored on full-width blocks (title/abstract), which fixes the
    "abstract body before its heading" bug and keeps cross-column blocks in place.
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

HEADING_RE = re.compile(
    r"^(?:\d+(?:\.\d+)*\.?\s+[A-Z][A-Za-z\-]{1,}|"
    r"(?:Abstract|Introduction|Related Work|Background|Methods?|Methodology|"
    r"Experiments?|Results?|Discussion|Conclusions?|References|Acknowledg|Appendix)\b.*)",
    re.IGNORECASE,
)
CAPTION_RE = re.compile(r"^(?:Fig(?:ure)?\.?|Table|Tab\.?|Algorithm|Scheme)\s*\d+", re.IGNORECASE)
FORMULA_NUM_RE = re.compile(r"\(\d+(?:\.\d+)?\)\s*$")
AFFIL_RE = re.compile(
    r"(University|Universit|Institute|Department|Laborator|School|College|Academy|"
    r"Inc\.|Ltd\.|Research Center|Centre)", re.IGNORECASE)
NAMED_HEADING_RE = re.compile(
    r"^(Abstract|References|Acknowledg(e)?ments?|Appendix)\b", re.IGNORECASE)


def classify_block(text, y0, page_h, is_first_page):
    t = text.strip()
    if not t:
        return "empty"
    if y0 < page_h * 0.055 and len(t) < 160:
        return "header"
    if y0 > page_h * 0.94 and (re.fullmatch(r"\d+", t) or len(t) < 100):
        return "footer"
    if CAPTION_RE.match(t):
        return "caption"
    if FORMULA_NUM_RE.search(t) and len(t) < 220:
        return "formula"
    if y0 > page_h * 0.88 and re.match(r"^(?:\d+|\*|†|‡)", t) and len(t) < 200:
        return "footnote"
    if re.match(r"^Abstract\b", t, re.IGNORECASE):
        return "abstract"
    if re.match(r"^References\b", t, re.IGNORECASE):
        return "references_heading"
    if NAMED_HEADING_RE.match(t) and len(t) < 80:
        return "heading"
    if HEADING_RE.match(t) and len(t) < 120 and not AFFIL_RE.search(t):
        # a section number is 1-2 digits / dotted numbers, not "2024."
        m = re.match(r"^(\d+(?:\.\d+)*)", t)
        if m and "." not in m.group(1) and int(m.group(1)) > 60:
            return "body"
        return "heading"
    if is_first_page and y0 < page_h * 0.22 and len(t) < 220 and not t.endswith((".", ":", ",")):
        return "title"
    return "body"


def detect_gutter(blocks, page_w, page_h):
    """Find the central column gutter from *narrow* blocks (full-width blocks excluded)."""
    narrow = []
    for b in blocks:
        x0, y0, x1, y1 = b["bbox"]
        if (x1 - x0) >= page_w * 0.45:
            continue
        if y0 < page_h * 0.20 or y1 > page_h * 0.94:
            continue
        narrow.append(b)
    left = [b for b in narrow if (b["bbox"][0] + b["bbox"][2]) / 2 < page_w / 2]
    right = [b for b in narrow if (b["bbox"][0] + b["bbox"][2]) / 2 >= page_w / 2]
    if len(left) < 3 or len(right) < 3:
        return None
    gx0 = max(b["bbox"][2] for b in left)
    gx1 = min(b["bbox"][0] for b in right)
    if gx1 - gx0 >= 6:
        return (gx0, gx1)
    return None


def build_reading_order(blocks, page_w, page_h):
    blocks = [b for b in blocks if b["type"] != "empty"]
    if not blocks:
        return []
    gutter = detect_gutter(blocks, page_w, page_h)
    if not gutter:
        return sorted(blocks, key=lambda b: (round(b["bbox"][1], 1), round(b["bbox"][0], 1)))
    gx0, gx1 = gutter
    spans, left, right = [], [], []
    for b in blocks:
        x0, y0, x1, y1 = b["bbox"]
        if x0 < gx0 - 2 and x1 > gx1 + 2:
            spans.append(b)
        elif (x0 + x1) / 2 < (gx0 + gx1) / 2:
            left.append(b)
        else:
            right.append(b)
    if len(left) < 2 or len(right) < 2:
        return sorted(blocks, key=lambda b: (round(b["bbox"][1], 1), round(b["bbox"][0], 1)))
    spans.sort(key=lambda b: b["bbox"][1])
    left.sort(key=lambda b: b["bbox"][1])
    right.sort(key=lambda b: b["bbox"][1])

    segments = [[] for _ in range(len(spans) + 1)]
    for col, items in ((0, left), (1, right)):
        for b in items:
            band = 0
            for s in spans:
                if s["bbox"][1] < b["bbox"][1]:
                    band += 1
                else:
                    break
            segments[band].append((col, b))

    out = []
    for i, seg in enumerate(segments):
        seg.sort(key=lambda t: (t[0], t[1]["bbox"][1], t[1]["bbox"][0]))
        out.extend(b for _, b in seg)
        if i < len(spans):
            out.append(spans[i])
    return out


def filter_headers_footers(pages_blocks):
    if len(pages_blocks) < 2:
        return pages_blocks
    margin_texts = Counter()
    for p in pages_blocks:
        h = p["height"]
        for b in p["blocks"]:
            y0, y1 = b["bbox"][1], b["bbox"][3]
            if y0 < h * 0.08 or y1 > h * 0.92:
                margin_texts[re.sub(r"\d+", "#", b["text"].strip())] += 1
    repeated = {t for t, c in margin_texts.items() if c >= 2}
    for p in pages_blocks:
        h = p["height"]
        kept = []
        for b in p["blocks"]:
            y0, y1 = b["bbox"][1], b["bbox"][3]
            norm = re.sub(r"\d+", "#", b["text"].strip())
            if (y0 < h * 0.08 or y1 > h * 0.92) and (norm in repeated or re.fullmatch(r"\d+", b["text"].strip())):
                continue
            kept.append(b)
        p["blocks"] = kept
    return pages_blocks


def parse_with_fitz(pdf_path):
    import fitz

    doc = fitz.open(str(pdf_path))
    pages_data = []
    for idx, page in enumerate(doc, start=1):
        w, h = page.rect.width, page.rect.height
        blocks = []
        for b in page.get_text("blocks"):
            if b[6] != 0:
                continue
            text = " ".join(line.strip() for line in b[4].splitlines() if line.strip())
            if not text:
                continue
            bbox = [round(b[0], 2), round(b[1], 2), round(b[2], 2), round(b[3], 2)]
            blocks.append({"page": idx, "bbox": bbox, "text": text,
                           "type": classify_block(text, bbox[1], h, idx == 1)})
        pages_data.append({"page": idx, "width": round(w, 2), "height": round(h, 2), "blocks": blocks})
    pages_data = filter_headers_footers(pages_data)
    for p in pages_data:
        p["blocks"] = build_reading_order(p["blocks"], p["width"], p["height"])
    return pages_data


def parse_with_pdftotext(pdf_path):
    res = subprocess.run(
        ["pdftotext", "-bbox-layout", str(pdf_path), "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if res.returncode != 0:
        raise RuntimeError("pdftotext failed: %s" % res.stderr[:300])
    root = ET.fromstring(res.stdout)
    ns = {"x": "http://www.w3.org/1999/xhtml"}
    pages_data = []
    for idx, page_el in enumerate(root.findall(".//x:page", ns), start=1):
        w = float(page_el.attrib.get("width", 612))
        h = float(page_el.attrib.get("height", 792))
        blocks = []
        for blk in page_el.findall(".//x:block", ns):
            words = [w_el.text for w_el in blk.findall(".//x:word", ns) if w_el.text]
            text = " ".join(words).strip()
            if not text:
                continue
            try:
                bbox = [round(float(blk.attrib["xMin"]), 2), round(float(blk.attrib["yMin"]), 2),
                        round(float(blk.attrib["xMax"]), 2), round(float(blk.attrib["yMax"]), 2)]
            except (KeyError, ValueError):
                continue
            blocks.append({"page": idx, "bbox": bbox, "text": text,
                           "type": classify_block(text, bbox[1], h, idx == 1)})
        pages_data.append({"page": idx, "width": round(w, 2), "height": round(h, 2), "blocks": blocks})
    pages_data = filter_headers_footers(pages_data)
    for p in pages_data:
        p["blocks"] = build_reading_order(p["blocks"], p["width"], p["height"])
    return pages_data


def main():
    parser = argparse.ArgumentParser(description="Layout-aware multi-column PDF parser (improved).")
    parser.add_argument("pdf", help="Input PDF path")
    parser.add_argument("--out", default="/app/work/layout.json", help="Output JSON path")
    args = parser.parse_args()

    pdf_path = Path(args.pdf)
    if not pdf_path.exists():
        print(json.dumps({"error": f"File not found: {pdf_path}"}), file=sys.stderr)
        sys.exit(1)

    engine = None
    try:
        import fitz  # noqa: F401
        engine = "fitz"
        pages = parse_with_fitz(pdf_path)
    except ImportError:
        if shutil.which("pdftotext"):
            engine = "pdftotext"
            try:
                pages = parse_with_pdftotext(pdf_path)
            except Exception as exc:  # corrupt / truncated / unreadable PDF
                print(json.dumps({"error": "pdftotext failed: %s" % str(exc)[:300]}),
                      file=sys.stderr)
                sys.exit(1)
        else:
            print(json.dumps({"error": "Neither fitz nor pdftotext is available."}), file=sys.stderr)
            sys.exit(1)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"engine": engine, "pages": pages},
                                   ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Layout written to {out_path} using {engine}")


if __name__ == "__main__":
    sys.exit(main())
