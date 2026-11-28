"""Generate small, deterministic PDF fixtures for authoring-only parser checks.

These are illustrative test materials, not runtime skill resources or formal
benchmark cases. The PDF writer below uses only the Python standard library;
Pillow, pypdf, and pypdfium2 are used only for the raster-only and encrypted
variants.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "fixtures"
CASES = ROOT / "cases"


class PDF:
    """Tiny PDF 1.4 object writer for fixture pages with simple content streams."""

    def __init__(self) -> None:
        self.objects: list[bytes | None] = [None]

    def add(self, body: bytes | str) -> int:
        if isinstance(body, str):
            body = body.encode("latin-1")
        self.objects.append(body)
        return len(self.objects) - 1

    def stream(self, data: bytes, dictionary: str = "") -> int:
        prefix = f"<< {dictionary} /Length {len(data)} >>\nstream\n".encode("latin-1")
        return self.add(prefix + data + b"\nendstream")

    def write(self, path: Path, catalog_obj: int) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        result = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0]
        for index, body in enumerate(self.objects[1:], start=1):
            assert body is not None
            offsets.append(len(result))
            result.extend(f"{index} 0 obj\n".encode("ascii"))
            result.extend(body)
            result.extend(b"\nendobj\n")
        xref_offset = len(result)
        result.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
        result.extend(b"0000000000 65535 f \n")
        for offset in offsets[1:]:
            result.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
        result.extend(
            f"trailer\n<< /Size {len(offsets)} /Root {catalog_obj} 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n".encode("ascii")
        )
        path.write_bytes(result)


def literal(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    return f"({escaped})"


def text_at(x: float, y: float, text: str, size: float = 9, font: str = "F1") -> str:
    return f"BT /{font} {size:g} Tf 1 0 0 1 {x:g} {y:g} Tm {literal(text)} Tj ET\n"


def create_text_pdf(path: Path, pages: list[list[str]], *, symbols: bool = False) -> None:
    pdf = PDF()
    font_helv = pdf.add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    font_bold = pdf.add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
    unicode_map = None
    if symbols:
        cmap = (
            "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
            "/CMapName /Adobe-Symbol-UCS def\n/CMapType 2 def\n"
            "1 begincodespacerange\n<00> <FF>\nendcodespacerange\n"
            "2 beginbfchar\n<61> <03B1>\n<62> <03B2>\nendbfchar\n"
            "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"
        )
        unicode_map = pdf.stream(cmap.encode("ascii"))
    font_symbol = pdf.add(
        "<< /Type /Font /Subtype /Type1 /BaseFont /Symbol /FirstChar 97 /LastChar 98 "
        f"/Widths [631 549] /Encoding << /Type /Encoding /Differences [97 /alpha /beta] >> /ToUnicode {unicode_map} 0 R >>"
    ) if symbols else None
    page_ids: list[int] = []
    page_refs: list[str] = []
    for commands in pages:
        content_id = pdf.stream("".join(commands).encode("latin-1"))
        fonts = f"/F1 {font_helv} 0 R /F2 {font_bold} 0 R"
        if font_symbol is not None:
            fonts += f" /FS {font_symbol} 0 R"
        resources = f"<< /Font << {fonts} >> >>"
        page_id = pdf.add(
            f"<< /Type /Page /Parent PAGES_REF /MediaBox [0 0 612 792] "
            f"/Resources {resources} /Contents {content_id} 0 R >>"
        )
        page_ids.append(page_id)
        page_refs.append(f"{page_id} 0 R")
    pages_id = pdf.add(f"<< /Type /Pages /Kids [{' '.join(page_refs)}] /Count {len(page_ids)} >>")
    for page_id in page_ids:
        pdf.objects[page_id] = pdf.objects[page_id].replace(b"PAGES_REF", f"{pages_id} 0 R".encode("ascii"))
    catalog_id = pdf.add(f"<< /Type /Catalog /Pages {pages_id} 0 R >>")
    pdf.write(path, catalog_id)


def rules(lines: Iterable[tuple[float, float, float, float]], width: float = 0.7) -> str:
    out = [f"q {width:g} w 0 G\n"]
    for x1, y1, x2, y2 in lines:
        out.append(f"{x1:g} {y1:g} m {x2:g} {y2:g} l S\n")
    out.append("Q\n")
    return "".join(out)


def article_pages() -> list[list[str]]:
    p1: list[str] = []
    p1 += [text_at(54, 772, "OFFLINE METHODS REVIEW | VOL. 1", 7.5, "F2"), text_at(488, 772, "PAPER 07", 7.5)]
    p1 += [text_at(54, 739, "A Transparent Benchmark for Offline PDF Extraction", 18, "F2")]
    p1 += [text_at(54, 712, "Mira Chen, Leon Park, and S. Imani", 10.5, "F2")]
    p1 += [text_at(54, 696, "Center for Document Systems, Northbridge Institute", 9)]
    p1 += [text_at(54, 669, "Abstract", 10, "F2")]
    p1 += [text_at(54, 652, "PDF pages preserve visual structure that plain text can lose. We describe a small", 9)]
    p1 += [text_at(54, 639, "offline benchmark with columns, ruled cells, positioned symbols, and scan-only input.", 9)]
    p1 += [text_at(54, 613, "1  Introduction", 11, "F2")]

    left1 = [
        "Most extraction begins by reading text objects.",
        "That order can hide columns, tables, and formulas.",
        "A page is also a geometric arrangement, so words",
        "must be grouped with their nearby visual neighbors.",
        "We provide explicit examples for offline checks.",
        "Each page has a running header and footer outside",
        "the article body, which makes accidental carryover",
        "easy to notice in a parsed result.",
        "The two columns below use a wide central gutter.",
        "A reader should preserve each column as its own",
        "reading stream before deciding how to combine it.",
        "This matters when a sentence continues on page two.",
    ]
    y = 575
    for line in left1:
        p1.append(text_at(54, y, line, 8.5)); y -= 13
    p1 += [text_at(54, 411, "2  Materials", 10, "F2")]
    left2 = [
        "The fixture uses ordinary Helvetica text and",
        "fixed page coordinates. Its content is intentionally",
        "short enough to inspect by eye. Section labels,",
        "author details, and references have known values.",
        "No external service is required to read the files.",
        "A separate scan-only page is generated from this",
        "article page so the visual source is known exactly.",
        "The encrypted copy provides a password boundary.",
        "A parser without credentials should report that",
        "the page is blocked, rather than inventing text.",
    ]
    y = 393
    for line in left2:
        p1.append(text_at(54, y, line, 8.5)); y -= 13

    right1 = [
        "A column boundary is not a paragraph boundary.",
        "Combining the last words on a left line with the",
        "first words on a right line can create false prose.",
        "Our sample keeps the gutter empty and the two",
        "streams at x positions 54 and 316 points.",
        "A layout-aware result should retain page numbers",
        "and word boxes that point back to the source.",
        "It should also record uncertainty when a rule or",
        "symbol cannot be recovered with confidence.",
        "The final paragraph crosses the page boundary.",
        "Its first half ends with an open modifier so a",
        "parser cannot treat the two page fragments as",
        "separate complete sentences without review.",
    ]
    y = 575
    for line in right1:
        p1.append(text_at(316, y, line, 8.5)); y -= 13
    right2 = [
        "We therefore include one deliberately split line.",
        "It is positioned after the main discussion to make",
        "cross-page sentence linking independently visible.",
    ]
    y = 393
    for line in right2:
        p1.append(text_at(316, y, line, 8.5)); y -= 13
    p1.append(text_at(316, 338, "The apparent gain therefore reflects a calibration", 8.5))
    p1 += [text_at(54, 28, "Journal of Reproducible Systems | 2026", 7), text_at(548, 28, "1", 7)]

    p2: list[str] = []
    p2 += [text_at(54, 772, "OFFLINE METHODS REVIEW | VOL. 1", 7.5, "F2"), text_at(488, 772, "PAPER 07", 7.5)]
    p2 += [text_at(54, 742, "offset rather than a biological change in the sample.", 8.5)]
    p2 += [text_at(54, 713, "3  Results", 11, "F2")]
    left3 = [
        "The article page has two visually separate columns.",
        "The title, authors, affiliation, and abstract span",
        "the full page width before the body begins.",
        "Running labels remain at the top and bottom edges.",
        "They are repeated on both pages by design.",
        "A parser can compare these labels with the body",
        "to decide whether to exclude or retain them.",
        "The line after the split completes the sentence:",
        "the calibration offset accounts for the increase.",
        "This statement is source text, not a prediction.",
    ]
    y = 685
    for line in left3:
        p2.append(text_at(54, y, line, 8.5)); y -= 13
    p2 += [text_at(54, 525, "4  Discussion", 10, "F2")]
    left4 = [
        "A stable output needs page-aware anchors, ordered",
        "blocks, and evidence for any repaired structure.",
        "The fixture contains no hidden text layer on its",
        "scan-only variant and no password on its encrypted",
        "variant. These cases exercise distinct boundaries.",
    ]
    y = 507
    for line in left4:
        p2.append(text_at(54, y, line, 8.5)); y -= 13

    right3 = [
        "The benchmark is deliberately modest in size.",
        "It tests whether layout clues remain attached to",
        "the text as a parser produces structured blocks.",
        "For a multi-column page, reading order should be",
        "column-aware rather than alternating by line height.",
        "For a split sentence, provenance should point to",
        "both pages when the fragments are joined.",
        "The examples state their expected facts in the",
        "authoring harness, not in runtime instructions.",
    ]
    y = 685
    for line in right3:
        p2.append(text_at(316, y, line, 8.5)); y -= 13
    p2 += [text_at(316, 548, "References", 10, "F2")]
    refs = [
        "1. Chen M, Park L. Geometry-first text recovery.",
        "   Methods Notes. 2024;3(2):14-21.",
        "2. Imani S. Practical PDF inspection offline.",
        "   Systems Review. 2025;8:101-109.",
    ]
    y = 530
    for line in refs:
        p2.append(text_at(316, y, line, 8)); y -= 13
    p2 += [text_at(54, 28, "Journal of Reproducible Systems | 2026", 7), text_at(548, 28, "2", 7)]
    return [p1, p2]


def table_and_equation_page() -> list[str]:
    cmds: list[str] = []
    cmds += [text_at(54, 772, "OFFLINE METHODS REVIEW | SUPPLEMENT", 7.5, "F2"), text_at(489, 772, "TABLE TEST", 7.5)]
    cmds += [text_at(72, 694, "Table 1. Cohort-level normalized response values.", 10, "F2")]
    cmds += [text_at(72, 675, "The top row contains two merged group headings.", 8.5)]
    # A ruled table with visible merged cells in the first header row.
    xs = [72, 184, 296, 418, 540]
    ys = [632, 602, 572, 542, 512, 482]
    segments: list[tuple[float, float, float, float]] = []
    for yy in ys:
        segments.append((72, yy, 540, yy))
    segments += [(72, 482, 72, 632), (540, 482, 540, 632), (296, 482, 296, 632)]
    segments += [(184, 482, 184, 602), (418, 482, 418, 602)]
    cmds.append(rules(segments, 0.65))
    cmds += [text_at(104, 613, "Cohort metadata", 8.5, "F2"), text_at(353, 613, "Response summary", 8.5, "F2")]
    for x, label in [(88, "Group"), (196, "Participants"), (324, "Mean"), (438, "SD")]:
        cmds.append(text_at(x, 583, label, 8, "F2"))
    rows = [
        (552, "Control", "n = 12", "0.41", "0.08"),
        (522, "Treatment", "n = 12", "0.63", "0.11"),
        (492, "Follow-up", "n = 10", "0.58", "0.09"),
    ]
    for yy, cohort, participants, mean, sd in rows:
        for x, value in [(88, cohort), (196, participants), (336, mean), (450, sd)]:
            cmds.append(text_at(x, yy, value, 8.5))
    cmds += [text_at(72, 457, "Note: Values are illustrative and preserve source row order.", 8)]
    cmds += [text_at(72, 407, "Equation 1. Indexed normalized score with a squared term.", 10, "F2")]
    cmds += [text_at(72, 388, "The subscript i and superscript 2 are separately positioned glyphs.", 8.5)]
    # z_i = alpha x_i^2 + beta; each index/power is an independent text run.
    cmds += [text_at(91, 337, "z", 22), text_at(102, 336, "i", 11)]
    cmds += [text_at(109, 337, "=", 22), text_at(125, 337, "a", 22, "FS")]
    cmds += [text_at(142, 337, "x", 22), text_at(153, 336, "i", 11), text_at(153, 350, "2", 11)]
    cmds += [text_at(164, 337, "+", 22), text_at(181, 337, "b", 22, "FS")]
    cmds += [text_at(72, 290, "Symbol-font a and b stand for alpha and beta in this fixture.", 8.5)]
    cmds += [text_at(72, 273, "The visible formula uses alpha, beta, subscript i, and superscript 2.", 8.5)]
    cmds += [text_at(54, 28, "Journal of Reproducible Systems | Supplement", 7), text_at(548, 28, "1", 7)]
    return cmds


def create_image_only(source_pdf: Path, destination: Path) -> None:
    import pypdfium2 as pdfium
    from PIL import Image

    doc = pdfium.PdfDocument(str(source_pdf))
    bitmap = doc[0].render(scale=1.6)
    image = bitmap.to_pil().convert("RGB")
    from io import BytesIO

    buffer = BytesIO()
    image.save(buffer, format="JPEG", quality=88, optimize=True)
    jpeg = buffer.getvalue()
    pdf = PDF()
    image_obj = pdf.stream(
        jpeg,
        f"/Type /XObject /Subtype /Image /Width {image.width} /Height {image.height} "
        "/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode",
    )
    content = b"q 612 0 0 792 0 0 cm /Im1 Do Q\n"
    content_obj = pdf.stream(content)
    page_obj = pdf.add(
        f"<< /Type /Page /Parent PAGES_REF /MediaBox [0 0 612 792] "
        f"/Resources << /XObject << /Im1 {image_obj} 0 R >> >> /Contents {content_obj} 0 R >>"
    )
    pages_obj = pdf.add(f"<< /Type /Pages /Kids [{page_obj} 0 R] /Count 1 >>")
    pdf.objects[page_obj] = pdf.objects[page_obj].replace(b"PAGES_REF", f"{pages_obj} 0 R".encode("ascii"))
    catalog_obj = pdf.add(f"<< /Type /Catalog /Pages {pages_obj} 0 R >>")
    pdf.write(destination, catalog_obj)
    doc.close()


def create_encrypted(source_pdf: Path, destination: Path) -> None:
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter(clone_from=str(source_pdf))
    writer.encrypt(user_password="fixture-pass-2026", owner_password="fixture-owner-2026")
    with destination.open("wb") as stream:
        writer.write(stream)


OUTPUT_CONTRACT = {
    "type": "object",
    "required": ["case_id", "blocks", "tables", "equations", "status", "evidence", "uncertainty", "change_records"],
    "properties": {
        "case_id": {"type": "string"},
        "blocks": {"type": "array"},
        "tables": {"type": "array"},
        "equations": {"type": "array"},
        "status": {"type": "string"},
        "evidence": {"type": "array"},
        "uncertainty": {"type": "array"},
        "change_records": {"type": "array"},
    },
}


def write_case(case_id: str, materials: list[str]) -> None:
    CASES.mkdir(parents=True, exist_ok=True)
    data = {
        "case_id": case_id,
        "materials": [{"path": path} for path in materials],
        "output_contract": OUTPUT_CONTRACT,
    }
    (CASES / f"{case_id}.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def write_authoring_docs() -> None:
    (ROOT / "task.md").write_text(
        "# Offline PDF extraction fixture task\n\n"
        "Parse the PDF material in the selected case into the case's `output_contract`. "
        "Preserve source page and geometric evidence for blocks, tables, and equations. "
        "Keep distinct columns separate, associate captions with the correct table, and "
        "record uncertainty when a scan, formula glyph, or encrypted page cannot be read. "
        "For the article fixture, keep running headers/footers identifiable, preserve the "
        "two-column reading order, and connect the intentionally split sentence across pages "
        "only when the source evidence supports it. Do not claim text extraction from the "
        "image-only or password-protected material without a successful OCR/password path.\n",
        encoding="utf-8",
    )
    (ROOT / "resources.yaml").write_text(
        "# Paths observed in the authoring environment on 2026-11-28.\n"
        "# These are local preinstalled modules; no packages were installed for fixtures.\n"
        "python:\n"
        "  executable: 'C:/Users/sxw/anaconda3/python.exe'\n"
        "  version: '3.12'\n"
        "packages:\n"
        "  pdfplumber:\n"
        "    version: '0.11.10'\n"
        "    module_path: 'C:/Users/sxw/AppData/Roaming/Python/Python312/site-packages/pdfplumber/__init__.py'\n"
        "  pypdf:\n"
        "    version: '6.13.2'\n"
        "    module_path: 'C:/Users/sxw/AppData/Roaming/Python/Python312/site-packages/pypdf/__init__.py'\n"
        "  pypdfium2:\n"
        "    version: '5.9.0'\n"
        "    module_path: 'C:/Users/sxw/AppData/Roaming/Python/Python312/site-packages/pypdfium2/__init__.py'\n"
        "  Pillow:\n"
        "    version: '12.2.0'\n"
        "    module_path: 'C:/Users/sxw/AppData/Roaming/Python/Python312/site-packages/PIL/__init__.py'\n"
        "  opencv-python-headless:\n"
        "    version: '4.13.0.92'\n"
        "    module_path: 'C:/Users/sxw/anaconda3/Lib/site-packages/cv2/__init__.py'\n"
        "tools:\n"
        "  tesseract: 'C:/Program Files/Tesseract-OCR/tesseract.exe' # observed v5.5.0.20241111\n"
        "fixture_generator:\n"
        "  path: 'authoring/make_fixtures.py'\n"
        "  dependencies: [stdlib, Pillow, pypdf, pypdfium2]\n",
        encoding="utf-8",
    )


def main() -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    article = FIXTURES / "article_two_column.pdf"
    table = FIXTURES / "table_and_equation.pdf"
    image = FIXTURES / "article_page1_image_only.pdf"
    encrypted = FIXTURES / "article_encrypted.pdf"
    create_text_pdf(article, article_pages())
    create_text_pdf(table, [table_and_equation_page()], symbols=True)
    create_image_only(article, image)
    create_encrypted(article, encrypted)
    write_case("article_two_column", ["authoring/fixtures/article_two_column.pdf"])
    write_case("table_and_equation", ["authoring/fixtures/table_and_equation.pdf"])
    write_case("image_only", ["authoring/fixtures/article_page1_image_only.pdf"])
    write_case("encrypted", ["authoring/fixtures/article_encrypted.pdf"])
    write_authoring_docs()
    print(f"Generated {len(list(FIXTURES.glob('*.pdf')))} PDFs in {FIXTURES}")


if __name__ == "__main__":
    main()
