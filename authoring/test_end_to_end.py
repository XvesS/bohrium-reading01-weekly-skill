"""Authoring-only end-to-end checks for the offline PDF reproduction CLI.

Run from the workspace root with ``python authoring/test_end_to_end.py`` after
``submission/src/reproduce.py`` is present. Actual CLI outputs and logs are
retained under ``authoring/runs/e2e`` by default.
"""

from __future__ import annotations

import argparse
import collections
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
AUTHORING = ROOT / "authoring"
CASES = AUTHORING / "cases"
TASK = AUTHORING / "task.md"
RESOURCES = AUTHORING / "resources.yaml"
ENTRY = ROOT / "submission" / "src" / "reproduce.py"

PAGE_COUNTS = {
    "article_two_column": 2,
    "table_and_equation": 1,
    "image_only": 1,
    "encrypted": 2,
}
PAGE_SIZE = (612.0, 792.0)


def fail(message: str) -> None:
    raise AssertionError(message)


def load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        fail(f"Expected output file is missing: {path}")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def norm(text: str) -> str:
    return " ".join(text.casefold().split())


def all_text(result: dict[str, Any]) -> str:
    return "\n".join(str(block.get("text", "")) for block in result.get("blocks", []))


def flatten_strings(value: Any) -> list[str]:
    found: list[str] = []
    if isinstance(value, str):
        found.append(value)
    elif isinstance(value, dict):
        for item in value.values():
            found.extend(flatten_strings(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(flatten_strings(item))
    return found


def validate_bbox(box: Any, page: int, label: str) -> None:
    if not isinstance(box, list) or len(box) != 4:
        fail(f"{label}: bbox must be a four-number list, got {box!r}")
    if not all(isinstance(number, (int, float)) for number in box):
        fail(f"{label}: bbox contains a non-numeric coordinate: {box!r}")
    x0, y0, x1, y1 = map(float, box)
    width, height = PAGE_SIZE
    if page < 1 or page > 2 or x0 < -1 or y0 < -1 or x1 > width + 1 or y1 > height + 1:
        fail(f"{label}: bbox falls outside page {page}: {box!r}")
    if x1 <= x0 or y1 <= y0:
        fail(f"{label}: bbox has no positive area: {box!r}")


def validate_contract_and_anchors(case_id: str, result: dict[str, Any], output: Path) -> None:
    required = {"case_id", "blocks", "tables", "equations", "status", "evidence", "uncertainty", "change_records"}
    missing = required - result.keys()
    if missing:
        fail(f"{case_id}: result.json misses required contract fields: {sorted(missing)}")
    if result["case_id"] != case_id:
        fail(f"{case_id}: wrong case_id in result: {result['case_id']!r}")
    if result["status"] not in {"success", "partial", "blocked"}:
        fail(f"{case_id}: unexpected status {result['status']!r}")
    for key in ("blocks", "tables", "equations", "evidence", "uncertainty", "change_records"):
        if not isinstance(result[key], list):
            fail(f"{case_id}: {key} is not an array")

    ids: dict[str, dict[str, Any]] = {}
    for kind in ("blocks", "tables", "equations", "figures"):
        for item in result[kind]:
            if not isinstance(item, dict):
                fail(f"{case_id}: non-object entry in {kind}")
            identity = item.get("block_id")
            if identity:
                ids[identity] = item
            if "bbox" in item:
                validate_bbox(item["bbox"], int(item.get("page", 0)), f"{case_id}/{identity or kind}")

    if result["blocks"] and not result["evidence"]:
        fail(f"{case_id}: parsed blocks have no source evidence anchors")
    for anchor in result["evidence"]:
        if not isinstance(anchor, dict):
            fail(f"{case_id}: evidence anchor is not an object: {anchor!r}")
        for field in ("document_id", "block_id", "page", "bbox"):
            if field not in anchor:
                fail(f"{case_id}: evidence anchor lacks {field}: {anchor!r}")
        identity = anchor["block_id"]
        if identity not in ids:
            fail(f"{case_id}: evidence anchor points to unknown block/table {identity!r}")
        source = ids[identity]
        if source.get("page") != anchor["page"]:
            fail(f"{case_id}: evidence page does not match {identity}")
        if source.get("bbox") != anchor["bbox"]:
            fail(f"{case_id}: evidence bbox does not match {identity}")
        validate_bbox(anchor["bbox"], int(anchor["page"]), f"{case_id}/evidence/{identity}")

    schema = load_json(output / "execution" / "results" / "schema_validation.json")
    if schema.get("valid") is not True or schema.get("errors") != []:
        fail(f"{case_id}: schema validation failed: {schema}")
    quality = load_json(output / "execution" / "results" / "quality.json")
    idem = quality.get("idempotence", {})
    if idem.get("verified") is not True or idem.get("equal") is not True:
        fail(f"{case_id}: idempotence did not pass: {idem}")
    coverage = quality.get("coverage")
    if not isinstance(coverage, list):
        fail(f"{case_id}: quality coverage is not a list")
    expected_pages = PAGE_COUNTS[case_id]
    for doc_index in range(1, 2):
        seen = {item.get("page") for item in coverage if item.get("document_id") == f"d{doc_index:03d}"}
        if case_id == "encrypted":
            if seen:
                fail("encrypted: blocked PDF unexpectedly reports extracted page coverage")
        elif seen != set(range(1, expected_pages + 1)):
            fail(f"{case_id}: expected page coverage 1..{expected_pages}, got {sorted(seen)}")


def assert_article(result: dict[str, Any], pdf_path: Path) -> None:
    text = all_text(result)
    normalized = norm(text)
    for phrase in (
        "A Transparent Benchmark for Offline PDF Extraction",
        "Mira Chen, Leon Park, and S. Imani",
        "Center for Document Systems, Northbridge Institute",
        "Abstract",
        "Introduction",
        "Materials",
        "Results",
        "Discussion",
        "References",
        "1. Chen M, Park L. Geometry-first text recovery.",
        "2. Imani S. Practical PDF inspection offline.",
        "The apparent gain therefore reflects a calibration",
        "offset rather than a biological change in the sample.",
    ):
        if norm(phrase) not in normalized:
            fail(f"article_two_column: conserved fixture text is missing: {phrase!r}")

    blocks = result["blocks"]
    left = next((b for b in blocks if "Most extraction begins by reading text objects." in b.get("text", "")), None)
    right = next((b for b in blocks if "A column boundary is not a paragraph boundary." in b.get("text", "")), None)
    if left is None or right is None:
        fail("article_two_column: did not recover the first independent lines from both columns")
    if left["block_id"] == right["block_id"]:
        fail("article_two_column: adjacent left and right column lines were merged into one block")
    if left.get("column") is None or right.get("column") is None or left["column"] == right["column"]:
        fail(f"article_two_column: columns are not distinguished: {left.get('column')}, {right.get('column')}")
    if blocks.index(left) >= blocks.index(right):
        fail("article_two_column: reading order does not finish the left column before the right column")

    continuation = next((b for b in blocks if "offset rather than a biological change" in b.get("text", "")), None)
    if continuation is None or not continuation.get("continue_of"):
        fail("article_two_column: split sentence has no explicit continuation link")
    parent = next((b for b in blocks if b.get("block_id") == continuation["continue_of"]), None)
    if parent is None or parent.get("page") != 1 or "calibration" not in parent.get("text", ""):
        fail("article_two_column: cross-page link does not point back to the open sentence on page 1")

    # Compare the non-space alphanumeric source glyph multiset with the actual
    # parsed blocks. This allows column reordering while detecting dropped or
    # duplicated text in the source layer.
    import pdfplumber

    with pdfplumber.open(pdf_path) as document:
        raw = "\n".join(page.extract_text() or "" for page in document.pages)
    tokens = lambda value: collections.Counter(char.casefold() for char in value if char.isalnum())
    if tokens(raw) != tokens(text):
        missing = tokens(raw) - tokens(text)
        duplicated = tokens(text) - tokens(raw)
        fail(f"article_two_column: text glyph conservation failed; missing={missing}, extra={duplicated}")


def assert_table_equation(result: dict[str, Any]) -> None:
    tables = result["tables"]
    if not tables:
        fail("table_and_equation: no ruled table was recovered")
    table_strings = [norm(value) for value in flatten_strings(tables)]
    for cell in ("Cohort metadata", "Response summary", "Group", "Participants", "Mean", "SD",
                 "Control", "n = 12", "Treatment", "0.63", "0.11", "Follow-up", "0.58"):
        if not any(norm(cell) in item for item in table_strings):
            fail(f"table_and_equation: table cell is missing: {cell!r}")
    spans = [cell for table in tables for cell in table.get("cells", []) if isinstance(cell, dict)]
    if not any(int(cell.get("colspan", 1)) > 1 for cell in spans):
        fail("table_and_equation: merged table header was not represented with a colspan")
    if not any("table 1" in norm(block.get("text", "")) for block in result["blocks"]):
        fail("table_and_equation: table caption was not preserved as a block")
    if not result["equations"]:
        fail("table_and_equation: no equation object was recovered")
    equation_text = norm(" ".join(str(equation.get("text", "")) for equation in result["equations"]))
    if any(token not in equation_text for token in ("=", "z", "x", "α", "β")):
        fail(f"table_and_equation: equation lost its positioned formula components: {equation_text!r}")
    equation = next((item for item in result["equations"] if "=" in str(item.get("text", ""))), None)
    spans = equation.get("spans", []) if equation else []
    base_z = next((span for span in spans if span.get("text") == "z"), None)
    sub_i = next((span for span in spans if span.get("text") == "i" and span.get("bbox", [0, 0, 0, 0])[1] > (base_z or {}).get("bbox", [0, 0, 0, 0])[1]), None)
    superscript = next((span for span in spans if span.get("text") == "2"), None)
    if not base_z or not sub_i or not superscript:
        fail("table_and_equation: separately positioned subscript/superscript spans are missing")
    base_top = base_z["bbox"][1]
    if sub_i["bbox"][1] <= base_top + 3 or superscript["bbox"][1] >= base_top:
        fail("table_and_equation: subscript/superscript geometry is not offset from the base glyph")


def assert_image_only(result: dict[str, Any], output: Path, source_pdf: Path) -> None:
    import pdfplumber

    with pdfplumber.open(source_pdf) as source:
        if len(source.pages) != 1 or (source.pages[0].extract_text() or "").strip():
            fail("image_only: source PDF unexpectedly has a native text layer")
        if not source.pages[0].images:
            fail("image_only: source PDF does not contain the expected page image")
    characterization = load_json(output / "characterization.json")
    docs = characterization.get("documents", [])
    if len(docs) != 1 or docs[0].get("page_count") != 1:
        fail("image_only: scan-only document characterization is incomplete")
    pages = docs[0].get("pages", [])
    if (len(pages) != 1 or pages[0].get("has_text_layer") is not False
            or pages[0].get("ocr_used") is not True or docs[0].get("scanned") is not True):
        fail(f"image_only: local OCR was not exercised on the raster-only page: {pages}")
    if not any("transparent benchmark" in norm(b.get("text", "")) for b in result["blocks"]):
        fail("image_only: OCR did not recover the visible article title")


def assert_encrypted(result: dict[str, Any]) -> None:
    if result["status"] != "blocked" or result["blocks"]:
        fail(f"encrypted: a password-protected PDF should be blocked, got {result['status']} with {len(result['blocks'])} blocks")
    issue_text = norm(" ".join(flatten_strings(result["uncertainty"])))
    if "password" not in issue_text and "encrypt" not in issue_text:
        fail("encrypted: uncertainty does not explain the password/encryption boundary")


def bbox_key(box: list[float]) -> tuple[float, float, float, float]:
    return tuple(round(float(item), 3) for item in box)


def write_layout_comparison(result: dict[str, Any], pdf_path: Path) -> Path:
    """Store measured row-major versus actual block-order evidence for the fixture."""
    import pdfplumber
    import sys

    sys.path.insert(0, str(ROOT / "submission" / "src"))
    from pdf_backend import _build_lines_from_chars

    by_page: dict[int, list[dict[str, Any]]] = {}
    with pdfplumber.open(pdf_path) as document:
        for page_number, page in enumerate(document.pages, 1):
            lines = _build_lines_from_chars(page.chars or [])
            for index, line in enumerate(lines):
                line["line_id"] = f"p{page_number:04d}-l{index + 1:04d}"
                line["page"] = page_number
            by_page[page_number] = lines

    raw_by_page_box = {
        page: {bbox_key(line["bbox"]): line for line in lines}
        for page, lines in by_page.items()
    }
    pipeline_order: dict[int, list[dict[str, Any]]] = {page: [] for page in by_page}
    by_line_id: dict[str, dict[str, Any]] = {}
    matched_boxes: dict[int, set[tuple[float, float, float, float]]] = {page: set() for page in by_page}
    unmapped_pipeline_lines: list[dict[str, Any]] = []
    margins = {"header", "footer", "footnote"}
    for block in result.get("blocks", []):
        if block.get("kind") in margins:
            continue
        page = int(block.get("page", 0))
        if page not in raw_by_page_box:
            continue
        for line_box in block.get("line_bboxes", []):
            key = bbox_key(line_box)
            raw = raw_by_page_box[page].get(key)
            if raw is None:
                unmapped_pipeline_lines.append({"page": page, "bbox": line_box, "block_id": block.get("block_id")})
                continue
            if key in matched_boxes[page]:
                continue
            matched_boxes[page].add(key)
            item = {
                "line_id": raw["line_id"], "page": page, "text": raw["text"],
                "bbox": raw["bbox"], "column": block.get("column"), "band": block.get("band"),
                "block_id": block.get("block_id"),
            }
            pipeline_order[page].append(item)
            by_line_id[item["line_id"]] = item

    page_reports = []
    all_naive: list[str] = []
    all_pipeline: list[str] = []
    for page in sorted(by_page):
        pipeline = pipeline_order[page]
        common = {item["line_id"] for item in pipeline}
        naive_raw = [line for line in by_page[page] if line["line_id"] in common]
        naive_raw.sort(key=lambda line: (line["bbox"][1], line["bbox"][0], line["line_id"]))
        naive = [{
            "line_id": line["line_id"], "page": page, "text": line["text"], "bbox": line["bbox"],
            "column": by_line_id[line["line_id"]].get("column"),
            "pipeline_block_id": by_line_id[line["line_id"]].get("block_id"),
        } for line in naive_raw]
        pipeline_rank = {item["line_id"]: index for index, item in enumerate(pipeline)}
        inversions = sum(
            pipeline_rank[naive[i]["line_id"]] > pipeline_rank[naive[j]["line_id"]]
            for i in range(len(naive)) for j in range(i + 1, len(naive))
        )

        def cross_column_transitions(sequence: list[dict[str, Any]]) -> int:
            return sum(
                a.get("column") is not None and b.get("column") is not None
                and a.get("column") != b.get("column")
                for a, b in zip(sequence, sequence[1:])
            )

        same_row_pairs = []
        for left, right in zip(naive, naive[1:]):
            if left.get("column") is None or right.get("column") is None or left["column"] == right["column"]:
                continue
            if abs(float(left["bbox"][1]) - float(right["bbox"][1])) <= 1.5:
                same_row_pairs.append({
                    "naive_left": left["text"], "naive_right": right["text"],
                    "left_column": left["column"], "right_column": right["column"],
                    "top_points": round(float(left["bbox"][1]), 3),
                    "pipeline_rank_gap": abs(pipeline_rank[left["line_id"]] - pipeline_rank[right["line_id"]]),
                })
        page_reports.append({
            "page": page,
            "body_line_count": len(common),
            "pairwise_order_inversions": inversions,
            "naive_yx_column_transitions": cross_column_transitions(naive),
            "pipeline_column_transitions": cross_column_transitions(pipeline),
            "naive_same_baseline_cross_column_adjacencies": len(same_row_pairs),
            "naive_order": naive,
            "pipeline_order": pipeline,
            "same_baseline_mismatch_examples": same_row_pairs[:12],
        })
        all_naive.extend(item["line_id"] for item in naive)
        all_pipeline.extend(item["line_id"] for item in pipeline)

    total_inversions = sum(page["pairwise_order_inversions"] for page in page_reports)
    comparison = {
        "artifact_type": "measured_authoring_fixture_layout_comparison",
        "case_id": "article_two_column",
        "fixture": "authoring/fixtures/article_two_column.pdf",
        "label": "Synthetic authoring example; not a baseline Agent result, benchmark score, or official evaluation.",
        "measurement": {
            "naive_order": "Actual PDF visual-line segments sorted by page, top y, then x; ignores column bands.",
            "pipeline_order": "Actual output/result.json block order expanded through source line_bboxes; header, footer, and footnote blocks excluded.",
            "pairwise_order_inversions": "For each page, count pairs in naive y/x order whose pipeline ranks are reversed.",
            "same_baseline_mismatch": "Adjacent naive lines from different pipeline columns with top coordinates within 1.5 points; these are expected to be separated by column reading order.",
            "geometry_source": "pdfplumber native character boxes and the installed submission pdf_backend line grouping; no hand-entered score.",
        },
        "totals": {
            "shared_body_lines": len(all_naive),
            "pairwise_order_inversions": total_inversions,
            "naive_same_baseline_cross_column_adjacencies": sum(page["naive_same_baseline_cross_column_adjacencies"] for page in page_reports),
            "unmapped_pipeline_lines": len(unmapped_pipeline_lines),
        },
        "pages": page_reports,
        "unmapped_pipeline_lines": unmapped_pipeline_lines,
    }
    destination = AUTHORING / "runs" / "evidence" / "article_two_column_layout_comparison.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(comparison, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not all_naive or not all_pipeline or unmapped_pipeline_lines:
        fail(f"article_two_column: comparison did not map all pipeline source lines: {comparison['totals']}")
    return destination


def run_case(case_id: str, run_root: Path) -> dict[str, Any]:
    case = CASES / f"{case_id}.json"
    case_root = run_root / case_id
    output = case_root / "output"
    work = case_root / "work"
    case_root.mkdir(parents=True, exist_ok=True)
    command = [
        sys.executable, str(ENTRY), "--case", str(case), "--task", str(TASK),
        "--resources", str(RESOURCES), "--output", str(output), "--work", str(work),
        "--verify-idempotence", "--offline",
    ]
    completed = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, timeout=720)
    (case_root / "cli.stdout.txt").write_text(completed.stdout, encoding="utf-8")
    (case_root / "cli.stderr.txt").write_text(completed.stderr, encoding="utf-8")
    if completed.returncode != 0:
        fail(f"{case_id}: CLI exited {completed.returncode}\nstdout:\n{completed.stdout}\nstderr:\n{completed.stderr}")
    result = load_json(output / "result.json")
    validate_contract_and_anchors(case_id, result, output)
    schema_report = load_json(output / "execution" / "results" / "schema_validation.json")
    quality = load_json(output / "execution" / "results" / "quality.json")
    if case_id == "article_two_column":
        article_pdf = ROOT / "authoring" / "fixtures" / "article_two_column.pdf"
        assert_article(result, article_pdf)
        baseline_path = write_layout_comparison(result, article_pdf)
    elif case_id == "table_and_equation":
        assert_table_equation(result)
    elif case_id == "image_only":
        assert_image_only(result, output, ROOT / "authoring" / "fixtures" / "article_page1_image_only.pdf")
    elif case_id == "encrypted":
        assert_encrypted(result)
    print(f"PASS {case_id}: status={result['status']} blocks={len(result['blocks'])} tables={len(result['tables'])} equations={len(result['equations'])}")
    summary = {
        "case_id": case_id, "cli_exit_code": completed.returncode,
        "status": result["status"], "block_count": len(result["blocks"]),
        "table_count": len(result["tables"]), "equation_count": len(result["equations"]),
        "schema_valid": schema_report.get("valid"),
        "idempotence_verified": quality.get("idempotence", {}).get("verified"),
        "idempotence_equal": quality.get("idempotence", {}).get("equal"),
        "coverage_pages": [f"{item.get('document_id')}:p{item.get('page')}" for item in quality.get("coverage", [])],
        "ocr_used_pages": [f"{item.get('document_id')}:p{item.get('page')}" for item in quality.get("coverage", []) if item.get("ocr_used")],
        "result_path": str((output / "result.json").relative_to(ROOT)),
        "stdout_path": str((case_root / "cli.stdout.txt").relative_to(ROOT)),
        "stderr_path": str((case_root / "cli.stderr.txt").relative_to(ROOT)),
        "schema_validation_path": str((output / "execution/results/schema_validation.json").relative_to(ROOT)),
        "quality_path": str((output / "execution/results/quality.json").relative_to(ROOT)),
        "layout_comparison_path": str(baseline_path.relative_to(ROOT)) if case_id == "article_two_column" else None,
    }
    if case_id == "article_two_column":
        comparison = load_json(baseline_path)
        summary["layout_comparison_metrics"] = comparison["totals"]
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-root", type=Path, help="retain CLI outputs, work files, and logs under this directory")
    args = parser.parse_args()
    if not ENTRY.is_file():
        print(f"CLI not ready yet; expected entrypoint at {ENTRY}", file=sys.stderr)
        return 2
    if not RESOURCES.is_file() or not TASK.is_file():
        print("Authoring resources.yaml or task.md is missing", file=sys.stderr)
        return 2
    for case_id in PAGE_COUNTS:
        if not (CASES / f"{case_id}.json").is_file():
            print(f"Missing case file for {case_id}", file=sys.stderr)
            return 2
    run_id = datetime.now(timezone.utc).strftime("run_%Y%m%dT%H%M%SZ")
    run_root = args.output_root or (AUTHORING / "runs" / "e2e" / run_id)
    run_root = run_root.resolve()
    run_root.mkdir(parents=True, exist_ok=True)
    summary = {"run_id": run_id, "started_utc": datetime.now(timezone.utc).isoformat(),
               "scope": "Authoring-only synthetic PDFs; not an official benchmark.",
               "fixture_repairs": [
                   "The first Symbol-font draft omitted explicit alpha/beta widths and produced a zero-width glyph box. The authoring PDF now includes Symbol widths and a ToUnicode map; the final glyph boxes have positive area. This was a fixture-definition repair, not a parser regression.",
               ],
               "cases": []}
    summary_path = run_root / "run_summary.json"
    for case_id in PAGE_COUNTS:
        try:
            summary["cases"].append(run_case(case_id, run_root))
            summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except Exception as exc:
            summary["failure"] = {"case_id": case_id, "error": f"{type(exc).__name__}: {exc}"}
            summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            raise
    summary["finished_utc"] = datetime.now(timezone.utc).isoformat()
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Run evidence: {summary_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
