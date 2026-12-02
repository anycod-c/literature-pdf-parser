#!/usr/bin/env python3
"""Contract validator (improved B).

Validates the *real* task contract instead of the skill's own old schema:
  * every field named in case.json output_contract (list or dict) is present;
  * case questions are all answered with page + snippet;
  * snippet is a contiguous substring of the cited page's text (skipped with a
    warning for image-only pages);
  * table cells stay inside declared dimensions; formulas carry a number and page.
"""

import argparse
import json
import re
import sys
from pathlib import Path

ALWAYS = ["case_id", "status", "page_count", "sections", "tables", "formulas",
          "qa", "uncertainties", "limitations"]


def norm(s):
    s = str(s or "").lower()
    s = re.sub(r"[^\w]+", " ", s, flags=re.UNICODE)
    return re.sub(r"\s+", " ", s).strip()


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main():
    ap = argparse.ArgumentParser(description="Validate result.json against the task contract.")
    ap.add_argument("result")
    ap.add_argument("--case", default="")
    ap.add_argument("--triage", default="")
    ap.add_argument("--layout", default="")
    ap.add_argument("--pages-text", default="",
                    help="alias of --layout: use pages_text.json ({page: text}) for snippet checks")
    args = ap.parse_args()

    data = load(args.result)
    errors, warnings = [], []

    for key in ALWAYS:
        if key not in data:
            errors.append("missing top-level field: %s" % key)

    case = load(args.case) if args.case and Path(args.case).exists() else {}
    contract = case.get("output_contract") or []
    if isinstance(contract, dict):
        names = contract.get("required_fields") or list(contract.keys())
    else:
        names = list(contract)
    for name in names:
        if name not in data:
            errors.append("output_contract field missing: %s" % name)

    max_page = None
    scanned = []
    if args.triage and Path(args.triage).exists():
        t = load(args.triage)
        max_page = t.get("page_count")
        scanned = (t.get("summary") or {}).get("scanned_pages") or []
    if max_page and data.get("page_count") != max_page:
        errors.append("page_count %r != triage %r" % (data.get("page_count"), max_page))

    pages_text = {}
    if args.layout and Path(args.layout).exists():
        layout = load(args.layout)
        for p in layout.get("pages", []):
            pages_text[p["page"]] = norm(" ".join(b["text"] for b in p.get("blocks", [])))
    elif args.pages_text and Path(args.pages_text).exists():
        raw = load(args.pages_text)
        pages_text = {int(k): norm(v) for k, v in raw.items()}

    qa = data.get("qa") or []
    answered = {str(item.get("id")) for item in qa
                if str(item.get("answer") or "").strip()}
    for q in case.get("questions") or []:
        qid = str(q.get("id"))
        if qid not in answered:
            errors.append("question %s not answered" % qid)
    for item in qa:
        qid = item.get("id")
        ev = item.get("evidence") or {}
        page = ev.get("page")
        snippet = str(ev.get("snippet") or "").strip()
        if not isinstance(page, int) or page < 1 or (max_page and page > max_page):
            errors.append("qa %s: bad evidence.page %r" % (qid, page))
            continue
        if not snippet:
            errors.append("qa %s: empty evidence.snippet" % qid)
            continue
        if page in scanned:
            warnings.append("qa %s cites image-only page %d; snippet cannot be text-verified" % (qid, page))
            continue
        if pages_text and page in pages_text and norm(snippet) not in pages_text[page]:
            errors.append("qa %s: snippet is not contiguous text on page %d" % (qid, page))

    for t in data.get("tables") or []:
        n_rows, n_cols = t.get("n_rows"), t.get("n_cols")
        for c in t.get("cells") or []:
            if not (0 <= c.get("row", -1) < n_rows and 0 <= c.get("col", -1) < n_cols):
                errors.append("table %s: cell (%s,%s) outside %sx%s"
                              % (t.get("table_id"), c.get("row"), c.get("col"), n_rows, n_cols))
                break
            if c.get("colspan", 1) < 1 or c.get("rowspan", 1) < 1:
                errors.append("table %s: bad span" % t.get("table_id"))
                break

    for f in data.get("formulas") or []:
        if not f.get("number") or not isinstance(f.get("page"), int):
            errors.append("formula %s: missing number/page" % f.get("formula_id"))

    if errors:
        print("VALIDATION FAILED:", file=sys.stderr)
        for e in errors:
            print("  - %s" % e, file=sys.stderr)
        sys.exit(1)
    print(json.dumps({"valid": True, "warnings": warnings}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
