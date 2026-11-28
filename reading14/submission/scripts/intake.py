"""Offline intake for source-anchored Nanopublication workflows.

This module has no network or package-install path.  PDF extractors are optional
and are used only when already importable (including a path declared in the
runtime resources file) or when an existing ``pdftotext`` executable is found.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any, Iterable
from xml.etree import ElementTree


PATH_KEYS = {
    "path", "file", "filename", "filepath", "file_path", "local_path",
    "document_path", "document_file", "source_path", "source_file",
    "material_path", "paper_path", "pdf_path", "file_name",
}
PATH_KEYS_NORMALIZED = {re.sub(r"[^a-z0-9]", "", key) for key in PATH_KEYS} | {
    "documentpath", "sourcepath", "materialpath", "paperpath", "pdfpath",
    "filepath", "localpath", "documentfile", "sourcefile", "filename",
}
SOURCE_CONTAINERS = {
    "material", "materials", "source", "sources", "document", "documents",
    "doc", "docs", "attachment", "attachments", "artifact", "artifacts",
    "paper", "papers", "input", "inputs",
}
INLINE_KEYS = {
    "text", "content", "inline", "inline_text", "source_text", "full_text",
    "abstract", "excerpt", "passage", "paragraphs", "chunks",
}
METADATA_KEYS = {
    "title", "author", "authors", "year", "date", "doi", "version",
    "journal", "publisher", "citation", "identifier", "type", "caption",
    "language", "section", "metadata",
}
TEXT_SUFFIXES = {
    ".txt", ".md", ".markdown", ".rst", ".csv", ".tsv", ".json",
    ".jsonl", ".xml", ".html", ".htm", ".tex", ".yaml", ".yml", ".log",
}
PDF_METHODS = ("fitz", "pdfplumber", "pypdf", "pdftotext")
_EN_CONNECTOR = re.compile(r"\b(and|while|therefore|whereas|but|because|although|so)\b", re.I)
_ZH_CONNECTOR = re.compile(r"与此相反|与此同时|因此|然而|但是|虽然|并且|而且|所以|而|但|则|并|且")
_VERB_WORDS = {
    "is", "are", "was", "were", "be", "been", "being", "has", "have",
    "had", "do", "does", "did", "can", "could", "may", "might", "will",
    "would", "should", "show", "shows", "showed", "found", "finds", "find",
    "increase", "increases", "increased", "decrease", "decreases", "decreased",
    "reduce", "reduced", "reduces", "improve", "improved", "impair", "impairs",
    "cause", "causes", "caused", "lead", "leads", "led", "associate", "associated",
    "correlate", "correlated", "predict", "predicted", "indicate", "indicates",
    "demonstrate", "demonstrated", "suggest", "suggests", "suggested", "remain",
    "remains", "remained", "depend", "depends", "dependent", "differ", "differs",
    "differed", "inhibit", "inhibited", "activate", "activated", "mediate", "mediated",
}
_ZH_VERBS = re.compile(
    r"是|为|有|具有|显示|表明|发现|增加|升高|降低|减少|提高|下降|导致|促进|"
    r"抑制|呈现|解释|产生|依赖|保持|影响|关联|相关|改善|恶化|观察|测量|"
    r"使用|采取|验证|证明|支持|预测|表达|诱导|参与|调节|改变|未能|未见"
)


def _json_pointer(parent: str, key: Any) -> str:
    escaped = str(key).replace("~", "~0").replace("/", "~1")
    return parent + "/" + escaped


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _source_id(content_sha256: str) -> str:
    """Content-address readable sources so IDs survive file and case moves."""
    return "src-" + content_sha256


def _provisional_source_id(locator: str) -> str:
    """Stable fallback for an unreadable source with no content digest."""
    return "src-provisional-" + hashlib.sha256(locator.encode("utf-8")).hexdigest()


def _safe_metadata(owner: Any) -> dict[str, Any]:
    if not isinstance(owner, dict):
        return {}

    def redact(value: Any) -> Any:
        if isinstance(value, dict):
            return {str(key): redact(child) for key, child in value.items()
                    if str(key).lower() not in {"password", "passphrase"}}
        if isinstance(value, list):
            return [redact(child) for child in value]
        return value

    result: dict[str, Any] = {}
    for key, value in owner.items():
        if str(key).lower() in METADATA_KEYS and str(key).lower() != "password":
            if str(key).lower() == "metadata" and isinstance(value, dict):
                result["declared_metadata"] = redact(value)
            elif str(key).lower() != "metadata":
                result[str(key)] = redact(value)
    return result


def _looks_like_path(value: str) -> bool:
    value = value.strip()
    if not value or "\n" in value or "\r" in value:
        return False
    if re.match(r"^(?:https?|ftp)://", value, re.I) or value.lower().startswith("file://"):
        return True
    return bool(
        Path(value).suffix or value.startswith(("./", "../", ".\\", "..\\", "/", "\\"))
        or re.match(r"^[A-Za-z]:[\\/]", value)
    )


def _inline_text(value: Any) -> str | None:
    if isinstance(value, str):
        return value if value.strip() else None
    if isinstance(value, list):
        chunks = []
        for item in value:
            if isinstance(item, str) and item.strip():
                chunks.append(item)
            elif isinstance(item, dict):
                text = item.get("text", item.get("content"))
                if isinstance(text, str) and text.strip():
                    chunks.append(text)
        return "\n\n".join(chunks) if chunks else None
    return None


def discover_sources(case: dict[str, Any], case_dir: Path,
                     explicit_sources: Iterable[str] = ()) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Find locally referenced source files and source-like inline text.

    Only source-bearing subtrees and path-named fields are considered. Output
    contracts and arbitrary prose are not treated as scientific source data.
    """
    references: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []

    def add_path(value: str, pointer: str, owner: Any, password: str | None = None) -> None:
        value = value.strip()
        if not value:
            return
        if re.match(r"^(?:https?|ftp)://", value, re.I):
            issues.append({"kind": "unsupported_remote_source", "reference": value,
                           "json_pointer": pointer, "reason": "Offline intake does not fetch network sources."})
            return
        if value.lower().startswith("file://"):
            from urllib.parse import unquote, urlparse
            parsed = urlparse(value)
            value = unquote(parsed.path)
            if parsed.netloc and parsed.netloc not in {"", "localhost"}:
                value = "//" + parsed.netloc + value
        raw_path = Path(value).expanduser()
        resolved = (raw_path if raw_path.is_absolute() else case_dir / raw_path).resolve()
        if resolved.is_dir():
            files = sorted((p for p in resolved.rglob("*") if p.is_file()), key=lambda p: str(p).casefold())
            if not files:
                issues.append({"kind": "empty_source_directory", "reference": value,
                               "json_pointer": pointer, "path": str(resolved), "reason": "Directory contains no files."})
            for child in files:
                references.append({"path": child, "pointer": pointer, "owner": owner,
                                   "declared_path": value, "password": password})
            issues.append({"kind": "source_directory_expanded", "reference": value,
                           "json_pointer": pointer, "file_count": len(files), "path": str(resolved)})
        elif not resolved.is_file():
            issues.append({"kind": "missing_source", "reference": value, "json_pointer": pointer,
                           "resolved_path": str(resolved), "reason": "Referenced local file does not exist."})
        else:
            references.append({"path": resolved, "pointer": pointer, "owner": owner,
                               "declared_path": value, "password": password})

    def walk(value: Any, pointer: str = "", source_context: bool = False,
             owner: Any = None, parent_key: str = "", inherited_password: str | None = None) -> None:
        if isinstance(value, dict):
            local_owner = value if source_context or parent_key in SOURCE_CONTAINERS else owner
            current_password = value.get("password") if isinstance(value.get("password"), str) else inherited_password
            for key, child in value.items():
                key_l = str(key).lower()
                key_normalized = re.sub(r"[^a-z0-9]", "", key_l)
                child_ptr = _json_pointer(pointer, key)
                if key_l == "output_contract":
                    continue
                if key_normalized in PATH_KEYS_NORMALIZED and isinstance(child, str):
                    add_path(child, child_ptr, local_owner or value, current_password)
                    continue
                if key_l in INLINE_KEYS and (source_context or key_l in {
                        "source_text", "inline_text", "paragraphs", "text", "full_text", "abstract", "excerpt"}):
                    inline = _inline_text(child)
                    if inline is not None:
                        references.append({"inline_text": inline, "pointer": child_ptr,
                                           "owner": local_owner or value})
                    # Text lists have already been combined with their original order.
                    continue
                child_is_source = source_context or key_l in SOURCE_CONTAINERS
                if key_l in SOURCE_CONTAINERS and isinstance(child, str):
                    if _looks_like_path(child):
                        add_path(child, child_ptr, value, current_password)
                    elif child.strip():
                        references.append({"inline_text": child, "pointer": child_ptr, "owner": value})
                    continue
                walk(child, child_ptr, child_is_source, local_owner or value, key_l, current_password)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, _json_pointer(pointer, index), source_context, owner, parent_key, inherited_password)
        elif isinstance(value, str) and source_context and parent_key in SOURCE_CONTAINERS:
            if _looks_like_path(value) or (case_dir / value).exists():
                add_path(value, pointer, owner, inherited_password)
            elif value.strip():
                references.append({"inline_text": value, "pointer": pointer, "owner": owner,
                                   "references": [{"json_pointer": pointer,
                                                   "metadata": _safe_metadata(owner)}]})

    walk(case)
    for index, value in enumerate(explicit_sources):
        add_path(str(value), f"/--source/{index}", None)

    # Deduplicate physical files, but retain every declared reference for provenance.
    merged: list[dict[str, Any]] = []
    by_path: dict[str, dict[str, Any]] = {}
    seen_inline: set[str] = set()
    for entry in references:
        if "path" in entry:
            key = os.path.normcase(str(entry["path"].resolve()))
            if key not in by_path:
                by_path[key] = {**entry, "references": [], "passwords": []}
                merged.append(by_path[key])
            elif not by_path[key].get("password") and entry.get("password"):
                by_path[key]["password"] = entry["password"]
            candidate_password = entry.get("password")
            if isinstance(candidate_password,str) and candidate_password and candidate_password not in by_path[key]["passwords"]:
                by_path[key]["passwords"].append(candidate_password)
            by_path[key]["references"].append({
                "json_pointer": entry["pointer"], "declared_path": entry["declared_path"],
                "metadata": _safe_metadata(entry["owner"]),
            })
        else:
            key = entry["pointer"]
            if key not in seen_inline:
                seen_inline.add(key)
                if "references" not in entry:
                    entry["references"] = [{
                        "json_pointer": entry["pointer"], "metadata": _safe_metadata(entry["owner"]),
                    }]
                merged.append(entry)
    return merged, issues


