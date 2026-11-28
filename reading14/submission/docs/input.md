# Offline intake

`scripts/intake.py` is the runtime's local-source intake API. It reads the
case's original `output_contract`, catalogs only files present on disk and
inline source text supplied in the case, extracts text where supported, and
keeps the source text and intermediate indexes under the requested work
directory. It makes no network requests and installs no packages.

## Command

```text
python scripts/intake.py --case /input/case.json --work /app/work \
  [--task task.md] [--resources environment/resources.yaml] [--source paper.pdf]
```

`--case` and `--work` are required. `--task`, `--resources`, and `--source`
are optional; pass `--source` more than once to add local files explicitly.
Paths declared inside the case and paths passed through `--source` resolve
relative to the directory containing `case.json`. Relative `--task` and
`--resources` paths resolve from the current working directory first, then
from the case directory. The task file is copied to `work/task.md` when it is
readable; it is not indexed as scientific evidence. Missing task or source
paths are reported and intake continues.

The script also exposes this Python API:

```python
from intake import run_intake

summary = run_intake(
    case_path="/input/case.json",
    work_dir="/app/work",
    task_path="/input/task.md",                 # optional
    resources_path="/app/environment/resources.yaml",  # optional
    explicit_sources=["paper.pdf"],             # optional, repeatable paths
)
```

`run_intake(...)` returns a summary with `case_id`, source/paragraph/candidate
counts, issue count, and work path. `discover_sources(case, case_dir,
explicit_sources=())` is also available for callers that need the local
reference inventory.

## Files written under `work`

- `contract.json` is the exact value of `case.json`'s `output_contract`,
  serialized as UTF-8 JSON. The intake does not replace, infer, or normalize
  contract fields. A missing contract is saved as JSON `null` and reported.
- `sources.json` has `{ "sources": [...], "issues": [...], "case_id": ... }`.
  Each source has `source_id`, resolved `path` (or `null` for inline text),
  SHA-256, declared metadata and reference pointers, and an
  `extraction_method`. Readable file IDs are `src-<sha256>` over the original
  file bytes; inline text IDs hash its UTF-8 bytes. Identical content shares an
  ID and one source record, even across filenames and case copies, while all
  reference pointers remain in metadata. An unreadable file has a provisional
  locator-based ID and a null digest until its bytes can be read.
- `paragraphs.jsonl` has one JSON object per extracted paragraph:
  `source_id`, `para_id`, literal `text`, `location`, and `char_start`.
  `location` contains `page`, `section_id`, `para_id`, `bbox`,
  `figure_or_table_id`, `row`, and `column`. Only text actually extracted from
  a PDF receives a physical page number. Section headings are copied from
  explicit Markdown/numbered headings. Geometry and table coordinates remain
  `null` when the extractor did not provide them.
- `candidates.jsonl` retains each sentence as a recall candidate, plus
  heuristic clause candidates where safe split points are recognized. Each
  candidate has `candidate_id`, `source_id`, `para_id`, literal `text`, the
  full original `parent_text`, copied `location`, `split_reason`, and absolute
  extracted-text Unicode character `char_start`/`char_end` offsets. Read saved
  source text with newline translation disabled when checking offsets, so CRLF
  source text keeps the same positions. Candidate text is a literal substring
  of its parent paragraph. These are candidate spans, not verified
  claims or nanopublications. Coordinated noun lists are not split just
  because they contain “and”; semicolon and English/Chinese clause cues are
  considered conservatively. The full paragraph remains available for
  evidence alignment in `paragraphs.jsonl`.
- `source_text/<source_id>.txt` stores each successfully extracted or inline
  source text. These working files are not formal answers and are not placed
  in the submission tree.

Each source also records `metadata.text_coverage`: original/indexed non-whitespace
character counts and exact sequence equality. Any indexing omission produces an
explicit partial issue, preventing silent under-counting of candidate coverage.

## Sources and limits

The inventory walks nested `materials`, `material`, `source`, `sources`,
`document(s)`, `doc(s)`, `paper(s)`, `attachment(s)`, `artifact(s)`, and
`input(s)` objects, plus path-named fields such as `path`, `file`,
`source_path`, and `document_path`. It recognizes inline strings under
source-like `text`, `content`, `source_text`, `abstract`, `excerpt`,
`paragraphs`, and `chunks` fields. The output contract and unrelated case
prose are not treated as source text. Local directories explicitly named as
sources are expanded into their files in sorted order. Remote URLs are never
fetched; unsupported formats are still inventoried and hashed, with an issue
explaining why text was not extracted.

Text files use UTF-8 (with BOM accepted); a cp1252 fallback is recorded if
needed. DOCX text is read from its XML document, footnotes, and endnotes.
PDFs are attempted offline in this order: preinstalled `fitz`, `pdfplumber`,
`pypdf`, then `pdftotext`. When `--resources` declares a module or executable
path, that exact path is attempted first; importable modules and `pdftotext`
on `PATH` are fallback choices. Every unavailable, failed, empty, or fallback
attempt is captured in `sources.json` issues or the source's
`metadata.extractor_attempts`. No extractor is installed or downloaded.

If available extractors return no PDF text, intake records a partial issue
(`pdf_no_text_layer_partial`) because the file may be scanned or blank; it
does not fabricate OCR text. Encryption failures are recorded as
`pdf_encrypted_partial`. An authorized `password` on the referencing material
object, or a top-level case `password`, may be used for local extraction; the
password is never written to intake metadata. Missing, unreadable, encrypted,
scanned, and unsupported inputs remain explicit issues so downstream work can
report partial coverage.

The splitter deliberately does not filter numeric-only paragraphs or
sentences. It does not infer paper facts from filenames, case labels, DOI,
topic, or discipline. Source text and hashes are for runtime work only; do not
place case-specific answers or extracted source material in the submission.
