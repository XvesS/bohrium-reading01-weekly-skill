"""Synthetic geometry checks for the reading-order module (standard library)."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "submission" / "src"))

from layout import analyze_layout, group_paragraphs  # noqa: E402


def line(text, x0, y0, x1, y1, size=10):
    return {"text": text, "bbox": [x0, y0, x1, y1], "font_size": size,
            "spans": [{"text": text, "bbox": [x0, y0, x1, y1], "size": size}]}


class LayoutTests(unittest.TestCase):
    def test_two_columns_interleaved_with_spanning_bands(self):
        source = [line("Paper title", 170, 15, 430, 38, 18)]
        source += [line("Introduction", 245, 46, 355, 61, 12)]
        for row in range(5):
            y = 85 + row * 18
            source.append(line("L{} body text".format(row), 45, y, 265, y + 11))
            source.append(line("R{} body text".format(row), 335, y, 555, y + 11))
        source.append(line("Methods", 260, 190, 340, 205, 12))
        for row in range(3):
            y = 225 + row * 18
            source.append(line("ML{} body text".format(row), 45, y, 265, y + 11))
            source.append(line("MR{} body text".format(row), 335, y, 555, y + 11))

        result = analyze_layout(source, 600, 800)
        ordered = result["lines"]
        texts = [item["text"] for item in ordered]
        self.assertEqual(result["columns"], 2)
        self.assertEqual(len(result["gutters"]), 1)
        self.assertEqual(texts[0], "Paper title")
        self.assertEqual(texts[1], "Introduction")
        # The first column is read down before the second column, then the
        # full-width Methods heading starts the next band.
        self.assertEqual(texts[2:7], ["L{} body text".format(i) for i in range(5)])
        self.assertEqual(texts[7:12], ["R{} body text".format(i) for i in range(5)])
        self.assertEqual(texts[12], "Methods")
        self.assertTrue(all(item["band"] == 3 for item in ordered if item["text"] == "Methods"))
        self.assertEqual(len(ordered), len(source))

    def test_three_columns_and_exact_line_conservation(self):
        source = []
        for row in range(6):
            y = 40 + row * 20
            source.extend([
                line("A{}".format(row), 30, y, 175, y + 12),
                line("B{}".format(row), 230, y, 375, y + 12),
                line("C{}".format(row), 430, y, 575, y + 12),
            ])
        result = analyze_layout(source, 600, 700)
        self.assertEqual(result["columns"], 3)
        self.assertEqual(len(result["gutters"]), 2)
        ordered = result["lines"]
        self.assertEqual([item["column"] for item in ordered],
                         [0] * 6 + [1] * 6 + [2] * 6)
        self.assertCountEqual([item["text"] for item in ordered],
                              [item["text"] for item in source])
        self.assertEqual(sorted(item["order"] for item in ordered), list(range(len(source))))

    def test_single_column_and_indented_paragraph_boundary(self):
        source = [
            line("First paragraph starts here", 55, 50, 360, 61),
            line("and continues on the next line", 55, 64, 360, 75),
            line("Indented new paragraph", 72, 95, 360, 106),
            line("continuation of the indented paragraph", 55, 109, 360, 120),
        ]
        result = analyze_layout(source, 600, 700)
        self.assertEqual(result["columns"], 1)
        self.assertEqual([item["text"] for item in result["lines"]],
                         [item["text"] for item in source])
        paragraphs = group_paragraphs(result["lines"])
        self.assertEqual([p["text"] for p in paragraphs], [
            "First paragraph starts here\nand continues on the next line",
            "Indented new paragraph",
            "continuation of the indented paragraph",
        ])
        self.assertEqual([p["column"] for p in paragraphs], [0, 0, 0])


if __name__ == "__main__":
    unittest.main()
