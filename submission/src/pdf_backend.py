"""Offline PDF extraction helpers for scientific documents.

The module has no required third-party imports at import time.  pdfplumber is
the preferred adapter; PyMuPDF (``fitz``) is used when pdfplumber is unavailable.
OCR is opt-in and only runs when a caller supplies a local Tesseract executable
in ``tools``.  No network access is performed.
"""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from typing import Any, Mapping, Optional, Sequence


def _issue(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"code": code, "message": message, **extra}


def _bbox(x0: Any, top: Any, x1: Any, bottom: Any) -> list[float]:
    vals = [float(x0), float(top), float(x1), float(bottom)]
    return [round(v, 3) for v in vals]


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError, OverflowError):
        return default


def _get_tool(tools: Optional[Mapping[str, Any]], name: str) -> Any:
    if not tools:
        return None
    value = tools.get(name)
    if isinstance(value, Mapping):
        value = value.get("path") or value.get("executable") or value.get("command")
    return value


def _command(value: Any) -> Optional[list[str]]:
    if not value:
        return None
    if isinstance(value, (list, tuple)):
        return [str(x) for x in value]
    return [str(value)]


def _parse_pdfinfo(text: str) -> tuple[dict[str, Any], bool, dict[int, tuple[float, float]]]:
    """Parse only stable, human-readable fields from Poppler's pdfinfo output."""
    metadata: dict[str, Any] = {}
    encrypted = False
    page_sizes: dict[int, tuple[float, float]] = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key, value = key.strip(), value.strip()
        if not key:
            continue
        metadata[key] = value
        if key.lower() == "encrypted":
            encrypted = value.lower().startswith("yes")
        if key.lower() == "page size":
            match = re.search(r"([\d.]+)\s+x\s+([\d.]+)\s+pts", value, re.I)
            if match:
                page_sizes[1] = (float(match.group(1)), float(match.group(2)))
        else:
            match = re.fullmatch(r"Page\s+(\d+)\s+size", key, re.I)
            if match:
                dimensions = re.search(r"([\d.]+)\s+x\s+([\d.]+)\s+pts", value, re.I)
                if dimensions:
                    page_sizes[int(match.group(1))] = (float(dimensions.group(1)), float(dimensions.group(2)))
    try:
        metadata["Pages"] = int(metadata.get("Pages", 0))
    except (TypeError, ValueError):
        metadata["Pages"] = 0
    return metadata, encrypted, page_sizes


def _run_pdfinfo(path: str, password: Any, tools: Optional[Mapping[str, Any]], deadline: Any, page: Optional[int] = None) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
    executable = _command(_get_tool(tools, "pdfinfo"))
    if not executable:
        return None, _issue("pdfinfo_unavailable", "Poppler PDF metadata query is unavailable.")
    command = list(executable)
    if page is not None:
        command.extend(["-f", str(page), "-l", str(page)])
    if password:
        command.extend(["-upw", str(password)])
    command.append(path)
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=_remaining(deadline, 30.0), check=True, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return None, _issue("pdfinfo_timeout", "PDF metadata query exceeded the available time.")
    except Exception as exc:
        combined = " ".join((getattr(exc, "stderr", "") or "", getattr(exc, "stdout", "") or "", str(exc))).lower()
        encrypted = _probe_encrypted(path, password) or "password" in combined or "encrypt" in combined
        if encrypted:
            return {"encrypted": True, "metadata": {}, "page_sizes": {}}, _issue("encrypted_pdf", "PDF requires a valid password.")
        return None, _issue("pdfinfo_failed", f"Poppler could not read PDF metadata: {type(exc).__name__}.")
    metadata, encrypted, page_sizes = _parse_pdfinfo(result.stdout)
    if encrypted:
        # pdfinfo reports that the file is encrypted even after successful
        # authentication. Block only when the supplied/empty password fails.
        if _probe_encrypted(path, password):
            return {"encrypted": True, "metadata": metadata, "page_sizes": page_sizes}, _issue("encrypted_pdf", "PDF requires a valid password.")
        return {"encrypted": False, "metadata": metadata, "page_sizes": page_sizes}, None
    return {"encrypted": False, "metadata": metadata, "page_sizes": page_sizes}, None


def _parse_poppler_page(xml_text: str, page_number: int) -> tuple[dict[str, Any], list[str]]:
    root = ET.fromstring(xml_text)
    # bbox-layout is XHTML and normally declares a default XML namespace.
    for element in root.iter():
        if isinstance(element.tag,str):element.tag=element.tag.rsplit('}',1)[-1]
    page_element = root.find(".//page")
    if page_element is None:
        raise ValueError("Poppler output contained no page element")
    width = _safe_float(page_element.get("width"))
    height = _safe_float(page_element.get("height"))
    record = _page_base(page_number, width, height)
    words_for_raw: list[str] = []
    parsed_lines = []
    line_index = 0
    # Poppler's bbox-layout flows encode the document's reading order. Preserve
    # that order and the individual word boxes; do not synthesize font metrics.
    for line_element in page_element.iter("line"):
        words = []
        for word_element in line_element.findall("word"):
            word_text = "".join(word_element.itertext())
            if not word_text:
                continue
            box = _bbox(
                _safe_float(word_element.get("xMin")),
                _safe_float(word_element.get("yMin")),
                _safe_float(word_element.get("xMax")),
                _safe_float(word_element.get("yMax")),
            )
            words.append({"text": word_text, "bbox": box})
        if not words:
            continue
        words_for_raw.append(" ".join(word["text"] for word in words))
        line_box = _bbox(
            _safe_float(line_element.get("xMin"), min(w["bbox"][0] for w in words)),
            _safe_float(line_element.get("yMin"), min(w["bbox"][1] for w in words)),
            _safe_float(line_element.get("xMax"), max(w["bbox"][2] for w in words)),
            _safe_float(line_element.get("yMax"), max(w["bbox"][3] for w in words)),
        )
        parsed_lines.append({
            "text": " ".join(word["text"] for word in words),
            "bbox": line_box,
            "spans": [{"text": word["text"], "bbox": word["bbox"], "font": None, "size": None, "script": None, "upright": None, "direction": None} for word in words],
            "font_size": None,
            "source_index": line_index,
            "upright": None,
            "direction": None,
        })
        line_index += 1
    record["lines"] = parsed_lines
    # Build raw_text from Poppler words rather than the derived line objects,
    # so this remains an independent record of exactly what the XML returned.
    record["raw_text"] = "\n".join(words_for_raw).strip()
    record["raw_native_text"] = record["raw_text"]
    record["native_text_count"] = sum(1 for char in record["raw_native_text"] if not char.isspace())
    return record, words_for_raw


