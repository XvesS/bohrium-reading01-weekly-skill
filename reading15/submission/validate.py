#!/usr/bin/env python3
"""Offline, standard-library validator for Reading15 evidence graphs.

The validator checks structure, links, source anchors and provenance. It does
not judge whether an extracted scientific claim is semantically correct.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any


SCHEMA_DIR = Path(__file__).resolve().parent / "schema"
NODE_TYPES = ["Researcher", "Material", "Method", "Task", "Metric", "Finding", "Dataset", "Condition", "Venue"]
CONCEPT_TYPES = {"Method", "Material", "Task", "Metric"}
LAYERS = {"concept", "instance"}
ATTRIBUTIONS = {"self", "cited"}
ADDED_IN = {"primary", "secondary"}
EVIDENCE_STRENGTHS = {"direct", "cited", "inferred", "none"}
GRAPH_FILES = [
    "sources.json", "paragraphs.jsonl", "nodes.jsonl", "edges.jsonl",
    "provenance.jsonl", "merge_decisions.jsonl", "id_redirects.json",
]
REQUIRED_ANCHOR_FIELDS = ("source_id", "paragraph_id", "quote")


def _json_file(path: Path, errors: list[str], label: str) -> Any:
    try:
        with path.open("r", encoding="utf-8") as stream:
            return json.load(stream)
    except FileNotFoundError:
        errors.append(f"Missing required file: {label}")
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        errors.append(f"Cannot read {label}: {exc}")
    return None


def _jsonl_file(path: Path, errors: list[str], label: str, *, required: bool = True) -> list[dict[str, Any]]:
    try:
        stream = path.open("r", encoding="utf-8")
    except FileNotFoundError:
        if required:
            errors.append(f"Missing required file: {label}")
        return []
    except (OSError, UnicodeError) as exc:
        errors.append(f"Cannot read {label}: {exc}")
        return []
    rows: list[dict[str, Any]] = []
    with stream:
        for line_no, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                errors.append(f"{label}:{line_no}: invalid JSON ({exc.msg})")
                continue
            if not isinstance(value, dict):
                errors.append(f"{label}:{line_no}: each JSONL row must be an object")
                continue
            rows.append(value)
    return rows


def _nonempty_str(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _enum_value(value: Any, choices: set[str]) -> bool:
    return isinstance(value, str) and value in choices


def _unique_ids(rows: list[dict[str, Any]], field: str, label: str, errors: list[str]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for index, row in enumerate(rows, 1):
        value = row.get(field)
        if not _nonempty_str(value):
            errors.append(f"{label} row {index}: {field} must be a non-empty string")
            continue
        if value in result:
            errors.append(f"{label}: duplicate {field} {value!r}")
            continue
        result[value] = row
    return result


def _anchors(record: dict[str, Any], label: str, errors: list[str]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    primary = record.get("anchor")
    if not isinstance(primary, dict):
        errors.append(f"{label}: anchor must be an object")
    else:
        found.append(primary)
    extra = record.get("anchors", [])
    if not isinstance(extra, list):
        errors.append(f"{label}: anchors must be an array")
    else:
        for i, anchor in enumerate(extra, 1):
            if not isinstance(anchor, dict):
                errors.append(f"{label}: anchors[{i - 1}] must be an object")
            else:
                found.append(anchor)
    for i, anchor in enumerate(found, 1):
        for key in REQUIRED_ANCHOR_FIELDS:
            if not _nonempty_str(anchor.get(key)):
                errors.append(f"{label}: anchor {i} field {key} must be a non-empty string")
    return found


def _anchor_key(anchor: dict[str, Any]) -> tuple[Any, Any, Any]:
    values = (anchor.get("source_id"), anchor.get("paragraph_id"), anchor.get("quote"))
    return values if all(isinstance(value, str) for value in values) else (None, None, None)


def _check_anchor(anchor: dict[str, Any], *, label: str, sources: set[str], paragraphs: dict[tuple[str, str], str], errors: list[str], counters: dict[str, int]) -> str | None:
    source_id, paragraph_id, quote = (anchor.get(key) for key in REQUIRED_ANCHOR_FIELDS)
    counters["anchors"] += 1
    if not (_nonempty_str(source_id) and _nonempty_str(paragraph_id) and _nonempty_str(quote)):
        return None
    good = True
    if source_id not in sources:
        errors.append(f"{label}: unknown source_id {source_id!r}")
        good = False
    paragraph = paragraphs.get((source_id, paragraph_id))
    if paragraph is None:
        errors.append(f"{label}: paragraph {paragraph_id!r} is not present for source {source_id!r}")
        good = False
    elif quote not in paragraph:
        errors.append(f"{label}: quote is not an exact substring of paragraph {paragraph_id!r}")
        good = False
    if good:
        counters["valid_quotes"] += 1
    return source_id


def _validate_source_hashes(output_dir: Path, sources_obj: dict[str, Any], source_rows: list[dict[str, Any]], errors: list[str], warnings: list[str]) -> None:
    """Verify any declared SHA-256 when its packaged path is available."""
    checks: list[tuple[str, Any, Any]] = []
    file_map = sources_obj.get("file_map", [])
    if isinstance(file_map, list):
        for row in file_map:
            if isinstance(row, dict):
                path = row.get("path", row.get("relative_path", row.get("file")))
                digest = row.get("sha256", row.get("input_sha256", row.get("hash")))
                if digest is not None:
                    checks.append((str(path or "file_map entry"), path, digest))
    elif file_map is not None:
        errors.append("sources.json: file_map must be an array")
    for row in source_rows:
        path = row.get("path", row.get("relative_path", row.get("file", row.get("input_file"))))
        digest = row.get("sha256", row.get("input_sha256", row.get("hash")))
        if digest is not None:
            if str(digest).strip().lower() in {"", "not_reported", "not reported", "unknown", "none"}:
                continue
            if not _nonempty_str(path):
                source_id = row.get("source_id")
                related = [item for item in file_map if isinstance(item, dict)
                           and isinstance(item.get("source_ids", []), list)
                           and source_id in item.get("source_ids", [])
                           and item.get("role") in {"primary_paper", "secondary_paper", "primary_material", "secondary_material"}]
                if related:
                    path = related[0].get("file")
                elif isinstance(row.get("files"), list) and row["files"]:
                    path = row["files"][0]
            checks.append((str(row.get("source_id", "source")), path, digest))

    seen: set[tuple[str, str]] = set()
    for label, raw_path, digest in checks:
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            errors.append(f"{label}: declared SHA-256 must be 64 hexadecimal characters")
            continue
        if not _nonempty_str(raw_path):
            warnings.append(f"{label}: SHA-256 is declared without a packaged path; hash could not be verified")
            continue
        candidate = (output_dir / raw_path).resolve()
        try:
            candidate.relative_to(output_dir.resolve())
        except ValueError:
            warnings.append(f"{label}: source path is outside the output directory; hash could not be verified offline")
            continue
        key = (str(candidate), digest.lower())
        if key in seen:
            continue
        seen.add(key)
        if not candidate.is_file():
            warnings.append(f"{label}: declared source file is unavailable for hash verification: {raw_path}")
            continue
        h = hashlib.sha256()
        try:
            with candidate.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    h.update(chunk)
        except OSError as exc:
            errors.append(f"{label}: cannot hash {raw_path}: {exc}")
            continue
        if h.hexdigest().lower() != digest.lower():
            errors.append(f"{label}: SHA-256 mismatch for {raw_path}")


def _node_sources(node: dict[str, Any], anchor_rows: list[dict[str, Any]]) -> set[str]:
    values = {a.get("source_id") for a in anchor_rows if _nonempty_str(a.get("source_id"))}
    if node.get("layer") == "instance" and _nonempty_str(node.get("source_id")):
        values.add(node["source_id"])
    return values


def _validate_redirects(value: Any, nodes: dict[str, dict[str, Any]], errors: list[str]) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        errors.append("id_redirects.json must be an object mapping removed node IDs to surviving node IDs")
        return {}
    redirects: dict[str, str] = {}
    for old, new in value.items():
        if not _nonempty_str(old) or not _nonempty_str(new):
            errors.append("id_redirects.json keys and values must be non-empty strings")
            continue
        if old in nodes:
            errors.append(f"id_redirects.json: redirected ID {old!r} is still present in nodes.jsonl")
        redirects[old] = new
    for old in redirects:
        seen: set[str] = set()
        current = old
        while current in redirects:
            if current in seen:
                errors.append(f"id_redirects.json: redirect cycle involving {current!r}")
                break
            seen.add(current)
            current = redirects[current]
        if current not in nodes:
            errors.append(f"id_redirects.json: redirect from {old!r} ends at unknown node {current!r}")
    return redirects


def _resolve_id(node_id: Any, redirects: dict[str, str]) -> Any:
    if not isinstance(node_id, str):
        return node_id
    seen: set[Any] = set()
    while node_id in redirects and node_id not in seen:
        seen.add(node_id)
        node_id = redirects[node_id]
    return node_id


def _graph_hash(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> str:
    """Match the graph digest used by the query runner (parsed rows, stable keys)."""
    encoded = json.dumps({"nodes": nodes, "edges": edges}, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _parse_utc(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        return None
    return parsed


def _validate_final(output_dir: Path, sources: dict[str, Any], graph_sha256: str, errors: list[str]) -> None:
    source_rows = sources.get("sources", []) if isinstance(sources, dict) else []
    if isinstance(source_rows, list) and len([row for row in source_rows if isinstance(row, dict)]) < 2:
        errors.append("--final: sources.json must list at least two independent sources")

    query_dirs: set[Path] = set()
    try:
        for path in output_dir.rglob("query.md"):
            if path.is_file():
                query_dirs.add(path.parent)
    except OSError as exc:
        errors.append(f"--final: cannot inspect query directories: {exc}")
        return

    required = ("query.md", "result.json", "evidence.md", "run.log", "spec.json", "stdout.txt")
    complete = 0
    undetermined = False
    for directory in sorted(query_dirs):
        missing = [name for name in required if not (directory / name).is_file()]
        if missing:
            errors.append(f"--final: query directory {directory.relative_to(output_dir)} is missing {', '.join(missing)}")
            continue
        complete += 1
        result_path = directory / "result.json"
        try:
            with result_path.open("r", encoding="utf-8") as stream:
                result = json.load(stream)
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            errors.append(f"--final: cannot read {result_path.relative_to(output_dir)}: {exc}")
            result = None
        if not isinstance(result, dict):
            errors.append(f"--final: {result_path.relative_to(output_dir)} must contain a JSON object")
        elif not _nonempty_str(result.get("status")):
            errors.append(f"--final: {result_path.relative_to(output_dir)} requires a non-empty status")
        elif result["status"].strip().lower() == "undetermined":
            undetermined = True

        log_path = directory / "run.log"
        try:
            with log_path.open("r", encoding="utf-8") as stream:
                run = json.load(stream)
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            errors.append(f"--final: run.log in {directory.relative_to(output_dir)} must be a JSON object: {exc}")
            continue
        if not isinstance(run, dict):
            errors.append(f"--final: run.log in {directory.relative_to(output_dir)} must be a JSON object")
            continue
        command = run.get("command")
        if not (_nonempty_str(command) or (isinstance(command, list) and command and all(_nonempty_str(part) for part in command))):
            errors.append(f"--final: run.log in {directory.relative_to(output_dir)} requires a non-empty command string or argv array")
        started = _parse_utc(run.get("started_utc"))
        finished = _parse_utc(run.get("finished_utc"))
        if started is None:
            errors.append(f"--final: run.log in {directory.relative_to(output_dir)} requires ISO-8601 started_utc with timezone")
        if finished is None:
            errors.append(f"--final: run.log in {directory.relative_to(output_dir)} requires ISO-8601 finished_utc with timezone")
        elif started is not None and finished < started:
            errors.append(f"--final: run.log in {directory.relative_to(output_dir)} finishes before it starts")
        exit_code = run.get("exit_code")
        if not isinstance(exit_code, int) or isinstance(exit_code, bool):
            errors.append(f"--final: run.log in {directory.relative_to(output_dir)} requires integer exit_code")
        elif exit_code != 0:
            errors.append(f"--final: query command in {directory.relative_to(output_dir)} exited with code {exit_code}")
        supplied_hash = run.get("graph_sha256")
        if not isinstance(supplied_hash, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", supplied_hash):
            errors.append(f"--final: run.log in {directory.relative_to(output_dir)} requires a 64-character graph_sha256")
        elif supplied_hash.lower() != graph_sha256.lower():
            errors.append(f"--final: graph_sha256 in {directory.relative_to(output_dir)} does not match the graph files")

        spec_path = directory / "spec.json"
        try:
            with spec_path.open("r", encoding="utf-8") as stream:
                spec = json.load(stream)
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            errors.append(f"--final: cannot read spec.json in {directory.relative_to(output_dir)}: {exc}")
            spec = None
        if isinstance(result, dict) and spec is not None and result.get("query") != spec:
            errors.append(f"--final: result.query in {directory.relative_to(output_dir)} differs from spec.json")

        stdout_path = directory / "stdout.txt"
        try:
            stdout_bytes = stdout_path.read_bytes()
        except OSError as exc:
            errors.append(f"--final: cannot read stdout.txt in {directory.relative_to(output_dir)}: {exc}")
            stdout_bytes = None
        stdout_hash = run.get("stdout_sha256")
        if not isinstance(stdout_hash, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", stdout_hash):
            errors.append(f"--final: run.log in {directory.relative_to(output_dir)} requires a 64-character stdout_sha256")
        elif stdout_bytes is not None and hashlib.sha256(stdout_bytes).hexdigest() != stdout_hash.lower():
            errors.append(f"--final: stdout.txt hash in {directory.relative_to(output_dir)} does not match run.log")
        if stdout_bytes is not None:
            try:
                stdout_result = json.loads(stdout_bytes.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError) as exc:
                errors.append(f"--final: stdout.txt in {directory.relative_to(output_dir)} is not JSON: {exc}")
            else:
                if isinstance(result, dict) and stdout_result != result:
                    errors.append(f"--final: result.json in {directory.relative_to(output_dir)} differs from actual worker stdout")

    if complete < 3:
        errors.append(f"--final: found {complete} complete query directories; at least 3 are required")
    if not undetermined:
        errors.append("--final: at least one query result.json must have status 'undetermined'")


def _validate_graph(output_dir: str | Path, final: bool = False) -> dict[str, Any]:
    """Validate graph files under *output_dir* and return errors, warnings, metrics."""
    root = Path(output_dir).expanduser().resolve()
    errors: list[str] = []
    warnings: list[str] = []
    if not root.is_dir():
        return {"valid": False, "errors": [f"Output directory does not exist or is not a directory: {root}"], "warnings": [], "metrics": {}}

    counters = {"anchors": 0, "valid_quotes": 0}
    source_obj = _json_file(root / "sources.json", errors, "sources.json")
    if not isinstance(source_obj, dict):
        if source_obj is not None:
            errors.append("sources.json must contain an object")
        source_obj = {}
    source_rows = source_obj.get("sources", [])
    if not isinstance(source_rows, list):
        errors.append("sources.json: sources must be an array")
        source_rows = []
    sources: dict[str, dict[str, Any]] = {}
    for i, row in enumerate(source_rows, 1):
        if not isinstance(row, dict):
            errors.append(f"sources.json: sources[{i - 1}] must be an object")
            continue
        source_id = row.get("source_id")
        if not _nonempty_str(source_id):
            errors.append(f"sources.json: sources[{i - 1}].source_id must be a non-empty string")
            continue
        if source_id in sources:
            errors.append(f"sources.json: duplicate source_id {source_id!r}")
            continue
        sources[source_id] = row
    if "status" not in source_obj or not _nonempty_str(source_obj.get("status")):
        errors.append("sources.json: status must be a non-empty string")
    if "uncertainty" not in source_obj:
        errors.append("sources.json: uncertainty field is required (it may be empty)")
    if "file_map" not in source_obj:
        errors.append("sources.json: file_map field is required (it may be empty)")

    paragraph_rows = _jsonl_file(root / "paragraphs.jsonl", errors, "paragraphs.jsonl")
    paragraphs: dict[tuple[str, str], str] = {}
    for i, row in enumerate(paragraph_rows, 1):
        source_id, paragraph_id, text = row.get("source_id"), row.get("paragraph_id"), row.get("text")
        if not _nonempty_str(source_id) or not _nonempty_str(paragraph_id) or not isinstance(text, str):
            errors.append(f"paragraphs.jsonl row {i}: source_id and paragraph_id must be strings and text must be a string")
            continue
        if source_id not in sources:
            errors.append(f"paragraphs.jsonl row {i}: unknown source_id {source_id!r}")
        key = (source_id, paragraph_id)
        if key in paragraphs:
            errors.append(f"paragraphs.jsonl: duplicate paragraph {paragraph_id!r} for source {source_id!r}")
            continue
        paragraphs[key] = text

    nodes_rows = _jsonl_file(root / "nodes.jsonl", errors, "nodes.jsonl")
    edges_rows = _jsonl_file(root / "edges.jsonl", errors, "edges.jsonl")
    provenance_rows = _jsonl_file(root / "provenance.jsonl", errors, "provenance.jsonl")
    merge_rows = _jsonl_file(root / "merge_decisions.jsonl", errors, "merge_decisions.jsonl", required=bool(final))
    redirects_value = _json_file(root / "id_redirects.json", errors, "id_redirects.json") if (root / "id_redirects.json").exists() else {}

    nodes = _unique_ids(nodes_rows, "node_id", "nodes.jsonl", errors)
    edges = _unique_ids(edges_rows, "edge_id", "edges.jsonl", errors)
    source_set = set(sources)
    node_anchor_map: dict[str, list[dict[str, Any]]] = {}
    node_sources: dict[str, set[str]] = {}
    node_type_counts = {entity_type: 0 for entity_type in NODE_TYPES}
    node_layer_counts = {layer: 0 for layer in sorted(LAYERS)}
    used_sources: set[str] = set()

    for node_id, node in nodes.items():
        label = f"node {node_id!r}"
        surface, entity_type, layer = node.get("surface"), node.get("type"), node.get("layer")
        if not _nonempty_str(surface):
            errors.append(f"{label}: surface must be a non-empty string")
        if not isinstance(entity_type, str) or entity_type not in NODE_TYPES:
            errors.append(f"{label}: unknown type {entity_type!r}")
        else:
            node_type_counts[entity_type] += 1
        if not _enum_value(layer, LAYERS):
            errors.append(f"{label}: layer must be 'concept' or 'instance'")
        else:
            node_layer_counts[layer] += 1
            if layer == "concept" and (not isinstance(entity_type, str) or entity_type not in CONCEPT_TYPES):
                errors.append(f"{label}: concept nodes may only have types Method, Material, Task, or Metric")
            if layer == "instance" and not _nonempty_str(node.get("source_id")):
                errors.append(f"{label}: instance nodes require source_id")
        if not _enum_value(node.get("attribution"), ATTRIBUTIONS):
            errors.append(f"{label}: attribution must be 'self' or 'cited'")
        if not _enum_value(node.get("added_in"), ADDED_IN):
            errors.append(f"{label}: added_in must be 'primary' or 'secondary'")

        anchors = _anchors(node, label, errors)
        node_anchor_map[node_id] = anchors
        aliases_for_match = node.get("aliases", [])
        anchor_source_ids: set[str] = set()
        for anchor_index, anchor in enumerate(anchors, 1):
            src = _check_anchor(anchor, label=f"{label} anchor {anchor_index}", sources=source_set, paragraphs=paragraphs, errors=errors, counters=counters)
            if src:
                anchor_source_ids.add(src)
                used_sources.add(src)
            if _nonempty_str(surface):
                paragraph = paragraphs.get((anchor.get("source_id"), anchor.get("paragraph_id")), "")
                quote = anchor.get("quote", "")
                surface_present = (isinstance(quote, str) and surface in quote) or (isinstance(paragraph, str) and surface in paragraph)
                alias_present = False
                if anchor_index > 1 and isinstance(aliases_for_match, list):
                    for alias in aliases_for_match:
                        if not isinstance(alias, dict) or not isinstance(alias.get("anchor"), dict) or not _nonempty_str(alias.get("surface")):
                            continue
                        alias_anchor = alias["anchor"]
                        if _anchor_key(alias_anchor) != _anchor_key(anchor):
                            continue
                        alias_quote = alias_anchor.get("quote")
                        alias_paragraph = paragraphs.get((alias_anchor.get("source_id"), alias_anchor.get("paragraph_id")), "")
                        if (isinstance(alias_quote, str) and alias["surface"] in alias_quote) or (isinstance(alias_paragraph, str) and alias["surface"] in alias_paragraph):
                            alias_present = True
                            break
                if anchor_index == 1 and not surface_present:
                    errors.append(f"{label}: primary surface {surface!r} is absent from its primary anchor quote and paragraph")
                elif anchor_index > 1 and not (surface_present or alias_present):
                    errors.append(f"{label}: additional anchor must contain the primary surface or an evidenced alias surface")
        aliases = node.get("aliases", [])
        if not isinstance(aliases, list):
            errors.append(f"{label}: aliases must be an array")
        else:
            for alias_index, alias in enumerate(aliases, 1):
                alias_label = f"{label} alias {alias_index}"
                if not isinstance(alias, dict):
                    errors.append(f"{alias_label}: must be an object")
                    continue
                alias_surface = alias.get("surface")
                if not _nonempty_str(alias_surface):
                    errors.append(f"{alias_label}: surface must be a non-empty string")
                alias_anchor = alias.get("anchor")
                if not isinstance(alias_anchor, dict):
                    errors.append(f"{alias_label}: anchor must be an object")
                    continue
                alias_source = _check_anchor(alias_anchor, label=alias_label, sources=source_set, paragraphs=paragraphs, errors=errors, counters=counters)
                if alias_source:
                    anchor_source_ids.add(alias_source)
                    used_sources.add(alias_source)
                alias_paragraph = paragraphs.get((alias_anchor.get("source_id"), alias_anchor.get("paragraph_id")), "")
                alias_quote = alias_anchor.get("quote")
                if _nonempty_str(alias_surface) and not ((isinstance(alias_quote, str) and alias_surface in alias_quote) or alias_surface in alias_paragraph):
                    errors.append(f"{alias_label}: alias surface is absent from its anchor quote and paragraph")
        if layer == "instance":
            node_source = node.get("source_id")
            if not _nonempty_str(node_source) or node_source not in source_set:
                errors.append(f"{label}: unknown source_id {node_source!r}")
            if len(anchor_source_ids) != 1:
                errors.append(f"{label}: instance anchors must identify exactly one source")
            elif node_source != next(iter(anchor_source_ids)):
                errors.append(f"{label}: source_id must match its only anchor source")
        elif layer == "concept" and node.get("source_id") is not None:
            node_source = node.get("source_id")
            if not _nonempty_str(node_source) or node_source not in source_set:
                errors.append(f"{label}: concept source_id must identify a declared source")
            elif anchor_source_ids and node_source not in anchor_source_ids:
                errors.append(f"{label}: concept source_id must be represented in its anchors")
        node_sources[node_id] = anchor_source_ids | ({node.get("source_id")} if _nonempty_str(node.get("source_id")) and layer == "instance" else set())

    relations_obj = _json_file(SCHEMA_DIR / "relation_types.json", errors, "schema/relation_types.json")
    if not isinstance(relations_obj, dict):
        relations_obj = {}
        errors.append("schema/relation_types.json must contain an object")
    relation_counts = {relation: 0 for relation in relations_obj}
    edge_anchor_map: dict[str, list[dict[str, Any]]] = {}
    for edge_id, edge in edges.items():
        label = f"edge {edge_id!r}"
        subject_id, object_id = edge.get("subject"), edge.get("object")
        subject = nodes.get(subject_id) if isinstance(subject_id, str) else None
        obj = nodes.get(object_id) if isinstance(object_id, str) else None
        if subject is None:
            errors.append(f"{label}: unknown subject node {subject_id!r}")
        if obj is None:
            errors.append(f"{label}: unknown object node {object_id!r}")
        relation = edge.get("relation")
        rule = relations_obj.get(relation) if isinstance(relation, str) else None
        if edge.get("direction") != "subject_to_object":
            errors.append(f"{label}: direction must be 'subject_to_object'")
        if not isinstance(edge.get("qualifiers"), dict):
            errors.append(f"{label}: qualifiers must be an object")
        if rule is None:
            errors.append(f"{label}: unknown relation {relation!r}")
        else:
            relation_counts[relation] += 1
            if subject is not None and obj is not None:
                domain, range_ = rule.get("domain", []), rule.get("range", [])
                if "*" not in domain and subject.get("type") not in domain:
                    errors.append(f"{label}: {relation} domain does not allow subject type {subject.get('type')!r}")
                if "*" not in range_ and obj.get("type") not in range_:
                    errors.append(f"{label}: {relation} range does not allow object type {obj.get('type')!r}")
                if rule.get("same_type") and subject.get("type") != obj.get("type"):
                    errors.append(f"{label}: {relation} requires subject and object to have the same type")
                if rule.get("subject_layer") and subject.get("layer") != rule["subject_layer"]:
                    errors.append(f"{label}: {relation} requires a {rule['subject_layer']} subject")
                if rule.get("object_layer") and obj.get("layer") != rule["object_layer"]:
                    errors.append(f"{label}: {relation} requires a {rule['object_layer']} object")
        strength = edge.get("evidence_strength")
        if not isinstance(strength, str) or strength not in EVIDENCE_STRENGTHS:
            errors.append(f"{label}: invalid evidence_strength {strength!r}")
        if relation == "co_occurs_with" and strength != "none":
            errors.append(f"{label}: co_occurs_with must use evidence_strength 'none'")
        if relation != "co_occurs_with" and strength == "none":
            errors.append(f"{label}: evidence_strength 'none' is reserved for co_occurs_with")
        if strength == "inferred" and not _nonempty_str(edge.get("rationale")):
            errors.append(f"{label}: inferred edges require a non-empty rationale")
        if not isinstance(edge.get("attribution"), str) or edge.get("attribution") not in ATTRIBUTIONS:
            errors.append(f"{label}: attribution must be 'self' or 'cited'")
        elif edge.get("attribution") == "cited" and strength != "cited":
            errors.append(f"{label}: cited attribution requires evidence_strength 'cited'")
        elif strength == "cited" and edge.get("attribution") != "cited":
            errors.append(f"{label}: evidence_strength 'cited' requires cited attribution")
        if not _nonempty_str(edge.get("claim_text")):
            errors.append(f"{label}: claim_text must be a non-empty string")
        if not isinstance(edge.get("added_in"), str) or edge.get("added_in") not in ADDED_IN:
            errors.append(f"{label}: added_in must be 'primary' or 'secondary'")
        anchors = _anchors(edge, label, errors)
        edge_anchor_map[edge_id] = anchors
        edge_source_ids: set[str] = set()
        for anchor_index, anchor in enumerate(anchors, 1):
            src = _check_anchor(anchor, label=f"{label} anchor {anchor_index}", sources=source_set, paragraphs=paragraphs, errors=errors, counters=counters)
            if src:
                edge_source_ids.add(src)
                used_sources.add(src)
        # An edge anchored in one paper cannot silently inherit a different paper's instance.
        for endpoint_id, endpoint in ((subject_id, subject), (object_id, obj)):
            if endpoint is None:
                continue
            if endpoint.get("layer") == "instance":
                endpoint_source = endpoint.get("source_id")
                if not _nonempty_str(endpoint_source) or endpoint_source not in edge_source_ids:
                    errors.append(f"{label}: anchor evidence must include instance {endpoint_id!r}'s source {endpoint_source!r}")
            elif endpoint.get("layer") == "concept":
                endpoint_sources = node_sources.get(endpoint_id, set())
                if not (endpoint_sources & edge_source_ids):
                    errors.append(f"{label}: concept endpoint {endpoint_id!r} has no anchor in the edge evidence source")
        if subject is not None and obj is not None and subject.get("layer") == "instance" and obj.get("layer") == "instance":
            if subject.get("source_id") != obj.get("source_id"):
                errors.append(f"{label}: an edge cannot connect instances from different sources")

    # Validate provenance against the corresponding source paragraph and record anchors.
    provenance_by_target: dict[tuple[str, str], int] = {}
    bound_targets: set[tuple[str, str]] = set()
    prov_ids: set[str] = set()
    for i, row in enumerate(provenance_rows, 1):
        label = f"provenance row {i}"
        record_id, target_kind, target_id = row.get("record_id"), row.get("target_kind"), row.get("target_id")
        if not _nonempty_str(record_id):
            errors.append(f"{label}: record_id must be a non-empty string")
        elif record_id in prov_ids:
            errors.append(f"provenance.jsonl: duplicate record_id {record_id!r}")
        else:
            prov_ids.add(record_id)
        if not _enum_value(target_kind, {"node", "edge"}):
            errors.append(f"{label}: target_kind must be 'node' or 'edge'")
            continue
        target = (nodes.get(target_id) if target_kind == "node" else edges.get(target_id)) if isinstance(target_id, str) else None
        if target is None:
            errors.append(f"{label}: target {target_kind} {target_id!r} does not exist")
            continue
        provenance_by_target[(target_kind, target_id)] = provenance_by_target.get((target_kind, target_id), 0) + 1
        src, para, quote = row.get("source_id"), row.get("paragraph_id"), row.get("quote")
        if not _nonempty_str(src) or not _nonempty_str(para) or not _nonempty_str(quote):
            errors.append(f"{label}: source_id, paragraph_id, and quote must be non-empty strings")
            continue
        _check_anchor({"source_id": src, "paragraph_id": para, "quote": quote}, label=label, sources=source_set, paragraphs=paragraphs, errors=errors, counters=counters)
        target_anchors = node_anchor_map.get(target_id, []) if target_kind == "node" else edge_anchor_map.get(target_id, [])
        anchor_signature = _anchor_key({"source_id": src, "paragraph_id": para, "quote": quote})
        anchor_matches = anchor_signature in {_anchor_key(a) for a in target_anchors}
        if not anchor_matches:
            errors.append(f"{label}: provenance anchor is not one of target {target_kind} {target_id!r}'s anchors")
        if anchor_matches and quote in paragraphs.get((src, para), ""):
            bound_targets.add((target_kind, target_id))
    for node_id in nodes:
        if provenance_by_target.get(("node", node_id), 0) == 0:
            errors.append(f"node {node_id!r}: requires at least one provenance row")
    for edge_id in edges:
        if provenance_by_target.get(("edge", edge_id), 0) == 0:
            errors.append(f"edge {edge_id!r}: requires at least one provenance row")

    redirects = _validate_redirects(redirects_value, nodes, errors)
    decisions = _unique_ids(merge_rows, "decision_id", "merge_decisions.jsonl", errors)
    for decision_id, decision in decisions.items():
        label = f"merge decision {decision_id!r}"
        a_id, b_id, decision_type = decision.get("candidate_a"), decision.get("candidate_b"), decision.get("decision")
        if not _nonempty_str(a_id) or not _nonempty_str(b_id):
            errors.append(f"{label}: candidate_a and candidate_b must be non-empty IDs")
        if not _enum_value(decision_type, {"merge", "keep_separate", "unresolved"}):
            errors.append(f"{label}: decision must be merge, keep_separate, or unresolved")
        if not _nonempty_str(decision.get("basis")):
            errors.append(f"{label}: basis must be a non-empty string")
        snapshots = decision.get("candidate_snapshots")
        if not isinstance(snapshots, list) or len(snapshots) != 2 or not all(isinstance(x, dict) for x in snapshots):
            errors.append(f"{label}: candidate_snapshots must contain the two original node objects")
            snapshots = []
        snapshot_sources: list[set[str]] = []
        for snapshot_index, snapshot in enumerate(snapshots, 1):
            if decision_type == "merge":
                if snapshot.get("layer") != "concept":
                    errors.append(f"{label}: candidate snapshot {snapshot_index} must be a concept (instances cannot be merged)")
                if not isinstance(snapshot.get("type"), str) or snapshot.get("type") not in CONCEPT_TYPES:
                    errors.append(f"{label}: candidate snapshot {snapshot_index} must have a mergeable concept type")
                if snapshot.get("type") != (snapshots[0].get("type") if snapshots else None):
                    errors.append(f"{label}: merged concepts must have the same type")
            snap_id = snapshot.get("node_id")
            if _nonempty_str(a_id) and _nonempty_str(b_id) and snapshot_index == 1 and snap_id != a_id:
                errors.append(f"{label}: first candidate snapshot must match candidate_a")
            if _nonempty_str(a_id) and _nonempty_str(b_id) and snapshot_index == 2 and snap_id != b_id:
                errors.append(f"{label}: second candidate snapshot must match candidate_b")
            snap_anchors = _anchors(snapshot, f"{label} snapshot {snapshot_index}", errors) if snapshot else []
            snap_src: set[str] = set()
            for anchor_index, anchor in enumerate(snap_anchors, 1):
                source_id = _check_anchor(anchor, label=f"{label} snapshot {snapshot_index} anchor {anchor_index}", sources=source_set, paragraphs=paragraphs, errors=errors, counters=counters)
                if source_id:
                    snap_src.add(source_id)
            snapshot_sources.append(snap_src)
        evidence = decision.get("evidence", decision.get("anchors", []))
        if not isinstance(evidence, list):
            errors.append(f"{label}: evidence must be an array of anchors")
        else:
            if not evidence:
                errors.append(f"{label}: alignment decisions require evidence anchors")
            for evidence_index, anchor in enumerate(evidence, 1):
                if not isinstance(anchor, dict):
                    errors.append(f"{label}: evidence[{evidence_index - 1}] must be an anchor object")
                    continue
                _check_anchor(anchor, label=f"{label} evidence {evidence_index}", sources=source_set, paragraphs=paragraphs, errors=errors, counters=counters)
        resolved_a, resolved_b = _resolve_id(a_id, redirects), _resolve_id(b_id, redirects)
        if decision_type == "merge":
            if len(snapshots) == 2 and snapshot_sources and len(set.union(*snapshot_sources)) < 2:
                errors.append(f"{label}: merge candidates must carry evidence from both papers")
            if len(snapshots) == 2 and snapshots[0].get("type") == "Metric":
                definitions = [snapshot.get("definition") for snapshot in snapshots]
                if not all(_nonempty_str(value) and value != "not_reported" for value in definitions):
                    errors.append(f"{label}: Metric merges require explicit comparable definitions")
                elif definitions[0] != definitions[1]:
                    errors.append(f"{label}: Metric candidates with different definitions cannot be merged")
            if resolved_a != resolved_b:
                errors.append(f"{label}: merged candidates must resolve to the same survivor through id_redirects.json")
            survivor_id = decision.get("survivor_id")
            if survivor_id is not None and _resolve_id(survivor_id, redirects) != resolved_a:
                errors.append(f"{label}: survivor_id does not match the resolved candidates")
            survivor = nodes.get(resolved_a) if isinstance(resolved_a, str) else None
            if survivor is None or survivor.get("layer") != "concept":
                errors.append(f"{label}: merged candidates must resolve to a surviving concept node")
        elif _enum_value(decision_type, {"keep_separate", "unresolved"}):
            if resolved_a == resolved_b or not isinstance(a_id, str) or a_id not in nodes or not isinstance(b_id, str) or b_id not in nodes:
                errors.append(f"{label}: {decision_type} candidates must remain as two distinct nodes")

    _validate_source_hashes(root, source_obj, source_rows, errors, warnings)
    graph_sha = _graph_hash(nodes_rows, edges_rows)
    if final:
        _validate_final(root, source_obj, graph_sha, errors)

    quote_rate = counters["valid_quotes"] / counters["anchors"] if counters["anchors"] else None
    source_coverage = len(used_sources) / len(source_set) if source_set else None
    present_node_types = sum(count > 0 for count in node_type_counts.values())
    present_relations = sum(count > 0 for count in relation_counts.values())
    if not nodes:
        warnings.append("No nodes were found; structural validation can still run on a partial graph")
    if not edges:
        warnings.append("No edges were found; structural validation can still run on a partial graph")
    if source_set and len(used_sources) < len(source_set):
        warnings.append("Some declared sources have no node or edge evidence anchors")
    metrics = {
        "source_count": len(source_set),
        "paragraph_count": len(paragraphs),
        "node_count": len(nodes),
        "edge_count": len(edges),
        "provenance_count": len(provenance_rows),
        "evidence_binding_rate": {"bound_targets": len(bound_targets), "total_targets": len(nodes) + len(edges), "fraction": len(bound_targets) / (len(nodes) + len(edges)) if nodes or edges else None},
        "node_type_counts": node_type_counts,
        "node_type_coverage": {"present": present_node_types, "total": len(node_type_counts), "fraction": present_node_types / len(node_type_counts) if node_type_counts else 0.0},
        "node_layer_counts": node_layer_counts,
        "relation_type_counts": relation_counts,
        "relation_type_coverage": {"present": present_relations, "total": len(relation_counts), "fraction": present_relations / len(relation_counts) if relation_counts else 0.0},
        "merge_decision_counts": {kind: sum(row.get("decision") == kind for row in decisions.values()) for kind in ("merge", "keep_separate", "unresolved")},
        "source_coverage": {"used": len(used_sources), "total": len(source_set), "fraction": source_coverage},
        "quote_rate": {"valid": counters["valid_quotes"], "checked": counters["anchors"], "fraction": quote_rate},
        "graph_sha256": graph_sha,
    }
    return {"valid": not errors, "errors": errors, "warnings": warnings, "metrics": metrics}


def validate_graph(output_dir: str | Path, final: bool = False) -> dict[str, Any]:
    """Exception-safe public validator API; malformed input is returned as an error."""
    try:
        return _validate_graph(output_dir, final=final)
    except Exception as exc:
        try:
            location = str(Path(output_dir).expanduser())
        except Exception:
            location = repr(output_dir)
        return {
            "valid": False,
            "errors": [f"Validation could not complete safely for {location}: {type(exc).__name__}: {exc}"],
            "warnings": [],
            "metrics": {},
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate a Reading15 evidence graph without network access or third-party packages.")
    parser.add_argument("--output", required=True, help="graph output directory")
    parser.add_argument("--final", action="store_true", help="also require three executed query bundles")
    args = parser.parse_args(argv)
    result = validate_graph(args.output, final=args.final)
    output_dir = Path(args.output).expanduser()
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        with (output_dir / "validation.json").open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(result, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    except OSError as exc:
        print(f"Cannot write validation.json: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
