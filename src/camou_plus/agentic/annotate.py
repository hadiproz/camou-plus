"""Draw ref badges on a captured PNG in memory."""

import time
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import TimeoutError as PlaywrightTimeout

from ..paths import get_paths
from .snapshot import SnapshotResult, resolve_ref

_COLORS = ("#004CCA", "#AC2154", "#006854", "#7730B8")


def save_png(png: bytes, output_path: str | Path | None, boxes=(), offset=(0, 0)) -> dict:
    path = Path(output_path) if output_path else get_paths()["run_dir"] / f"shot-{time.time_ns()}.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with Image.open(BytesIO(png)) as image:
        width, height = image.size
        if boxes:
            draw = ImageDraw.Draw(image)
            font = ImageFont.load_default(size=13)
            for ref, box in boxes:
                if not box or box["width"] <= 0 or box["height"] <= 0:
                    continue
                x, y = round(box["x"] + offset[0]), round(box["y"] + offset[1])
                right, bottom = round(x + box["width"]), round(y + box["height"])
                if x >= width or y >= height or right <= 0 or bottom <= 0:
                    continue
                color = _COLORS[count % len(_COLORS)]
                draw.rectangle((x, y, right, bottom), outline=color, width=2)
                badge = round(draw.textlength(ref, font=font)) + 12
                x = max(0, min(width - badge, x))
                y = max(0, min(height - 20, y - 20 if y >= 20 else y))
                draw.rounded_rectangle((x, y, x + badge, y + 19), radius=8, fill=color)
                draw.text((x + 6, y + 2), ref, font=font, fill="white")
                count += 1
            image.save(path, format="PNG")
        else:
            path.write_bytes(png)
    return {"path": str(path), "refs_drawn": count, "width": width, "height": height}


def capture_annotated_screenshot(page: Any, snapshot: SnapshotResult, output_path=None,
                                 full_page: bool = False) -> dict:
    png = page.screenshot(full_page=full_page, scale="css", caret="initial")
    offset = page.evaluate("[scrollX, scrollY]") if full_page else (0, 0)
    boxes = []
    for ref in snapshot.refs:
        try:
            boxes.append((ref, resolve_ref(page, snapshot, ref).bounding_box(timeout=300)))
        except (PlaywrightTimeout, LookupError):
            continue  # The control or its frame may have disappeared since the snapshot.
    return save_png(png, output_path, boxes, offset)


async def async_capture_annotated_screenshot(page: Any, snapshot: SnapshotResult, output_path=None,
                                             full_page: bool = False) -> dict:
    png = await page.screenshot(full_page=full_page, scale="css", caret="initial")
    offset = await page.evaluate("[scrollX, scrollY]") if full_page else (0, 0)
    boxes = []
    for ref in snapshot.refs:
        try:
            boxes.append((ref, await resolve_ref(page, snapshot, ref).bounding_box(timeout=300)))
        except (PlaywrightTimeout, LookupError):
            continue
    return save_png(png, output_path, boxes, offset)
