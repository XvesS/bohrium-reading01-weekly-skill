"""Focused, offline regression checks for the reading14 source intake."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "reading14" / "submission" / "scripts" / "intake.py"
sys.path.insert(0, str(SCRIPT.parent))
import intake  # noqa: E402


def write_minimal_pdf(text: str) -> bytes:
    """Build a one-page PDF with one Helvetica text operation, using stdlib only."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET\n".encode("ascii")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode("ascii") + b" >>\nstream\n"
        + stream + b"endstream",
    ]
    data = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data.extend(f"{index} 0 obj\n".encode("ascii"))
        data.extend(obj + b"\nendobj\n")
    xref = len(data)
    data.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    data.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        data.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    data.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n".encode("ascii")
    )
    return bytes(data)


def read_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


class IntakeTests(unittest.TestCase):
    def test_final_paragraph_survives_every_trailing_whitespace_form(self) -> None:
        for suffix in ('','\n','\r\n','\n\n',' \t\n','\r\r\n'):
            with self.subTest(suffix=repr(suffix)):
                text='First paragraph.\n\nLast paragraph.'+suffix
                paragraphs=intake._text_paragraphs(text,'src-test')
                self.assertEqual([p['text'] for p in paragraphs],['First paragraph.','Last paragraph.'])
                self.assertEqual(''.join(''.join(p['text'].split()) for p in paragraphs),''.join(text.split()))

    def test_contract_inventory_literal_offsets_and_repeatable_ids(self) -> None:
        with tempfile.TemporaryDirectory(prefix="np-intake-case-") as temp:
            root = Path(temp)
            content = (
                "# Results\r\n\r\n"
                "Values were 12.4 and 9.7. A increased; B decreased.\r\n\r\n"
                "A and B increased.\r\n\r\nOnly 0.05."
            )
            (root / "paper.md").write_bytes(content.encode("utf-8"))
            (root / "extra.txt").write_text("Additional supplied material.", encoding="utf-8")
            contract = {"required_fields": ["claims"], "nested": {"keep": True}}
            case = {
                "case_id": "smoke-14",
                "output_contract": contract,
                "materials": [
                    {"source": {"path": "paper.md", "title": "Declared title"}},
                    "extra.txt",
                    {"text": "Inline statement 2."},
                ],
                "docs": {"missing": {"sourcePath": "absent.pdf"}},
            }
            case_path = root / "case.json"
            case_path.write_text(json.dumps(case), encoding="utf-8")
            work = root / "work"
            result = intake.run_intake(case_path, work, explicit_sources=["paper.md"])

            self.assertEqual(result["source_count"], 3)
            self.assertEqual(json.loads((work / "contract.json").read_text(encoding="utf-8")), contract)
            inventory = json.loads((work / "sources.json").read_text(encoding="utf-8"))
            self.assertEqual(inventory["case_id"], "smoke-14")
            self.assertEqual(len(inventory["sources"]), 3)  # repeated file ref is deduplicated
            self.assertTrue(any(issue["kind"] == "missing_source" for issue in inventory["issues"]))
            paragraphs = read_jsonl(work / "paragraphs.jsonl")
            candidates = read_jsonl(work / "candidates.jsonl")
            self.assertTrue(any(row["text"] == "Only 0.05." for row in paragraphs))
            self.assertTrue(any(row["text"] == "A and B increased." for row in candidates))
            self.assertTrue(any(row["text"] == "A increased" and
                                row["split_reason"] == "split_on_semicolon" for row in candidates))

            extracted = {
                path.stem: path.read_bytes().decode("utf-8")
                for path in (work / "source_text").glob("*.txt")
            }
            for candidate in candidates:
                text = extracted[candidate["source_id"]]
                self.assertEqual(text[candidate["char_start"]:candidate["char_end"]], candidate["text"])

            # Content-addressed IDs remain identical when the same file is moved.
            copied = root / "copied"
            copied.mkdir()
            (copied / "paper.md").write_bytes((root / "paper.md").read_bytes())
            (copied / "case.json").write_text(json.dumps(case), encoding="utf-8")
            second = intake.run_intake(copied / "case.json", copied / "work")
            other = json.loads((copied / "work" / "sources.json").read_text(encoding="utf-8"))
            original_paper = next(row for row in inventory["sources"] if row["path"].endswith("paper.md"))
            copied_paper = next(row for row in other["sources"] if row["path"].endswith("paper.md"))
            self.assertEqual(original_paper["source_id"], copied_paper["source_id"])

    def test_task_prefers_working_directory_and_sources_use_case_directory(self) -> None:
        with tempfile.TemporaryDirectory(prefix="np-intake-paths-") as temp:
            root = Path(temp)
            input_dir, app_dir = root / "input", root / "app"
            input_dir.mkdir()
            app_dir.mkdir()
            (input_dir / "source.txt").write_text("Literal evidence.", encoding="utf-8")
            (input_dir / "task.md").write_text("input task", encoding="utf-8")
            (app_dir / "task.md").write_text("cwd task", encoding="utf-8")
            case = {"case_id": "paths", "output_contract": {"required_fields": []},
                    "materials": [{"path": "source.txt"}]}
            case_path = input_dir / "case.json"
            case_path.write_text(json.dumps(case), encoding="utf-8")
            work = app_dir / "work"
            run = subprocess.run(
                [sys.executable, str(SCRIPT), "--case", str(case_path), "--work", str(work), "--task", "task.md"],
                cwd=app_dir, capture_output=True, text=True, check=False,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual((work / "task.md").read_text(encoding="utf-8"), "cwd task")
            sources = json.loads((work / "sources.json").read_text(encoding="utf-8"))["sources"]
            self.assertEqual(Path(sources[0]["path"]), (input_dir / "source.txt").resolve())

    @unittest.skipUnless(
        any(__import__("importlib").util.find_spec(name) for name in ("fitz", "pdfplumber", "pypdf"))
        or shutil.which("pdftotext"),
        "requires a preinstalled offline PDF extractor",
    )
    def test_pdf_page_extraction_keeps_successful_fallback_out_of_issues(self) -> None:
        with tempfile.TemporaryDirectory(prefix="np-intake-pdf-") as temp:
            root = Path(temp)
            (root / "paper.pdf").write_bytes(write_minimal_pdf("Verified PDF sentence."))
            case = {"case_id": "pdf", "output_contract": {"required_fields": []},
                    "materials": [{"path": "paper.pdf"}]}
            case_path = root / "case.json"
            case_path.write_text(json.dumps(case), encoding="utf-8")
            work = root / "work"
            intake.run_intake(case_path, work)
            inventory = json.loads((work / "sources.json").read_text(encoding="utf-8"))
            paragraphs = read_jsonl(work / "paragraphs.jsonl")
            self.assertEqual(inventory["issues"], [])
            self.assertEqual(paragraphs[0]["text"], "Verified PDF sentence.")
            self.assertEqual(paragraphs[0]["location"]["page"], 1)
            self.assertIsNone(paragraphs[0]["location"]["bbox"])
            self.assertIn("extractor_attempts", inventory["sources"][0]["metadata"])

    def test_resources_paths_and_enclosing_password_redaction(self) -> None:
        with tempfile.TemporaryDirectory(prefix="np-intake-resources-") as temp:
            root = Path(temp)
            resources = root / "resources.yaml"
            resources.write_text(
                "tools:\n  pdftotext:\n    path: /opt/bin/pdftotext\n"
                "packages:\n  pypdf:\n    version: 1\n    module_path: /opt/pypdf/__init__.py\n",
                encoding="utf-8",
            )
            configured, issues = intake._resource_paths(resources)
            self.assertEqual(issues, [])
            self.assertEqual(configured, {"pdftotext": "/opt/bin/pdftotext",
                                          "pypdf": "/opt/pypdf/__init__.py"})
            safe = intake._safe_metadata({"title": "Provided", "metadata": {
                "nested": {"password": "do-not-save", "year": 2024}}})
            self.assertNotIn("do-not-save", json.dumps(safe))

    def test_same_file_later_password_is_retained_privately(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); (root/'paper.pdf').write_bytes(b'%PDF-test')
            case={'case_id':'credentials','output_contract':{},'materials':[{'path':'paper.pdf','password':'first-wrong'},{'path':'paper.pdf','password':'second-correct'}]}
            (root/'case.json').write_text(json.dumps(case),encoding='utf-8')
            tried=[]
            def extractor(path,password,resources):
                tried.append(password)
                return ([(1,'Real source sentence.')] if password=='second-correct' else [],'mock',[],True)
            with patch.object(intake,'_extract_pdf',side_effect=extractor): intake.run_intake(root/'case.json',root/'work')
            self.assertEqual(tried,['first-wrong','second-correct'])
            inventory=(root/'work/sources.json').read_text('utf-8')
            self.assertNotIn('first-wrong',inventory);self.assertNotIn('second-correct',inventory)
            self.assertTrue(read_jsonl(root/'work/paragraphs.jsonl'))


if __name__ == "__main__":
    unittest.main()
