"""Deterministic, geometry-based reading order for PDF text lines.

The module deliberately works on already extracted line records. It does not
attempt OCR, paragraph reconstruction across pages, or document semantics.
Coordinates are PDF points with a top-left origin.
"""

from __future__ import annotations

import math
import re
import statistics
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


Box = Tuple[float, float, float, float]


def _box(line: Dict[str, Any]) -> Box:
    raw = line.get("bbox", (0, 0, 0, 0))
    try:
        if len(raw) >= 4:
            vals = tuple(float(raw[i]) for i in range(4))
            if all(math.isfinite(v) for v in vals):
                x0, y0, x1, y1 = vals
                return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
    except (TypeError, ValueError, OverflowError):
        pass
    return (0.0, 0.0, 0.0, 0.0)


def _text(line: Dict[str, Any]) -> str:
    return str(line.get("text", ""))


def _font_size(line: Dict[str, Any]) -> Optional[float]:
    candidates = [line.get("font_size")]
    spans = line.get("spans")
    if isinstance(spans, list):
        candidates.extend(s.get("size") for s in spans if isinstance(s, dict))
    for value in candidates:
        try:
            number = float(value)
            if math.isfinite(number) and number > 0:
                return number
        except (TypeError, ValueError, OverflowError):
            continue
    return None


def _median_font(lines: Sequence[Dict[str, Any]]) -> Optional[float]:
    sizes = [s for s in (_font_size(line) for line in lines) if s is not None]
    return statistics.median(sizes) if sizes else None


def _probable_full_page_line(line: Dict[str, Any], page_width: float,
                             body_size: Optional[float]) -> bool:
    x0, _, x1, _ = _box(line)
    width = max(0.0, x1 - x0)
    center = (x0 + x1) / 2.0
    centered = abs(center - page_width / 2.0) <= page_width * 0.08
    size = _font_size(line)
    return width >= page_width * 0.70 or (
        centered and width >= page_width * 0.32 and
        (body_size is None or size is None or size >= body_size * 1.12)
    )


def _candidate_gutters(lines: Sequence[Dict[str, Any]], page_width: float,
                       page_height: float) -> List[Dict[str, Any]]:
    """Find wide empty x intervals that repeatedly separate line populations."""
    if page_width <= 0 or len(lines) < 8:
        return []
    body_size = _median_font(lines)
    core = [line for line in lines
            if _box(line)[2] - _box(line)[0] > 0 and
            not _probable_full_page_line(line, page_width, body_size)]
    if len(core) < 8:
        return []

    endpoints = sorted({max(0.0, min(page_width, v))
                        for line in core for v in (_box(line)[0], _box(line)[2])})
    minimum_gap = max(10.0, page_width * 0.018)
    maximum_gap = page_width * 0.32
    raw: List[Tuple[float, float, float]] = []
    for left, right in zip(endpoints, endpoints[1:]):
        gap = right - left
        if minimum_gap <= gap <= maximum_gap:
            raw.append(((left + right) / 2.0, left, right))
    if not raw:
        return []

    # Ragged line endings produce several nearby candidate gaps. Collapse them
    # into one gutter hypothesis before scoring support on either side.
    merge_distance = max(5.0, page_width * 0.025)
    clusters: List[List[Tuple[float, float, float]]] = []
    for candidate in raw:
        if clusters and candidate[0] - clusters[-1][-1][0] <= merge_distance:
            clusters[-1].append(candidate)
        else:
            clusters.append([candidate])

    y_bin_size = max(30.0, min(72.0, page_height * 0.08))
    scored: List[Dict[str, Any]] = []
    for cluster in clusters:
        x = statistics.median(c[0] for c in cluster)
        gap_left = min(c[1] for c in cluster)
        gap_right = max(c[2] for c in cluster)
        left_lines: List[Dict[str, Any]] = []
        right_lines: List[Dict[str, Any]] = []
        crossing = 0
        left_bins, right_bins = set(), set()
        for line in core:
            x0, y0, x1, y1 = _box(line)
            if x1 <= x + 1.0:
                left_lines.append(line)
                left_bins.add(int(((y0 + y1) / 2.0) / y_bin_size))
            elif x0 >= x - 1.0:
                right_lines.append(line)
                right_bins.add(int(((y0 + y1) / 2.0) / y_bin_size))
            else:
                crossing += 1
        n = len(core)
        support_floor = max(3, int(math.ceil(n * 0.12)))
        shared_rows = len(left_bins & right_bins)
        balance = min(len(left_lines), len(right_lines)) / max(1, n)
        if (len(left_lines) < support_floor or len(right_lines) < support_floor or
                balance < 0.12 or crossing / max(1, n) > 0.20 or shared_rows < 2):
            continue

        # Favor gutters with repeated simultaneous activity in both lanes,
        # balanced line support and a broad whitespace corridor.
        score = (len(left_lines) + len(right_lines) + 2.5 * shared_rows +
                 min(gap_right - gap_left, page_width * 0.12) / page_width * 10.0 -
                 crossing * 2.0)
        scored.append({
            "x": x,
            "gap": [gap_left, gap_right],
            "score": score,
            "support": {"left": len(left_lines), "right": len(right_lines),
                        "shared_y_bins": shared_rows, "crossing": crossing},
        })
    # Nearby cluster windows can still overlap; keep their strongest instance.
    scored.sort(key=lambda g: g["x"])
    deduped: List[Dict[str, Any]] = []
    for item in scored:
        if deduped and item["x"] - deduped[-1]["x"] < max(8.0, page_width * 0.035):
            if item["score"] > deduped[-1]["score"]:
                deduped[-1] = item
        else:
            deduped.append(item)
    return deduped


