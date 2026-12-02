---
name: literature-pdf-parser
description: Adaptive, evidence-backed scientific literature PDF parser. One command recovers multi-column reading order, merged table headers with cross-page continuation, formula Greek letters and sub/superscripts, and flags scanned pages for visual transcription; every element carries page and bbox provenance.
---

# Literature PDF Parser

把论文 PDF 解析成可复核的结构化结果（`sections` / `tables` / `formulas` / `qa`），
每条内容都带页码与 bbox。解析、结构还原与草稿组装收敛为一条命令，
Agent 只需回答 `case.json` 里的问题并核对证据。

## 何时使用
- 输入是 PDF（单栏 / 双栏 / 多栏，含扫描页），要求章节、表格、公式或页级证据。
- `case.json` 里有 `output_contract`，需要交付 `/app/output/result.json`。

## 输入 / 输出

| 路径 | 说明 |
|---|---|
| `/input/case.json` | 案例元数据：`case_id`、PDF 路径、`output_contract`、`questions` |
| `/input/*.pdf` | 真实论文；以 `case.json` 指向的为准 |
| `/app/work/` | 中间产物：`triage.json`、`layout.json`、`tables.json`、`formulas.json`、`pages_text.json` |
| `/app/output/result.json` | 最终结果：`case_id/status/page_count/sections/tables/formulas/qa/uncertainties/limitations` |

## 一条命令跑完解析

```bash
python -B /skills/weekly-skill/scripts/run_all.py \
  --case /input/case.json --pdf /input/paper.pdf \
  --work /app/work --out /app/output/result.json
```

依次执行 triage → layout → tables → formulas → 组装 → 契约校验，产出带
`sections/tables/formulas` 的草稿；`qa` 是空骨架，校验会失败并列出未答问题，这是**预期行为**。

失败也不会没有结果：PDF 缺失、损坏或加密时，`result.json` 仍会写出，`status` 为 `failed`，
失败原因写入 `uncertainties`，退出码 2/3，不抛未捕获异常；表格或公式步骤失败只降级为
warning，不影响整体结果。

## 然后 Agent 要做的（约 3–5 步）

1. 从 `/app/work/layout.json`（阅读顺序块，含 page/bbox）生成 `qa` 答案：
   每题 `{id, question, answer, evidence:{page, snippet}}`，`snippet` 必须是该页**连续原文**。
2. 从 `/app/work/tables.json` 核对表格：每张表带 `columns`（已把 `400 K` + `Conv.` 合并成
   `"400 K Conv."` 这类列名）和 `records`（每行 `{列名: 值}`），**答题直接引用 `records`**，
   不要按数字位置猜列；`colspan` 与 `continuation`（`continued_from` / `continued_to`）已给出；
   如与渲染图不符，以图为准并在 `change_log` 记录。
3. 从 `/app/work/formulas.json` 核对公式：`_{...}` 表示下标、`^{...}` 表示上标。
4. 扫描页（`triage.json` 的 `scanned_pages`）没有文字层：用
   `python -B scripts/ocr_fallback.py in.pdf --pages 1,3-4 --out-dir /app/work/ocr` 渲染 200 DPI PNG
   （或直接 `pdftoppm -r 200 -png`）后视觉转录，写入 `qa` 与 `uncertainties`（标注
   "visual transcription"），**不要当作文本层可校验的证据**。
5. 重跑校验；通过后把 `status` 改为 `success`，或保留 `partial` 并说明缺口。

```bash
python -B /skills/weekly-skill/scripts/validate_result.py \
  /app/output/result.json --case /input/case.json --triage /app/work/triage.json \
  --layout /app/work/layout.json
```

`--pages-text /app/work/pages_text.json` 是 `--layout` 的等价别名。

校验内容：契约字段齐全、每个问题有答案、`evidence.page` 在页范围内、
`snippet` 是该页连续原文（扫描页只告警）、表格单元格不越界、公式带编号与页码。
校验失败会逐条列出问题并以 exit 1 结束。

## 已知限制
- 无内置 OCR：扫描页必须由 Agent 视觉转录（结果标 uncertain）。
- `rowspan` 不从表格线推断，只保留 `colspan` 与 `header_rows`。
- 公式只收录"编号在右侧页边（x > 55% 页宽）"的编号公式；窄左栏内的编号公式可能漏检，
  无编号展示公式不输出。
- 真实论文表格精度尚未人工标注校准：`bert.pdf` 产出 13 张候选、`transformer.pdf` 5 张
  （精度闸门收紧前为 27 / 9），图示标签与两列标签网格仍会误检，竖排表头会被粗合并；
  因此所有表格统一标 `confidence: "medium"`。
- 中文 / 双语文档、旋转或低分辨率扫描件未验证。

## 文件
| 文件 | 用途 |
|---|---|
| `scripts/run_all.py` | 一键流水线（推荐入口）：triage → layout → tables → formulas → 组装 → 校验，并负责失败兜底 |
| `scripts/pdf_triage.py` | 加密 / 扫描页 / 多栏 / 可用工具探测 |
| `scripts/layout_parser.py` | 栏沟分割 + 全宽带阅读顺序 + 页眉页脚过滤 + 标题分类 |
| `scripts/table_extractor.py` | 按列带切行、合并表头 colspan、`columns`/`records`、跨页续表、精度闸门 |
| `scripts/formula_extractor.py` | 词框几何还原上下标与希腊字母，按编号对齐右侧页边 |
| `scripts/validate_result.py` | 真契约校验：字段 / 问答覆盖 / 证据连续性 / 表格越界 / 公式编号 |
| `scripts/ocr_fallback.py` | 扫描页渲染 PNG 并调用 tesseract（缺失时交由 Agent 视觉转录） |
| `scripts/bboxlib.py` | 共享底层：`pdftotext -bbox-layout` 词框解析、行/单元格聚类、中位数工具 |
| `docs/USAGE.md` | 完整用法、失败行为、限制与回归命令 |
| `examples/sample_case.json` | 输入契约示例（dict 形 `output_contract`） |
| `examples/sample_result.json` | 输出契约示例（**示意，非正式案例结果**） |
