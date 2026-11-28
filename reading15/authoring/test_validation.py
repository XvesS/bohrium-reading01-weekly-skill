"""Synthetic offline tests for the Reading15 graph validator."""

import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from reading15.submission.validate import main, validate_graph


def put_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def put_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def graph_fixture(root: Path) -> tuple[list[dict], list[dict]]:
    sources = {
        "sources": [{"source_id": "s-primary", "title": "First"}, {"source_id": "s-secondary", "title": "Second"}],
        "file_map": [], "status": "partial", "uncertainty": [],
    }
    paragraphs = [
        {"source_id": "s-primary", "paragraph_id": "p1", "text": "Alpha Method uses beta material."},
        {"source_id": "s-secondary", "paragraph_id": "p2", "text": "AP is also described."},
    ]
    nodes = [
        {"node_id": "method-a", "surface": "Alpha Method", "type": "Method", "layer": "concept", "source_id": "s-primary",
         "anchor": {"source_id": "s-primary", "paragraph_id": "p1", "quote": "Alpha Method"},
         "anchors": [{"source_id": "s-secondary", "paragraph_id": "p2", "quote": "AP"}],
         "aliases": [{"surface": "AP", "anchor": {"source_id": "s-secondary", "paragraph_id": "p2", "quote": "AP"}}],
         "attribution": "self", "added_in": "primary"},
        {"node_id": "material-a", "surface": "beta material", "type": "Material", "layer": "concept", "source_id": "s-primary",
         "anchor": {"source_id": "s-primary", "paragraph_id": "p1", "quote": "beta material"}, "attribution": "self", "added_in": "primary"},
    ]
    edges = [{
        "edge_id": "edge-a", "subject": "method-a", "relation": "uses", "object": "material-a",
        "direction": "subject_to_object", "qualifiers": {}, "evidence_strength": "direct", "attribution": "self",
        "anchor": {"source_id": "s-primary", "paragraph_id": "p1", "quote": "Alpha Method uses beta material."},
        "claim_text": "Alpha Method uses beta material.", "added_in": "primary",
    }]
    put_json(root / "sources.json", sources)
    put_jsonl(root / "paragraphs.jsonl", paragraphs)
    put_jsonl(root / "nodes.jsonl", nodes)
    put_jsonl(root / "edges.jsonl", edges)
    provenance = []
    for kind, rows, id_field in (("node", nodes, "node_id"), ("edge", edges, "edge_id")):
        for index, row in enumerate(rows):
            for anchor in [row["anchor"], *row.get("anchors", [])]:
                provenance.append({"record_id": f"{kind}-{index}-{len(provenance)}", "target_kind": kind,
                                   "target_id": row[id_field], **anchor})
    put_jsonl(root / "provenance.jsonl", provenance)
    put_jsonl(root / "merge_decisions.jsonl", [])
    put_json(root / "id_redirects.json", {})
    return nodes, edges