def _select_columns(gutters: Sequence[Dict[str, Any]], lines: Sequence[Dict[str, Any]],
                    page_width: float) -> List[Dict[str, Any]]:
    if not gutters:
        return []
    best_single = max(gutters, key=lambda g: g["score"])
    body_size = _median_font(lines)
    core = [line for line in lines
            if not _probable_full_page_line(line, page_width, body_size)]
    best_pair: Optional[Tuple[float, Dict[str, Any], Dict[str, Any]]] = None
    for i, first in enumerate(gutters):
        for second in gutters[i + 1:]:
            if second["x"] - first["x"] < page_width * 0.12:
                continue
            counts = [0, 0, 0]
            for line in core:
                center = (_box(line)[0] + _box(line)[2]) / 2.0
                counts[0 if center < first["x"] else 1 if center < second["x"] else 2] += 1
            floor = max(4, int(math.ceil(len(core) * 0.10)))
            if min(counts) < floor:
                continue
            score = first["score"] + second["score"] + min(counts) * 0.5
            if best_pair is None or score > best_pair[0]:
                best_pair = (score, first, second)
    if best_pair is None:
        return [best_single]

    # Three columns need independent support for all three zones. When that
    # condition holds, the extra lane has more evidence than either one split.
    return [best_pair[1], best_pair[2]]


_HEADING_RE = re.compile(
    r"^\s*(?:(?:\d+(?:\.\d+)*\.?\s+)|(?:[IVXLC]+[.)]?\s+))?"
    r"(?:abstract|introduction|background|methods?|materials? and methods|"
    r"results?|discussion|conclusion|supplementary|references|acknowledg(?:e)?ments?)\s*$",
    re.IGNORECASE,
)
_LABEL_RE = re.compile(r"^\s*(?:fig(?:ure)?|table)\s*[\dIVX]+\b", re.IGNORECASE)


def _is_centered_band_line(line: Dict[str, Any], page_width: float,
                           body_size: Optional[float], gutters: Sequence[Dict[str, Any]]) -> bool:
    x0, _, x1, _ = _box(line)
    center = (x0 + x1) / 2.0
    if abs(center - page_width / 2.0) > page_width * 0.065:
        return False
    # A heading at the start of the right column can be close to page center.
    # It is not a spanning separator unless its box actually occupies a gutter.
    if not any(g['gap'][0] <= x0 and x1 <= g['gap'][1] for g in gutters):
        return False
    text = _text(line).strip()
    if _HEADING_RE.match(text) or _LABEL_RE.match(text):
        return True
    size = _font_size(line)
    if body_size is not None and size is not None and size >= body_size * 1.18:
        return True
    # A narrow centered label wholly in the actual whitespace corridor is a
    # page-level separator even when its font metadata is unavailable.
    return any(g["gap"][0] <= center <= g["gap"][1]
               for g in gutters)


