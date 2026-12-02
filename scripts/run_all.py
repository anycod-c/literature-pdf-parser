#!/usr/bin/env python3
"""One-command pipeline for the literature-pdf-parser skill.

triage -> layout -> tables -> formulas -> assemble draft result.json -> validate.
The agent then only has to answer the case questions (qa) and review evidence,
which cuts the model-request count from ~15 to ~3-5.

Failure behaviour: a corrupt, encrypted or missing PDF never raises an uncaught
exception.  A result.json is always written; on failure it carries
status="failed" plus the concrete reason in `uncertainties`, while any step that
did succeed keeps its intermediate artefacts under `--work`.
"""

import sys

sys.dont_write_bytecode = True

import argparse  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import subprocess  # noqa: E402
from pathlib import Path  # noqa: E402

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from bboxlib import extract_pages  # noqa: E402


def call(script, *args):
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"  # never leave .pyc next to the skill
    proc = subprocess.run([sys.executable, "-B", str(HERE / script), *args],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env)
    if proc.stdout.strip():
        print(proc.stdout.strip())
    if proc.stderr.strip():
        print(proc.stderr.strip(), file=sys.stderr)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise RuntimeError("%s failed (exit %d): %s"
                           % (script, proc.returncode, tail[-1] if tail else "no stderr"))
    return proc


def load_case(case_path):
    try:
        return json.loads(Path(case_path).read_text(encoding="utf-8"))
    except Exception:
        return {}


def resolve_pdf(case_path, pdf_arg):
    if pdf_arg:
        return Path(pdf_arg)
    case = load_case(case_path)
    for key in ("pdf_path", "file_path", "input_pdf", "pdf"):
        if case.get(key):
            p = Path(case[key])
            return p if p.is_absolute() else (Path(case_path).parent / p)
    for f in case.get("files", []) or []:
        return Path(case_path).parent / f
    raise RuntimeError("cannot resolve PDF path from case.json")


def question_skeletons(case):
    return [{"id": q.get("id"), "question": q.get("question"), "answer": "",
             "evidence": {"page": None, "snippet": ""}}
            for q in (case.get("questions") or [])]


def contract_names(case):
    contract = case.get("output_contract")
    if not contract:
        return ["sections", "tables", "formulas", "qa", "page_count"]
    if isinstance(contract, dict):
        names = contract.get("required_fields") or list(contract.keys())
    else:
        names = list(contract)
    return [n for n in names if isinstance(n, str)]


def apply_contract(result, names, page_count):
    """Ensure every contracted field exists; a dict-shaped contract must not leak
    a top-level `required_fields` key into the result."""
    for name in names:
        if name == "page_count":
            if not result.get("page_count"):
                result["page_count"] = page_count
        else:
            result.setdefault(name, [])
    return result


def write_failure(out_path, case, page_count, message):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    message = str(message)[:400]
    result = {
        "case_id": case.get("case_id", "unknown"),
        "status": "failed",
        "page_count": page_count or 0,
        "sections": [],
        "tables": [],
        "formulas": [],
        "qa": question_skeletons(case),
        "uncertainties": [{"item": "parsing failed", "reason": message}],
        "limitations": ["pipeline aborted before completion; see uncertainties"],
        "change_log": ["failure result written by run_all: %s" % message],
    }
    apply_contract(result, contract_names(case), page_count)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("FAILURE result written to %s: %s" % (out_path, message), file=sys.stderr)
    return out_path


def build_sections(layout):
    secs = []
    for p in layout["pages"]:
        for b in p["blocks"]:
            if b["type"] in ("heading", "abstract", "references_heading"):
                title = b["text"].strip()
                m = re.match(r"^(\d+(?:\.\d+)*)", title)
                level = 1 + m.group(1).count(".") if m else 1
                secs.append({"title": title, "level": level, "page": b["page"], "bbox": b["bbox"]})
    dedup = []
    for s in secs:
        if dedup and dedup[-1]["title"] == s["title"] and dedup[-1]["page"] == s["page"]:
            continue
        dedup.append(s)
    return dedup


def sort_numbered_sections(secs):
    """Repair the section order when column-major extraction puts 4 Conclusion before 3.2."""
    def key(s):
        return tuple(int(x) for x in re.match(r"^(\d+(?:\.\d+)*)", s["title"]).group(1).split("."))
    numbered_idx = [i for i, s in enumerate(secs) if re.match(r"^\d", s["title"])]
    if len(numbered_idx) < 3:
        return secs, False
    keys = [key(secs[i]) for i in numbered_idx]
    if len(set(keys)) != len(keys):
        return secs, False
    numbered_set = set(numbered_idx)
    front = [s for i, s in enumerate(secs)
             if i not in numbered_set and re.match(r"^(Abstract|Keywords)\b", s["title"], re.I)]
    back = [s for i, s in enumerate(secs) if i not in numbered_set and s not in front]
    numbered = sorted((secs[i] for i in numbered_idx), key=key)
    return front + numbered + back, True


def map_tables(tables_doc, page_count):
    tables = []
    for t in tables_doc.get("tables", []):
        cont = {"continued_from": None, "continued_to": None}
        if t.get("is_continuation"):
            for prev in reversed(tables):
                if prev["page"] < t["page"] and prev["n_cols"] == t["n_cols"]:
                    cont["continued_from"] = prev["page"]
                    prev["continuation"]["continued_to"] = t["page"]
                    break
        tables.append({
            "table_id": t["table_id"], "page": t["page"], "bbox": t["bbox"],
            "caption": t.get("caption", ""), "n_rows": t["n_rows"], "n_cols": t["n_cols"],
            "header_rows": t.get("header_rows", 0),
            "columns": t.get("columns", []),
            "records": t.get("records", []),
            "cells": [{"row": c["row"], "col": c["col"], "rowspan": c.get("rowspan", 1),
                       "colspan": c.get("colspan", 1), "text": c["text"],
                       "bbox": c.get("bbox")} for c in t.get("cells", [])],
            "continuation": cont,
            # Calibration on real papers is not done yet: never claim high confidence.
            "confidence": "medium",
        })
    return tables


