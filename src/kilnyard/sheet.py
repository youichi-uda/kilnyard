"""Review sheet: every stage's images on one PNG, with versions and check results.

Used for side-by-side comparison (before/after a revision) and as material for
the promo video.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .manifest import APPROVED, STAGES, Manifest
from .naming import PRODUCT_NAME

TILE_W, TILE_H = 480, 300
PAD = 16
BG = (24, 26, 30)
FG = (230, 232, 236)
MUTED = (150, 155, 165)
COLORS = {"pass": (80, 200, 120), "warn": (235, 180, 60), "fail": (230, 80, 80)}

_FONT_CANDIDATES = [
    "C:/Windows/Fonts/meiryo.ttc", "C:/Windows/Fonts/YuGothM.ttc", "C:/Windows/Fonts/msgothic.ttc",
    "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def _font(size: int) -> ImageFont.ImageFont:
    for p in _FONT_CANDIDATES:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def _tiles(m: Manifest) -> list[dict[str, Any]]:
    tiles = []
    for s in STAGES:
        for v in m.stage(s)["versions"]:
            img = v["images"][0] if v["images"] else None
            tiles.append({"stage": s, "version": v["version"], "status": v["status"],
                          "image": m.abspath(img["path"]) if img else None,
                          "checks": v["checks"], "notes": v["notes"]})
    return tiles


def _fit(d: ImageDraw.ImageDraw, text: str, font: Any, width: int) -> str:
    """Shorten text with "..." so it stays inside one tile (Japanese is wide)."""
    if d.textlength(text, font=font) <= width:
        return text
    while text and d.textlength(text + "...", font=font) > width:
        text = text[:-1]
    return text + "..."


def build_sheet(m: Manifest, out: Path) -> Path:
    tiles = _tiles(m)
    cols = max(1, min(4, len(tiles)))
    rows = max(1, (len(tiles) + cols - 1) // cols)
    head_h = 96
    cell_h = TILE_H + 92
    W = PAD + cols * (TILE_W + PAD)
    H = head_h + rows * (cell_h + PAD) + 40
    sheet = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(sheet)
    f_title, f_body, f_small = _font(26), _font(16), _font(13)

    d.text((PAD, PAD), f"{m.asset_id}", font=f_title, fill=FG)
    brief = m.data["brief"].replace("\n", " ")
    d.text((PAD, PAD + 38), brief[:110] + ("..." if len(brief) > 110 else ""), font=f_body, fill=MUTED)

    for i, t in enumerate(tiles):
        r, c = divmod(i, cols)
        x = PAD + c * (TILE_W + PAD)
        y = head_h + r * (cell_h + PAD)
        d.rectangle([x, y, x + TILE_W, y + TILE_H], fill=(40, 43, 50))
        if t["image"] and Path(t["image"]).exists():
            with Image.open(t["image"]) as im:
                im = im.convert("RGB")
                im.thumbnail((TILE_W, TILE_H))
                sheet.paste(im, (x + (TILE_W - im.width) // 2, y + (TILE_H - im.height) // 2))
        else:
            d.text((x + 12, y + 12), "(no image)", font=f_body, fill=MUTED)
        mark = {"approved": "OK", "revised": "sent back", "awaiting_review": "awaiting review",
                "failed": "FAILED", "stale": "stale", "running": "running"}.get(t["status"], t["status"])
        col = COLORS["pass"] if t["status"] == APPROVED else (COLORS["fail"] if t["status"] == "failed" else FG)
        d.text((x, y + TILE_H + 6), f"{t['stage']}  v{t['version']}  [{mark}]", font=f_body, fill=col)
        # check dots
        cx = x
        for ch in t["checks"][:12]:
            d.ellipse([cx, y + TILE_H + 32, cx + 10, y + TILE_H + 42], fill=COLORS.get(ch["status"], MUTED))
            cx += 14
        fails = [ch["id"] for ch in t["checks"] if ch["status"] != "pass"]
        if fails:
            d.text((cx + 6, y + TILE_H + 29), _fit(d, ", ".join(fails), f_small, TILE_W - (cx + 6 - x)),
                   font=f_small, fill=MUTED)
        req = next((n["text"] for n in t["notes"] if n.get("kind") in ("request", "revise")), None)
        if req:
            d.text((x, y + TILE_H + 52), _fit(d, f"note: {req}", f_small, TILE_W), font=f_small, fill=MUTED)
    d.text((PAD, H - 30), f"{PRODUCT_NAME} - manifest.json has tools, versions, sha256 and approvals",
           font=f_small, fill=MUTED)
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return out
