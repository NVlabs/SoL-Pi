# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: MIT
"""Exercise the same stdio entry point clients use, without a model or credentials."""
import asyncio
import json

from client import image, session, text


async def main():
    async with session("core") as (client, ws):
        tools = sorted(t.name for t in (await client.list_tools()).tools)
        if tools != ["blender", "mujoco", "web"]:
            raise RuntimeError(f"Unexpected core tools {tools}")
        print("Connected to core · " + ", ".join(tools))
        (ws / "index.html").write_text(
            '<meta charset="UTF-8"><h1></h1><script src="title.js"></script>',
            encoding="utf-8",
        )
        pixels = None
        for title in ("Studio connected", "Revision 2"):
            (ws / "title.js").write_text(
                f"document.querySelector('h1').textContent = {json.dumps(title)}",
                encoding="utf-8",
            )
            result = await client.call_tool("web", {
                "path": "index.html", "js": "document.querySelector('h1').textContent",
                "size": [640, 360], "look": True,
            })
            if result.isError:
                raise RuntimeError(f"{text(result)}\nCheck Node.js and Chromium. "
                                   "Try npx playwright install chromium or set "
                                   "PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH.")
            if json.loads(text(result)).get("js_result") != title:
                raise RuntimeError("Unexpected heading after editing title.js")
            shot = image(result)
            if shot.tobytes() == pixels:
                raise RuntimeError("The new screenshot still shows the previous page")
            pixels = shot.tobytes()
            print(f"{title} · {shot.width}×{shot.height} image")
    print("OK · the preview followed the source edit")


if __name__ == "__main__":
    asyncio.run(main())
