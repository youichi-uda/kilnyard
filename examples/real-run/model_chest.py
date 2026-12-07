import json, sys
LID_SQUASH = float(sys.argv[1])   # 0.55 = flat lid (v1), 1.0 = round lid (v2)
SEG = int(sys.argv[2])
code = r'''
import bpy, math
for n in ("Cube", "Chest"):
    o = bpy.data.objects.get(n)
    if o is not None:
        bpy.data.objects.remove(o, do_unlink=True)
if bpy.context.object and bpy.context.object.mode != 'OBJECT':
    bpy.ops.object.mode_set(mode='OBJECT')
W, D, H, R = 0.8, 0.5, 0.42, 0.25
parts = []
def add(o):
    parts.append(o)
    return o
bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, H / 2))
body = add(bpy.context.object)
body.scale = (W, D, H)
bpy.ops.object.transform_apply(scale=True)
bev = body.modifiers.new("worn", 'BEVEL')
bev.width = 0.02
bev.segments = 2
bpy.ops.object.modifier_apply(modifier="worn")
bpy.ops.mesh.primitive_cylinder_add(vertices=SEG, radius=R, depth=W, location=(0, 0, H), rotation=(0, math.radians(90), 0))
lid = add(bpy.context.object)
lid.scale = (LID_SQUASH, 1.0, 1.0)
bpy.ops.object.transform_apply(rotation=True, scale=True)
me = lid.data
for v in me.vertices:
    if v.co.z < 0:
        v.co.z = 0
for x in (-0.27, 0.27):
    bpy.ops.mesh.primitive_cube_add(size=1, location=(x, 0, H / 2))
    b = add(bpy.context.object)
    b.scale = (0.05, D + 0.02, H + 0.01)
    bpy.ops.mesh.primitive_cylinder_add(vertices=SEG, radius=R + 0.012, depth=0.05, location=(x, 0, H), rotation=(0, math.radians(90), 0))
    bb = add(bpy.context.object)
    bb.scale = (LID_SQUASH, 1.0, 1.0)
bpy.ops.mesh.primitive_cube_add(size=1, location=(0, -D / 2 - 0.015, H - 0.03))
lock = add(bpy.context.object)
lock.scale = (0.09, 0.03, 0.11)
bpy.ops.object.select_all(action='DESELECT')
for o in parts:
    o.select_set(True)
    bpy.context.view_layer.objects.active = o
bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
bpy.context.view_layer.objects.active = body
bpy.ops.object.join()
chest = bpy.context.object
chest.name = "Chest"
chest.data.name = "Chest"
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='SELECT')
bpy.ops.mesh.normals_make_consistent(inside=False)
bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.02)
bpy.ops.object.mode_set(mode='OBJECT')
bpy.ops.object.shade_flat()
tris = sum(len(p.vertices) - 2 for p in chest.data.polygons)
__result__ = {"object": chest.name, "triangles": tris, "dims": list(chest.dimensions), "uv": [u.name for u in chest.data.uv_layers]}
'''.replace("SEG", str(SEG)).replace("LID_SQUASH", str(LID_SQUASH))
# R+0.012 etc remain literal
print(json.dumps([{"tool": "hub_call", "args": {"asset_id": "treasure-chest", "stage": "model", "tool": "execute_python", "arguments": {"code": code}}}], ensure_ascii=False))
