"""Offline intake and evidence normalization for the Reading 15 skill.

Only the primary-material and secondary-material documents are treated as
papers.  ``material.json`` and the corpus manifest are metadata indexes: they
can help associate a paper with an existing source ID or file, but their text
is never emitted as paper evidence.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Iterable


NOT_REPORTED = "not_reported"
_CONTAINER_KEYS = {
    "papers", "sources", "documents", "items", "materials", "records",
    "entries", "primary", "secondary", "paper", "document", "source",
}
_META_KEYS = {"metadata", "paper", "source", "citation", "bibliographic", "bibliography"}
_ID_KEYS = ("source_id", "sourceId", "paper_id", "paperId")
_DOI_KEYS = ("doi", "DOI", "doi_url", "doiUrl")
_FILE_KEYS = ("file", "path", "files", "paths", "source_file", "sourceFile")
_PAPER_METADATA_FIELDS = {
    "source_id", "sourceId", "paper_id", "paperId", "id", "doi", "DOI",
    "doi_url", "doiUrl", "title", "authors", "author", "license", "licence",
    "sha256", "checksum", "content_hash", "file", "path", "files", "paths",
}


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _norm_doi(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    doi = value.strip()
    doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", doi, flags=re.I)
    if doi.casefold() in {"not_reported", "not reported", "unknown", "none", "n/a", "na"}:
        return None
    return doi.casefold()


def _scalar_id(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value
    if type(value) is int:
        return str(value)
    return None


def _strings(value: Any) -> list[str]:
    if isinstance(value, str) and value.strip():
        return [value]
    if isinstance(value, (list, tuple)):
        return [item for item in value if isinstance(item, str) and item.strip()]
    return []


def _walk_dicts(value: Any, parent_key: str = "") -> Iterable[tuple[dict, str]]:
    if isinstance(value, dict):
        yield value, parent_key
        for key, child in value.items():
            yield from _walk_dicts(child, str(key))
    elif isinstance(value, list):
        for child in value:
            yield from _walk_dicts(child, parent_key)


def _first(mapping: dict, keys: Iterable[str], default: Any = None) -> Any:
    for key in keys:
        if key in mapping and mapping[key] not in (None, ""):
            return mapping[key]
    return default


def _metadata_views(record: dict) -> list[dict]:
    """Return direct metadata before nested bibliographic metadata."""
    views = [record]
    for key in _META_KEYS:
        value = record.get(key)
        if isinstance(value, dict):
            views.append(value)
    return views


def _metadata_value(records: Iterable[dict], keys: Iterable[str]) -> Any:
    for record in records:
        for view in _metadata_views(record):
            value = _first(view, keys)
            if value is not None:
                return value
    return None


def _identity(record: dict, use_bare_id: bool = False) -> tuple[str | None, Any]:
    views = _metadata_views(record)
    source_id = _scalar_id(_metadata_value(views, _ID_KEYS))
    if source_id is None and use_bare_id:
        source_id = _scalar_id(_metadata_value(views, ("id",)))
    doi = _metadata_value(views, _DOI_KEYS)
    return source_id, doi


def _norm_path(value: str) -> str:
    return os.path.normcase(os.path.normpath(value.replace("\\", "/"))).replace("\\", "/").casefold()


def _normalized_hash(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    digest = value.strip()
    if digest.casefold().startswith("sha256:"):
        digest = digest.split(":", 1)[1].strip()
    return digest.casefold() if re.fullmatch(r"[0-9a-fA-F]{64}", digest) else None


def _same_local_file(reference: str, material_file: str, root: Path,
                     case_parent: Path) -> bool:
    if _norm_path(reference) == _norm_path(material_file):
        return True
    declared_path = _resolve_local(reference, root, case_parent)
    material_path = Path(material_file)
    if not material_path.is_absolute():
        material_path = root / material_path
    try:
        return bool(declared_path and declared_path.resolve() == material_path.resolve())
    except OSError:
        return False


def _display_reference(reference: str, root: Path, case_parent: Path) -> str:
    path = _resolve_local(reference, root, case_parent)
    return _display_path(path, root) if path else reference


def _record_hash_checks(source: dict, records: list[dict], material_file: str,
                        material_digest: str, root: Path, case_parent: Path,
                        uncertainty: list[str]) -> None:
    """Compare only checksums explicitly scoped to this exact material file."""
    checks = source.setdefault("hash_checks", [])
    existing = {(item.get("scope"), item.get("declared_sha256")) for item in checks}
    for record in records:
        declared = _metadata_value([record], ("sha256", "content_hash", "checksum"))
        if declared in (None, ""):
            continue
        references = _file_refs(record)
        scopes = [_display_reference(ref, root, case_parent) for ref in references]
        scope = scopes[0] if len(scopes) == 1 else "; ".join(scopes) if scopes else NOT_REPORTED
        pair = (scope, str(declared))
        if pair in existing:
            continue
        existing.add(pair)
        matched_same_file = len(references) == 1 and _same_local_file(
            references[0], material_file, root, case_parent)
        normalized = _normalized_hash(declared)
        if matched_same_file and normalized is not None and material_digest != NOT_REPORTED:
            matches = normalized == material_digest.casefold()
            verification = "verified" if matches else "mismatch"
            computed = material_digest
            if not matches:
                uncertainty.append(
                    f"Declared SHA-256 mismatch for source {source['source_id']} at {scope}: "
                    "the material file bytes do not match the manifest checksum.")
        else:
            verification = "unavailable"
            computed = NOT_REPORTED
            if matched_same_file and normalized is None:
                uncertainty.append(f"Declared SHA-256 for source {source['source_id']} at {scope} is not a 64-character hexadecimal digest.")
            else:
                uncertainty.append(
                    f"Hash verification unavailable for source {source['source_id']}: "
                    f"declared scope {scope} is not explicitly the material file {material_file}.")
        checks.append({"scope": scope, "declared_sha256": declared,
                       "computed_sha256": computed, "verification": verification})
    scopes = list(dict.fromkeys(item["scope"] for item in checks))
    source["hash_scope"] = scopes[0] if len(scopes) == 1 else "; ".join(scopes) if scopes else NOT_REPORTED
    outcomes = {item["verification"] for item in checks}
    if "mismatch" in outcomes:
        source["hash_verification"] = "mismatch"
    elif "unavailable" in outcomes:
        source["hash_verification"] = "unavailable"
    elif "verified" in outcomes:
        source["hash_verification"] = "verified"
    else:
        source["hash_verification"] = "not_declared"


def _display_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (ValueError, OSError):
        return str(path.resolve()) if path.exists() else path.as_posix()


def _resolve_local(reference: str, root: Path, case_parent: Path) -> Path | None:
    """Resolve only local declared paths; never fetch a remote reference."""
    if re.match(r"^[a-z][a-z0-9+.-]*://", reference, flags=re.I):
        return None
    raw = Path(reference)
    candidates = [raw] if raw.is_absolute() else [root / raw, case_parent / raw]
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None


def _explicit_refs(value: Any, hints: tuple[str, ...]) -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            key_text = str(key).casefold().replace("-", "_")
            if isinstance(child, str) and any(hint in key_text for hint in hints):
                found.append(child)
            elif isinstance(child, list) and any(hint in key_text for hint in hints):
                found.extend(item for item in child if isinstance(item, str))
            found.extend(_explicit_refs(child, hints))
    elif isinstance(value, list):
        for child in value:
            found.extend(_explicit_refs(child, hints))
    return list(dict.fromkeys(found))


def _declared_json_refs(value: Any) -> list[str]:
    """Collect local JSON-looking values wherever a case declares them."""
    found: list[str] = []
    if isinstance(value, dict):
        for child in value.values():
            found.extend(_declared_json_refs(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(_declared_json_refs(child))
    elif isinstance(value, str) and value.casefold().split("?", 1)[0].endswith(".json"):
        found.append(value)
    return list(dict.fromkeys(found))


def _find_named(root: Path, names: Iterable[str]) -> list[Path]:
    if not root.is_dir():
        return []
    accepted = {name.casefold() for name in names}
    try:
        return sorted((p.resolve() for p in root.rglob("*") if p.is_file() and p.name.casefold() in accepted),
                      key=lambda p: (len(p.parts), str(p).casefold()))
    except OSError:
        return []


def _locate(kind: str, explicit: str | None, case_obj: Any, root: Path,
            case_parent: Path, uncertainty: list[str]) -> Path | None:
    refs = ([explicit] if explicit else [])
    hints = {
        "case": ("case",), "task": ("task",), "resources": ("resource",),
        "manifest": ("manifest", "corpus_manifest"),
        "index": ("material_index", "combined_index", "index"),
        "primary": ("primary_material", "primary"),
        "secondary": ("secondary_material", "secondary"),
    }[kind]
    if not explicit:
        refs.extend(_explicit_refs(case_obj, hints))
    for reference in refs:
        path = _resolve_local(reference, root, case_parent)
        if path:
            return path
    names = {
        "task": ("task.md", "task.txt"),
        "resources": ("resources.yaml", "resources.yml"),
        "manifest": ("corpus-manifest.json",),
        "index": ("material.json",),
        "primary": ("primary-material.json",),
        "secondary": ("secondary-material.json",),
    }.get(kind, ())
    matches = _find_named(root, names)
    if matches:
        chosen = matches[0]
        if len(matches) > 1:
            uncertainty.append(f"Multiple {kind} files found; used { _display_path(chosen, root) } by deterministic shallow-path ordering.")
        return chosen
    return None


def _read_json(path: Path | None, label: str, uncertainty: list[str]) -> Any:
    if path is None:
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        uncertainty.append(f"Could not read {label} ({path.name}): {type(exc).__name__}: {exc}.")
        return None


def _read_text(path: Path | None, label: str, uncertainty: list[str]) -> str:
    if path is None:
        uncertainty.append(f"Missing {label} file.")
        return ""
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        uncertainty.append(f"Could not read {label} ({path.name}): {type(exc).__name__}: {exc}.")
        return ""


def _file_refs(record: dict) -> list[str]:
    refs: list[str] = []
    for view in _metadata_views(record):
        for key in _FILE_KEYS:
            if key in view:
                refs.extend(_strings(view[key]))
    return list(dict.fromkeys(refs))


def _manifest_records(value: Any) -> list[dict]:
    result: list[dict] = []
    seen: set[int] = set()
    for record, parent_key in _walk_dicts(value):
        if id(record) in seen:
            continue
        if any(key in record for key in _ID_KEYS + _DOI_KEYS + _FILE_KEYS):
            if not ("paragraph_id" in record and ("text" in record or "content" in record)):
                result.append(record)
                seen.add(id(record))
        # Support manifests that key a file map by its path rather than storing
        # a repeated `file` member.
        elif parent_key and ("." in parent_key or "/" in parent_key or "\\" in parent_key):
            # The parent-key path is added by the dedicated mapping reader below.
            pass
    if isinstance(value, dict):
        for container_key in ("files", "papers", "sources", "documents", "items"):
            mapping = value.get(container_key)
            if isinstance(mapping, dict):
                for file_name, item in mapping.items():
                    if isinstance(item, dict):
                        entry = dict(item)
                        entry.setdefault("file", file_name)
                        result.append(entry)
    return result


def _record_matches(candidate: dict, entries: list[dict], container_file: str,
                    root: Path, case_parent: Path, uncertainty: list[str]) -> list[dict]:
    source_id, doi = _identity(candidate, use_bare_id=True)
    doi_key = _norm_doi(doi)
    candidate_file_keys = {_norm_path(x) for x in _file_refs(candidate)}
    candidate_file_keys.add(_norm_path(container_file))
    matches: list[dict] = []
    for entry in entries:
        entry_id, entry_doi = _identity(entry, use_bare_id=True)
        id_match = source_id is not None and entry_id == source_id
        doi_match = doi_key is not None and _norm_doi(entry_doi) == doi_key
        entry_files = _file_refs(entry)
        file_match = any(_norm_path(x) in candidate_file_keys for x in entry_files)
        # Also resolve an explicit manifest path against the material container.
        if not file_match:
            for reference in entry_files:
                path = _resolve_local(reference, root, case_parent)
                if path and str(path).casefold() == str(Path(container_file)).casefold():
                    file_match = True
                    break
        if id_match or doi_match or file_match:
            matches.append(entry)
    return matches


def _paper_records(value: Any, role: str) -> tuple[list[dict], bool]:
    """Find paper-shaped records without interpreting the combined index as papers."""
    if isinstance(value, list):
        found: list[dict] = []
        for item in value:
            if isinstance(item, dict):
                found.append(item)
            else:
                # Keep looking through wrappers, but do not invent a record.
                nested, _ = _paper_records(item, role)
                found.extend(nested)
        return found, bool(found)
    if not isinstance(value, dict):
        return [], False

    # Only inspect this object itself here. Looking recursively would mistake
    # a wrapper containing several papers for one paper record.
    has_paragraphs = "paragraphs" in value or "sections" in value
    if has_paragraphs or any(key in value for key in _ID_KEYS + _DOI_KEYS + ("title",)):
        return [value], True

    found: list[dict] = []
    for key, child in value.items():
        key_lower = str(key).casefold()
        if key_lower in _CONTAINER_KEYS or key_lower == role:
            if isinstance(child, dict):
                child_found, recognized = _paper_records(child, role)
                if child_found:
                    found.extend(child_found)
                elif recognized or any(k in child for k in _PAPER_METADATA_FIELDS):
                    found.append(child)
                else:
                    # Also accept containers keyed by a paper/source ID.
                    for item in child.values():
                        if isinstance(item, dict):
                            child_found, _ = _paper_records(item, role)
                            found.extend(child_found or [item])
            elif isinstance(child, list):
                for item in child:
                    if isinstance(item, dict):
                        child_found, _ = _paper_records(item, role)
                        found.extend(child_found or [item])
        elif isinstance(child, (dict, list)) and key_lower in ("data", "result", "payload", "content", "body"):
            child_found, _ = _paper_records(child, role)
            found.extend(child_found)
    if found:
        return found, True
    if any(key in value for key in _PAPER_METADATA_FIELDS):
        return [value], True
    return [], False


def _section_label(value: dict) -> str | None:
    for key in ("section", "section_title", "heading", "title", "name"):
        candidate = value.get(key)
        if isinstance(candidate, str) and candidate.strip():
            return candidate
    return None


def _extract_paragraphs(record: dict, file_name: str, uncertainty: list[str]) -> list[dict]:
    found: list[dict] = []
    had_collection = False

    def paragraph(item: Any, section: str) -> None:
        if isinstance(item, str):
            uncertainty.append(f"A paragraph in {file_name} has text but no supplied paragraph ID; it was skipped.")
            return
        if not isinstance(item, dict):
            uncertainty.append(f"Unrecognized paragraph entry in {file_name}; it was skipped.")
            return
        pid = _first(item, ("paragraph_id", "paragraphId", "id"))
        text = _first(item, ("text", "content"))
        if not isinstance(pid, (str, int)) or isinstance(pid, bool) or not isinstance(text, str):
            if "paragraph_id" not in item and "paragraphId" not in item and "id" not in item:
                uncertainty.append(f"A paragraph in {file_name} has no supplied paragraph ID; it was skipped.")
            else:
                uncertainty.append(f"Unrecognized paragraph shape in {file_name}; expected a supplied ID and exact string text/content.")
            return
        own_section = _section_label(item)
        full_section = " > ".join(part for part in (section, own_section) if part)
        found.append({"paragraph_id": str(pid), "text": text, "section": full_section or NOT_REPORTED,
                      "file": file_name})

    def walk(node: Any, section: str = "") -> None:
        nonlocal had_collection
        if isinstance(node, list):
            for child in node:
                walk(child, section)
            return
        if not isinstance(node, dict):
            return
        label = _section_label(node)
        current = " > ".join(part for part in (section, label) if part)
        for key, child in node.items():
            key_lower = str(key).casefold()
            if key_lower == "paragraphs":
                had_collection = True
                if isinstance(child, dict):
                    # An ID-to-text mapping is explicit evidence and can be
                    # normalized without manufacturing paragraph identifiers.
                    for paragraph_id, text in child.items():
                        paragraph({"paragraph_id": paragraph_id, "text": text}, current)
                elif isinstance(child, list):
                    for item in child:
                        paragraph(item, current)
                else:
                    uncertainty.append(f"Unrecognized paragraphs collection in {file_name}.")
            elif key_lower == "sections":
                had_collection = True
                walk(child, current)
            elif key_lower in ("content", "body", "data") and isinstance(child, (dict, list)):
                walk(child, current)
            elif isinstance(child, (dict, list)) and key_lower not in _META_KEYS:
                # Some exports omit a `sections` wrapper; recurse only into
                # nested containers, retaining any explicit heading.
                walk(child, current)

    walk(record)
    if not had_collection and not found:
        uncertainty.append(f"No recognized paragraph/section structure in {file_name}; source text was not guessed.")
    return found


def _case_contract(case_obj: Any) -> Any:
    if isinstance(case_obj, dict):
        return _first(case_obj, ("output_contract", "outputContract", "contract"), NOT_REPORTED)
    return NOT_REPORTED


def _case_id(case_obj: Any, case_path: Path) -> str:
    if isinstance(case_obj, dict):
        value = _first(case_obj, ("case_id", "caseId", "id"))
        if isinstance(value, (str, int)) and not isinstance(value, bool):
            return str(value)
    return case_path.stem if case_path else NOT_REPORTED


def _add_unique(target: list[str], values: Iterable[str]) -> None:
    for value in values:
        if value not in target:
            target.append(value)


def _json_write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def _add_file(file_map: dict[str, dict], file_name: str, role: str,
              source_id: str | None = None) -> None:
    row = file_map.setdefault(file_name, {"file": file_name, "role": role, "source_ids": []})
    if row["role"] in ("paper", "primary_paper", "secondary_paper") and role in (
            "paper", "primary_paper", "secondary_paper") and row["role"] != role:
        row["role"] = "paper"
    elif row["role"] == "source_material" and role != "source_material":
        row["role"] = role
    if source_id and source_id not in row["source_ids"]:
        row["source_ids"].append(source_id)


def _packet_text(context: dict, paragraphs: list[dict], errors: list[str]) -> str:
    lines = ["# Reading 15 intake packet", "", f"- Case: `{context['case_id']}`",
             f"- Intake status: **{context['status']}**", "", "## Output contract", "",
             "```json", json.dumps(context["output_contract"], ensure_ascii=False, indent=2), "```",
             "", "## Task", "", context["task_text"] or "(task file missing or empty)",
             "", "## Resources", "", context["resources_text"] or "(resources file missing or empty)",
             "", "## Sources", "", "```json", json.dumps(context["sources"], ensure_ascii=False, indent=2), "```",
             "", "## Intake uncertainties", ""]
    if errors:
        lines.extend(f"- {error}" for error in errors)
    else:
        lines.append("- None reported.")
    lines.extend(["", "## Exact source paragraphs", ""])
    for index, paragraph in enumerate(paragraphs, 1):
        lines.append(f"### {index}. {paragraph['source_id']} / {paragraph['paragraph_id']}")
        lines.append(f"Section: {paragraph['section']} · File: {paragraph['file']}")
        max_ticks = max((len(match.group(0)) for match in re.finditer(r"`+", paragraph["text"])), default=0)
        fence = "`" * max(3, max_ticks + 1)
        lines.extend(["", fence, paragraph["text"], fence, ""])
    if not paragraphs:
        lines.append("No paragraph evidence was emitted.")
    return "\n".join(lines).rstrip("\n") + "\n"


def prepare(case_path: Path, input_dir: Path, output_dir: Path, task_path: Path | None = None,
            resources_path: Path | None = None) -> dict:
    """Read the local case, normalize source metadata/evidence, and write artifacts.

    ``sources.json`` is always written before the other artifacts. All paths
    in generated records are local display paths; no network access is used.
    """
    case_path = Path(case_path)
    input_dir = Path(input_dir).resolve()
    output_dir = Path(output_dir)
    uncertainty: list[str] = []
    file_map: dict[str, dict] = {}
    input_files: list[dict] = []
    raw_bytes: dict[str, bytes] = {}

    def register(path: Path | None, role: str) -> str | None:
        if path is None:
            return None
        display = _display_path(path, input_dir)
        _add_file(file_map, display, role)
        if display not in raw_bytes:
            try:
                data = path.read_bytes()
                raw_bytes[display] = data
                input_files.append({"path": display, "sha256": _sha256(data)})
            except OSError as exc:
                uncertainty.append(f"Could not hash {display}: {type(exc).__name__}: {exc}.")
        return display

    case_actual = case_path if case_path.is_absolute() else (input_dir / case_path)
    if not case_actual.is_file() and not case_path.is_absolute():
        case_actual = case_path
    case_actual = case_actual.resolve()
    case_obj = _read_json(case_actual if case_actual.is_file() else None, "case", uncertainty)
    if case_obj is None:
        uncertainty.append(f"Case JSON is missing or unreadable: {case_actual}.")
    register(case_actual if case_actual.is_file() else None, "case")
    case_parent = case_actual.parent

    task_actual = _locate("task", str(task_path) if task_path else None, case_obj,
                          input_dir, case_parent, uncertainty)
    resources_actual = _locate("resources", str(resources_path) if resources_path else None, case_obj,
                               input_dir, case_parent, uncertainty)
    manifest_actual = _locate("manifest", None, case_obj, input_dir, case_parent, uncertainty)
    index_actual = _locate("index", None, case_obj, input_dir, case_parent, uncertainty)
    primary_actual = _locate("primary", None, case_obj, input_dir, case_parent, uncertainty)
    secondary_actual = _locate("secondary", None, case_obj, input_dir, case_parent, uncertainty)

    task_text = _read_text(task_actual, "task", uncertainty)
    resources_text = _read_text(resources_actual, "resources", uncertainty)
    register(task_actual, "task")
    register(resources_actual, "resources")
    register(manifest_actual, "corpus_manifest")
    register(index_actual, "index")
    primary_file = register(primary_actual, "primary_material")
    secondary_file = register(secondary_actual, "secondary_material")

    manifest_obj = _read_json(manifest_actual, "corpus manifest", uncertainty)
    index_obj = _read_json(index_actual, "material index", uncertainty)
    primary_obj = _read_json(primary_actual, "primary material", uncertainty)
    secondary_obj = _read_json(secondary_actual, "secondary material", uncertainty)
    if manifest_actual is None:
        uncertainty.append("Missing corpus-manifest.json; source-to-file identity cannot be confirmed.")
    if index_actual is None:
        uncertainty.append("Missing material.json index; paper metadata cross-reference is unavailable.")
    if primary_actual is None:
        uncertainty.append("Missing primary-material.json.")
    if secondary_actual is None:
        uncertainty.append("Missing secondary-material.json.")

    # Follow additional JSON paths explicitly declared by the case. They are
    # recorded as inputs and can contribute metadata mappings, never text.
    related_json_paths: list[Path] = []
    for reference in _declared_json_refs(case_obj):
        resolved = _resolve_local(reference, input_dir, case_parent)
        if resolved and resolved not in related_json_paths and resolved not in (
                manifest_actual, index_actual, primary_actual, secondary_actual, case_actual):
            related_json_paths.append(resolved)
    related_objects: list[tuple[str, Any]] = []
    for path in related_json_paths:
        display = register(path, "declared_json")
        related_objects.append((display or str(path), _read_json(path, "declared JSON", uncertainty)))

    manifest_entries = _manifest_records(manifest_obj)
    index_entries = _manifest_records(index_obj)
    for _, obj in related_objects:
        manifest_entries.extend(_manifest_records(obj))

    candidate_groups: list[tuple[str, str, Any]] = []
    for stage, file_name, obj in (("primary", primary_file, primary_obj),
                                  ("secondary", secondary_file, secondary_obj)):
        if obj is None or file_name is None:
            continue
        records, recognized = _paper_records(obj, stage)
        if not records or not recognized:
            uncertainty.append(f"Unknown {stage}-material structure in {file_name}; no paper was inferred from it.")
            continue
        for record in records:
            candidate_groups.append((stage, file_name, record))

    sources_by_key: dict[str, dict] = {}
    source_key_aliases: dict[str, str] = {}
    paragraph_records: dict[str, dict[str, dict]] = {}
    paragraph_conflicts: dict[str, set[str]] = {}

    case_root_metadata = case_obj if isinstance(case_obj, dict) else {}
    for stage, container_file, record in candidate_groups:
        record_id, record_doi = _identity(record, use_bare_id=True)
        matches = _record_matches(record, manifest_entries + index_entries,
                                  container_file, input_dir, case_parent, uncertainty)
        # A case-root citation is a fallback only for the primary paper.
        metadata_records = [record] + matches
        if stage == "primary":
            metadata_records.append(case_root_metadata)

        source_id = record_id
        doi = record_doi
        if source_id is None:
            source_id = _scalar_id(_metadata_value(matches, _ID_KEYS))
        if source_id is None and stage == "primary":
            source_id = _scalar_id(_metadata_value([case_root_metadata], _ID_KEYS))
        if doi is None:
            doi = _metadata_value(matches, _DOI_KEYS)
        if doi is None and stage == "primary":
            doi = _metadata_value([case_root_metadata], _DOI_KEYS)
        doi_key = _norm_doi(doi)
        if source_id is not None:
            key = "source_id:" + source_id
        elif doi_key:
            key = "doi:" + doi_key
            source_id = "doi:" + doi_key
        else:
            key = "unresolved:" + container_file + "#" + str(len(sources_by_key) + 1)
            source_id = key
            uncertainty.append(f"Unresolved source identity for {container_file}; no source_id or explicit DOI was found.")
        # A record with only a DOI can join a previously seen record with the
        # same explicit DOI. A title is never used to infer an identity.
        if key not in sources_by_key and doi_key:
            prior = source_key_aliases.get("doi:" + doi_key)
            if prior:
                key = prior
                if source_id.startswith("doi:"):
                    source_id = sources_by_key[key]["source_id"]
        if key not in sources_by_key:
            fields = {
                "source_id": source_id,
                "doi": doi if _norm_doi(doi) is not None else NOT_REPORTED,
                "title": _metadata_value(metadata_records, ("title", "paper_title")) or NOT_REPORTED,
                "authors": _metadata_value(metadata_records, ("authors", "author")) or NOT_REPORTED,
                "license": _metadata_value(metadata_records, ("license", "licence")) or NOT_REPORTED,
                "sha256": NOT_REPORTED,
                "declared_sha256": _metadata_value(metadata_records, ("sha256", "content_hash", "checksum")) or NOT_REPORTED,
                "hash_scope": NOT_REPORTED,
                "hash_verification": "not_declared",
                "hash_checks": [],
                "files": [],
                "stage": stage,
                "metadata_status": "resolved" if (record_id or doi_key) else "unresolved",
            }
            sources_by_key[key] = fields
            paragraph_records[key] = {}
            paragraph_conflicts[key] = set()
        source = sources_by_key[key]
        if source["stage"] != stage and stage == "primary":
            source["stage"] = "primary"
        # Fill absent metadata from exact identity/path matches, without
        # carrying a case-level paper citation into secondary sources.
        for field, aliases in (("doi", _DOI_KEYS), ("title", ("title", "paper_title")),
                               ("authors", ("authors", "author")),
                               ("license", ("license", "licence")),
                               ("declared_sha256", ("sha256", "content_hash", "checksum"))):
            if source[field] == NOT_REPORTED:
                value = _metadata_value(metadata_records, aliases)
                if value not in (None, ""):
                    source[field] = value
        if source["sha256"] == NOT_REPORTED:
            source["sha256"] = next((item["sha256"] for item in input_files if item["path"] == container_file), NOT_REPORTED)
        material_digest = next((item["sha256"] for item in input_files if item["path"] == container_file), NOT_REPORTED)
        _record_hash_checks(source, [record] + matches, container_file, material_digest,
                            input_dir, case_parent, uncertainty)
        if source_id.startswith("unresolved:"):
            source["metadata_status"] = "unresolved"
        elif any(source[field] == NOT_REPORTED for field in ("doi", "title", "authors", "license")):
            source["metadata_status"] = "partial"

        if doi_key:
            source_key_aliases.setdefault("doi:" + doi_key, key)
        source_key_aliases.setdefault("source_id:" + str(source["source_id"]), key)
        _add_unique(source["files"], [container_file])
        _add_file(file_map, container_file, "primary_paper" if stage == "primary" else "secondary_paper",
                  str(source["source_id"]))

        for matched in matches:
            for reference in _file_refs(matched):
                resolved = _resolve_local(reference, input_dir, case_parent)
                display = _display_path(resolved, input_dir) if resolved else reference
                if re.match(r"^[a-z][a-z0-9+.-]*://", reference, flags=re.I):
                    uncertainty.append(f"Remote source reference was not fetched offline: {reference}.")
                elif resolved is None:
                    uncertainty.append(f"Manifest/index references a file not found locally: {reference}.")
                _add_unique(source["files"], [display])
                _add_file(file_map, display, "paper", str(source["source_id"]))
        for reference in _file_refs(record):
            resolved = _resolve_local(reference, input_dir, case_parent)
            display = _display_path(resolved, input_dir) if resolved else reference
            if resolved is None:
                uncertainty.append(f"Declared source file was not resolved locally: {reference}.")
            _add_unique(source["files"], [display])
            _add_file(file_map, display, "paper", str(source["source_id"]))

        declared = _metadata_value(metadata_records, ("sha256", "content_hash", "checksum"))
        if declared not in (None, "") and source["declared_sha256"] != declared:
            uncertainty.append(f"Conflicting declared hashes for source {source['source_id']}; first value retained.")
        for matched in matches:
            matched_doi = _norm_doi(_metadata_value([matched], _DOI_KEYS))
            if doi_key and matched_doi and matched_doi != doi_key:
                uncertainty.append(f"Manifest/index DOI conflicts with paper metadata for source {source['source_id']}.")
                break
        if doi_key and source["doi"] not in (NOT_REPORTED, doi):
            if _norm_doi(source["doi"]) != doi_key:
                uncertainty.append(f"Conflicting DOI metadata for source {source['source_id']}.")

        extracted = _extract_paragraphs(record, container_file, uncertainty)
        for paragraph in extracted:
            pid = paragraph["paragraph_id"]
            if pid in paragraph_conflicts[key]:
                continue
            existing = paragraph_records[key].get(pid)
            if existing is None:
                paragraph_records[key][pid] = paragraph
            elif existing["text"] == paragraph["text"]:
                # Multiple representations of the same source paragraph are
                # expected; retain one exact copy.
                continue
            else:
                paragraph_records[key].pop(pid, None)
                paragraph_conflicts[key].add(pid)
                uncertainty.append(f"Conflicting text for duplicate paragraph ID {pid!r} in source {source['source_id']}; all copies were omitted.")

    for source in sources_by_key.values():
        source["files"] = sorted(dict.fromkeys(source["files"]))
        if source["doi"] == NOT_REPORTED:
            source["metadata_status"] = "unresolved" if source["metadata_status"] == "unresolved" else "partial"
        for field in ("doi", "title", "authors", "license"):
            if source[field] == NOT_REPORTED:
                uncertainty.append(f"{field} not reported for source {source['source_id']}.")

    paragraphs: list[dict] = []
    for key, records in paragraph_records.items():
        source_id = sources_by_key[key]["source_id"]
        for paragraph in records.values():
            paragraphs.append({"source_id": source_id, **paragraph})
    paragraphs.sort(key=lambda item: (str(item["source_id"]), item["file"], item["paragraph_id"]))

    if not sources_by_key:
        uncertainty.append("No independent paper records were resolved from primary-material.json or secondary-material.json.")
    if not paragraphs:
        uncertainty.append("No uniquely identified exact paragraphs are available for evidence-based work.")
    if case_obj is None:
        status = "blocked"
    elif not sources_by_key or not paragraphs:
        status = "blocked"
    elif uncertainty:
        status = "partial"
    else:
        status = "success"
    uncertainty = list(dict.fromkeys(uncertainty))

    sources = sorted(sources_by_key.values(), key=lambda source: (source["stage"] != "primary", str(source["source_id"])))
    file_rows = []
    for file_name, row in sorted(file_map.items(), key=lambda item: item[0].casefold()):
        row["source_ids"] = sorted(set(row["source_ids"]))
        file_rows.append(row)
    sources_payload = {"sources": sources, "file_map": file_rows, "status": status,
                       "uncertainty": uncertainty}
    output_contract = _case_contract(case_obj)
    context = {
        "case_id": _case_id(case_obj, case_actual),
        "case": case_obj if case_obj is not None else NOT_REPORTED,
        "output_contract": output_contract,
        "status": status,
        "uncertainty": uncertainty,
        "sources": sources,
        "paragraphs": paragraphs,
        "input_files": sorted(input_files, key=lambda item: item["path"].casefold()),
        "task_text": task_text,
        "resources_text": resources_text,
    }

    # Ordering is deliberate: source identity resolution must be visible even
    # if a later artifact write is interrupted.
    _json_write(output_dir / "sources.json", sources_payload)
    (output_dir / "paragraphs.jsonl").parent.mkdir(parents=True, exist_ok=True)
    with (output_dir / "paragraphs.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for paragraph in paragraphs:
            handle.write(json.dumps(paragraph, ensure_ascii=False) + "\n")
    _json_write(output_dir / "context.json", context)
    (output_dir / "reading_packet.md").write_text(
        _packet_text(context, paragraphs, uncertainty), encoding="utf-8")
    return context

