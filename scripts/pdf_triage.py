#!/usr/bin/env python3
"""PDF Triage & Capability Probing for Scientific Literature Parsing."""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path


def probe_tools() -> dict:
    tools = {
        "fitz": False,
        "pdfplumber": False,
        "pdftotext": shutil.which("pdftotext") is not None,
        "pdftoppm": shutil.which("pdftoppm") is not None,
        "pdfinfo": shutil.which("pdfinfo") is not None,
        "tesseract": shutil.which("tesseract") is not None,
    }
    try:
        import fitz  # noqa: F401
        tools["fitz"] = True
    except ImportError:
        pass
    try:
        import pdfplumber  # noqa: F401
        tools["pdfplumber"] = True
    except ImportError:
        pass
    return tools


def triage_with_fitz(pdf_path: Path) -> dict:
    import fitz

    doc = fitz.open(str(pdf_path))
    if doc.is_encrypted:
        return {
            "encrypted": True,
            "page_count": len(doc),
            "pages": [],
            "summary": {"status": "encrypted", "recommended_pipeline": "abort_or_decrypt"},
        }

    pages_info = []
    scanned_pages = []
    multi_col_pages = []

    for idx, page in enumerate(doc, start=1):
        rect = page.rect
        blocks = page.get_text("blocks")
        text_blocks = [b for b in blocks if b[6] == 0 and b[4].strip()]
        char_count = sum(len(b[4].strip()) for b in text_blocks)
        image_count = len(page.get_images(full=True))

        is_scanned = char_count < 40
        if is_scanned:
            scanned_pages.append(idx)

        # Simple 2-column heuristic: check if blocks cluster on both left and right halves
        mid_x = rect.width / 2.0
        left_blocks = [b for b in text_blocks if b[2] < mid_x + 20]
        right_blocks = [b for b in text_blocks if b[0] > mid_x - 20]
        is_multi_col = len(left_blocks) >= 2 and len(right_blocks) >= 2
        if is_multi_col:
            multi_col_pages.append(idx)

        pages_info.append({
            "page": idx,
            "width": round(rect.width, 2),
            "height": round(rect.height, 2),
            "char_count": char_count,
            "text_block_count": len(text_blocks),
            "image_count": image_count,
            "is_scanned": is_scanned,
            "is_multi_column": is_multi_col,
        })

    return {
        "encrypted": False,
        "page_count": len(doc),
        "pages": pages_info,
        "summary": {
            "status": "ok",
            "scanned_pages": scanned_pages,
            "multi_column_pages": multi_col_pages,
            "needs_ocr": len(scanned_pages) > 0,
            "recommended_pipeline": "hybrid_ocr" if scanned_pages else "text_layout",
        },
    }


def triage_with_cli(pdf_path: Path) -> dict:
    page_count = 0
    encrypted = False
    if shutil.which("pdfinfo"):
        res = subprocess.run(["pdfinfo", str(pdf_path)], capture_output=True, text=True)
        for line in res.stdout.splitlines():
            if line.startswith("Pages:"):
                page_count = int(line.split(":", 1)[1].strip())
            elif line.startswith("Encrypted:") and "yes" in line.lower():
                encrypted = True

    pages_info = []
    scanned_pages = []
    if not encrypted and page_count > 0 and shutil.which("pdftotext"):
        for idx in range(1, page_count + 1):
            res = subprocess.run(
                ["pdftotext", "-f", str(idx), "-l", str(idx), str(pdf_path), "-"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            char_count = len(res.stdout.strip())
            is_scanned = char_count < 40
            if is_scanned:
                scanned_pages.append(idx)
            pages_info.append({
                "page": idx,
                "char_count": char_count,
                "is_scanned": is_scanned,
            })

    needs_ocr = len(scanned_pages) > 0
    return {
        "encrypted": encrypted,
        "page_count": page_count,
        "pages": pages_info,
        "summary": {
            "status": "encrypted" if encrypted else "cli_fallback",
            "scanned_pages": scanned_pages,
            "needs_ocr": needs_ocr,
            "recommended_pipeline": "ocr_or_vision" if needs_ocr else "pdftotext_bbox",
        },
    }


def main():
    parser = argparse.ArgumentParser(description="Triage a scientific PDF.")
    parser.add_argument("pdf", help="Path to input PDF")
    parser.add_argument("--out", default="/app/work/triage.json", help="Output JSON path")
    args = parser.parse_args()

    pdf_path = Path(args.pdf)
    if not pdf_path.exists():
        print(json.dumps({"error": f"File not found: {pdf_path}"}), file=sys.stderr)
        sys.exit(1)

    tools = probe_tools()
    if tools["fitz"]:
        report = triage_with_fitz(pdf_path)
    else:
        report = triage_with_cli(pdf_path)

    report["file"] = str(pdf_path)
    report["tools"] = tools

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Triage written to {out_path}")


if __name__ == "__main__":
    main()
