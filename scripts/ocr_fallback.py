#!/usr/bin/env python3
"""Render scanned or dense-formula PDF pages to PNG and run tesseract OCR if available."""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path


def parse_pages_arg(pages_str: str) -> list:
    pages = []
    for part in pages_str.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            pages.extend(range(int(a), int(b) + 1))
        else:
            pages.append(int(part))
    return sorted(set(pages))


def main():
    parser = argparse.ArgumentParser(description="Render PDF pages and run OCR fallback.")
    parser.add_argument("pdf", help="Input PDF path")
    parser.add_argument("--pages", required=True, help="Comma-separated page numbers or ranges, e.g. 1,2,4-6")
    parser.add_argument("--out-dir", default="/app/work/ocr", help="Directory for rendered PNGs and OCR JSON")
    parser.add_argument("--dpi", type=int, default=200, help="Rendering DPI")
    args = parser.parse_args()

    pdf_path = Path(args.pdf)
    if not pdf_path.exists():
        print(json.dumps({"error": f"File not found: {pdf_path}"}), file=sys.stderr)
        sys.exit(1)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    pages = parse_pages_arg(args.pages)

    has_pdftoppm = shutil.which("pdftoppm") is not None
    has_tesseract = shutil.which("tesseract") is not None

    results = []
    for p in pages:
        prefix = out_dir / f"page_{p:03d}"
        img_path = None
        if has_pdftoppm:
            subprocess.run(
                ["pdftoppm", "-png", "-r", str(args.dpi), "-f", str(p), "-l", str(p), str(pdf_path), str(prefix)],
                check=True,
            )
            candidates = sorted(out_dir.glob(f"page_{p:03d}*.png"))
            if candidates:
                img_path = str(candidates[0])

        ocr_text = ""
        if img_path and has_tesseract:
            res = subprocess.run(["tesseract", img_path, "stdout", "-l", "eng"], capture_output=True, text=True)
            ocr_text = res.stdout.strip()

        results.append({
            "page": p,
            "image_path": img_path,
            "ocr_engine": "tesseract" if (img_path and has_tesseract) else "none_agent_vision_required",
            "text": ocr_text,
        })

    summary_path = out_dir / "ocr_results.json"
    summary_path.write_text(json.dumps({"pages": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"OCR/render results written to {summary_path}")


if __name__ == "__main__":
    main()
