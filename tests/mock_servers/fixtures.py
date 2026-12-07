"""Generate small test assets (GLB box, PBR textures) without Blender/Painter."""
from __future__ import annotations

import json
import struct
from pathlib import Path

from PIL import Image

_FACES = [  # normal, 4 corners (CCW seen from outside)
    ((1, 0, 0), [(1, -1, -1), (1, 1, -1), (1, 1, 1), (1, -1, 1)]),
    ((-1, 0, 0), [(-1, -1, 1), (-1, 1, 1), (-1, 1, -1), (-1, -1, -1)]),
    ((0, 1, 0), [(-1, 1, -1), (-1, 1, 1), (1, 1, 1), (1, 1, -1)]),
    ((0, -1, 0), [(-1, -1, 1), (-1, -1, -1), (1, -1, -1), (1, -1, 1)]),
    ((0, 0, 1), [(-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)]),
    ((0, 0, -1), [(1, -1, -1), (-1, -1, -1), (-1, 1, -1), (1, 1, -1)]),
]


def box_glb(path: Path, size=(0.8, 0.6, 0.5), flip=False, uv=True, rest_on_ground=True,
            name="Chest", subdiv=1, two_objects=False) -> Path:
    """Write a box mesh as GLB. ``subdiv`` splits each face into subdiv^2 quads
    (to raise the triangle count)."""
    sx, sy, sz = (s / 2 for s in size)
    pos, nrm, uvs, idx = [], [], [], []
    for fi, (n, corners) in enumerate(_FACES):
        c0, c1, c2, c3 = corners
        for i in range(subdiv):
            for j in range(subdiv):
                def lerp(u, v):
                    a = [c0[k] + (c1[k] - c0[k]) * u for k in range(3)]
                    b = [c3[k] + (c2[k] - c3[k]) * u for k in range(3)]
                    return [a[k] + (b[k] - a[k]) * v for k in range(3)]
                quad = [lerp(i / subdiv, j / subdiv), lerp((i + 1) / subdiv, j / subdiv),
                        lerp((i + 1) / subdiv, (j + 1) / subdiv), lerp(i / subdiv, (j + 1) / subdiv)]
                base = len(pos)
                for q in quad:
                    y = q[1] * sy + (sy if rest_on_ground else 0)
                    pos.append((q[0] * sx, y, q[2] * sz))
                    nrm.append(n)
                ux, uy = (fi % 3) / 3, (fi // 3) / 2
                for du, dv in ((0, 0), (1, 0), (1, 1), (0, 1)):
                    uvs.append((ux + (i + du) / subdiv / 3, uy + (j + dv) / subdiv / 2))
                tri = [base, base + 1, base + 2, base, base + 2, base + 3]
                if flip:
                    tri = [base, base + 2, base + 1, base, base + 3, base + 2]
                idx.extend(tri)
    blob = b""
    views, accs = [], []

    def add(data: bytes, comp: int, typ: str, count: int, target: int, mn=None, mx=None):
        nonlocal blob
        while len(blob) % 4:
            blob += b"\0"
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target})
        blob += data
        a = {"bufferView": len(views) - 1, "componentType": comp, "count": count, "type": typ}
        if mn is not None:
            a["min"], a["max"] = mn, mx
        accs.append(a)
        return len(accs) - 1

    p = add(b"".join(struct.pack("<3f", *v) for v in pos), 5126, "VEC3", len(pos), 34962,
            [min(v[k] for v in pos) for k in range(3)], [max(v[k] for v in pos) for k in range(3)])
    n = add(b"".join(struct.pack("<3f", *v) for v in nrm), 5126, "VEC3", len(nrm), 34962)
    attrs = {"POSITION": p, "NORMAL": n}
    if uv:
        attrs["TEXCOORD_0"] = add(b"".join(struct.pack("<2f", *v) for v in uvs), 5126, "VEC2", len(uvs), 34962)
    i = add(struct.pack(f"<{len(idx)}I", *idx), 5125, "SCALAR", len(idx), 34963)
    nodes = [{"name": name, "mesh": 0}]
    if two_objects:
        nodes.append({"name": name + "_Lid", "mesh": 0, "translation": [0, size[1], 0]})
    js = {"asset": {"version": "2.0", "generator": "kilnyard test fixture"},
          "scene": 0, "scenes": [{"nodes": list(range(len(nodes)))}], "nodes": nodes,
          "meshes": [{"name": name, "primitives": [{"attributes": attrs, "indices": i}]}],
          "accessors": accs, "bufferViews": views, "buffers": [{"byteLength": len(blob)}]}
    jb = json.dumps(js).encode()
    jb += b" " * (-len(jb) % 4)
    blob += b"\0" * (-len(blob) % 4)
    out = struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(jb) + 8 + len(blob))
    out += struct.pack("<II", len(jb), 0x4E4F534A) + jb + struct.pack("<II", len(blob), 0x004E4942) + blob
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(out)
    return path


def fbx_stub(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"Kaydara FBX Binary  \x00\x1a\x00 mock")
    return path


def png(path: Path, color, size=(512, 512), mode="RGB") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new(mode, size, color).save(path)
    return path


def painter_gltf_export(out_dir: Path, texture_set="DefaultMaterial", size=(1024, 1024),
                        style="gltf") -> list[Path]:
    """Files as Painter's export presets name them."""
    if style == "gltf":   # glTF PBR Metal Roughness (seen on disk)
        return [png(out_dir / f"{texture_set}_baseColor.png", (120, 80, 40), size),
                png(out_dir / f"{texture_set}_normal.png", (128, 128, 255), size),
                png(out_dir / f"{texture_set}_occlusionRoughnessMetallic.png", (230, 180, 20), size)]
    if style == "unreal":
        return [png(out_dir / f"{texture_set}_BaseColor.png", (120, 80, 40), size),
                png(out_dir / f"{texture_set}_Normal.png", (128, 100, 255), size),
                png(out_dir / f"{texture_set}_OcclusionRoughnessMetallic.png", (230, 180, 20), size)]
    if style == "pbr":
        return [png(out_dir / f"{texture_set}_BaseColor.png", (120, 80, 40), size),
                png(out_dir / f"{texture_set}_Normal.png", (128, 128, 255), size),
                png(out_dir / f"{texture_set}_Roughness.png", 180, size, "L"),
                png(out_dir / f"{texture_set}_Metallic.png", 20, size, "L"),
                png(out_dir / f"{texture_set}_Height.png", 128, size, "L")]
    raise ValueError(style)
