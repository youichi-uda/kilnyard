"""Edit the captured frames into the 45-second Kilnyard video (no audio).

    python examples/video/make_video.py --frames <frames dir> --out examples/video

<frames dir> has the folders written by capture.py (a_build, b_revise, c_paint, d_godot,
e_sheet/sheet.png). The frames can also be restored from raw/*.mp4 (see README.md).

Writes kilnyard_45s_1920x1080.mp4 and kilnyard_45s_1080x1080.mp4. Frames are drawn with
Pillow and piped as raw RGB to ffmpeg (libx264, yuv420p, 30 fps, no audio track).
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FPS = 30
FADE = 5  # frames of dip-to-black at each scene edge
BG = (18, 19, 22)
FG = (236, 238, 242)
MUTED = (150, 156, 168)
ACCENT = (240, 168, 72)

BRIEF_JA = "古い木の宝箱。鉄の帯と錠前、角は擦り減っている"
BRIEF_EN = "An old wooden treasure chest, iron bands and a lock, worn corners."
CREDIT = "Blender: official MCP or MCP Pro  ·  Painter & Godot: MCP Pro"

FONTS = {
    "en": "C:/Windows/Fonts/segoeui.ttf",
    "en_bold": "C:/Windows/Fonts/segoeuib.ttf",
    "ja": "C:/Windows/Fonts/meiryo.ttc",
}


@lru_cache(maxsize=None)
def font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONTS[kind], size)


@lru_cache(maxsize=6)
def load(path: str) -> Image.Image:
    return Image.open(path).convert("RGB")


def cover(im: Image.Image, w: int, h: int) -> Image.Image:
    """Scale to fill w x h and crop the middle."""
    s = max(w / im.width, h / im.height)
    r = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
    x, y = (r.width - w) // 2, (r.height - h) // 2
    return r.crop((x, y, x + w, y + h))


class Clip:
    """A run of frames shown over `seconds`; `keys` maps time (s) to a frame index (linear,
    fractional indexes cross-fade between two frames)."""

    def __init__(self, files: list[Path], seconds: float, keys: list[tuple[float, float]] | None = None):
        self.files = files
        self.seconds = seconds
        self.keys = keys or [(0.0, 0.0), (seconds, len(files) - 1)]

    def index(self, t: float) -> float:
        k = self.keys
        if t <= k[0][0]:
            return k[0][1]
        for (t0, i0), (t1, i1) in zip(k, k[1:]):
            if t <= t1:
                return i0 + (i1 - i0) * (t - t0) / max(t1 - t0, 1e-6)
        return k[-1][1]

    def image(self, t: float, w: int, h: int) -> Image.Image:
        f = self.index(t)
        i0 = int(f)
        i1 = min(i0 + 1, len(self.files) - 1)
        a = cover(load(str(self.files[i0])), w, h)
        if i1 == i0 or f - i0 < 0.02:
            return a
        b = cover(load(str(self.files[i1])), w, h)
        return Image.blend(a, b, f - i0)


def overlay_text_box(img: Image.Image, text: str, center_x: int, y: int, size: int, kind: str = "en_bold",
                     fill=FG, box=(0, 0, 0, 165), pad=(26, 12)) -> None:
    d = ImageDraw.Draw(img, "RGBA")
    f = font(kind, size)
    l, t, r, b = d.textbbox((0, 0), text, font=f)
    tw, th = r - l, b - t
    x = center_x - tw // 2
    d.rounded_rectangle([x - pad[0], y - pad[1], x + tw + pad[0], y + th + pad[1] + 4], radius=14, fill=box)
    d.text((x - l, y - t), text, font=f, fill=fill)


def step_label(img: Image.Image, n: int, name: str, x: int, y: int, size: int) -> None:
    d = ImageDraw.Draw(img, "RGBA")
    f = font("en_bold", size)
    label = f"{n}  {name}"
    l, t, r, b = d.textbbox((0, 0), label, font=f)
    d.rounded_rectangle([x, y, x + r - l + 28, y + b - t + 20], radius=10, fill=(0, 0, 0, 150))
    d.text((x + 14 - l, y + 10 - t), label, font=f, fill=ACCENT)


def wrap(text: str, f: ImageFont.FreeTypeFont, width: int, d: ImageDraw.ImageDraw) -> list[str]:
    """Wrap by words (English) or characters (Japanese)."""
    parts = text.split(" ") if " " in text else list(text)
    sep = " " if " " in text else ""
    lines, cur = [], ""
    for p in parts:
        nxt = cur + (sep if cur else "") + p
        if d.textlength(nxt, font=f) > width and cur:
            lines.append(cur)
            cur = p
        else:
            cur = nxt
    if cur:
        lines.append(cur)
    return lines


class Video:
    def __init__(self, frames: Path, w: int, h: int):
        self.w, self.h = w, h
        self.square = w == h
        def files(d: str) -> list[Path]:
            fs = sorted((frames / d).glob("*.png"))
            if not fs:
                raise SystemExit(f"no frames in {frames / d}")
            return fs
        self.a = Clip(files("a_build"), 10.0)
        b = files("b_revise")  # 4 x v1, 12 morph frames, 4 x v2
        self.b = Clip(b, 7.0, [(0.0, 0), (2.2, 3), (5.0, 15), (7.0, len(b) - 1)])
        self.c = Clip(files("c_paint"), 12.0)
        self.d = Clip(files("d_godot"), 8.0)
        self.sheet = load(str(frames / "e_sheet" / "sheet.png"))
        # (seconds, draw function, label)
        self.scenes = [
            (3.0, self.title),
            (10.0, lambda t: self.shot(self.a, t, 1, "Blender", "The AI builds the model in Blender  (sped up)")),
            (7.0, self.revise),
            (12.0, lambda t: self.shot(self.c, t, 3, "Substance 3D Painter",
                                       "Painter: wood first, then iron bands and lock  (sped up)")),
            (8.0, lambda t: self.shot(self.d, t, 4, "Godot", "In Godot: metallic iron, wooden body")),
            (5.0, self.ending),
        ]

    # layout -------------------------------------------------------------
    def area(self) -> tuple[int, int, int, int]:
        """Where the app picture goes: (x, y, w, h)."""
        if self.square:
            return 0, 130, self.w, 770
        return 0, 0, self.w, self.h

    def canvas(self) -> Image.Image:
        img = Image.new("RGB", (self.w, self.h), BG)
        if self.square:
            d = ImageDraw.Draw(img)
            d.text((40, 38), "Kilnyard", font=font("en_bold", 48), fill=FG)
            d.text((300, 56), "prompt → Blender → Painter → Godot", font=font("en", 28), fill=MUTED)
        return img

    def subtitle(self, img: Image.Image, text: str) -> None:
        if self.square:
            overlay_text_box(img, text, self.w // 2, 958, 38, box=(0, 0, 0, 0))
        else:
            overlay_text_box(img, text, self.w // 2, self.h - 120, 46)

    def shot(self, clip: Clip, t: float, n: int, name: str, sub: str) -> Image.Image:
        img = self.canvas()
        x, y, w, h = self.area()
        img.paste(clip.image(t, w, h), (x, y))
        if self.square:
            step_label(img, n, name, 24, y + 20, 30)
        else:
            step_label(img, n, name, 40, 36, 36)
        self.subtitle(img, sub)
        return img

    # scenes -------------------------------------------------------------
    def title(self, t: float) -> Image.Image:
        img = Image.new("RGB", (self.w, self.h), BG)
        d = ImageDraw.Draw(img)
        sq = self.square
        big = 52 if sq else 84
        margin = 70 if sq else 200
        top = 430 if sq else 440
        d.text((margin, top - (120 if sq else 150)), "Kilnyard", font=font("en_bold", 44 if sq else 56), fill=ACCENT)
        d.text((margin, top - (56 if sq else 66)), "The prompt", font=font("en", 30 if sq else 38), fill=MUTED)
        n = min(len(BRIEF_JA), int(len(BRIEF_JA) * t / 1.8))
        typed = BRIEF_JA[:n]
        f = font("ja", big)
        lines = wrap(BRIEF_JA, f, self.w - 2 * margin, d)
        # type into the same wrapped lines
        y = top + 10
        left = typed
        for line in lines:
            part = left[:len(line)]
            left = left[len(line):]
            d.text((margin, y), part, font=f, fill=FG)
            if part:
                cur = (margin + int(d.textlength(part, font=f)) + 6, y)
            y += int(big * 1.5)
        # blinking cursor after the last typed character
        if n < len(BRIEF_JA) or int(t * 2) % 2 == 0:
            cx, cy = cur if typed else (margin, top + 10)
            d.rectangle([cx, cy + 8, cx + 4, cy + big + 10], fill=ACCENT)
        if t > 1.9:
            a = min(1.0, (t - 1.9) / 0.4)
            col = tuple(int(BG[i] + (FG[i] - BG[i]) * a) for i in range(3))
            fe = font("en", 34 if sq else 44)
            for i, line in enumerate(wrap(BRIEF_EN, fe, self.w - 2 * margin, d)):
                d.text((margin, y + 30 + i * (48 if sq else 60)), line, font=fe, fill=col)
        return img

    def revise(self, t: float) -> Image.Image:
        img = self.shot(self.b, t, 2, "Revise",
                        'You: "make the lid a bit rounder"' if t < 4.6 else "v1 → v2, the hub keeps both")
        x, y, w, h = self.area()
        tag = "v1" if t < 2.4 else ("v2" if t > 5.0 else "…")
        d = ImageDraw.Draw(img, "RGBA")
        f = font("en_bold", 64 if not self.square else 48)
        tx = x + w - (170 if not self.square else 120)
        ty = y + (40 if not self.square else 20)
        d.rounded_rectangle([tx - 20, ty - 6, tx + (130 if not self.square else 96), ty + (84 if not self.square else 64)],
                            radius=12, fill=(0, 0, 0, 150))
        d.text((tx, ty - (6 if not self.square else 4)), tag, font=f, fill=ACCENT if tag == "v2" else FG)
        return img

    def ending(self, t: float) -> Image.Image:
        img = Image.new("RGB", (self.w, self.h), BG)
        d = ImageDraw.Draw(img)
        sq = self.square
        sw = self.w - (40 if sq else 160)
        sh = round(self.sheet.height * sw / self.sheet.width)
        sy = 170 if sq else 150
        img.paste(self.sheet.resize((sw, sh), Image.LANCZOS), ((self.w - sw) // 2, sy))
        d.text(((self.w - sw) // 2, sy - (60 if sq else 80)), "Every version, check and approval on one sheet",
               font=font("en_bold", 34 if sq else 44), fill=FG)
        fc = font("en", 34 if sq else 40)
        lines = wrap(CREDIT, fc, self.w - 80, d) if sq else [CREDIT]
        cy = sy + sh + (90 if sq else 110)
        for line in lines:
            lw = d.textlength(line, font=fc)
            d.text(((self.w - lw) / 2, cy), line, font=fc, fill=MUTED)
            cy += 52
        fk = font("en_bold", 56 if sq else 64)
        kw = d.textlength("Kilnyard", font=fk)
        d.text(((self.w - kw) / 2, cy + 30), "Kilnyard", font=fk, fill=ACCENT)
        return img

    # output -------------------------------------------------------------
    def frames(self):
        for seconds, draw in self.scenes:
            n = round(seconds * FPS)
            for i in range(n):
                img = draw(i / FPS)
                k = min(1.0, (i + 1) / FADE, (n - i) / FADE)
                if k < 1.0:
                    img = Image.blend(Image.new("RGB", img.size, (0, 0, 0)), img, k)
                yield img


def encode(video: Video, out: Path, ffmpeg: str) -> None:
    cmd = [ffmpeg, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{video.w}x{video.h}", "-r", str(FPS), "-i", "-",
           "-an", "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p",
           "-movflags", "+faststart", str(out)]
    print(" ".join(cmd))
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    assert p.stdin
    count = 0
    for img in video.frames():
        p.stdin.write(img.tobytes())
        count += 1
    p.stdin.close()
    if p.wait() != 0:
        raise SystemExit(f"ffmpeg failed for {out}")
    print(out, count, "frames", f"{count / FPS:.1f}s")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", type=Path, required=True)
    ap.add_argument("--out", type=Path, default=Path(__file__).parent)
    ap.add_argument("--ffmpeg", default=shutil.which("ffmpeg") or "ffmpeg")
    ap.add_argument("--only", choices=["wide", "square"])
    ap.add_argument("--still", type=float, help="write one PNG at this second instead of encoding")
    a = ap.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    for name, (w, h) in {"wide": (1920, 1080), "square": (1080, 1080)}.items():
        if a.only and a.only != name:
            continue
        v = Video(a.frames, w, h)
        if a.still is not None:
            t = a.still
            for seconds, draw in v.scenes:
                if t < seconds:
                    draw(t).save(a.out / f"still_{name}_{a.still:05.1f}.png")
                    break
                t -= seconds
            continue
        encode(v, a.out / f"kilnyard_45s_{w}x{h}.mp4", a.ffmpeg)


if __name__ == "__main__":
    main()