def analyze_layout(lines: Sequence[Dict[str, Any]], page_width: float,
                   page_height: float) -> Dict[str, Any]:
    """Annotate lines with deterministic column, band, and reading-order fields.

    `lines` is not mutated. Every input line appears exactly once in the
    returned `lines` list; original fields are retained.
    """
    page_width, page_height = float(page_width), float(page_height)
    if page_width <= 0 or page_height <= 0:
        raise ValueError("page_width and page_height must be positive")
    records: List[Dict[str, Any]] = []
    for input_index, source in enumerate(lines):
        record = dict(source)
        record.setdefault("source_index", input_index)
        record["_layout_index"] = input_index
        record["_layout_bbox"] = _box(source)
        records.append(record)

    hypotheses = _candidate_gutters(records, page_width, page_height)
    selected = _select_columns(hypotheses, records, page_width)
    n_columns = len(selected) + 1
    body_size = _median_font(records)
    separators: List[Dict[str, Any]] = []
    ordinary: List[Dict[str, Any]] = []
    for record in records:
        x0, _, x1, _ = record["_layout_bbox"]
        if n_columns > 1:
            crosses = any(x0 < gutter["x"] < x1 for gutter in selected)
            broad = _probable_full_page_line(record, page_width, body_size)
            centered = _is_centered_band_line(record, page_width, body_size, selected)
            if crosses or broad or centered:
                record["column"] = None
                separators.append(record)
                continue
        center = (x0 + x1) / 2.0
        column = sum(center >= gutter["x"] for gutter in selected)
        record["column"] = int(column)
        ordinary.append(record)

    # Nearby page-level lines (e.g. a title and its subtitle) form one vertical
    # boundary. Each ordinary region is then read by column, top to bottom.
    separator_sorted = sorted(
        separators,
        key=lambda line: (line["_layout_bbox"][1], line["_layout_bbox"][0],
                          line["_layout_index"]),
    )
    clusters: List[List[Dict[str, Any]]] = []
    for line in separator_sorted:
        y0, y1 = line["_layout_bbox"][1], line["_layout_bbox"][3]
        if clusters:
            prior_bottom = max(item["_layout_bbox"][3] for item in clusters[-1])
            prior_height = max(item["_layout_bbox"][3] - item["_layout_bbox"][1]
                               for item in clusters[-1])
            if y0 <= prior_bottom + max(12.0, prior_height * 1.4):
                clusters[-1].append(line)
                continue
        clusters.append([line])

    regions: List[List[Dict[str, Any]]] = [[] for _ in range(len(clusters) + 1)]
    for line in ordinary:
        center_y = (line["_layout_bbox"][1] + line["_layout_bbox"][3]) / 2.0
        # Region zero precedes the first separator cluster. Each cluster moves
        # subsequent body lines into the next region.
        region = sum(center_y > max(item["_layout_bbox"][3] for item in cluster)
                     for cluster in clusters)
        regions[region].append(line)

    ordered: List[Dict[str, Any]] = []
    for region_index, region in enumerate(regions):
        region.sort(key=lambda line: (
            line["column"], line["_layout_bbox"][1], line["_layout_bbox"][0],
            line["_layout_index"],
        ))
        for line in region:
            line["band"] = region_index * 2
            ordered.append(line)
        if region_index < len(clusters):
            for line in clusters[region_index]:
                line["band"] = region_index * 2 + 1
                ordered.append(line)

    # Use original input order as a stable tie breaker and strip private data.
    for index, line in enumerate(ordered):
        line["order"] = index
        line.pop("_layout_bbox", None)
        line.pop("_layout_index", None)

    gutters_out = [{
        "x": round(float(g["x"]), 3),
        "gap": [round(float(g["gap"][0]), 3), round(float(g["gap"][1]), 3)],
        "support": dict(g["support"]),
    } for g in selected]
    diagnostics = {
        "method": "repeated empty x-gutter support with y-bin co-occurrence",
        "candidate_gutters": len(hypotheses),
        "selected_gutter_support": [dict(g["support"]) for g in selected],
        "spanning_lines": sum(line["column"] is None for line in ordered),
        "invalid_bbox_count": sum(_box(source) == (0.0, 0.0, 0.0, 0.0)
                                  for source in lines),
    }
    return {"lines": ordered, "columns": n_columns,
            "gutters": gutters_out, "diagnostics": diagnostics}


def group_paragraphs(ordered_lines: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Group adjacent compatible lines without joining their text content.

    Newline characters are retained between line strings. A column change,
    band change, visible paragraph indent, font-size change, or large vertical
    gap always starts a new paragraph.
    """
    groups: List[Dict[str, Any]] = []
    current: List[Dict[str, Any]] = []

    def finish() -> None:
        if not current:
            return
        boxes = [_box(line) for line in current]
        groups.append({
            "text": "\n".join(_text(line) for line in current),
            "bbox": [min(b[0] for b in boxes), min(b[1] for b in boxes),
                     max(b[2] for b in boxes), max(b[3] for b in boxes)],
            "lines": list(current),
            "column": current[0].get("column", 0),
            "band": current[0].get("band", 0),
        })
        current.clear()

    for line in ordered_lines:
        if not current:
            current.append(line)
            continue
        previous = current[-1]
        pbox, box = _box(previous), _box(line)
        same_flow = (previous.get("column", 0) == line.get("column", 0) and
                     previous.get("band", 0) == line.get("band", 0))
        previous_size, size = _font_size(previous), _font_size(line)
        font_ok = (previous_size is None or size is None or
                   abs(previous_size - size) <= max(2.0, 0.20 * max(previous_size, size)))
        previous_height = max(1.0, pbox[3] - pbox[1])
        line_height = max(1.0, box[3] - box[1])
        vertical_gap = box[1] - pbox[3]
        col_width = max(pbox[2] - pbox[0], box[2] - box[0], 40.0)
        indent_ok = abs(box[0] - pbox[0]) < max(7.0, col_width * 0.025)
        gap_ok = vertical_gap <= max(4.5, min(previous_height, line_height) * 0.70)
        if same_flow and font_ok and indent_ok and gap_ok:
            current.append(line)
        else:
            finish()
            current.append(line)
    finish()
    return groups