def _resource_paths(resources_path: Path | None) -> tuple[dict[str, str], list[dict[str, Any]]]:
    """Read the small package/tool path subset used by offline extractors from YAML."""
    configured: dict[str, str] = {}
    issues: list[dict[str, Any]] = []
    if resources_path is None:
        return configured, issues
    if not resources_path.is_file():
        issues.append({"kind": "resources_file_missing", "path": str(resources_path),
                       "reason": "No runtime fallback paths could be read; installed fallbacks may still be used."})
        return configured, issues
    try:
        lines = resources_path.read_text(encoding="utf-8-sig").splitlines()
    except (OSError, UnicodeError) as exc:
        issues.append({"kind": "resources_file_unreadable", "path": str(resources_path), "reason": str(exc)})
        return configured, issues
    package: str | None = None
    tool: str | None = None
    for line in lines:
        pkg_match = re.match(r"^\s{0,8}(fitz|PyMuPDF|pdfplumber|pypdf)\s*:\s*(?:#.*)?$", line, re.I)
        if pkg_match and line[:1].isspace():
            package = pkg_match.group(1).lower()
            tool = None
            continue
        if re.match(r"^\s{0,8}tools\s*:", line):
            package = None
            tool = "tools"
            continue
        if tool == "tools":
            tool_match = re.match(r"^\s{2,}(pdftotext)\s*:\s*(.*?)\s*$", line, re.I)
            if tool_match:
                rhs = tool_match.group(2).split("#", 1)[0].strip().strip("'\"")
                if rhs and rhs not in {"null", "~"}:
                    configured["pdftotext"] = rhs
                    package = None
                else:
                    package = "pdftotext"
                continue
            path_match = re.match(r"^\s{4,}path\s*:\s*(.*?)\s*$", line, re.I)
            # A nested path is meaningful only directly below a pdftotext key.
            if path_match and package == "pdftotext":
                rhs = path_match.group(1).split("#", 1)[0].strip().strip("'\"")
                if rhs:
                    configured["pdftotext"] = rhs
                continue
            if re.match(r"^\s{2,}[A-Za-z0-9_-]+\s*:", line) and not re.match(
                    r"^\s{4,}path\s*:", line, re.I):
                package = None
            if line and not line[0].isspace():
                tool = None
            continue
        if package:
            module_match = re.match(r"^\s+module_path\s*:\s*(.*?)\s*$", line, re.I)
            if module_match:
                rhs = module_match.group(1).split("#", 1)[0].strip().strip("'\"")
                if rhs:
                    name = "fitz" if package in {"fitz", "pymupdf"} else package
                    configured[name] = rhs
            if line and not line[0].isspace():
                package = None
    return configured, issues