def _remaining(deadline: Any, default: float = 45.0) -> float:
    """Return a positive subprocess timeout; numeric deadlines are monotonic."""
    if deadline is None:
        return default
    try:
        remaining = float(deadline) - time.monotonic()
        return max(0.05, min(default, remaining))
    except (TypeError, ValueError, OverflowError):
        return default


def _make_workdir(work_dir: Any) -> tuple[str, bool]:
    if work_dir:
        directory = os.fspath(work_dir)
        os.makedirs(directory, exist_ok=True)
        return directory, False
    return tempfile.mkdtemp(prefix="bo_pdf_"), True


def _cleanup_workdir(directory: str, owned: bool) -> None:
    if owned:
        shutil.rmtree(directory, ignore_errors=True)


def _detect_pdfplumber() -> Any:
    try:
        import pdfplumber  # type: ignore

        return pdfplumber
    except Exception:
        return None


def _detect_fitz() -> Any:
    try:
        import fitz  # type: ignore

        return fitz
    except Exception:
        return None


def _probe_encrypted(path: str, password: Any = None) -> bool:
    """Distinguish encrypted PDFs from other parser errors when possible."""
    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(path, strict=False)
        if not reader.is_encrypted:
            return False
        try:
            # Some encrypted PDFs use an empty user password and remain
            # readable without prompting. Treat only failed authentication as
            # a blocked document.
            return not bool(reader.decrypt(str(password or "")))
        except Exception:
            return True
    except Exception:
        return False


def _file_is_encrypted(path: str) -> bool:
    """Return the PDF's encryption flag independently of password access."""
    try:
        from pypdf import PdfReader  # type: ignore

        return bool(PdfReader(path, strict=False).is_encrypted)
    except Exception:
        return False


def _median(values: Sequence[float], fallback: float) -> float:
    if not values:
        return fallback
    vals = sorted(values)
    mid = len(vals) // 2
    return vals[mid] if len(vals) % 2 else (vals[mid - 1] + vals[mid]) / 2


def _char_box(char: Mapping[str, Any]) -> tuple[float, float, float, float]:
    x0 = _safe_float(char.get("x0"))
    x1 = _safe_float(char.get("x1"), x0)
    top = _safe_float(char.get("top", char.get("y0")))
    bottom = _safe_float(char.get("bottom", char.get("y1")), top)
    if bottom < top:
        top, bottom = bottom, top
    return x0, top, x1, bottom


