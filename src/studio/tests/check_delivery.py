# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Optional end-to-end test requiring XlsxWriter, LibreOffice and Poppler."""
import json
import unittest

import xlsxwriter

from client import session, text, text_pdf


class DeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_read_only_recalculation_and_cross_format_values(self):
        async with session("delivery") as (s, ws):
            xlsx, pdf, html = [ws / f"report.{suffix}" for suffix in ("xlsx", "pdf", "html")]
            with xlsxwriter.Workbook(str(xlsx)) as book:
                sheet = book.add_worksheet("Sheet1")
                sheet.write_number("A1", 101)
                sheet.write_formula("B1", "=A1*2", None, 202)
            pdf.write_bytes(text_pdf("Total 404"))
            html.write_text('<button onclick="this.innerText=404" id="total">202</button>')
            before = [p.read_bytes() for p in (xlsx, pdf, html)]
            r = await s.call_tool("workbook_check", {"file": xlsx.name, "cells": ["Sheet1!B1"]})
            original = json.loads(text(r))
            self.assertTrue(original["ok"], original)
            self.assertEqual(original["cells"][0]["value"], 202)
            r = await s.call_tool("delivery_check", {
                "checks": [
                    {"id": "a", "file": xlsx.name, "cells": ["Sheet1!B1"], "set": {"Sheet1!A1": 202}},
                    {"id": "b", "file": pdf.name, "match": r"Total (\d+)"},
                    {"id": "c", "file": html.name, "actions": [{"click": "#total"}], "read": ["#total"]},
                ],
                "equal": [["a:Sheet1!B1", "b:match", "c:#total"]],
            })
            self.assertFalse(r.isError, text(r))
            report = json.loads(text(r))
            self.assertEqual([c["status"] for c in report["checks"]], ["ok"] * 3, report)
            self.assertTrue(report["equal"][0]["equal"], report)
            self.assertEqual([p.read_bytes() for p in (xlsx, pdf, html)], before)


if __name__ == "__main__":
    unittest.main()
