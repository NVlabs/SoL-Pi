# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Cold SoL-Studio look (no resident engines): fresh PyMOL (pymol2, molkit.pymol_truth) + fresh Blender
(molkit_bl.py on outputs/figure.blend) + molkit.build -> OUT/sheet.png + OUT/facts.txt. Same code as studio_mol.py's
look, so the same files give the same sheet and facts. Does not run the build script.
usage: python3 mol_look.py WS OUT [DESIGN]      env: BLENDER, MOL_PYTHON"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import molkit as MK  # noqa: E402

MOL_PY = os.environ.get("MOL_PYTHON", sys.executable)
TRUTH = ("import json, sys; sys.path.insert(0, sys.argv[1]); import pymol2, molkit; p = pymol2.PyMOL(); p.start(); "
         "T = molkit.pymol_truth(p.cmd, sys.argv[2], sys.argv[3]); json.dump(T, open(sys.argv[4], 'w'))")


def look(ws, out, design="inputs/design.pml"):
    ws, out = Path(ws).resolve(), Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    td = Path(tempfile.mkdtemp(prefix="mol_look_", dir=os.environ.get("TMPDIR")))
    tj = td / "truth.json"
    subprocess.run([MOL_PY, "-c", TRUTH, str(HERE), design, str(td), str(tj)], cwd=ws, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=600)
    T = json.loads(tj.read_text())
    blend, P, previews = ws / "outputs/figure.blend", None, {}
    if blend.is_file():
        missing = [v for v in T["views"] if not (ws / "outputs" / f"{v}.png").is_file()]
        pj = td / "probe.json"
        subprocess.run([os.environ["BLENDER"], "-b", str(blend), "--python", str(HERE / "molkit_bl.py"), "--", str(tj),
                        str(pj), str(td), *missing], cwd=ws, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=900)
        res = json.loads(pj.read_text()) if pj.is_file() else {"probe": {"ok": False, "error": "blender probe wrote nothing"}}
        P, previews = res["probe"], res.get("previews") or {}
    sheet, lines = MK.build(T, P, ws, None, previews)
    if sheet is not None:
        sheet.save(out / "sheet.png")
    (out / "facts.txt").write_text("\n".join(lines) + "\n")
    return sheet, lines


if __name__ == "__main__":
    s, fl = look(*sys.argv[1:4])
    print("\n".join(fl))
