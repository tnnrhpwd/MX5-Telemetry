"""Render the rotating Miata startup turntable frames in Blender.

Run headless against the portfolio app's cleaned Miata source file:

    blender -b "C:\\Users\\tanne\\Documents\\Blender\\Projects\\Miata\\miata-v3-shaded1-cleaned1.blend" \
        --python tools/display/render_miata_startup.py -- --out <frame_dir>

The .blend is never saved.  The script:
  * unhides the car parts the file was saved with hidden (glass, lamps, badges,
    interior and the front wheels/tires);
  * hides the garage, reference planes and wheel-guide curves from the camera;
  * replaces the body paint and glass with clean showcase materials so the
    low-resolution sprite has a bright blue car with dark glass;
  * renders 32 transparent 400x260 frames through a fixed 3/4 camera while the
    Miata root spins 360 degrees.

Then run tools/display/build_miata_sprites.py over the output folder to create
display/include/miata_startup_sprites.h.
"""

import math
import os
import sys
import time

import bpy
from mathutils import Vector

FRAME_COUNT = 32
RENDER_W, RENDER_H = 400, 260
EXCLUDE = {"Body_Underbody", "Cabin_Door_Interior_L"}


def output_dir():
    argv = sys.argv
    if "--" in argv:
        rest = argv[argv.index("--") + 1:]
        if "--out" in rest:
            i = rest.index("--out")
            if i + 1 < len(rest):
                return rest[i + 1]
    raise SystemExit("usage: blender -b <miata.blend> --python render_miata_startup.py -- --out <dir>")


def under(obj, root):
    p = obj
    while p:
        if p == root:
            return True
        p = p.parent
    return False


def make_material(name, color, metallic, roughness, coat=0.0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")

    def set_input(key, value):
        if key in bsdf.inputs:
            bsdf.inputs[key].default_value = value

    set_input("Base Color", (*color, 1.0))
    set_input("Metallic", metallic)
    set_input("Roughness", roughness)
    if coat:
        set_input("Coat Weight", coat)
        set_input("Coat Roughness", 0.05)
    return mat


def main():
    out_dir = output_dir()
    os.makedirs(out_dir, exist_ok=True)

    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.resolution_x = RENDER_W
    scene.render.resolution_y = RENDER_H
    scene.render.resolution_percentage = 100
    scene.render.film_transparent = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    # Noise from EEVEE's raytraced glossy paths reads as white speckles on the
    # paint at sprite scale; direct studio lights are cleaner and faster here.
    scene.eevee.taa_render_samples = 64
    scene.eevee.use_raytracing = False
    scene.eevee.use_shadows = False

    miata = bpy.data.objects.get("Miata")
    if not miata:
        raise SystemExit("Miata root empty not found in the .blend")

    for obj in bpy.data.objects:
        if obj.type not in ("MESH", "CURVE"):
            continue
        if obj.name.startswith("Garage") or obj.name.startswith("Ref_"):
            obj.visible_camera = False
        elif "Guide" in obj.name:
            obj.hide_render = True
            obj.visible_camera = False
        elif obj.name in EXCLUDE:
            obj.hide_render = True
            obj.visible_camera = False
        elif under(obj, miata) or obj.name == "Body_Badge_Rear":
            obj.hide_render = False
            obj.visible_camera = True

    # The rear badge is not parented to the car root in the source file.
    badge = bpy.data.objects.get("Body_Badge_Rear")
    if badge and badge.parent is None:
        badge.parent = miata
        badge.matrix_parent_inverse = miata.matrix_world.inverted()

    paint = make_material("MX5ShowcasePaint", (0.02, 0.11, 0.38), 0.82, 0.24, 0.9)
    glass = make_material("MX5ShowcaseGlass", (0.006, 0.016, 0.032), 0.55, 0.07, 0.5)
    for obj in bpy.data.objects:
        if obj.type == "MESH" and under(obj, miata):
            for slot in obj.material_slots:
                if not slot.material:
                    continue
                if slot.material.name == "Body":
                    slot.material = paint
                elif slot.material.name == "Glass_Car":
                    slot.material = glass

    cam_data = bpy.data.cameras.new("SpriteCamera")
    cam = bpy.data.objects.new("SpriteCamera", cam_data)
    scene.collection.objects.link(cam)
    cam.location = (1.45, -2.0, 0.62)
    target = Vector((0.0, 0.05, 0.02))
    cam.rotation_euler = (target - Vector(cam.location)).to_track_quat("-Z", "Y").to_euler()
    cam_data.lens = 55
    scene.camera = cam

    def area(name, loc, energy, size, color):
        light_data = bpy.data.lights.new(name, "AREA")
        light_data.energy = energy
        light_data.size = size
        light_data.color = color
        light = bpy.data.objects.new(name, light_data)
        scene.collection.objects.link(light)
        light.location = loc
        light.rotation_euler = (target - Vector(loc)).to_track_quat("-Z", "Y").to_euler()

    area("SpriteKey", (1.5, -1.6, 1.6), 300, 2.0, (0.85, 0.92, 1.0))
    area("SpriteFill", (-1.8, -1.0, 0.8), 110, 2.0, (0.55, 0.75, 1.0))
    area("SpriteRim", (-0.4, 1.8, 1.2), 260, 1.5, (0.35, 0.65, 1.0))

    try:
        for node in scene.world.node_tree.nodes:
            if node.type == "BACKGROUND":
                node.inputs["Strength"].default_value = max(node.inputs["Strength"].default_value, 0.4)
    except Exception:
        pass

    # Centre the car on its rotation axis rather than orbiting 5 cm around it.
    miata.location.y -= 0.05

    start = time.time()
    for i in range(FRAME_COUNT):
        miata.rotation_euler[2] = -2.0 * math.pi * i / FRAME_COUNT
        scene.render.filepath = os.path.join(out_dir, f"frame_{i:02d}.png")
        bpy.ops.render.render(write_still=True)
    print(f"[miata] rendered {FRAME_COUNT} frames in {time.time() - start:.1f}s to {out_dir}")


if __name__ == "__main__":
    main()
