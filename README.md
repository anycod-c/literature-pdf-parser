# literature-pdf-parser

An Agent skill that turns a scientific PDF into a **verifiable structured result** —
`sections`, `tables`, `formulas`, `qa` — where every element carries its `page` and `bbox`
provenance, so answers can be traced back to the original document instead of "looks like
the full text".

## What it handles

| Capability | How |
|---|---|
| 双栏 / 多栏阅读顺序 | 栏沟检测（窄块 + 正文区）→ 全宽带分段 → 带内先左栏后右栏，页眉页脚单独过滤 |
| 章节层级 | 标题分类 + 编号重排（Abstract 前置、`1 < 1.1 < … < 4`、References 后置） |
| 复杂表格 | 列带内切行（避免左右栏污染）、表头 `colspan` 合并、`columns`/`records` 显式列名、跨页 `continuation` 双向互指 |
| 公式与上下标 | 词框几何（字号高度 + 基线偏移）还原 `_{...}` / `^{...}`，按公式编号对齐右侧页边 |
| 扫描页 | 逐页文字密度分诊，标记 `scanned_pages`，渲染 200 DPI PNG 供 Agent 视觉转录并写入 `uncertainties` |
| 失败兜底 | 缺失 / 损坏 / 加密 PDF 不崩溃：仍写出 `result.json`，`status=failed` + 具体原因 |
| 契约校验 | `validate_result.py` 校验字段、问答覆盖、`evidence.page` 范围、`snippet` 连续原文、表格越界、公式编号 |

## Quick start

```bash
python -B scripts/run_all.py \
  --case /input/case.json --pdf /input/paper.pdf \
  --work /app/work --out /app/output/result.json
```

一条命令完成 triage → layout → tables → formulas → 组装草稿 → 契约校验。
`qa` 留空是预期行为：草稿会以 exit 2 结束并列出所有未答问题，由 Agent 按
`/app/work/layout.json` 的证据作答后重跑校验。

```bash
python -B scripts/validate_result.py /app/output/result.json \
  --case /input/case.json --triage /app/work/triage.json --layout /app/work/layout.json
```

## Repository layout

```
SKILL.md              # skill 定义：何时用、输入输出、Agent 步骤、已知限制
docs/USAGE.md         # 完整用法、失败行为、限制、回归命令
scripts/run_all.py    # 一键流水线入口
scripts/pdf_triage.py # 加密/扫描/多栏/工具探测
scripts/layout_parser.py
scripts/table_extractor.py
scripts/formula_extractor.py
scripts/validate_result.py
scripts/ocr_fallback.py
scripts/bboxlib.py    # 共享词框解析与聚类工具
examples/sample_case.json
examples/sample_result.json   # 示例输出（示意，非正式案例结果）
GITHUB_URL.txt
```

## Requirements

- Python 3.8+（仅标准库）
- 外部二进制：`pdftotext`、`pdfinfo`（`pdfimages` 不需要）；渲染用 `pdftoppm`
- 可选：`fitz` / `pdfplumber` / `tesseract`——存在时自动使用，缺失时自动回退

## Known limitations

- 无内置 OCR：扫描页须由 Agent 视觉转录，结果标 `uncertain`。
- `rowspan` 不从表格线推断，只保留 `colspan` 与 `header_rows`。
- 只收录编号在右侧页边的编号公式；窄左栏内的编号公式可能漏检，无编号展示公式不输出。
- 真实论文表格精度尚未人工标注校准（`bert.pdf` 13 张候选、`transformer.pdf` 5 张），
  图示标签与两列标签网格仍会误检，故所有表格统一 `confidence: "medium"`。
- 中文 / 双语文档、旋转或低分辨率扫描件未验证。

## 使用与再分发

本仓库内容可自由用于科研与教学；二次分发请保留 `SKILL.md` 与 `docs/USAGE.md` 中的已知限制说明，
以免使用者误以为未校准的表格精度已是生产级。
