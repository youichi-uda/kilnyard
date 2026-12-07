"""Minimal glTF 2.0 / GLB reader (stdlib only) for the checks.

Reads positions, normals, UVs and indices of triangle primitives and the node
transforms. Not a general glTF library: no sparse accessors, no Draco/meshopt
(those are reported as unsupported so the check says "could not inspect"
instead of passing silently).
"""

from __future__ import annotations

import base64
import json
import math
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_COMP = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2), 5123: ("H", 2), 5125: ("I", 4), 5126: ("f", 4)}
_NCOMP = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


class GltfError(Exception):
    pass


@dataclass
class Primitive:
    mesh: str
    positions: list[tuple[float, float, float]]
    normals: list[tuple[float, float, float]] | None
    uvs: list[tuple[float, float]] | None
    indices: list[int]
    world: list[list[float]] = field(default_factory=lambda: _identity())

    @property
    def triangles(self) -> int:
        return len(self.indices) // 3


@dataclass
class GltfScene:
    path: Path
    json: dict[str, Any]
    primitives: list[Primitive]
    mesh_nodes: list[str]
    extensions_required: list[str]


def _identity() -> list[list[float]]:
    return [[1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]


def _matmul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def _trs(node: dict[str, Any]) -> list[list[float]]:
    if "matrix" in node:
        m = node["matrix"]  # column-major
        return [[m[c * 4 + r] for c in range(4)] for r in range(4)]
    t = node.get("translation", [0, 0, 0])
    x, y, z, w = node.get("rotation", [0, 0, 0, 1])
    s = node.get("scale", [1, 1, 1])
    r = [
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ]
    return [
        [r[0][0] * s[0], r[0][1] * s[1], r[0][2] * s[2], t[0]],
        [r[1][0] * s[0], r[1][1] * s[1], r[1][2] * s[2], t[1]],
        [r[2][0] * s[0], r[2][1] * s[1], r[2][2] * s[2], t[2]],
        [0, 0, 0, 1],
    ]


def apply(m: list[list[float]], p: tuple[float, float, float]) -> tuple[float, float, float]:
    x, y, z = p
    return (m[0][0] * x + m[0][1] * y + m[0][2] * z + m[0][3],
            m[1][0] * x + m[1][1] * y + m[1][2] * z + m[1][3],
            m[2][0] * x + m[2][1] * y + m[2][2] * z + m[2][3])


def det3(m: list[list[float]]) -> float:
    return (m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
            - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
            + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0]))


def _load(path: Path) -> tuple[dict[str, Any], list[bytes]]:
    raw = path.read_bytes()
    if raw[:4] == b"glTF":
        _magic, version, length = struct.unpack_from("<III", raw, 0)
        if version != 2:
            raise GltfError(f"GLB version {version} not supported")
        off = 12
        js: dict[str, Any] | None = None
        bin_chunk = b""
        while off < min(length, len(raw)):
            clen, ctype = struct.unpack_from("<II", raw, off)
            data = raw[off + 8: off + 8 + clen]
            if ctype == 0x4E4F534A:
                js = json.loads(data.decode("utf-8"))
            elif ctype == 0x004E4942:
                bin_chunk = data
            off += 8 + clen
        if js is None:
            raise GltfError("GLB has no JSON chunk")
        buffers = []
        for i, b in enumerate(js.get("buffers", [])):
            if "uri" not in b and i == 0:
                buffers.append(bin_chunk)
            else:
                buffers.append(_load_uri(path, b["uri"]))
        return js, buffers
    js = json.loads(raw.decode("utf-8"))
    return js, [_load_uri(path, b["uri"]) for b in js.get("buffers", [])]


def _load_uri(path: Path, uri: str) -> bytes:
    if uri.startswith("data:"):
        return base64.b64decode(uri.split(",", 1)[1])
    return (path.parent / uri).read_bytes()


def _accessor(js: dict[str, Any], buffers: list[bytes], idx: int) -> list[tuple]:
    acc = js["accessors"][idx]
    if "sparse" in acc:
        raise GltfError("sparse accessors are not supported by the checker")
    fmt, size = _COMP[acc["componentType"]]
    n = _NCOMP[acc["type"]]
    count = acc["count"]
    if "bufferView" not in acc:
        return [tuple([0] * n)] * count
    bv = js["bufferViews"][acc["bufferView"]]
    buf = buffers[bv["buffer"]]
    base = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
    stride = bv.get("byteStride") or size * n
    st = struct.Struct("<" + fmt * n)
    out = [st.unpack_from(buf, base + i * stride) for i in range(count)]
    if acc.get("normalized") and fmt != "f":
        mx = float((1 << (8 * size - (0 if fmt.isupper() else 1))) - 1)
        out = [tuple(max(c / mx, -1.0) for c in v) for v in out]
    return out


def read_gltf(path: str | Path) -> GltfScene:
    path = Path(path)
    js, buffers = _load(path)
    req = list(js.get("extensionsRequired", []))
    unsupported = [e for e in req if e in ("KHR_draco_mesh_compression", "EXT_meshopt_compression")]
    if unsupported:
        raise GltfError(f"compressed geometry not supported by the checker: {unsupported}")

    meshes = js.get("meshes", [])
    nodes = js.get("nodes", [])
    prims: list[Primitive] = []
    mesh_nodes: list[str] = []

    scene_idx = js.get("scene", 0)
    scenes = js.get("scenes") or [{"nodes": list(range(len(nodes)))}]
    roots = scenes[scene_idx].get("nodes", []) if scenes else []

    def visit(ni: int, parent: list[list[float]]) -> None:
        node = nodes[ni]
        world = _matmul(parent, _trs(node))
        if "mesh" in node:
            mesh = meshes[node["mesh"]]
            mname = node.get("name") or mesh.get("name") or f"mesh{node['mesh']}"
            mesh_nodes.append(mname)
            for p in mesh.get("primitives", []):
                if p.get("mode", 4) != 4:
                    continue
                attrs = p["attributes"]
                pos = [tuple(map(float, v)) for v in _accessor(js, buffers, attrs["POSITION"])]
                nrm = ([tuple(map(float, v)) for v in _accessor(js, buffers, attrs["NORMAL"])]
                       if "NORMAL" in attrs else None)
                uv = ([tuple(map(float, v)) for v in _accessor(js, buffers, attrs["TEXCOORD_0"])]
                      if "TEXCOORD_0" in attrs else None)
                if "indices" in p:
                    ind = [int(v[0]) for v in _accessor(js, buffers, p["indices"])]
                else:
                    ind = list(range(len(pos)))
                prims.append(Primitive(mname, pos, nrm, uv, ind, world))  # type: ignore[arg-type]
        for c in node.get("children", []):
            visit(c, world)

    for r in roots:
        visit(r, _identity())
    return GltfScene(path, js, prims, mesh_nodes, req)


def vsub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def vcross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def vdot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def vlen(a):
    return math.sqrt(vdot(a, a))