def _build_lines_from_chars(chars: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Group PDF glyphs into visual lines and split obvious column gaps."""
    usable = []
    for idx, char in enumerate(chars):
        text = str(char.get("text") or "")
        if not text:
            continue
        x0, top, x1, bottom = _char_box(char)
        if not all(math.isfinite(v) for v in (x0, top, x1, bottom)):
            continue
        usable.append({
            "char": char,
            "original_index": idx,
            "text": text,
            "x0": x0,
            "x1": x1,
            "top": top,
            "bottom": bottom,
            "cy": (top + bottom) / 2,
            "size": _safe_float(char.get("size"), max(1.0, bottom - top)),
            "font": str(char.get("fontname") or char.get("font") or ""),
            "upright": char.get("upright") if isinstance(char.get("upright"), bool) else None,
        })
    if not usable:
        return []

    # Cluster by vertical center.  The tolerance scales with glyph size while
    # remaining conservative for tightly packed equations and table rows.
    median_size = _median([max(1.0, c["size"]) for c in usable], 10.0)
    line_tol = max(1.5, median_size * 0.36)
    vertical = sorted(usable, key=lambda c: (c["cy"], c["x0"], c["original_index"]))
    clusters: list[list[dict[str, Any]]] = []
    centers: list[float] = []
    for item in vertical:
        best = None
        best_delta = None
        for i, center in enumerate(centers):
            delta = abs(item["cy"] - center)
            if delta <= max(line_tol, item["size"] * 0.65) and (best_delta is None or delta < best_delta):
                best, best_delta = i, delta
        if best is None:
            clusters.append([item])
            centers.append(item["cy"])
        else:
            clusters[best].append(item)
            centers[best] = sum(c["cy"] for c in clusters[best]) / len(clusters[best])

    result: list[dict[str, Any]] = []
    for cluster in clusters:
        cluster.sort(key=lambda c: (c["x0"], c["top"], c["original_index"]))
        positive_gaps = [max(0.0, b["x0"] - a["x1"]) for a, b in zip(cluster, cluster[1:])]
        typical_gap = _median([g for g in positive_gaps if 0.1 < g < median_size * 1.5], 0.0)
        # A fixed floor catches common two-column gutters.  The relative term
        # also works for large-font slides and wide-format pages.
        split_gap = max(11.0, median_size * 1.35, typical_gap * 4.0)
        segments: list[list[dict[str, Any]]] = [[]]
        for item in cluster:
            if segments[-1]:
                gap = item["x0"] - segments[-1][-1]["x1"]
                if gap > split_gap:
                    segments.append([])
            segments[-1].append(item)
        for segment in segments:
            if not segment:
                continue
            sizes = [c["size"] for c in segment if c["size"] > 0]
            size_counts: dict[float, int] = {}
            for size in sizes:
                bucket = round(size * 2) / 2
                size_counts[bucket] = size_counts.get(bucket, 0) + 1
            main_size = sorted(size_counts, key=lambda value: (size_counts[value], value), reverse=True)[0] if size_counts else median_size
            main_glyphs = [c for c in segment if abs(c["size"] - main_size) <= 0.75]
            main_center = _median([c["cy"] for c in main_glyphs or segment], 0.0)
            spans: list[dict[str, Any]] = []
            run: list[dict[str, Any]] = []
            run_key: tuple[Any, ...] | None = None
            prev: Optional[dict[str, Any]] = None

            def flush() -> None:
                nonlocal run, run_key
                if not run:
                    return
                text = "".join(c["text"] for c in run)
                spans.append({
                    "text": text,
                    "bbox": _bbox(
                        min(c["x0"] for c in run), min(c["top"] for c in run),
                        max(c["x1"] for c in run), max(c["bottom"] for c in run),
                    ),
                    "font": run_key[0] if run_key else "",
                    "size": round(_median([c["size"] for c in run], main_size), 2),
                    "script": run_key[1] if run_key else None,
                    "upright": run_key[3] if run_key else None,
                })
                run = []
                run_key = None

            for item in segment:
                delta = item["cy"] - main_center
                script = None
                if delta < -max(1.6, main_size * 0.23):
                    script = "superscript"
                elif delta > max(1.6, main_size * 0.23):
                    script = "subscript"
                key = (item["font"], script, round(item["size"], 1), item["upright"])
                if prev is not None:
                    gap = item["x0"] - prev["x1"]
                    # Keep glyphs in their original order and add only a
                    # typographic word space; no characters are normalized.
                    if gap > max(0.7, min(item["size"], prev["size"]) * 0.22):
                        flush()
                        spans.append({
                            "text": " ",
                            "bbox": _bbox(prev["x1"], min(prev["top"], item["top"]), item["x0"], max(prev["bottom"], item["bottom"])),
                            "font": "",
                            "size": round(main_size, 2),
                            "script": None,
                            "upright": None,
                        })
                if run and key != run_key:
                    flush()
                run_key = key
                run.append(item)
                prev = item
            flush()
            text = "".join(span["text"] for span in spans)
            if not text.strip():
                continue
            result.append({
                "text": text,
                "bbox": _bbox(
                    min(c["x0"] for c in segment), min(c["top"] for c in segment),
                    max(c["x1"] for c in segment), max(c["bottom"] for c in segment),
                ),
                "spans": spans,
                "font_size": round(main_size, 2),
                "source_index": min(c["original_index"] for c in segment),
                "upright": False if any(c["upright"] is False for c in segment) else (True if all(c["upright"] is True for c in segment) else None),
                "_order": (min(c["top"] for c in segment), min(c["x0"] for c in segment)),
            })
    result.sort(key=lambda line: (line["_order"][0], line["_order"][1], line["source_index"]))
    for line in result:
        line.pop("_order", None)
    return result


def _image_records_pdfplumber(page: Any) -> list[dict[str, Any]]:
    records = []
    try:
        for image in page.images or []:
            x0 = _safe_float(image.get("x0"))
            x1 = _safe_float(image.get("x1"), x0)
            top = _safe_float(image.get("top", image.get("y0")))
            bottom = _safe_float(image.get("bottom", image.get("y1")), top)
            record = {"bbox": _bbox(x0, top, x1, bottom)}
            for source, target in (("name", "name"), ("width", "pixel_width"), ("height", "pixel_height"), ("stream", "stream_ref")):
                value = image.get(source)
                if source == "stream":
                    # Never expose image bytes/objects; the indirect reference
                    # can still be useful if it is a small scalar identifier.
                    value = getattr(value, "objid", None) if value is not None else None
                if isinstance(value, (str, int, float)):
                    record[target] = value
            if record.get("pixel_width") and x1 > x0:
                dpi = record["pixel_width"] * 72.0 / (x1 - x0)
                record["effective_dpi_x"] = round(dpi, 1)
            records.append(record)
    except Exception:
        return records
    return sorted(records, key=lambda r: (r["bbox"][1], r["bbox"][0]))


def _has_large_image_without_text_coverage(page_width: float, page_height: float, images: Sequence[Mapping[str, Any]], text_boxes: Sequence[Sequence[float]]) -> bool:
    """Identify substantial raster regions whose area contains little native text.

    This only decides whether to attempt OCR; it does not classify the image as
    a table, figure, or scan. Image/table structure remains unresolved.
    """
    page_area = max(1.0, page_width * page_height)
    for image in images:
        box = image.get("bbox")
        if not isinstance(box, (list, tuple)) or len(box) != 4:
            continue
        x0, top, x1, bottom = map(_safe_float, box)
        area = max(0.0, x1 - x0) * max(0.0, bottom - top)
        if area / page_area < 0.08:
            continue
        covered_area = 0.0
        for text_box in text_boxes:
            if len(text_box) < 4:
                continue
            tx0, ty0, tx1, ty1 = map(_safe_float, text_box[:4])
            covered_area += max(0.0, min(x1, tx1) - max(x0, tx0)) * max(0.0, min(bottom, ty1) - max(top, ty0))
        if covered_area / max(1.0, area) < 0.01:
            return True
    return False


def _deadline_expired(deadline: Any) -> bool:
    if deadline is None:
        return False
    try:
        return time.monotonic() >= float(deadline)
    except (TypeError, ValueError, OverflowError):
        return False


def _extract_tables_pdfplumber(page: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    tables: list[dict[str, Any]] = []
    issues: list[dict[str, Any]] = []
    try:
        found = page.find_tables()
    except Exception as exc:
        return [], [_issue("table_detection_failed", f"Native table detection failed: {type(exc).__name__}.")]
    for table_index, table in enumerate(found):
        try:
            extracted = table.extract() or []
            rows = [[cell if isinstance(cell, str) else (str(cell) if cell is not None else None) for cell in (row or [])] for row in extracted]
            raw_cells = [cell for cell in (getattr(table, "cells", None) or []) if cell and len(cell) >= 4]
            xs = sorted({round(float(cell[0]), 2) for cell in raw_cells} | {round(float(cell[2]), 2) for cell in raw_cells})
            ys = sorted({round(float(cell[1]), 2) for cell in raw_cells} | {round(float(cell[3]), 2) for cell in raw_cells})
            cells_out = []
            for bbox in raw_cells:
                x0, top, x1, bottom = map(float, bbox[:4])
                c0 = min(range(len(xs)), key=lambda i: abs(xs[i] - x0)) if xs else 0
                c1 = min(range(len(xs)), key=lambda i: abs(xs[i] - x1)) if xs else c0 + 1
                r0 = min(range(len(ys)), key=lambda i: abs(ys[i] - top)) if ys else 0
                r1 = min(range(len(ys)), key=lambda i: abs(ys[i] - bottom)) if ys else r0 + 1
                row_idx, col_idx = max(0, r0), max(0, c0)
                value = rows[row_idx][col_idx] if row_idx < len(rows) and col_idx < len(rows[row_idx]) else None
                cells_out.append({
                    "row": row_idx,
                    "col": col_idx,
                    "rowspan": max(1, r1 - r0),
                    "colspan": max(1, c1 - c0),
                    "text": value,
                    "bbox": _bbox(x0, top, x1, bottom),
                })
            bbox = getattr(table, "bbox", None)
            if not bbox:
                bbox = (
                    min((cell[0] for cell in raw_cells), default=0),
                    min((cell[1] for cell in raw_cells), default=0),
                    max((cell[2] for cell in raw_cells), default=0),
                    max((cell[3] for cell in raw_cells), default=0),
                )
            tables.append({
                "bbox": _bbox(*bbox),
                "rows": rows,
                "cells": sorted(cells_out, key=lambda c: (c["row"], c["col"], c["bbox"][0])),
                # pdfplumber returns geometry and text, but no calibrated
                # confidence score. Keep the field explicit without fabricating one.
                "confidence": None,
                "method": "pdfplumber",
                "table_index": table_index,
            })
        except Exception as exc:
            issues.append(_issue("table_extract_failed", f"A detected table could not be fully extracted: {type(exc).__name__}.", table_index=table_index))
    return tables, issues


def _fitz_lines(page: Any) -> list[dict[str, Any]]:
    output = []
    index = 0
    try:
        blocks = page.get_text("dict").get("blocks", [])
        for block in blocks:
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                spans = []
                raw_direction = line.get("dir")
                direction = None
                upright = None
                if isinstance(raw_direction, (list, tuple)) and len(raw_direction) >= 2:
                    direction = [round(_safe_float(raw_direction[0]), 6), round(_safe_float(raw_direction[1]), 6)]
                    upright = abs(direction[1]) <= 0.01 and direction[0] >= 0.99
                for span in line.get("spans", []):
                    text = str(span.get("text") or "")
                    if not text:
                        continue
                    x0, y0, x1, y1 = span.get("bbox", (0, 0, 0, 0))
                    spans.append({
                        "text": text,
                        "bbox": _bbox(x0, y0, x1, y1),
                        "font": str(span.get("font") or ""),
                        "size": round(_safe_float(span.get("size")), 2),
                        "script": None,
                        "upright": upright,
                        "direction": direction,
                    })
                if not spans:
                    continue
                output.append({
                    "text": "".join(s["text"] for s in spans),
                    "bbox": _bbox(*line.get("bbox", (0, 0, 0, 0))),
                    "spans": spans,
                    "font_size": round(_median([s["size"] for s in spans], 0.0), 2),
                    "source_index": index,
                    "upright": upright,
                    "direction": direction,
                    "_order": (line.get("bbox", (0, 0, 0, 0))[1], line.get("bbox", (0, 0, 0, 0))[0]),
                })
                index += 1
    except Exception:
        return output
    output.sort(key=lambda line: (*line["_order"], line["source_index"]))
    for line in output:
        line.pop("_order", None)
    return output


def _render_page_image(path: str, page_number: int, password: Any, tools: Optional[Mapping[str, Any]], work_dir: str, deadline: Any, page_obj: Any = None) -> tuple[Optional[str], Optional[dict[str, Any]]]:
    """Render a page to PNG using already installed local renderers."""
    target = os.path.join(work_dir, f"page_{page_number:04d}.png")
    # pdfplumber's pdfium adapter is preferred because it uses the open handle.
    if page_obj is not None and hasattr(page_obj, "to_image"):
        try:
            page_obj.to_image(resolution=300).save(target, format="PNG")
            return target, None
        except Exception:
            pass
    fitz = _detect_fitz()
    if fitz is not None:
        try:
            doc = fitz.open(path)
            if doc.is_encrypted and password:
                if not doc.authenticate(str(password)):
                    doc.close()
                    return None, _issue("encrypted_pdf", "PDF requires a valid password.")
            page = doc.load_page(page_number - 1)
            pix = page.get_pixmap(matrix=fitz.Matrix(300 / 72, 300 / 72), alpha=False)
            pix.save(target)
            doc.close()
            return target, None
        except Exception:
            pass
    pdftoppm = _command(_get_tool(tools, "pdftoppm"))
    if pdftoppm:
        prefix = os.path.join(work_dir, f"page_{page_number:04d}_render")
        command = pdftoppm + ["-f", str(page_number), "-l", str(page_number), "-singlefile", "-png", "-r", "300"]
        if password:
            command += ["-upw", str(password)]
        command += [path, prefix]
        try:
            subprocess.run(command, capture_output=True, timeout=_remaining(deadline), check=True)
            rendered = prefix + ".png"
            if os.path.exists(rendered):
                return rendered, None
        except subprocess.TimeoutExpired:
            return None, _issue("renderer_timeout", "PDF rendering exceeded the available time.")
        except Exception:
            pass
    return None, _issue("renderer_unavailable", "No available local PDF renderer could render this page.")


def _preprocess_image(source: str, destination: str, page_width: float, page_height: float) -> tuple[int, int]:
    from PIL import Image, ImageOps  # type: ignore

    with Image.open(source) as opened:
        image = ImageOps.autocontrast(opened.convert("L"))
        # Renderers are requested at 300 dpi. If a renderer ignored that
        # request, enlarge to a readable working size and disclose uncertainty.
        min_width = max(1200, int(max(1.0, page_width) * 240 / 72))
        if image.width < min_width:
            scale = min(2.5, min_width / max(1, image.width))
            image = image.resize((int(image.width * scale), int(image.height * scale)))
        image.save(destination, format="PNG")
        return image.size


def _split_ocr_words(words: Sequence[Mapping[str, Any]]) -> list[list[Mapping[str, Any]]]:
    """Split a Tesseract line at broad geometric gutters before layout use."""
    ordered = sorted(words, key=lambda word: (word["bbox"][0], word["bbox"][1]))
    if len(ordered) < 2:
        return [ordered] if ordered else []
    heights = [max(0.0, word["bbox"][3] - word["bbox"][1]) for word in ordered]
    typical_height = _median(heights, 8.0)
    gaps = [max(0.0, right["bbox"][0] - left["bbox"][2]) for left, right in zip(ordered, ordered[1:])]
    typical_word_gap = _median([gap for gap in gaps if 0.1 < gap < typical_height * 1.25], 0.0)
    split_gap = max(18.0, typical_height * 2.5, typical_word_gap * 4.0)
    segments: list[list[Mapping[str, Any]]] = [[]]
    for word in ordered:
        if segments[-1] and word["bbox"][0] - segments[-1][-1]["bbox"][2] > split_gap:
            segments.append([])
        segments[-1].append(word)
    return [segment for segment in segments if segment]


def _ocr_page(path: str, page_number: int, page_width: float, page_height: float, password: Any, tools: Optional[Mapping[str, Any]], work_dir: str, deadline: Any, page_obj: Any = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]], Optional[float]]:
    tesseract = _command(_get_tool(tools, "tesseract"))
    if not tesseract:
        return [], [_issue("ocr_unavailable", "Readable text is sparse, but no local Tesseract executable was supplied.")], None
    rendered, render_issue = _render_page_image(path, page_number, password, tools, work_dir, deadline, page_obj)
    if not rendered:
        return [], [render_issue or _issue("renderer_unavailable", "Page rendering failed; OCR was not run.")], None
    prepared = os.path.join(work_dir, f"page_{page_number:04d}_ocr.png")
    try:
        from PIL import Image  # type: ignore  # noqa: F401

        image_size = _preprocess_image(rendered, prepared, page_width, page_height)
    except Exception as exc:
        return [], [_issue("ocr_preprocess_failed", f"OCR image preparation failed: {type(exc).__name__}.")], None
    try:
        command = tesseract + [prepared, "stdout", "--psm", "6", "tsv"]
        completed = subprocess.run(command, capture_output=True, text=True, timeout=_remaining(deadline), check=True, encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        return [], [_issue("ocr_timeout", "Tesseract exceeded the available time.")], None
    except Exception as exc:
        return [], [_issue("ocr_failed", f"Tesseract could not process this page: {type(exc).__name__}.")], None

    # Page coordinates are mapped from the processed image dimensions. The
    # image is only enlarged proportionally, so this remains a point mapping.
    sx = page_width / max(1, image_size[0])
    sy = page_height / max(1, image_size[1])
    lines: dict[tuple[int, int, int], list[dict[str, Any]]] = {}
    confidences = []
    issues = []
    for raw in completed.stdout.splitlines()[1:]:
        parts = raw.split("\t", 11)
        if len(parts) < 12 or parts[0] != "5":
            continue
        word = parts[11].strip()
        if not word:
            continue
        conf = _safe_float(parts[10], -1.0)
        if conf >= 0:
            confidences.append(conf / 100.0)
        try:
            left, top, width, height = map(float, parts[6:10])
            block, par, line_num = map(int, parts[2:5])
        except (ValueError, TypeError):
            continue
        box = _bbox(left * sx, top * sy, (left + width) * sx, (top + height) * sy)
        lines.setdefault((block, par, line_num), []).append({"text": word, "bbox": box, "confidence": conf / 100 if conf >= 0 else None})
    output = []
    source_index = 0
    for _, row_words in sorted(lines.items()):
        for words in _split_ocr_words(row_words):
            text = " ".join(w["text"] for w in words)
            if not text:
                continue
            box = _bbox(min(w["bbox"][0] for w in words), min(w["bbox"][1] for w in words), max(w["bbox"][2] for w in words), max(w["bbox"][3] for w in words))
            line_confidences = [w["confidence"] for w in words if w["confidence"] is not None]
            line_confidence = _median(line_confidences, 0.0) if line_confidences else None
            output.append({
                "text": text,
                "bbox": box,
                "spans": [{"text": w["text"], "bbox": w["bbox"], "font": "OCR", "size": None, "script": None, "confidence": w["confidence"], "upright": None, "direction": None} for w in words],
                "font_size": None,
                "source_index": source_index,
                "upright": None,
                "direction": None,
                "confidence": line_confidence,
                "_mean_confidence": line_confidence,
                "words": [{"text": w["text"], "bbox": w["bbox"], "confidence": w["confidence"]} for w in words],
            })
            source_index += 1
    if not output:
        issues.append(_issue("ocr_no_text", "Tesseract returned no readable words for this page."))
    low_conf = _median(confidences, 0.0) if confidences else None
    if low_conf is not None and low_conf < 0.55:
        issues.append(_issue("low_ocr_confidence", "OCR confidence is low; recognized text may contain errors.", confidence=round(low_conf, 3)))
    # Small source images can remain unreadable even after upsampling. Report
    # the source image's effective dpi where available.
    source_dpi = None
    if page_obj is not None:
        try:
            dpis = []
            for image in page_obj.images or []:
                width = _safe_float(image.get("width"))
                x0, x1 = _safe_float(image.get("x0")), _safe_float(image.get("x1"))
                if width > 0 and x1 > x0:
                    dpis.append(width * 72 / (x1 - x0))
            source_dpi = min(dpis) if dpis else None
        except Exception:
            pass
    if source_dpi is not None and source_dpi < 150:
        issues.append(_issue("low_source_resolution", "The source page image has low effective resolution; OCR may be unreliable.", effective_dpi=round(source_dpi, 1)))
    return output, issues, low_conf


def _overlaps(a: Sequence[float], b: Sequence[float]) -> float:
    x0, y0, x1, y1 = a
    u0, v0, u1, v1 = b
    area_a = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    area_b = max(0.0, u1 - u0) * max(0.0, v1 - v0)
    intersection = max(0.0, min(x1, u1) - max(x0, u0)) * max(0.0, min(y1, v1) - max(y0, v0))
    return intersection / max(1e-6, min(area_a, area_b))


def _merge_native_ocr(native: list[dict[str, Any]], ocr: list[dict[str, Any]]) -> list[dict[str, Any]]:
    kept_ocr = []
    for ocr_line in ocr:
        if any(_overlaps(ocr_line["bbox"], line["bbox"]) > 0.52 for line in native):
            continue
        copied = dict(ocr_line)
        copied["source"] = "ocr"
        kept_ocr.append(copied)
    merged = list(native) + kept_ocr
    merged.sort(key=lambda line: (line["bbox"][1], line["bbox"][0], line.get("source_index", 0)))
    return merged


def _page_base(page_number: int, width: float, height: float) -> dict[str, Any]:
    return {
        "page": page_number,
        "width": round(width, 3),
        "height": round(height, 3),
        "lines": [],
        "tables": [],
        "images": [],
        "raw_text": "",
        "raw_native_text": "",
        "native_text_count": 0,
        "ocr_used": False,
        "issues": [],
        "printed_page": None,
    }


def _extract_pdfplumber(path: str, password: Any, tools: Optional[Mapping[str, Any]], work_dir: Any, deadline: Any) -> dict[str, Any]:
    pdfplumber = _detect_pdfplumber()
    if pdfplumber is None:
        raise RuntimeError("pdfplumber is unavailable")
    global_issues: list[dict[str, Any]] = []
    pages: list[dict[str, Any]] = []
    metadata: dict[str, Any] = {}
    temp, owned = _make_workdir(work_dir)
    try:
        try:
            pdf = pdfplumber.open(path, password=password)
        except Exception as exc:
            name = type(exc).__name__.lower()
            message = str(exc).lower()
            encrypted = any(marker in name + " " + message for marker in ("password", "encrypt", "decrypt")) or _probe_encrypted(path, password)
            issue = _issue("encrypted_pdf" if encrypted else "pdf_open_failed", "PDF requires a valid password." if encrypted else f"PDF could not be opened: {type(exc).__name__}.")
            return {"pages": [], "encrypted": encrypted, "backend": "pdfplumber", "issues": [issue], "metadata": metadata}
        with pdf:
            metadata = dict(getattr(pdf, "metadata", None) or {})
            encrypted = _file_is_encrypted(path) or bool(getattr(getattr(pdf, "stream", None), "is_encrypted", False))
            page_total = len(pdf.pages)
            metadata["Pages"] = page_total
            metadata["page_count"] = page_total
            for index, page in enumerate(pdf.pages, start=1):
                if _deadline_expired(deadline):
                    global_issues.append(_issue("deadline_exceeded", "Page extraction stopped when the available time expired.", first_unprocessed_page=index))
                    break
                width, height = _safe_float(page.width), _safe_float(page.height)
                record = _page_base(index, width, height)
                try:
                    chars = list(page.chars or [])
                    lines = _build_lines_from_chars(chars)
                    tables, table_issues = _extract_tables_pdfplumber(page)
                    images = _image_records_pdfplumber(page)
                    record["lines"] = lines
                    record["tables"] = tables
                    record["images"] = images
                    record["issues"].extend(table_issues)
                    native_text = "\n".join(line["text"] for line in lines).strip()
                    record["raw_text"] = native_text
                    readable_count = sum(
                        sum(1 for glyph in text if not glyph.isspace())
                        for char in chars
                        for text in [str(char.get("text") or "")]
                        if text and any(not glyph.isspace() for glyph in text)
                    )
                    record["raw_native_text"] = native_text
                    record["native_text_count"] = readable_count
                    raster_sparse = _has_large_image_without_text_coverage(
                        width,
                        height,
                        images,
                        [_char_box(char) for char in chars if str(char.get("text") or "").strip()],
                    )
                    if raster_sparse:
                        record["issues"].append(_issue("raster_structure_unresolved", "A substantial raster region has little native text coverage; OCR may recover text, but image-based table or grid structure remains unresolved."))
                    if any(char.get("upright") is False for char in chars):
                        record["issues"].append(_issue("rotated_text_unresolved", "Non-upright native text was preserved, but its reading order may be unreliable."))
                    unreadable_glyphs = sum(str(char.get("text") or "").count("\ufffd") + str(char.get("text") or "").count("\x00") for char in chars)
                    if unreadable_glyphs:
                        record["issues"].append(_issue("unreadable_glyphs", "Some native glyphs are replacement or null characters; their count is preserved but their text is unreadable.", count=unreadable_glyphs))
                    if readable_count < 20 or len(native_text) < 24 or raster_sparse:
                        ocr_lines, ocr_issues, confidence = _ocr_page(path, index, width, height, password, tools, temp, deadline, page)
                        record["issues"].extend(ocr_issues)
                        if ocr_lines:
                            record["lines"] = _merge_native_ocr(lines, ocr_lines)
                            record["ocr_used"] = True
                            record["raw_text"] = "\n".join(line["text"] for line in record["lines"]).strip()
                            if native_text:
                                record["issues"].append(_issue("mixed_text_ocr", "OCR supplemented sparse native text; the native text layer was retained."))
                            if confidence is not None:
                                record["ocr_confidence"] = round(confidence, 3)
                    pages.append(record)
                except Exception as exc:
                    record["issues"].append(_issue("page_extract_failed", f"Page extraction was incomplete: {type(exc).__name__}."))
                    pages.append(record)
        return {"pages": pages, "encrypted": encrypted, "backend": "pdfplumber", "issues": global_issues, "metadata": metadata}
    finally:
        _cleanup_workdir(temp, owned)


def _extract_poppler(path: str, password: Any, tools: Optional[Mapping[str, Any]], work_dir: Any, deadline: Any) -> dict[str, Any]:
    """Extract page-level word boxes using Poppler's bbox-layout XML output."""
    pdftotext = _command(_get_tool(tools, "pdftotext"))
    if not pdftotext:
        return {"pages": [], "encrypted": _probe_encrypted(path, password), "backend": "unavailable", "issues": [_issue("poppler_unavailable", "No PDF library or local pdftotext executable is available.")], "metadata": {}}
    # Bound total work even when the caller did not provide a deadline. Page
    # selectors keep each Poppler extraction local and independently salvageable.
    effective_deadline = deadline if deadline is not None else time.monotonic() + 120.0
    info, info_issue = _run_pdfinfo(path, password, tools, effective_deadline)
    if info is None:
        return {
            "pages": [],
            "encrypted": _probe_encrypted(path, password),
            "backend": "poppler",
            "issues": [info_issue or _issue("pdfinfo_failed", "Page count is unavailable; Poppler extraction was not started.")],
            "metadata": {},
        }
    if info.get("encrypted"):
        return {"pages": [], "encrypted": True, "backend": "poppler", "issues": [info_issue or _issue("encrypted_pdf", "PDF requires a valid password.")], "metadata": info.get("metadata", {})}
    metadata = dict(info.get("metadata", {}))
    page_count = int(metadata.get("Pages", 0) or 0)
    metadata["page_count"] = page_count
    if page_count <= 0:
        return {"pages": [], "encrypted": False, "backend": "poppler", "issues": [_issue("page_count_unavailable", "Poppler did not report a usable page count.")], "metadata": metadata}

    pages: list[dict[str, Any]] = []
    global_issues: list[dict[str, Any]] = []
    temp, owned = _make_workdir(work_dir)
    try:
        for page_number in range(1, page_count + 1):
            if _remaining(effective_deadline, 30.0) <= 0.051:
                global_issues.append(_issue("deadline_exceeded", "Page extraction stopped when the available time expired.", first_unprocessed_page=page_number))
                break
            command = list(pdftotext) + ["-bbox-layout", "-f", str(page_number), "-l", str(page_number)]
            if password:
                command.extend(["-upw", str(password)])
            command.extend([path, "-"])
            try:
                result = subprocess.run(command, capture_output=True, text=True, timeout=_remaining(effective_deadline, 30.0), check=True, encoding="utf-8", errors="replace")
                record, words_for_raw = _parse_poppler_page(result.stdout, page_number)
            except subprocess.TimeoutExpired:
                global_issues.append(_issue("poppler_page_timeout", "Poppler timed out while extracting a page; later pages were not attempted.", page=page_number))
                break
            except subprocess.CalledProcessError as exc:
                combined = " ".join((exc.stderr or "", exc.stdout or "")).lower()
                if "password" in combined or "encrypt" in combined or _probe_encrypted(path, password):
                    return {"pages": [], "encrypted": True, "backend": "poppler", "issues": [_issue("encrypted_pdf", "PDF requires a valid password.")], "metadata": metadata}
                record = _page_base(page_number, 0.0, 0.0)
                record["issues"].append(_issue("poppler_page_failed", "Poppler could not extract this page.", detail=type(exc).__name__))
                words_for_raw = []
            except Exception as exc:
                record = _page_base(page_number, 0.0, 0.0)
                record["issues"].append(_issue("poppler_page_failed", f"Page XML could not be parsed: {type(exc).__name__}."))
                words_for_raw = []

            record["issues"].append(_issue("table_detection_unavailable", "Poppler bbox output does not identify table cell structure; image-based tables remain unclassified."))
            record["issues"].append(_issue("image_geometry_unavailable", "Poppler bbox output does not expose placed-image bounds."))
            record["issues"].append(_issue("text_orientation_unavailable", "Poppler bbox-layout output does not report text orientation, so rotated text could not be classified."))
            if len(record["raw_text"]) < 24:
                ocr_lines, ocr_issues, confidence = _ocr_page(path, page_number, record["width"], record["height"], password, tools, temp, deadline)
                record["issues"].extend(ocr_issues)
                if ocr_lines:
                    native = record["lines"]
                    record["lines"] = _merge_native_ocr(native, ocr_lines)
                    record["raw_text"] = "\n".join(words_for_raw).strip()
                    ocr_only = [line["text"] for line in record["lines"] if line.get("source") == "ocr"]
                    if ocr_only:
                        record["raw_text"] = "\n".join([record["raw_text"], *ocr_only]).strip()
                    record["ocr_used"] = True
                    if native:
                        record["issues"].append(_issue("mixed_text_ocr", "OCR supplemented sparse native text; the native text layer was retained."))
                    if confidence is not None:
                        record["ocr_confidence"] = round(confidence, 3)
            pages.append(record)
    finally:
        _cleanup_workdir(temp, owned)
    return {"pages": pages, "encrypted": False, "backend": "poppler", "issues": global_issues, "metadata": metadata}


def _extract_fitz(path: str, password: Any, tools: Optional[Mapping[str, Any]], work_dir: Any, deadline: Any) -> dict[str, Any]:
    fitz = _detect_fitz()
    if fitz is None:
        raise RuntimeError("No supported PDF library is available (install neither performed nor attempted).")
    pages: list[dict[str, Any]] = []
    metadata: dict[str, Any] = {}
    temp, owned = _make_workdir(work_dir)
    try:
        try:
            doc = fitz.open(path)
        except Exception as exc:
            return {"pages": [], "encrypted": False, "backend": "fitz", "issues": [_issue("pdf_open_failed", f"PDF could not be opened: {type(exc).__name__}.")], "metadata": {}}
        encrypted = bool(getattr(doc, "is_encrypted", False))
        if encrypted and (not password or not doc.authenticate(str(password))):
            doc.close()
            return {"pages": [], "encrypted": True, "backend": "fitz", "issues": [_issue("encrypted_pdf", "PDF requires a valid password.")], "metadata": {}}
        metadata = dict(getattr(doc, "metadata", None) or {})
        metadata["Pages"] = doc.page_count
        metadata["page_count"] = doc.page_count
        global_issues: list[dict[str, Any]] = []
        for index in range(doc.page_count):
            if _deadline_expired(deadline):
                global_issues.append(_issue("deadline_exceeded", "Page extraction stopped when the available time expired.", first_unprocessed_page=index + 1))
                break
            page = doc.load_page(index)
            width, height = float(page.rect.width), float(page.rect.height)
            record = _page_base(index + 1, width, height)
            try:
                lines = _fitz_lines(page)
                record["lines"] = lines
                record["raw_text"] = "\n".join(line["text"] for line in lines).strip()
                record["raw_native_text"] = record["raw_text"]
                record["native_text_count"] = sum(1 for char in record["raw_native_text"] if not char.isspace())
                if any(line.get("upright") is False for line in lines):
                    record["issues"].append(_issue("rotated_text_unresolved", "Non-upright native text was preserved, but its reading order may be unreliable."))
                record["issues"].append(_issue("table_detection_unavailable", "The active PDF backend does not provide native table geometry."))
                try:
                    for image in page.get_image_info(xrefs=True):
                        x0, y0, x1, y1 = image.get("bbox", (0, 0, 0, 0))
                        record["images"].append({"bbox": _bbox(x0, y0, x1, y1), "pixel_width": image.get("width"), "pixel_height": image.get("height")})
                except Exception:
                    pass
                raster_sparse = _has_large_image_without_text_coverage(
                    width,
                    height,
                    record["images"],
                    [span["bbox"] for line in lines for span in line.get("spans", [])],
                )
                if raster_sparse:
                    record["issues"].append(_issue("raster_structure_unresolved", "A substantial raster region has little native text coverage; OCR may recover text, but image-based table or grid structure remains unresolved."))
                if len(record["raw_text"]) < 24 or raster_sparse:
                    # The fitz page object cannot be used by pdfplumber renderer;
                    # direct rendering fallback is handled in _render_page_image.
                    ocr_lines, ocr_issues, confidence = _ocr_page(path, index + 1, width, height, password, tools, temp, deadline)
                    record["issues"].extend(ocr_issues)
                    if ocr_lines:
                        record["lines"] = _merge_native_ocr(lines, ocr_lines)
                        record["raw_text"] = "\n".join(line["text"] for line in record["lines"]).strip()
                        record["ocr_used"] = True
                        if record["lines"] and lines:
                            record["issues"].append(_issue("mixed_text_ocr", "OCR supplemented sparse native text; the native text layer was retained."))
                        if confidence is not None:
                            record["ocr_confidence"] = round(confidence, 3)
                pages.append(record)
            except Exception as exc:
                record["issues"].append(_issue("page_extract_failed", f"Page extraction was incomplete: {type(exc).__name__}."))
                pages.append(record)
        doc.close()
        return {"pages": pages, "encrypted": encrypted, "backend": "fitz", "issues": global_issues, "metadata": metadata}
    finally:
        _cleanup_workdir(temp, owned)


def extract_document(path: Any, password: Any = None, tools: Optional[Mapping[str, Any]] = None, work_dir: Any = None, deadline: Any = None) -> dict[str, Any]:
    """Extract native text, table/image geometry, and optional local OCR.

    Output coordinates are PDF points measured from the top left. Each page is
    salvaged independently so a damaged object does not discard later pages.
    """
    source = os.fspath(path)
    if not os.path.isfile(source):
        return {"pages": [], "encrypted": False, "backend": "unavailable", "issues": [_issue("file_not_found", "The PDF file does not exist.")], "metadata": {}}
    if _detect_pdfplumber() is not None:
        try:
            result = _extract_pdfplumber(source, password, tools, work_dir, deadline)
            if result.get("encrypted") or not result.get("issues") or result["issues"][0].get("code") != "pdf_open_failed" or _detect_fitz() is None:
                if result.get("issues") and result["issues"][0].get("code") == "pdf_open_failed" and _detect_fitz() is None:
                    return _extract_poppler(source, password, tools, work_dir, deadline)
                return result
        except Exception as exc:
            # Fall back only if the optional secondary adapter is installed.
            fitz = _detect_fitz()
            if fitz is None:
                return _extract_poppler(source, password, tools, work_dir, deadline)
    if _detect_fitz() is not None:
        try:
            return _extract_fitz(source, password, tools, work_dir, deadline)
        except Exception as exc:
            return {"pages": [], "encrypted": False, "backend": "unavailable", "issues": [_issue("pdf_backend_unavailable", f"No usable PDF backend is available: {type(exc).__name__}.")], "metadata": {}}
    return _extract_poppler(source, password, tools, work_dir, deadline)


def _render_crop_poppler(source: str, page_number: int, requested_bbox: Sequence[float], target: str, password: Any, tools: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    pdftoppm = _command(_get_tool(tools, "pdftoppm"))
    if not pdftoppm:
        return {"ok": False, "issues": [_issue("renderer_unavailable", "No local PDF renderer could render this crop.")]}
    temp, owned = _make_workdir(None)
    try:
        prefix = os.path.join(temp, "crop_page")
        command = list(pdftoppm) + ["-f", str(page_number), "-l", str(page_number), "-singlefile", "-png", "-r", "200"]
        if password:
            command.extend(["-upw", str(password)])
        command.extend([source, prefix])
        try:
            subprocess.run(command, capture_output=True, timeout=30.0, check=True)
        except subprocess.CalledProcessError as exc:
            raw_stderr = exc.stderr or b""
            combined = (raw_stderr.decode("utf-8", "replace") if isinstance(raw_stderr, bytes) else str(raw_stderr)).lower()
            if "password" in combined or "encrypt" in combined or _probe_encrypted(source, password):
                return {"ok": False, "issues": [_issue("encrypted_pdf", "PDF requires a valid password.")]}
            return {"ok": False, "issues": [_issue("crop_render_failed", "Poppler could not render the requested page.")]}
        except subprocess.TimeoutExpired:
            return {"ok": False, "issues": [_issue("renderer_timeout", "Page rendering exceeded the available time.")]}
        rendered = prefix + ".png"
        if not os.path.isfile(rendered):
            return {"ok": False, "issues": [_issue("crop_render_failed", "Poppler produced no page image.")]}
        from PIL import Image  # type: ignore

        with Image.open(rendered) as image:
            image.load()
            info, _ = _run_pdfinfo(source, password, tools, None, page=page_number)
            sizes = info.get("page_sizes", {}) if info else {}
            page_size = sizes.get(page_number) or sizes.get(1)
            if page_size:
                page_width, page_height = page_size
            else:
                # pdftoppm renders at 200 dpi, so dimensions can be recovered
                # from pixels when pdfinfo is not available.
                page_width = image.width * 72.0 / 200.0
                page_height = image.height * 72.0 / 200.0
            x0, top, x1, bottom = map(float, requested_bbox)
            clipped = (max(0.0, x0), max(0.0, top), min(page_width, x1), min(page_height, bottom))
            if clipped[2] <= clipped[0] or clipped[3] <= clipped[1]:
                return {"ok": False, "issues": [_issue("crop_out_of_bounds", "Crop does not intersect the requested page.")]}
            sx, sy = image.width / page_width, image.height / page_height
            pixel_box = (
                max(0, int(math.floor(clipped[0] * sx))),
                max(0, int(math.floor(clipped[1] * sy))),
                min(image.width, int(math.ceil(clipped[2] * sx))),
                min(image.height, int(math.ceil(clipped[3] * sy))),
            )
            image.crop(pixel_box).save(target, format="PNG")
        return {"ok": True, "path": target, "page": page_number, "bbox": _bbox(*clipped), "backend": "pdftoppm", "issues": []}
    finally:
        _cleanup_workdir(temp, owned)


def render_crop(path: Any, page: int, bbox: Sequence[float], destination: Any, password: Any = None, tools: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    """Render a PDF crop in top-left point coordinates to the destination PNG."""
    source = os.fspath(path)
    target = os.fspath(destination)
    try:
        if len(bbox) != 4:
            raise ValueError("bbox must have four point coordinates")
        x0, top, x1, bottom = map(float, bbox)
        if not all(math.isfinite(v) for v in (x0, top, x1, bottom)) or x1 <= x0 or bottom <= top:
            raise ValueError("bbox must be a finite positive-area rectangle")
        if int(page) < 1:
            raise ValueError("page numbers are one-based")
        os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
        pdfplumber = _detect_pdfplumber()
        if pdfplumber is not None:
            try:
                with pdfplumber.open(source, password=password) as pdf:
                    if int(page) > len(pdf.pages):
                        return {"ok": False, "issues": [_issue("page_out_of_range", "Requested page does not exist.")]}
                    page_obj = pdf.pages[int(page) - 1]
                    bounds = (0.0, 0.0, float(page_obj.width), float(page_obj.height))
                    clipped = (max(0.0, x0), max(0.0, top), min(bounds[2], x1), min(bounds[3], bottom))
                    if clipped[2] <= clipped[0] or clipped[3] <= clipped[1]:
                        return {"ok": False, "issues": [_issue("crop_out_of_bounds", "Crop does not intersect the requested page.")]}
                    page_obj.crop(clipped).to_image(resolution=200).save(target, format="PNG")
                    return {"ok": True, "path": target, "page": int(page), "bbox": _bbox(*clipped), "backend": "pdfplumber", "issues": []}
            except Exception as exc:
                name = type(exc).__name__.lower()
                msg = "PDF requires a valid password." if any(t in name for t in ("password", "encrypt")) else f"Crop rendering failed: {type(exc).__name__}."
                code = "encrypted_pdf" if "password" in msg.lower() else "crop_render_failed"
                # Continue to fitz only for a renderer/backend failure, not for
                # a password error which may expose a different adapter message.
                if code == "encrypted_pdf":
                    return {"ok": False, "issues": [_issue(code, msg)]}
                if _probe_encrypted(source, password):
                    return {"ok": False, "issues": [_issue("encrypted_pdf", "PDF requires a valid password.")]}
        fitz = _detect_fitz()
        if fitz is None:
            return _render_crop_poppler(source, int(page), (x0, top, x1, bottom), target, password, tools)
        doc = fitz.open(source)
        if doc.is_encrypted and (not password or not doc.authenticate(str(password))):
            doc.close()
            return {"ok": False, "issues": [_issue("encrypted_pdf", "PDF requires a valid password.")]}
        if int(page) > doc.page_count:
            doc.close()
            return {"ok": False, "issues": [_issue("page_out_of_range", "Requested page does not exist.")]}
        page_obj = doc.load_page(int(page) - 1)
        clipped = (max(0.0, x0), max(0.0, top), min(float(page_obj.rect.width), x1), min(float(page_obj.rect.height), bottom))
        if clipped[2] <= clipped[0] or clipped[3] <= clipped[1]:
            doc.close()
            return {"ok": False, "issues": [_issue("crop_out_of_bounds", "Crop does not intersect the requested page.")]}
        pix = page_obj.get_pixmap(matrix=fitz.Matrix(200 / 72, 200 / 72), clip=fitz.Rect(*clipped), alpha=False)
        pix.save(target)
        doc.close()
        return {"ok": True, "path": target, "page": int(page), "bbox": _bbox(*clipped), "backend": "fitz", "issues": []}
    except Exception as exc:
        return {"ok": False, "issues": [_issue("crop_render_failed", f"Crop rendering failed: {type(exc).__name__}.")]}