def _import_extractor(module_name: str, declared: str | None) -> tuple[Any | None, str | None]:
    if declared:
        module_file = Path(declared).expanduser()
        if not module_file.is_file():
            return None, f"declared module path is missing: {declared}"
        # A package's __init__.py needs its parent on sys.path; a single module file
        # needs the containing directory.  No code is installed or downloaded.
        module_dir = module_file.parent.parent if module_file.name == "__init__.py" else module_file.parent
        if str(module_dir) not in sys.path:
            sys.path.insert(0, str(module_dir))
        if module_name in sys.modules:
            loaded_file = getattr(sys.modules[module_name], "__file__", None)
            if loaded_file and Path(loaded_file).resolve() == module_file.resolve():
                return sys.modules[module_name], None
            return None, (f"module is already loaded from {loaded_file or 'an unknown path'}, "
                          f"not the declared path {declared}")
    try:
        return importlib.import_module(module_name), None
    except Exception as exc:  # optional binary wheels may not load on this runtime
        return None, f"import failed: {type(exc).__name__}: {exc}"


def _pdf_fitz(path: Path, password: str | None, module: Any) -> list[str]:
    document = module.open(str(path))
    try:
        if getattr(document, "needs_pass", False):
            if not document.authenticate(password or ""):
                raise PermissionError("PDF is encrypted and the supplied/empty password was rejected.")
        return [page.get_text("text") or "" for page in document]
    finally:
        document.close()


