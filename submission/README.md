# Weekly Skill: anchored scientific PDF parsing

An offline Agent Skill for Bohrium 阅读01. Its specific improvement is geometry-based multi-column reading order with explicit spanning bands and conserved glyph records. It extracts real PDFs and provides traceable structure; it does not reproduce a paper's computations or redraw figures.

## Installation and use

Copy this directory to `/skills/weekly-skill` (or `/app/submission` while authoring). Start with `SKILL.md`. Runtime inputs are `/input/case.json`, `task.md`, and `environment/resources.yaml`. All mutable work is under `/app/work`; final output is `/app/output`. No local author paths are runtime dependencies.

Python 3.10+ is required. Use the preinstalled interpreter and tools named by the supplied resource inventory. No runtime installation is allowed. Preferred text/table adapter: pdfplumber and its pdfminer dependency; rendering: its installed PDFium adapter. Optional adapters: PyMuPDF, Poppler CLI; OCR: Tesseract plus installed language data and Pillow. `jsonschema` is preferred; the bundled fallback validates common schema constructs and fails explicitly on unsupported constraints. PyYAML reads resource declarations. The actual versions used are written to `quality.json`, rather than assuming the evaluator's image matches the author's environment.

`python3 src/reproduce.py --help` describes all arguments. Use `--inspect` first; it prints names and types before deriving the schema. `--offline --verify-idempotence` rejects Python network access and repeats extraction. No LLM/API is invoked by the scripts.

## Deliverables and evidence

- `result.json`: original case contract plus case ID, honest status, anchors, uncertainty, and changes.
- `parsed.json`: complete extraction with glyph spans, ordered blocks, tables/cells, equations, image positions, headings, references and separated margins.
- `characterization.json`: physical page count, observed columns/text layers/scans/encryption and detected structure counts. Counts are heuristic detections, not guaranteed ground truth.
- `execution/results/quality.json`: per-page character accounting, deterministic order/crop samples, idempotence and inventory.
- `execution/results/reading_order.json`: block sequence, gutters, bands and continuation links.
- `execution/results/crops/`: actual source crops. Visual checks remain pending until performed.
- `arm_manifest.json`, `execution/run.log`, `trace/trace.jsonl`: one evidence chain for these same outputs. No invented model usage, cost or score.

Table `rows` retain cells; `cells` include row/column indices and spans when geometry supports them. Multi-level headers are preserved as raw rows; the program does not assert semantic header roles it cannot prove. Explicit continued captions can create table continuation links; no unsupported cross-page merge is claimed. Equations keep glyph spans and equation numbers; ambiguous glyphs are unreadable records, not guessed LaTeX.

The minimal example generator is UTF-8 Python, produces its PDF at runtime, and is labeled as an example. The distributed Skill contains no formal-case inputs, whiteboards, or prepared formal outputs. Author regression sources, fixtures and full outputs stay outside the runtime Skill. Compact measured validation records are included under `execution/results/` and are explicitly labeled as author examples.

## Efficiency and boundaries

The agent spends requests on inspecting the task/contract, invoking extraction, checking focused evidence, and final validation. Scripts do the page-by-page work. Stable block IDs and conserved raw glyph spans make corrections local: fewer full-document rereads, repeat runs or format conversions are needed. These are workflow benefits, not claimed official comparison scores.

The intended scope is left-to-right scientific PDFs with conventional 1–3-column layouts. Margin and section labels are heuristics. Rotated text, very sparse pages, nested floats, borderless/image-only complex tables, and exact equation syntax can remain unresolved. Low OCR confidence and missing language packs are not silently corrected. Coverage measures retention relative to the text layer, **not** correctness of that text layer or completeness of image-only text. Refer to `docs/selection.md` for candidate selection and failure behavior.

## 参考与归属 / References and attribution

Original implementation and prose: XvesS and collaborating Codex agents, 2026. No external prompt text or parser implementation is copied. Consulted primary references:

- [Agent Skills specification](https://agentskills.io/specification): frontmatter and portable file organization. We added contract inspection, a bounded execution recipe and explicit evidence semantics; no upstream code is included.
- [pdfplumber](https://github.com/jsvine/pdfplumber), MIT: character/line geometry and ruled-table interfaces. We use the preinstalled library and add independent gutter/band ordering, stable anchors and loss accounting.
- [pdfminer.six](https://github.com/pdfminer/pdfminer.six), MIT: pdfplumber's text-layer dependency; unmodified and not bundled.
- [PyMuPDF](https://pymupdf.readthedocs.io/en/latest/recipes-text.html), AGPL/commercial: optional installed fallback. No PyMuPDF code is distributed with this MIT Skill; users must comply with the installed library's license.
- [Tesseract](https://tesseract-ocr.github.io/tessdoc/ImproveQuality.html), Apache-2.0: pre-processing, resolution and page segmentation guidance. Our wrapper records confidence and source resolution without scientific spelling guesses.
- [Poppler](https://poppler.freedesktop.org/), GPL: optional installed text/render CLI; no binary or source is bundled.
- [Pillow](https://python-pillow.org/), HPND-style license: optional installed image preprocessing. [pypdfium2](https://github.com/pypdfium2-team/pypdfium2), Apache-2.0/BSD-3-Clause with PDFium notices: optional installed rendering via pdfplumber; unmodified and not bundled.

The repository license applies to this project's original files only. Dependencies retain their own licenses. The algorithm thresholds are documented as engineering choices, not literature-derived optimum values.

## Maintenance

Version 1.0.0 (2026-11-28). Maintainer: GitHub account XvesS. To reproduce a failure, supply a shareable source page, original output contract, tool versions and block/crop identifiers. Test changes on fresh examples; never tune against hidden formal answers. Keep known failure records and measured outcomes distinct from official scores.

