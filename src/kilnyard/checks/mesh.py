"""Model checks on the exported .glb (the source-of-truth model file).

Two of the three v0.1 check groups live here:

1. ``check_poly_uv``  — triangle budget, UVs present / usable, one mesh object.
2. ``check_orientation`` — scale (metres), up axis (glTF is Y-up; the object
   should stand on Y and rest near y=0), normal direction (face winding vs
   vertex normals, outward-facing ratio), mirrored transforms.

Each returns a list of result dicts: ``{"id", "status": pass|warn|fail,
"message", "values"}``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .gltf import GltfError, apply, det3, read_gltf, vcross, vdot, vlen, vsub


def result(cid: str, status: str, message: str, **values: Any) -> dict[str, Any]:
    return {"id": cid, "status": status, "message": message, "values": values}


def _load(path: Path):
    try:
        return read_gltf(path), None
    except (GltfError, OSError, ValueError, KeyError, IndexError) as e:
        return None, e


def check_poly_uv(path: str | Path, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    scene, err = _load(Path(path))
    if scene is None:
        return [result("mesh.readable", "fail", f"could not read {Path(path).name}: {err}")]
    out: list[dict[str, Any]] = []
    tris = sum(p.triangles for p in scene.primitives)
    budget = int(cfg.get("max_triangles", 2000))
    if not scene.primitives:
        return [result("mesh.triangles", "fail", "no triangle geometry in the file")]
    out.append(result("mesh.triangles", "pass" if tris <= budget else "fail",
                      f"{tris} triangles (budget {budget})", triangles=tris, budget=budget))

    objs = sorted(set(scene.mesh_nodes))
    out.append(result("mesh.objects", "pass" if len(objs) == 1 else "warn",
                      "1 mesh object" if len(objs) == 1 else
                      f"{len(objs)} mesh objects {objs[:5]} - join into one before export "
                      "(Godot import takes the first mesh only)", objects=objs))

    missing = [p.mesh for p in scene.primitives if not p.uvs]
    if missing:
        st = "fail" if cfg.get("require_uv", True) else "warn"
        out.append(result("mesh.uv", st, f"no UV map (TEXCOORD_0) on {sorted(set(missing))}"))
    else:
        total = 0
        outside = 0
        degenerate = 0
        area = 0.0
        for p in scene.primitives:
            uv = p.uvs or []
            for u, v in uv:
                total += 1
                if u < -1e-4 or u > 1 + 1e-4 or v < -1e-4 or v > 1 + 1e-4:
                    outside += 1
            for i in range(0, len(p.indices) - 2, 3):
                a, b, c = (uv[p.indices[i]], uv[p.indices[i + 1]], uv[p.indices[i + 2]])
                ar = abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])) / 2
                area += ar
                if ar < 1e-12:
                    degenerate += 1
        ratio_out = outside / total if total else 0.0
        ratio_deg = degenerate / tris if tris else 0.0
        if area < 1e-6:
            out.append(result("mesh.uv", "fail", "UVs exist but are collapsed (total UV area ~0) - unwrap the mesh",
                              uv_area=area))
        else:
            st = "pass"
            msgs = [f"UV area {area:.3f} of 0-1 space"]
            if ratio_out > 0.01:
                st = "warn"
                msgs.append(f"{ratio_out:.0%} of UV vertices outside 0-1 (UDIM/tiling? Painter bakes 0-1)")
            if ratio_deg > 0.05:
                st = "warn"
                msgs.append(f"{ratio_deg:.0%} of faces have zero UV area")
            out.append(result("mesh.uv", st, "; ".join(msgs), uv_area=round(area, 4),
                              outside_ratio=round(ratio_out, 4), degenerate_ratio=round(ratio_deg, 4)))
    return out


def check_orientation(path: str | Path, cfg: dict[str, Any]) -> list[dict[str, Any]]:
    scene, err = _load(Path(path))
    if scene is None:
        return [result("orient.readable", "fail", f"could not read {Path(path).name}: {err}")]
    out: list[dict[str, Any]] = []
    pts: list[tuple[float, float, float]] = []
    mirrored = []
    for p in scene.primitives:
        if det3(p.world) < 0:
            mirrored.append(p.mesh)
        pts.extend(apply(p.world, q) for q in p.positions)
    if not pts:
        return [result("orient.scale", "fail", "no vertices")]
    mn = [min(q[i] for q in pts) for i in range(3)]
    mx = [max(q[i] for q in pts) for i in range(3)]
    size = [mx[i] - mn[i] for i in range(3)]
    longest = max(size)
    lo, hi = float(cfg.get("min_size_m", 0.05)), float(cfg.get("max_size_m", 5.0))
    if longest < lo / 10 or longest > hi * 10:
        st = "fail"
    elif longest < lo or longest > hi:
        st = "warn"
    else:
        st = "pass"
    hint = ""
    if st != "pass":
        if 50 <= longest / max(hi, 1e-9) * 100 <= 5000 and longest > hi:
            hint = " - looks like centimetres exported as metres (scale 0.01?)"
        elif longest < lo:
            hint = " - too small; check unit scale"
    out.append(result("orient.scale", st,
                      f"bounding box {size[0]:.3f} x {size[1]:.3f} x {size[2]:.3f} m (X x Y-up x Z), "
                      f"expected longest side {lo}-{hi} m{hint}",
                      size_m=[round(s, 4) for s in size], min=[round(v, 4) for v in mn],
                      max=[round(v, 4) for v in mx]))

    # Up axis: glTF is Y-up. A prop exported from Blender with the default
    # "+Y up" conversion stands on Y. A Z-up mistake shows up as the object
    # lying on its side: base not at the minimum Y, or Y extent tiny vs Z.
    rest = mn[1]
    st = "pass"
    msgs = [f"lowest point y={rest:.3f} m"]
    if abs(rest) > max(0.02, 0.05 * longest):
        st = "warn"
        msgs.append("object does not rest on y=0 (origin should be at the base for engine placement)")
    if size[1] < 0.2 * max(size[0], size[2]) and size[2] > 2 * size[0]:
        st = "warn"
        msgs.append("very flat in Y but long in Z - possibly exported Z-up (lying on its back)")
    out.append(result("orient.up_axis", st, "; ".join(msgs), rest_y=round(rest, 4)))

    # Normals
    if mirrored:
        out.append(result("orient.mirrored", "warn",
                          f"negative scale on {sorted(set(mirrored))} - apply transforms before export"))
    center = tuple((mn[i] + mx[i]) / 2 for i in range(3))
    agree = total = outward = 0
    no_normals = False
    for p in scene.primitives:
        wp = [apply(p.world, q) for q in p.positions]
        flip = det3(p.world) < 0
        for i in range(0, len(p.indices) - 2, 3):
            ia, ib, ic = p.indices[i], p.indices[i + 1], p.indices[i + 2]
            a, b, c = wp[ia], wp[ib], wp[ic]
            n = vcross(vsub(b, a), vsub(c, a))
            if flip:
                n = (-n[0], -n[1], -n[2])
            if vlen(n) < 1e-12:
                continue
            total += 1
            cen = tuple((a[k] + b[k] + c[k]) / 3 for k in range(3))
            if vdot(n, vsub(cen, center)) > 0:
                outward += 1
            if p.normals:
                lp = (p.positions[ia], p.positions[ib], p.positions[ic])
                ln = vcross(vsub(lp[1], lp[0]), vsub(lp[2], lp[0]))
                vn = tuple(p.normals[ia][k] + p.normals[ib][k] + p.normals[ic][k] for k in range(3))
                if vdot(ln, vn) > 0:
                    agree += 1
            else:
                no_normals = True
    if total == 0:
        out.append(result("orient.normals", "fail", "no non-degenerate faces"))
        return out
    out_ratio = outward / total
    need = float(cfg.get("outward_normal_ratio_min", 0.9))
    msgs = [f"{out_ratio:.0%} of faces point away from the centre"]
    st = "pass" if out_ratio >= need else ("warn" if out_ratio >= 0.5 else "fail")
    if out_ratio < need:
        msgs.append("faces may be flipped (Recalculate Outside in Blender)" if out_ratio < 0.5
                    else "some faces point inward (fine for concave shapes, check the screenshot)")
    if no_normals:
        msgs.append("no vertex normals in file")
        st = "warn" if st == "pass" else st
    else:
        ag = agree / total
        msgs.append(f"{ag:.0%} of faces agree with their vertex normals")
        if ag < 0.95:
            st = "fail" if ag < 0.5 else "warn"
            msgs.append("winding and normals disagree (flipped normals)")
    out.append(result("orient.normals", st, "; ".join(msgs),
                      outward_ratio=round(out_ratio, 4),
                      normal_agreement=None if no_normals else round(agree / total, 4)))
    return out