def _pdf_pdfplumber(path: Path, password: str | None, module: Any) -> list[str]:
    with module.open(str(path), password=password or "") as pdf:
        return [page.extract_text() or "" for page in pdf.pages]


def _pdf_pypdf(path: Path, password: str | None, module: Any) -> list[str]:
    reader = module.PdfReader(str(path))
    if reader.is_encrypted:
        result = reader.decrypt(password or "")
        if not result:
            raise PermissionError("PDF is encrypted and the supplied/empty password was rejected.")
    return [page.extract_text() or "" for page in reader.pages]


def _pdftotext_exe(configured: str | None) -> tuple[str | None, str | None]:
    if configured:
        path = Path(configured).expanduser()
        if path.is_file():
            return str(path), None
        return None, f"declared executable path is missing: {configured}"
    found = shutil.which("pdftotext")
    return (found, None) if found else (None, "pdftotext is not on PATH")


def _pdf_pdftotext(path: Path, password: str | None, exe: str) -> list[str]:
    command = [exe, "-layout"]
    if password:
        command.extend(["-upw", password])
    command.extend([str(path), "-"])
    proc = subprocess.run(command, capture_output=True, timeout=90, check=False)
    if proc.returncode:
        message = proc.stderr.decode("utf-8", "replace").strip()[-500:]
        raise RuntimeError(f"pdftotext exited {proc.returncode}: {message}")
    decoded = proc.stdout.decode("utf-8", "replace")
    return decoded.split("\f")


def _extract_pdf(path: Path, password: str | None, resources: dict[str, str]) -> tuple[list[tuple[int, str]], str, list[dict[str, str]], bool]:
    attempts: list[dict[str, str]] = []
    pages: list[tuple[int, str]] | None = None
    encrypted_seen = False
    importers: dict[str, Any] = {}
    for method in PDF_METHODS:
        try:
            if method == "pdftotext":
                exe, error = _pdftotext_exe(resources.get(method))
                if error:
                    attempts.append({"method": method, "status": "unavailable", "detail": error})
                    continue
                assert exe is not None
                extracted = _pdf_pdftotext(path, password, exe)
            else:
                module_name = "fitz" if method == "fitz" else method
                module, error = _import_extractor(module_name, resources.get(method))
                if error:
                    attempts.append({"method": method, "status": "unavailable", "detail": error})
                    continue
                importers[method] = module
                if method == "fitz":
                    extracted = _pdf_fitz(path, password, module)
                elif method == "pdfplumber":
                    extracted = _pdf_pdfplumber(path, password, module)
                else:
                    extracted = _pdf_pypdf(path, password, module)
            if any(page.strip() for page in extracted):
                attempts.append({"method": method, "status": "used", "detail": "Text extracted."})
                pages = [(index, page) for index, page in enumerate(extracted, 1)]
                return pages, method, attempts, encrypted_seen
            attempts.append({"method": method, "status": "empty", "detail": "Extractor returned no page text."})
        except PermissionError as exc:
            encrypted_seen = True
            attempts.append({"method": method, "status": "blocked", "detail": str(exc)})
        except Exception as exc:
            msg = str(exc).strip()
            if re.search(r"encrypt|password|decrypt|credential", msg, re.I):
                encrypted_seen = True
            attempts.append({"method": method, "status": "failed",
                             "detail": f"{type(exc).__name__}: {msg[:400]}"})
    return [], "unavailable", attempts, encrypted_seen


def _read_text_file(path: Path, raw: bytes) -> tuple[str | None, str | None, str | None]:
    try:
        return raw.decode("utf-8-sig"), "utf-8", None
    except UnicodeDecodeError:
        try:
            return raw.decode("cp1252"), "cp1252", "Decoded as cp1252 after UTF-8 failed."
        except UnicodeDecodeError as exc:
            return None, None, f"Text decoding failed: {exc}"


