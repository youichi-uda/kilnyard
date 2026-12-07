"""Texture naming conversion + the texture check (third v0.1 check group).

Painter export presets name maps differently. Seen on disk
(painter-mcp-demo-barrel, "glTF PBR Metal Roughness" preset):
``DefaultMaterial_baseColor.png``, ``DefaultMaterial_normal.png``,
``DefaultMaterial_occlusionRoughnessMetallic.png`` (+ ``Untitled.glb``). The
Unreal "(Packed)" fallback uses ``_BaseColor``/``_Normal`` (DirectX)/
``_OcclusionRoughnessMetallic``; "PBR Metallic Roughness" writes separate
``_Roughness``/``_Metallic``/``_Height`` maps and no AO.

``normalize_textures`` turns any of these into the neutral set kept by the hub
(PROPOSAL §8): ``<asset>_BaseColor.png``, ``<asset>_Normal.png`` (OpenGL),
``<asset>_ORM.png`` (R=AO, G=Roughness, B=Metallic), optional ``_Emissive``,
``_Opacity``. DirectX normals get their green channel flipped; separate
AO/Roughness/Metallic maps are packed into ORM.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageStat

from .mesh import result

# suffix (lowercase, separators removed) -> (neutral name, normal convention)
SUFFIXES: dict[str, tuple[str, str | None]] = {
    "basecolor": ("BaseColor", None), "basecolour": ("BaseColor", None), "albedo": ("BaseColor", None),
    "diffuse": ("BaseColor", None), "color": ("BaseColor", None),
    "normal": ("Normal", None), "normalopengl": ("Normal", "OpenGL"), "normalgl": ("Normal", "OpenGL"),
    "normaldirectx": ("Normal", "DirectX"), "normaldx": ("Normal", "DirectX"),
    "occlusionroughnessmetallic": ("ORM", None), "orm": ("ORM", None),
    "emissive": ("Emissive", None), "emission": ("Emissive", None),
    "opacity": ("Opacity", None), "alpha": ("Opacity", None),
    "roughness": ("Roughness", None), "metallic": ("Metallic", None), "metalness": ("Metallic", None),
    "ambientocclusion": ("AO", None), "occlusion": ("AO", None), "ao": ("AO", None), "mixedao": ("AO", None),
    "height": ("Height", None), "displacement": ("Height", None),
}

# Which normal convention each Painter preset writes when the file name does not say.
PRESET_NORMAL = {
    "glTF PBR Metal Roughness": "OpenGL",
    "PBR Metallic Roughness": "OpenGL",
    "Unreal Engine (Packed)": "DirectX",
    "Unreal Engine 4 (Packed)": "DirectX",
}

NEUTRAL = ("BaseColor", "Normal", "ORM", "Emissive", "Opacity")
IMG_EXT = {".png", ".tga", ".jpg", ".jpeg", ".tif", ".tiff", ".exr"}


def classify(filename: str) -> tuple[str, str | None] | None:
    stem = Path(filename).stem
    # the map name is the last "_"-separated token(s); try longest suffix first
    tokens = stem.split("_")
    for n in range(min(3, len(tokens) - 1 if len(tokens) > 1 else 1), 0, -1):
        key = re.sub(r"[^a-z]", "", "".join(tokens[-n:]).lower())
        if key in SUFFIXES:
            return SUFFIXES[key]
    key = re.sub(r"[^a-z]", "", stem.lower())
    return SUFFIXES.get(key)


def normalize_textures(files: list[Path], out_dir: Path, asset: str,
                       preset: str | None = None, normal_format: str | None = None) -> dict[str, Any]:
    """Copy/convert exported maps into ``out_dir`` with neutral names.

    Returns ``{"maps": {neutral: path}, "conversions": [...], "unrecognized": [...],
    "duplicates": [...]}``. Only one texture set is supported in v0.1.

    ``normal_format`` ("OpenGL"/"DirectX") is what the exporter reported; it wins
    over the file name and the preset guess.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    found: dict[str, tuple[Path, str | None]] = {}
    unrecognized: list[str] = []
    duplicates: list[str] = []
    for f in files:
        if f.suffix.lower() not in IMG_EXT:
            continue
        c = classify(f.name)
        if c is None:
            unrecognized.append(f.name)
            continue
        name, conv = c
        if name in found:
            duplicates.append(f.name)
            continue
        found[name] = (f, conv)

    maps: dict[str, Path] = {}
    conversions: list[str] = []

    def dest(n: str) -> Path:
        return out_dir / f"{asset}_{n}.png"

    for n in ("BaseColor", "Emissive", "Opacity"):
        if n in found:
            _save_png(found[n][0], dest(n))
            maps[n] = dest(n)

    if "Normal" in found:
        src, conv = found["Normal"]
        conv = normal_format or conv or PRESET_NORMAL.get(preset or "", "OpenGL")
        if conv == "DirectX":
            im = Image.open(src).convert("RGB")
            r, g, b = im.split()
            Image.merge("RGB", (r, ImageChops.invert(g), b)).save(dest("Normal"))
            conversions.append(f"{src.name}: DirectX normal -> OpenGL (green flipped)")
        else:
            _save_png(src, dest("Normal"))
        maps["Normal"] = dest("Normal")

    if "ORM" in found:
        _save_png(found["ORM"][0], dest("ORM"))
        maps["ORM"] = dest("ORM")
    elif "Roughness" in found or "Metallic" in found:
        ref = found.get("Roughness", found.get("Metallic"))[0]  # type: ignore[index]
        size = Image.open(ref).size

        def chan(key: str, default: int) -> Image.Image:
            if key in found:
                im = Image.open(found[key][0])
                im = im.convert("L") if im.mode not in ("L", "I;16") else im.convert("L")
                return im.resize(size) if im.size != size else im
            return Image.new("L", size, default)

        Image.merge("RGB", (chan("AO", 255), chan("Roughness", 255), chan("Metallic", 0))).save(dest("ORM"))
        parts = [k for k in ("AO", "Roughness", "Metallic") if k in found]
        conversions.append(f"packed ORM from {parts}" + ("" if "AO" in found else " (no AO map: R=1.0)"))
        maps["ORM"] = dest("ORM")

    return {"maps": {k: str(v) for k, v in maps.items()}, "conversions": conversions,
            "unrecognized": unrecognized, "duplicates": duplicates,
            "source_names": {k: v[0].name for k, v in found.items()}}