def page_texts(pdf_path):
    pages = extract_pages(pdf_path)
    out = {}
    for p in pages:
        out[str(p.num)] = " ".join(w.text for w in sorted(p.words, key=lambda z: (z.y0, z.x0)))
    return out


def main():
    ap = argparse.ArgumentParser(description="Run the full literature-pdf-parser pipeline.")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--pdf", default=None)
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--out", default="/app/output/result.json")
    args = ap.parse_args()

    case_path = Path(args.case)
    case = load_case(case_path)
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        pdf_path = resolve_pdf(case_path, args.pdf)
    except Exception as exc:
        write_failure(out_path, case, 0, "cannot resolve input PDF: %s" % exc)
        return 2
    if not pdf_path.exists():
        write_failure(out_path, case, 0, "input PDF not found: %s" % pdf_path)
        return 2

    try:
        call("pdf_triage.py", str(pdf_path), "--out", str(work / "triage.json"))
        triage = json.loads((work / "triage.json").read_text(encoding="utf-8"))
    except Exception as exc:
        write_failure(out_path, case, 0, "triage failed: %s" % exc)
        return 2

    page_count = triage.get("page_count") or 0
    if triage.get("encrypted"):
        write_failure(out_path, case, page_count,
                      "encrypted PDF: text layer cannot be extracted without a password")
        return 2

    try:
        call("layout_parser.py", str(pdf_path), "--out", str(work / "layout.json"))
        layout = json.loads((work / "layout.json").read_text(encoding="utf-8"))
    except Exception as exc:
        write_failure(out_path, case, page_count,
                      "corrupt or unreadable PDF: layout extraction failed (%s)" % exc)
        return 3

    warnings = []
    tables_doc = {"tables": []}
    try:
        call("table_extractor.py", str(pdf_path), "--out", str(work / "tables.json"))
        tables_doc = json.loads((work / "tables.json").read_text(encoding="utf-8"))
    except Exception as exc:
        warnings.append("table extraction failed: %s" % exc)
        print("WARNING: table extraction failed: %s" % exc, file=sys.stderr)

    formulas_doc = {"formulas": []}
    try:
        call("formula_extractor.py", str(pdf_path), "--out", str(work / "formulas.json"))
        formulas_doc = json.loads((work / "formulas.json").read_text(encoding="utf-8"))
    except Exception as exc:
        warnings.append("formula extraction failed: %s" % exc)
        print("WARNING: formula extraction failed: %s" % exc, file=sys.stderr)

    page_count = page_count or len(layout.get("pages") or [])
    scanned = (triage.get("summary") or {}).get("scanned_pages") or []
    sections, reordered = sort_numbered_sections(build_sections(layout))
    tables = map_tables(tables_doc, page_count)
    formulas = formulas_doc.get("formulas", [])

    questions = case.get("questions") or []
    qa = question_skeletons(case)

    uncertainties = []
    for p in scanned:
        uncertainties.append({
            "item": "page %d has no text layer" % p,
            "reason": "scanned/image-only page: render it (pdftoppm) and transcribe visually; "
                      "any value taken from it must be marked as visual transcription",
            "page": p,
        })
    if questions:
        uncertainties.append({
            "item": "qa answers pending",
            "reason": "pipeline filled structure only; the agent must answer every question and cite page+snippet",
        })
    for w in warnings:
        uncertainties.append({"item": "pipeline step degraded", "reason": w})

    limitations = [
        "pdftotext/fitz text layer only; no embedded OCR engine.",
        "table cells come from word bboxes; rowspan is not inferred from ruling lines.",
        "formula sub/superscripts are inferred from glyph height and baseline offset.",
    ]
    if warnings:
        limitations.append("pipeline finished with degraded steps: " + "; ".join(warnings))

    result = {
        "case_id": case.get("case_id", "unknown"),
        "status": "partial" if (scanned or questions or warnings) else "success",
        "page_count": page_count,
        "sections": sections,
        "tables": tables,
        "formulas": formulas,
        "qa": qa,
        "uncertainties": uncertainties,
        "limitations": limitations,
        "change_log": [
            "sections: reading order rebuilt from column gutter + full-width bands",
            "sections: numbered order repaired" if reordered else "sections: layout order kept",
            "tables: column-aware rows, merged-header colspan, continuation flag",
            "formulas: sub/superscript markers recovered from bbox geometry",
            "qa: skeleton created from case.json (agent must fill answers)",
        ] + (["warnings: " + w for w in warnings]),
    }
    apply_contract(result, contract_names(case), page_count)

    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        (work / "pages_text.json").write_text(
            json.dumps(page_texts(pdf_path), ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        print("WARNING: page text index unavailable: %s" % exc, file=sys.stderr)

    try:
        call("validate_result.py", str(out_path), "--case", str(case_path),
             "--triage", str(work / "triage.json"), "--layout", str(work / "layout.json"))
    except Exception:
        print("pipeline wrote the draft, but the contract is not complete yet (qa pending).", file=sys.stderr)
        return 2
    print("pipeline ok: %s" % out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