def _extract_docx(raw: bytes) -> str:
    import io
    parts: list[str] = []
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        for member in ("word/document.xml", "word/footnotes.xml", "word/endnotes.xml"):
            if member not in archive.namelist():
                continue
            root = ElementTree.fromstring(archive.read(member))
            for paragraph in root.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"):
                content = "".join(node.text or "" for node in paragraph.iter(
                    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}t"))
                if content.strip():
                    parts.append(content)
    return "\n\n".join(parts)


def _text_paragraphs(text: str, source_id: str,
                     page_ranges: list[tuple[int, int, int]] | None = None) -> list[dict[str, Any]]:
    """Return literal paragraph spans with offsets into extracted source text."""
    paragraphs: list[dict[str, Any]] = []
    current_section: str | None = None
    # Blank lines and page separators delimit blocks; ordinary line wraps stay intact.
    pattern = re.compile(r"\S(?:.*?\S)?(?=\r?\n[ \t]*\r?\n|\f|\s*\Z)", re.S)
    for match in pattern.finditer(text):
        value = match.group(0)
        if not value.strip():
            continue
        start, end = match.start(), match.end()
        page = None
        if page_ranges:
            for page_no, page_start, page_end in page_ranges:
                if page_start <= start <= page_end:
                    page = page_no
                    break
        heading = re.match(r"^\s*(?:#{1,6}\s+|\d+(?:\.\d+)*\.?\s+)(.+?)\s*$", value)
        if heading:
            current_section = heading.group(1).strip()
        para_id = f"{source_id}-p{len(paragraphs) + 1:06d}"
        paragraphs.append({
            "source_id": source_id,
            "para_id": para_id,
            "text": value,
            "location": {
                "page": page,
                "section_id": current_section,
                "para_id": para_id,
                "bbox": None,
                "figure_or_table_id": None,
                "row": None,
                "column": None,
            },
            "char_start": start,
            "char_end": end,
        })
    return paragraphs


def _sentence_spans(text: str) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    start = 0
    for match in re.finditer(r"(?<=[.!?。！？])(?=\s|$)", text):
        left, right = start, match.start()
        while left < right and text[left].isspace():
            left += 1
        while right > left and text[right - 1].isspace():
            right -= 1
        if left < right:
            spans.append((left, right))
        start = match.end()
    left, right = start, len(text)
    while left < right and text[left].isspace():
        left += 1
    while right > left and text[right - 1].isspace():
        right -= 1
    if left < right:
        spans.append((left, right))
    return spans or ([(0, len(text))] if text else [])


def _looks_like_clause(text: str) -> bool:
    if _ZH_VERBS.search(text):
        return True
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", text)
    if len(words) < 2:
        return False
    lower_words = [word.lower() for word in words]
    if any(word in _VERB_WORDS for word in lower_words):
        return True
    return any(word.endswith(("ed", "ing", "izes", "ise", "ize", "ates", "ate", "ies", "ied"))
               for word in lower_words[1:])


def _clause_spans(text: str) -> list[tuple[int, int, str]]:
    """Conservatively split clauses; the whole sentence is always emitted too."""
    separators: list[tuple[int, int, str, bool]] = []
    for match in re.finditer(r"[;；]", text):
        separators.append((match.start(), match.end(), "semicolon", False))
    for match in _EN_CONNECTOR.finditer(text):
        word = match.group(1).lower()
        separators.append((match.start(), match.end(), "and" if word == "and" else word, False))
    for match in _ZH_CONNECTOR.finditer(text):
        separators.append((match.start(), match.end(), "Chinese conjunction", False))
    separators.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    spans: list[tuple[int, int, str]] = []
    start = 0
    accepted: list[tuple[int, int, str]] = []
    for sep_start, sep_end, reason, always in separators:
        # Ignore overlapping shorter matches (e.g. "但" inside "但是").
        if accepted and sep_start < accepted[-1][1]:
            continue
        left = text[start:sep_start].strip()
        right_start = sep_end
        while right_start < len(text) and (text[right_start].isspace() or text[right_start] in ",，"):
            right_start += 1
        right = text[right_start:].strip()
        # Coordinated noun objects such as "A and B increased" fail the left-clause test.
        if left and right and (always or (_looks_like_clause(left) and _looks_like_clause(right))):
            accepted.append((sep_start, sep_end, reason))
            start = right_start
    if not accepted:
        return []
    start = 0
    previous_reason = "clause"
    for sep_start, sep_end, reason in accepted:
        a, b = start, sep_start
        while a < b and text[a].isspace():
            a += 1
        while b > a and text[b - 1].isspace():
            b -= 1
        if a < b:
            spans.append((a, b, f"split_on_{reason}"))
        start = sep_end
        while start < len(text) and (text[start].isspace() or text[start] in ",，"):
            start += 1
        previous_reason = reason
    a, b = start, len(text)
    while a < b and text[a].isspace():
        a += 1
    while b > a and text[b - 1].isspace():
        b -= 1
    if a < b:
        spans.append((a, b, f"split_on_{previous_reason}"))
    return spans if len(spans) > 1 else []


def _make_candidates(paragraphs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for paragraph in paragraphs:
        original = paragraph["text"]
        paragraph_candidate_number = 0
        for sent_start, sent_end in _sentence_spans(original):
            sentence = original[sent_start:sent_end]
            paragraph_candidate_number += 1
            candidates.append({
                "candidate_id": f"{paragraph['para_id']}-c{paragraph_candidate_number:06d}",
                "source_id": paragraph["source_id"], "para_id": paragraph["para_id"],
                "text": sentence, "parent_text": original,
                "location": dict(paragraph["location"]),
                "split_reason": "sentence_recall",
                "char_start": paragraph["char_start"] + sent_start,
                "char_end": paragraph["char_start"] + sent_end,
            })
            for clause_start, clause_end, reason in _clause_spans(sentence):
                paragraph_candidate_number += 1
                candidates.append({
                    "candidate_id": f"{paragraph['para_id']}-c{paragraph_candidate_number:06d}",
                    "source_id": paragraph["source_id"], "para_id": paragraph["para_id"],
                    "text": sentence[clause_start:clause_end], "parent_text": original,
                    "location": dict(paragraph["location"]), "split_reason": reason,
                    "char_start": paragraph["char_start"] + sent_start + clause_start,
                    "char_end": paragraph["char_start"] + sent_start + clause_end,
                })
    return candidates


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


def _stable_locator(case_dir: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(case_dir.resolve()).as_posix()
    except ValueError:
        try:
            return "external/" + path.name + "/" + _sha256(path.read_bytes())
        except OSError:
            return "external-unreadable/" + str(path.resolve())


def run_intake(case_path: str | Path, work_dir: str | Path, task_path: str | Path | None = None,
               resources_path: str | Path | None = None,
               explicit_sources: Iterable[str] = ()) -> dict[str, Any]:
    """Run offline intake and write contract, inventory, paragraphs, and candidates.

    Paths inside case.json and explicit source arguments resolve from the case
    file's directory. Relative task/resource paths first resolve from the process
    working directory, then the case folder.
    """
    case_file = Path(case_path).expanduser().resolve()
    if not case_file.is_file():
        raise FileNotFoundError(f"case file not found: {case_file}")
    case_dir = case_file.parent
    case = json.loads(case_file.read_text(encoding="utf-8-sig"))
    if not isinstance(case, dict):
        raise ValueError("case.json must contain a JSON object")
    work = Path(work_dir).expanduser().resolve()
    work.mkdir(parents=True, exist_ok=True)
    case_id = case.get("case_id", case.get("id"))
    issues: list[dict[str, Any]] = []
    if "output_contract" in case:
        contract = case["output_contract"]
    else:
        contract = None
        issues.append({"kind": "missing_output_contract", "reason": "case.json has no output_contract field."})
    _write_json(work / "contract.json", contract)

    if task_path is not None:
        task_file = Path(task_path).expanduser()
        if not task_file.is_absolute():
            cwd_choice = Path.cwd() / task_file
            case_choice = case_dir / task_file
            task_file = cwd_choice if cwd_choice.exists() else case_choice
        task_file = task_file.resolve()
        if task_file.is_file():
            try:
                task_text, _, issue = _read_text_file(task_file, task_file.read_bytes())
                if task_text is not None:
                    (work / "task.md").write_text(task_text, encoding="utf-8")
                if issue:
                    issues.append({"kind": "task_decode_fallback", "path": str(task_file), "reason": issue})
            except OSError as exc:
                issues.append({"kind": "task_unreadable", "path": str(task_file), "reason": str(exc)})
        else:
            issues.append({"kind": "task_missing", "path": str(task_file),
                           "reason": "Optional task file was not found; intake continued."})

    resources_file: Path | None = None
    if resources_path is not None:
        given_resource = Path(resources_path).expanduser()
        if given_resource.is_absolute():
            resources_file = given_resource.resolve()
        else:
            cwd_choice = Path.cwd() / given_resource
            case_choice = case_dir / given_resource
            resources_file = (cwd_choice if cwd_choice.exists() else case_choice).resolve()
    resource_paths, resource_issues = _resource_paths(resources_file)
    issues.extend(resource_issues)

    source_specs, discovery_issues = discover_sources(case, case_dir, explicit_sources)
    issues.extend(discovery_issues)
    source_records: list[dict[str, Any]] = []
    paragraphs: list[dict[str, Any]] = []
    source_text_dir = work / "source_text"
    source_text_dir.mkdir(exist_ok=True)

    # Hash first, then merge equal content before extraction. Source IDs and
    # paragraph IDs therefore do not change when a case is copied or renamed.
    prepared_specs: list[dict[str, Any]] = []
    prepared_by_id: dict[str, dict[str, Any]] = {}
    for discovered in source_specs:
        path: Path | None = discovered.get("path")
        inline: str | None = discovered.get("inline_text")
        if inline is None and path is None:
            continue
        locator = "inline:" + str(discovered["pointer"]) if path is None else _stable_locator(case_dir, path)
        if path is not None:
            try:
                raw = path.read_bytes()
            except OSError as exc:
                source_id = _provisional_source_id(locator)
                prepared_specs.append({"discovered": discovered, "path": path, "inline": None,
                                      "raw": None, "sha256": None, "source_id": source_id,
                                      "unreadable": str(exc), "passwords": []})
                continue
            content_hash = _sha256(raw)
        else:
            raw = inline.encode("utf-8")
            content_hash = _sha256(raw)
        source_id = _source_id(content_hash)
        item = prepared_by_id.get(source_id)
        if item is None:
            item = {"discovered": discovered, "path": path, "inline": inline, "raw": raw,
                    "sha256": content_hash, "source_id": source_id, "unreadable": None,
                    "passwords": [], "references": list(discovered["references"]),
                    "declared_path": discovered.get("declared_path")}
            prepared_by_id[source_id] = item
            prepared_specs.append(item)
        else:
            item["references"].extend(discovered["references"])
            # Prefer a directly extractable file path over an opaque extension.
            if path is not None and item.get("path") is None:
                item["path"] = path
                item["inline"] = None
                item["declared_path"] = discovered.get("declared_path")
                item["discovered"] = discovered
            elif path is not None and item.get("path") is not None:
                current = item["path"]
                current_score = int(current.suffix.lower() in TEXT_SUFFIXES | {".pdf", ".docx"})
                incoming_score = int(path.suffix.lower() in TEXT_SUFFIXES | {".pdf", ".docx"})
                if incoming_score > current_score:
                    item["path"] = path
                    item["declared_path"] = discovered.get("declared_path")
                    item["discovered"] = discovered
        owner = discovered.get("owner")
        for supplied_candidate in discovered.get("passwords",[]):
            if supplied_candidate not in item["passwords"]:
                item["passwords"].append(supplied_candidate)
        supplied_password = discovered.get("password")
        if not supplied_password and isinstance(owner, dict):
            supplied_password = owner.get("password")
        if isinstance(supplied_password, str) and supplied_password and supplied_password not in item["passwords"]:
            item["passwords"].append(supplied_password)
        case_password = case.get("password")
        if isinstance(case_password, str) and case_password and case_password not in item["passwords"]:
            item["passwords"].append(case_password)

    for item in prepared_specs:
        spec = item["discovered"]
        path: Path | None = item["path"]
        inline: str | None = item["inline"]
        source_id = item["source_id"]
        file_hash: str | None = item["sha256"]
        extraction_method = "inline_text"
        text: str | None = inline
        metadata = {
            "json_pointer": spec["pointer"],
            "references": item.get("references", spec["references"]),
            "declared": item.get("references", spec["references"])[0].get("metadata", {}),
        }
        page_ranges: list[tuple[int, int, int]] | None = None
        if item["unreadable"]:
            issues.append({"kind": "source_unreadable", "source_id": source_id,
                           "path": str(path), "reason": item["unreadable"]})
            source_records.append({"source_id": source_id, "path": str(path), "sha256": None,
                                   "metadata": metadata, "extraction_method": "unreadable"})
            continue
        raw: bytes = item["raw"]
        if path is not None:
            metadata["declared_path"] = item.get("declared_path")
            is_pdf = path.suffix.lower() == ".pdf" or raw.startswith(b"%PDF-")
            if is_pdf:
                credential_candidates = item["passwords"] or [None]
                attempts: list[dict[str, str]] = []
                page_values: list[tuple[int, str]] = []
                method = "unavailable"
                encrypted = False
                for credential_index, password in enumerate(credential_candidates, 1):
                    page_values, method, tried, was_encrypted = _extract_pdf(path, password, resource_paths)
                    attempts.extend({**attempt, "credential_attempt": str(credential_index)} for attempt in tried)
                    encrypted = encrypted or was_encrypted
                    if page_values:
                        break
                extraction_method = method
                metadata["extractor_attempts"] = attempts
                metadata["resources_file"] = str(resources_file) if resources_file else None
                if not page_values:
                    if encrypted:
                        issues.append({"kind": "pdf_encrypted_partial", "source_id": source_id,
                                       "path": str(path), "attempts": attempts,
                                       "reason": "Offline extractors detected encryption but could not confirm a readable text layer."})
                    else:
                        issues.append({"kind": "pdf_no_text_layer_partial", "source_id": source_id,
                                       "path": str(path), "attempts": attempts,
                                       "reason": "Available offline extractors returned no text; this may be a scan, a blank PDF, or an unavailable parser. OCR was not run."})
                    text = None
                else:
                    text_parts: list[str] = []
                    page_ranges = []
                    offset = 0
                    for page_no, page_text in page_values:
                        if page_no > 1:
                            text_parts.append("\f")
                            offset += 1
                        start = offset
                        text_parts.append(page_text)
                        offset += len(page_text)
                        page_ranges.append((page_no, start, offset))
                    text = "".join(text_parts)
            elif path.suffix.lower() == ".docx":
                try:
                    text = _extract_docx(raw)
                    extraction_method = "docx_xml"
                except Exception as exc:
                    text = None
                    extraction_method = "unsupported_docx"
                    issues.append({"kind": "unsupported_document_partial", "source_id": source_id,
                                   "path": str(path), "reason": f"DOCX extraction failed: {type(exc).__name__}: {exc}"})
            elif path.suffix.lower() in TEXT_SUFFIXES:
                text, encoding, decode_issue = _read_text_file(path, raw)
                extraction_method = f"text:{encoding}" if encoding else "text_unavailable"
                metadata["text_encoding"] = encoding
                if decode_issue:
                    issues.append({"kind": "text_decode_fallback", "source_id": source_id,
                                   "path": str(path), "reason": decode_issue})
                if text is None:
                    issues.append({"kind": "unsupported_document_partial", "source_id": source_id,
                                   "path": str(path), "reason": decode_issue or "Text could not be decoded."})
            else:
                extraction_method = "unsupported"
                issues.append({"kind": "unsupported_document_partial", "source_id": source_id,
                               "path": str(path), "suffix": path.suffix,
                               "reason": "File was inventoried and hashed, but this offline intake has no extractor for its format."})
                text = None
        else:
            metadata["inline"] = True

        source_record = {
            "source_id": source_id,
            "path": str(path) if path is not None else None,
            "sha256": file_hash,
            "metadata": metadata,
            "extraction_method": extraction_method,
        }
        source_records.append(source_record)
        if text is not None:
            (source_text_dir / f"{source_id}.txt").write_text(text, encoding="utf-8", newline="")
            source_paragraphs = _text_paragraphs(text, source_id, page_ranges)
            source_chars = ''.join(text.split())
            indexed_chars = ''.join(''.join(p['text'].split()) for p in source_paragraphs)
            metadata['text_coverage'] = {'source_nonspace_characters':len(source_chars),
                                         'indexed_nonspace_characters':len(indexed_chars),
                                         'exact_nonspace_sequence':source_chars==indexed_chars}
            if source_chars!=indexed_chars:
                issues.append({'kind':'source_text_coverage_partial','source_id':source_id,
                               'reason':'Paragraph indexing did not preserve every non-whitespace character in source order.'})
            paragraphs.extend(source_paragraphs)

    if not source_records:
        issues.append({"kind": "no_sources", "reason": "No local source files or inline source text were found."})
    if not paragraphs:
        issues.append({"kind": "no_extracted_paragraphs", "reason": "No source text was extracted; review issues and provide readable local materials."})
    candidates = _make_candidates(paragraphs)
    # Internal bookkeeping fields never escape into the public JSONL contract.
    public_paragraphs = [
        {key: row[key] for key in ("source_id", "para_id", "text", "location", "char_start")}
        for row in paragraphs
    ]
    _write_json(work / "sources.json", {"sources": source_records, "issues": issues, "case_id": case_id})
    _write_jsonl(work / "paragraphs.jsonl", public_paragraphs)
    _write_jsonl(work / "candidates.jsonl", candidates)
    return {"case_id": case_id, "source_count": len(source_records),
            "paragraph_count": len(public_paragraphs), "candidate_count": len(candidates),
            "issue_count": len(issues), "work": str(work)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Offline source intake for Nanopublication workflows")
    parser.add_argument("--case", required=True, help="case.json; material paths resolve from its directory")
    parser.add_argument("--work", required=True, help="writable runtime work directory")
    parser.add_argument("--task", help="optional task.md; relative path resolves from cwd, then case directory")
    parser.add_argument("--resources", help="optional runtime resources.yaml for preinstalled PDF extractor paths")
    parser.add_argument("--source", action="append", default=[],
                        help="additional local source path (repeatable; relative to the case directory)")
    args = parser.parse_args(argv)
    try:
        summary = run_intake(args.case, args.work, args.task, args.resources, args.source)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