class ValidationTests(unittest.TestCase):
    def test_valid_partial_graph_and_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            graph_fixture(root)
            result = validate_graph(root)
            self.assertTrue(result["valid"], result["errors"])
            self.assertEqual(result["metrics"]["node_count"], 2)
            self.assertEqual(result["metrics"]["quote_rate"]["fraction"], 1.0)
            self.assertEqual(result["metrics"]["evidence_binding_rate"]["fraction"], 1.0)
            self.assertNotIn("semantic_accuracy", result["metrics"])
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(["--output", str(root)]), 0)
            self.assertTrue(json.loads((root / "validation.json").read_text(encoding="utf-8"))["valid"])

    def test_invalid_relation_and_malformed_input_are_safe(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            nodes, edges = graph_fixture(root)
            edges[0]["relation"] = "made_up"
            put_jsonl(root / "edges.jsonl", edges)
            result = validate_graph(root)
            self.assertFalse(result["valid"])
            self.assertTrue(any("unknown relation" in error for error in result["errors"]))
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(["--output", str(root)]), 1)

            edges[0]["subject"] = ["unhashable"]
            put_jsonl(root / "edges.jsonl", edges)
            malformed = validate_graph(root)
            self.assertFalse(malformed["valid"])
            self.assertTrue(malformed["errors"])

    def test_cited_attribution_cannot_be_labeled_direct(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _, edges = graph_fixture(root)
            edges[0]["attribution"] = "cited"
            edges[0]["evidence_strength"] = "direct"
            put_jsonl(root / "edges.jsonl", edges)
            result = validate_graph(root)
            self.assertFalse(result["valid"])
            self.assertTrue(any("cited attribution requires evidence_strength 'cited'" in error for error in result["errors"]))

    def test_keep_separate_decision_can_preserve_instances(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            graph_fixture(root)
            nodes = json.loads("[" + ",".join((root / "nodes.jsonl").read_text(encoding="utf-8").splitlines()) + "]")
            first = {"node_id": "sample-a", "surface": "Alpha", "type": "Researcher", "layer": "instance", "source_id": "s-primary",
                     "anchor": {"source_id": "s-primary", "paragraph_id": "p1", "quote": "Alpha Method"}, "attribution": "self", "added_in": "primary"}
            second = {"node_id": "sample-b", "surface": "AP", "type": "Researcher", "layer": "instance", "source_id": "s-secondary",
                      "anchor": {"source_id": "s-secondary", "paragraph_id": "p2", "quote": "AP"}, "attribution": "self", "added_in": "secondary"}
            nodes.extend([first, second])
            put_jsonl(root / "nodes.jsonl", nodes)
            provenance = [json.loads(line) for line in (root / "provenance.jsonl").read_text(encoding="utf-8").splitlines()]
            for record in (first, second):
                provenance.append({"record_id": "prov-" + record["node_id"], "target_kind": "node", "target_id": record["node_id"], **record["anchor"]})
            put_jsonl(root / "provenance.jsonl", provenance)
            put_jsonl(root / "merge_decisions.jsonl", [{
                "decision_id": "separate-a-b", "candidate_a": "sample-a", "candidate_b": "sample-b", "decision": "keep_separate",
                "basis": "Same surface does not establish same identity.",
                "evidence": [first["anchor"], second["anchor"]], "candidate_snapshots": [first, second],
            }])
            result = validate_graph(root)
            self.assertTrue(result["valid"], result["errors"])
            self.assertEqual(result["metrics"]["merge_decision_counts"]["keep_separate"], 1)

    def test_final_requires_three_real_query_bundles_and_matching_hash(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            nodes, edges = graph_fixture(root)
            graph_hash = hashlib.sha256(json.dumps({"nodes": nodes, "edges": edges}, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
            statuses = ("answered", "undetermined", "answered")
            for index, status in enumerate(statuses, 1):
                directory = root / "queries" / f"q{index}"
                directory.mkdir(parents=True)
                (directory / "query.md").write_text("# Query\n", encoding="utf-8")
                (directory / "evidence.md").write_text("Evidence checked.\n", encoding="utf-8")
                spec = {"query_id": f"q{index}", "question": "synthetic query"}
                result = {"query": spec, "status": status}
                stdout = (json.dumps(result, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
                put_json(directory / "spec.json", spec)
                (directory / "result.json").write_bytes(stdout)
                (directory / "stdout.txt").write_bytes(stdout)
                put_json(directory / "run.log", {
                    "command": ["python", "query.py"], "started_utc": "2026-11-28T10:00:00Z",
                    "finished_utc": "2026-11-28T10:00:01Z", "exit_code": 0, "graph_sha256": graph_hash,
                    "stdout_sha256": hashlib.sha256(stdout).hexdigest(),
                })
            result = validate_graph(root, final=True)
            self.assertTrue(result["valid"], result["errors"])


if __name__ == "__main__":
    unittest.main()
