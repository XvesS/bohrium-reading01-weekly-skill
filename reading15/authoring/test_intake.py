"""Offline regression checks for reading15.submission.scripts.intake."""

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parents[1] / "submission" / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))
from intake import prepare  # noqa: E402


class IntakeTests(unittest.TestCase):
    def make_case(self, root: Path, *, conflicting: bool = False) -> dict:
        (root / "task.md").write_text("Read the supplied papers.", encoding="utf-8")
        (root / "resources.yaml").write_text("mode: offline\n", encoding="utf-8")
        primary = {
            "source_id": "src-primary",
            "doi": "10.1234/example.primary",
            "title": "Primary paper",
            "authors": ["Ada Author"],
            "license": "CC-BY-4.0",
            "sections": [{"title": "Methods", "paragraphs": [
                {"paragraph_id": "p-1", "text": "  Exact source text.\nSecond line."},
            ]}],
        }
        secondary = {
            "papers": [{
                "source_id": "src-secondary",
                "sections": [{"heading": "Results", "paragraphs": [
                    {"id": "s-1", "content": "Secondary evidence."},
                ]}],
            }],
        }
        if conflicting:
            secondary["papers"].append({
                "source_id": "src-primary",
                "title": "Primary paper",
                "authors": ["Ada Author"],
                "license": "CC-BY-4.0",
                "sections": [{"title": "Methods", "paragraphs": [
                    {"paragraph_id": "p-1", "text": "Different text with the same ID."},
                ]}],
            })
        (root / "primary-material.json").write_text(json.dumps(primary), encoding="utf-8")
        (root / "secondary-material.json").write_text(json.dumps(secondary), encoding="utf-8")
        # This combined index can enrich metadata, but is not an independent
        # paper and its paragraph must never be emitted as evidence.
        (root / "material.json").write_text(json.dumps({"items": [
            {"source_id": "index-only", "title": "Index row",
             "paragraphs": [{"paragraph_id": "fake", "text": "Not paper evidence."}]},
        ]}), encoding="utf-8")
        (root / "corpus-manifest.json").write_text(json.dumps({"files": [
            {"source_id": "src-primary", "path": "papers/primary.pdf", "sha256": "declared-hash"},
        ]}), encoding="utf-8")
        case = {
            "case_id": "fixture-15",
            "doi": "10.1234/example.primary",
            "title": "Case-level primary title",
            "authors": ["Case-level author"],
            "output_contract": {"required": ["entities", "relations"]},
        }
        (root / "case.json").write_text(json.dumps(case), encoding="utf-8")
        return case

    def test_offline_normalization_deduplicates_sources_and_keeps_exact_text(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.make_case(root)
            out = root / "out"
            context = prepare(root / "case.json", root, out)

            self.assertEqual(context["status"], "partial")  # secondary metadata is incomplete
            self.assertEqual(context["case_id"], "fixture-15")
            sources = json.loads((out / "sources.json").read_text(encoding="utf-8"))["sources"]
            self.assertEqual({source["source_id"] for source in sources}, {"src-primary", "src-secondary"})
            primary = next(source for source in sources if source["source_id"] == "src-primary")
            self.assertEqual(primary["sha256"], hashlib.sha256((root / "primary-material.json").read_bytes()).hexdigest())
            self.assertEqual(primary["declared_sha256"], "declared-hash")
            self.assertEqual(primary["hash_scope"], "papers/primary.pdf")
            self.assertEqual(primary["hash_verification"], "unavailable")
            self.assertIn("papers/primary.pdf", primary["files"])
            secondary = next(source for source in sources if source["source_id"] == "src-secondary")
            self.assertEqual(secondary["doi"], "not_reported")
            self.assertEqual(secondary["title"], "not_reported")
            self.assertEqual(secondary["authors"], "not_reported")

            rows = [json.loads(line) for line in (out / "paragraphs.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["text"], "  Exact source text.\nSecond line.")
            self.assertNotIn("Not paper evidence.", "\n".join(row["text"] for row in rows))
            self.assertIn("  Exact source text.\nSecond line.", (out / "reading_packet.md").read_text(encoding="utf-8"))

    def test_conflicting_duplicate_paragraph_id_is_omitted_and_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.make_case(root, conflicting=True)
            out = root / "out"
            context = prepare(root / "case.json", root, out)
            self.assertEqual(context["status"], "partial")
            rows = [json.loads(line) for line in (out / "paragraphs.jsonl").read_text(encoding="utf-8").splitlines()]
            self.assertFalse(any(row["paragraph_id"] == "p-1" for row in rows))
            self.assertTrue(any("Conflicting text for duplicate paragraph ID 'p-1'" in item
                                for item in context["uncertainty"]))

    def test_manifest_hash_mismatch_is_reported_only_for_same_material_file(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.make_case(root)
            manifest_path = root / "corpus-manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["files"][0]["path"] = "primary-material.json"
            manifest["files"][0]["sha256"] = "0" * 64
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

            out = root / "out"
            context = prepare(root / "case.json", root, out)
            self.assertEqual(context["status"], "partial")
            source = next(item for item in context["sources"] if item["source_id"] == "src-primary")
            self.assertEqual(source["hash_scope"], "primary-material.json")
            self.assertEqual(source["hash_verification"], "mismatch")
            self.assertNotEqual(source["sha256"], source["declared_sha256"])
            self.assertTrue(any("Declared SHA-256 mismatch for source src-primary" in item
                                for item in context["uncertainty"]))


if __name__ == "__main__":
    unittest.main()
