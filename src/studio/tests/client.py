# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Start repository entrypoints over real MCP stdio in an isolated workspace."""
import base64
import io
import os
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
LAUNCH = ROOT / "bin/solstudio"


@asynccontextmanager
async def session(profile="core", **overrides):
    with tempfile.TemporaryDirectory(prefix="studio_test_") as directory:
        ws = Path(directory)
        for child in ("inputs", "outputs", "tmp"):
            (ws / child).mkdir()
        env = {k: v for k, v in os.environ.items()
               if not any(key in k.upper() for key in ("KEY", "TOKEN", "SECRET", "PASSW", "AUTH", "COOKIE"))}
        env.update(STUDIO_PY=sys.executable, STUDIO_WORKSPACE=str(ws), TMPDIR=str(ws / "tmp"),
                   STUDIO_EVIDENCE_DIR=str(ws / ".studio"))
        env.update(overrides)
        params = StdioServerParameters(command=str(LAUNCH), args=[profile], env=env, cwd=ws)
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer) as client:
                await client.initialize()
                yield client, ws


def text(result):
    return "\n".join(c.text for c in result.content if c.type == "text")


def images(result):
    return [c.data for c in result.content if c.type == "image"]


def image(result):
    raw, = images(result)
    with Image.open(io.BytesIO(base64.b64decode(raw))) as im:
        return im.convert("RGB")


def text_pdf(line):
    """A one-page PDF with one line of Helvetica."""
    stream = f"BT /F1 12 Tf 50 780 Td ({line}) Tj ET".encode()
    body = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, at = b"%PDF-1.4\n", []
    for i, obj in enumerate(body, 1):
        at.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, obj)
    xref = b"".join(b"%010d 00000 n \n" % a for a in at)
    return out + b"xref\n0 6\n0000000000 65535 f \n%strailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (xref, len(out))
