# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
from pathlib import Path
import sys
import tempfile
import unittest

from client import text_pdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workflows/authoring/kits"))
import pagekit  # noqa: E402
import scorekit  # noqa: E402


class PdfTests(unittest.TestCase):
    def page(self, content):
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory, "page.pdf")
            pdf.write_bytes(text_pdf("Alpha) Tj ET " + content + " BT /F1 12 Tf 50 100 Td (End"))
            return pagekit.pdf_report(pdf)["pages"][0], pagekit.raster(pdf, 0, 1.0), scorekit.edge_ink(pdf)

    def test_overlap_and_text_cut_by_the_page(self):
        page, _, _ = self.page("BT /F1 12 Tf 54 777 Td (Beta) Tj ET BT /F1 12 Tf 560 400 Td (Runs off the page) Tj ET")
        off, overlaps = pagekit.text_problems(page)
        self.assertEqual([s["t"] for s in off], ["Runs off the page"])
        self.assertEqual([(a["t"], b["t"]) for a, b in overlaps], [("Alpha", "Beta")])

    def test_neighbouring_lines_do_not_overlap(self):
        page, _, _ = self.page("BT /F1 12 Tf 50 766 Td (Beta) Tj ET")
        self.assertEqual(pagekit.text_problems(page), ([], []))

    def test_paths_fonts_pixels_and_edge_ink(self):
        page, image, (pages, sizes, hits) = self.page("1 0 0 rg 0 0 1 RG 2 w 0 442 100 100 re B")
        self.assertEqual([(d["fill"], d["stroke"], d["rect"]) for d in page["drawings"]],
                         [("#ff0000", "#0000ff", [0.0, 300.0, 100.0, 400.0])])
        self.assertEqual(page["fonts"], [{"name": "Helvetica", "embedded": False}])
        self.assertEqual(image.size, (595, 842))
        self.assertEqual(image.getpixel((50, 350)), (255, 0, 0))
        self.assertEqual((pages, sizes), (1, [(210, 297)]))
        self.assertEqual([(n, list(e)) for n, e in hits], [(1, ["left"])])


if __name__ == "__main__":
    unittest.main()
