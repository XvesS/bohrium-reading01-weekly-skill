# Selection record: one deep problem, reading order

## Objective and alternatives

The contribution is a deterministic **gutter-and-band ordering stage** between native extraction and structural labeling. It preserves input line records once, groups adjacent compatible lines without deleting their line boundaries, and links possible continuations without splicing them. It is an engineering improvement with author regression evidence, not a claim to a novel research algorithm or an official baseline-Agent win.

| Decision | Candidates → selected | Threshold and rationale | Failure behavior |
|---|---|---|---|
| Text source | Model page reading, OCR everywhere, native characters → native coordinates first | Sparse native text triggers optional OCR; native characters preserve font and script positions | Missing extractor/locked PDF is blocked; glyph decoding anomalies remain visible |
| Layout order | Whole-page y-sort; fixed 50% cut; learned document model → supported empty x gutters plus spanning bands | Candidate whitespace at least max(10 pt, 1.8% page width), at most 32% width; require >=3 lines and >=12% line support on both sides, >=2 shared vertical bins, <=20% crossing lines | Sparse/unsupported pages remain one column; diagnostic support retained, order samples must be inspected |
| Three columns | Always force three; optimize arbitrary lanes → require two independently supported gutters | Gutters separated >=12% width, each zone >=4 lines and >=10% of core lines | Keep the strongest single gutter if the third population lacks support |
| Spanning regions | Global column sort; whole-page y-sort → page-wide/centered separators split vertical bands | Broad line >=70% page width, or centered >=32% width and font >=1.12× typical; additional centered heading rules | Floating objects and rotated diagrams can be ambiguous; retain source geometry and uncertainty rather than claim semantic understanding |
| Paragraph grouping | Concatenate every line; classify with an LLM → same band/column, compatible size, indentation and gap | Indent change >=max(7 pt, 2.5% nearby width) splits; line gap exceeds max(4.5 pt, 0.7× line height) splits | Preserve newlines within groups; no sentence repair; continuation links are heuristic |
| Margin separation | Drop top/bottom 10%; classify by repetition → repeated edge text, standalone edge page numbers | Repetition on >=2 physical pages within top 7.5% / bottom 7%; numbers normalized only for matching, original text retained | Unique title/footnote not automatically dropped; separated blocks remain in the complete inventory |
| Tables | Infer arbitrary grids by language model; deep table model → installed native ruled-line extraction | Geometric row/column boundaries and spans; confidence is null unless measured by OCR | Borderless/image table structure can be unresolved; source images, OCR words and captions survive; no invented cells |
| Formulas | Generate plausible LaTeX; flatten typography → raw symbols, spans, script positions and equation-number candidates | Numbered short formula lines plus math symbols; size/baseline metadata retained | Ambiguous CID/private-use glyph is unreadable with font/source location; no symbolic equivalence claim |
| Scans | Install OCR model; remote service → installed Tesseract with local rendering | Grayscale/autocontrast, upsample toward readable resolution, TSV confidence; low source resolution separately noted | Missing language/tool or uncertain recognition stays partial; no domain-based word completion |
| Contract | Fixed JSON template; infer schema from labels → inspect actual output_contract first | JSON Schema or explicit field list supported; required unknown names receive null + unresolved item | Validator rejects type/field mismatch; agent maps only evidence-backed fields and reruns validation |
| Quality | Self-description; screenshot aesthetics → glyph retention + repeated extraction + source crops | >2% nonspace text-layer discrepancy requires explanation; 3 transition and 5 bbox samples seeded by case ID | OCR/text-layer counts are not equivalent; rendered samples remain pending until reviewed |

Thresholds were chosen for ordinary scientific page geometry and tested on clearly labeled synthetic layouts. They are explicit, maintainable defaults, not hidden-case tuning. The current algorithm supports at most three columns; vertical and right-to-left text are outside its tested scope.

## Reproducible evidence

Author tests generate real PDFs rather than passing pre-extracted strings to the full pipeline. A separate geometry unit test isolates gutter/band logic. Full tests assert character conservation, source anchor bounds, column order, repeated-run digests, table cell relationships, password failure/success and OCR provenance. A naive y/x ordering comparison is labeled **synthetic geometry baseline**, not the platform's baseline Agent. Actual measured records are in the repository's author validation artifacts; official cases and scores remain platform-owned.

The extraction library can itself return damaged text, so 100% character accounting only establishes retention. Visual crop inspection is a different check. PDF physical page numbers are canonical; publisher numbers are observations. Any resource/path/contract mismatch produces an actionable partial result.

## Offline and budget behavior

The runtime sources use no HTTP client, network request, package manager, model downloader or author-machine import path. Python networking can be actively denied with `--offline`. Local OCR/render commands operate on actual files with bounded subprocess timeouts. Expensive phases check remaining time, and the program saves initial and per-document partial state before final enrichment. A model need not read each page: one inspection, one execution, one batched quality review, and at most two repair/validation calls are the intended workflow.

See README for primary projects/licenses and exact changes. Source URLs are confined to attribution documents, so execution instructions do not ask the agent to browse them.

