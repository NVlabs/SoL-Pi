# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""w13 Studio: KiCad schematic -> netlist -> ngspice -> curves as one fused, self-syncing chain.
usage: python3 studio_w13.py <workspace> <log.jsonl>
Tools: chain_start(build), spice(deck, name), look(view). Sheets and facts come from the native spicekit functions
(skills/native/w13/spicekit/scripts/spicekit.py), the same as `spicekit.py look`."""
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "skills/native/w13/spicekit/scripts"))
sys.dont_write_bytecode = True
import spicekit as K  # noqa: E402
import studio_core as C  # noqa: E402

ws, log = C.main_args()
S = C.Studio("studio", ws, log,
             chain_globs=["inputs/**/*", "outputs/*.sh", "outputs/*.py", "outputs/*.cir"],
             derived_globs=["outputs/studio_runs/*"],
             template=K.TEMPLATE,
             look_fn=lambda w, png, view: K.look(w, png, view or "all"))

S.register_standard(
    start_doc="""Link the chain and build it once. `build` is your rebuild script (default outputs/make.sh); a starter
    (kicad-cli SPICE netlist export + `ngspice -b outputs/testbench.cir` if present) is written only if it does not exist.
    Returns ONE sheet: the schematic as KiCad draws it and every outputs/*.csv curve, plus <= 10 facts (current
    kicad-cli netlist, whether outputs/netlist.cir matches it, report.json values, curve ranges, freshness).
    Afterwards any change to inputs/, the build script or outputs/*.py|*.sh|*.cir (by any tool) re-runs the build at
    the next Studio call.""",
    look_doc="""Re-sync (re-run the build if any chain file changed) and return the sheet. view: all | schematic | curves.""")


@S.mcp.tool()
def spice(deck: str, name: str = "probe"):
    """Run an ngspice batch deck right now (after syncing the chain). `deck` is the full deck text (elements, sources,
    .control ... .endc with ac/tran/op, wrdata/print/meas, quit). It is saved as outputs/studio_runs/<name>.cir and run
    in that folder (put copies of netlist cards in the deck; paths are relative to outputs/studio_runs/). Returns rc,
    error/print/meas lines and, for every wrdata file the run wrote, its curve as one image."""
    t0 = time.time()
    rec = {"tool": "spice", "args": {"name": name, "deck_chars": len(deck)}, "t": t0}
    head = S.sync_head(rec, t0)
    safe = "".join(c for c in name if c.isalnum() or c in "_-")[:40] or "probe"
    d = S.ws / "outputs/studio_runs"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{safe}.cir"
    p.write_text(deck if deck.endswith("\n") else deck + "\n")
    rc, keep, wrote, secs = K.sim(p)
    lines = head + [f"ngspice rc={rc} {secs:.2f}s deck=outputs/studio_runs/{p.name} wrote={wrote}"] + keep
    imgs = []
    for w in wrote:
        wp = d / w
        if wp.suffix in (".txt", ".csv", ".data", ".dat"):
            try:
                png = S.tmp / f"{safe}_{wp.stem}.png"
                K.plot(wp, png)
                imgs.append(png)
            except Exception:  # noqa
                pass
    if imgs:
        from PIL import Image
        ims = [Image.open(i) for i in imgs[:3]]
        W, H = max(i.width for i in ims), sum(i.height for i in ims)
        sheet = Image.new("RGB", (W, H), "white")
        y = 0
        for i in ims:
            sheet.paste(i, (0, y))
            y += i.height
        out = S.tmp / f"{safe}_sheet.png"
        sheet.save(out)
        import base64
        data = out.read_bytes()
        blocks = [C.ImageContent(type="image", mimeType="image/png", data=base64.b64encode(data).decode())] + \
            C.text("\n".join([f"image: {W}x{H} px PNG"] + lines)[:4000])
        rec.update(png_bytes=len(data), image_wh=[W, H])
    else:
        blocks = C.text("\n".join(lines)[:4000])
    rec.update(rc=rc, wrote=wrote, ok=rc == 0)
    return S.finish(rec, t0, blocks)


if __name__ == "__main__":
    S.run()