def _save_png(src: Path, dst: Path) -> None:
    if src.suffix.lower() == ".png":
        shutil.copyfile(src, dst)
    else:
        Image.open(src).save(dst)


def _pow2(n: int) -> bool:
    return n > 0 and (n & (n - 1)) == 0


def check_textures(maps: dict[str, str], cfg: dict[str, Any], asset: str,
                   normalize_info: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    required = list(cfg.get("texture_required", ["BaseColor", "Normal", "ORM"]))
    missing = [r for r in required if r not in maps]
    out.append(result("tex.present", "fail" if missing else "pass",
                      f"missing {missing}" if missing else f"all required maps present {required}",
                      present=sorted(maps), missing=missing))

    bad_names = [Path(p).name for k, p in maps.items() if Path(p).name != f"{asset}_{k}.png"]
    info = normalize_info or {}
    st = "pass"
    msgs = [f"names follow {asset}_<Map>.png"]
    if bad_names:
        st, msgs = "fail", [f"unexpected names {bad_names}"]
    if info.get("unrecognized"):
        st = "warn" if st == "pass" else st
        msgs.append(f"ignored files with unknown map names: {info['unrecognized']}")
    if info.get("duplicates"):
        st = "warn" if st == "pass" else st
        msgs.append(f"more than one file per map (several texture sets?): {info['duplicates']} - v0.1 uses one set")
    if info.get("conversions"):
        msgs.append("converted: " + "; ".join(info["conversions"]))
    out.append(result("tex.naming", st, "; ".join(msgs), source_names=info.get("source_names")))

    sizes: dict[str, tuple[int, int]] = {}
    modes: dict[str, str] = {}
    for k, p in maps.items():
        with Image.open(p) as im:
            sizes[k] = im.size
            modes[k] = im.mode
    mx = int(cfg.get("texture_max_px", 2048))
    mn = int(cfg.get("texture_min_px", 256))
    probs = []
    for k, (w, h) in sizes.items():
        if not (_pow2(w) and _pow2(h)):
            probs.append(f"{k} {w}x{h} not power of two")
        if max(w, h) > mx:
            probs.append(f"{k} {w}x{h} above {mx}")
        if min(w, h) < mn:
            probs.append(f"{k} {w}x{h} below {mn}")
    if len(set(sizes.values())) > 1:
        probs.append(f"maps differ in size {sizes}")
    out.append(result("tex.resolution", "fail" if any("power" in p or "above" in p for p in probs)
                      else ("warn" if probs else "pass"),
                      "; ".join(probs) if probs else
                      f"{next(iter(sizes.values()))[0]}x{next(iter(sizes.values()))[1]}, power of two" if sizes else "no maps",
                      sizes={k: list(v) for k, v in sizes.items()}, modes=modes))

    # ORM channel sanity: AO mostly bright, metallic channel is not all-mid-grey noise
    if "ORM" in maps:
        with Image.open(maps["ORM"]) as im:
            im = im.convert("RGB")
            im.thumbnail((128, 128))
            r, g, b = im.split()
            mean = lambda ch: ImageStat.Stat(ch).mean[0] / 255  # noqa: E731
            ao, rough, metal = mean(r), mean(g), mean(b)
        st = "pass"
        msgs = [f"mean AO {ao:.2f}, roughness {rough:.2f}, metallic {metal:.2f}"]
        if ao < 0.3:
            st = "warn"
            msgs.append("R (AO) very dark - is the channel order R=AO,G=Rough,B=Metal?")
        out.append(result("tex.orm_channels", st, "; ".join(msgs),
                          mean_ao=round(ao, 3), mean_roughness=round(rough, 3), mean_metallic=round(metal, 3)))
    if "Normal" in maps:
        with Image.open(maps["Normal"]) as im:
            im = im.convert("RGB")
            im.thumbnail((128, 128))
            b = im.split()[2]
            mb = ImageStat.Stat(b).mean[0] / 255
        out.append(result("tex.normal_map", "pass" if mb > 0.6 else "warn",
                          f"mean blue {mb:.2f}" + ("" if mb > 0.6 else " - does not look like a tangent-space normal map"),
                          convention="OpenGL", mean_blue=round(mb, 3)))
    return out
