#!/usr/bin/env python3
"""Shared word/line extraction from `pdftotext -bbox-layout` for the improved B skill."""

import subprocess
import xml.etree.ElementTree as ET


class Word:
    __slots__ = ("x0", "y0", "x1", "y1", "text")

    def __init__(self, x0, y0, x1, y1, text):
        self.x0, self.y0, self.x1, self.y1, self.text = x0, y0, x1, y1, text

    @property
    def cx(self):
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self):
        return (self.y0 + self.y1) / 2.0

    @property
    def h(self):
        return self.y1 - self.y0

    def __repr__(self):
        return "Word(%s @%.1f,%.1f)" % (self.text, self.x0, self.y0)


class Page:
    __slots__ = ("num", "width", "height", "words")

    def __init__(self, num, width, height, words):
        self.num, self.width, self.height, self.words = num, width, height, words


NS = {"x": "http://www.w3.org/1999/xhtml"}


def extract_pages(pdf_path):
    """Return [Page] with word bboxes; empty list when no text layer exists."""
    res = subprocess.run(
        ["pdftotext", "-bbox-layout", str(pdf_path), "-"],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if res.returncode != 0 or not res.stdout.strip():
        return []
    root = ET.fromstring(res.stdout)
    pages = []
    for idx, page_el in enumerate(root.findall(".//x:page", NS), start=1):
        w = float(page_el.attrib.get("width", 612))
        h = float(page_el.attrib.get("height", 792))
        words = []
        for w_el in page_el.findall(".//x:word", NS):
            text = (w_el.text or "").strip()
            if not text:
                continue
            try:
                words.append(Word(
                    float(w_el.attrib["xMin"]), float(w_el.attrib["yMin"]),
                    float(w_el.attrib["xMax"]), float(w_el.attrib["yMax"]), text,
                ))
            except (KeyError, ValueError):
                continue
        words.sort(key=lambda x: (x.y0, x.x0))
        pages.append(Page(idx, w, h, words))
    return pages


def median(values):
    values = sorted(values)
    if not values:
        return 0.0
    n = len(values)
    return values[n // 2] if n % 2 else (values[n // 2 - 1] + values[n // 2]) / 2.0


def cluster_lines(words, tol=3.0):
    """Group words into visual lines by baseline (y1), tolerating sub/superscripts."""
    if not words:
        return []
    ordered = sorted(words, key=lambda w: (w.y1, w.x0))
    lines, cur, cur_y = [], [ordered[0]], ordered[0].y1
    for w in ordered[1:]:
        if abs(w.y1 - cur_y) <= tol:
            cur.append(w)
            cur_y = max(cur_y, w.y1)
        else:
            lines.append(sorted(cur, key=lambda z: z.x0))
            cur, cur_y = [w], w.y1
    lines.append(sorted(cur, key=lambda z: z.x0))
    return lines


def line_text(words):
    return " ".join(w.text for w in sorted(words, key=lambda z: z.x0))


def cells_from_line(words, gap=10.0):
    """Split one line into cells on horizontal gaps > gap points."""
    ordered = sorted(words, key=lambda z: z.x0)
    if not ordered:
        return []
    cells = [[ordered[0]]]
    for w in ordered[1:]:
        if w.x0 - max(z.x1 for z in cells[-1]) > gap:
            cells.append([w])
        else:
            cells[-1].append(w)
    return [{"x0": min(z.x0 for z in c), "x1": max(z.x1 for z in c),
             "y0": min(z.y0 for z in c), "y1": max(z.y1 for z in c),
             "text": " ".join(z.text for z in c)} for c in cells]
