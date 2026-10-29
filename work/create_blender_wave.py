"""Build a local, editable five-second PMX wave study with Blender 4.5.

Run with Blender's --background --factory-startup --python-exit-code 1
--python work/create_blender_wave.py -- --model MODEL --addon-source DIRECTORY
--output DIRECTORY [--render]. The addon source is MMD Tools v4.5.14; its
bundled OpenCC wheel is loaded locally. No Blender preferences are changed.
"""

import argparse
import hashlib
import json
import math
import sys
import zipfile
from pathlib import Path

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Quaternion, Vector


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--addon-source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--render', action='store_true')
    parser.add_argument('--qa-only', action='store_true')
    return parser.parse_args(sys.argv[sys.argv.index('--') + 1:])


def smooth(value):
    value = max(0.0, min(1.0, value))
    return value * value * (3.0 - 2.0 * value)


def load_addon(source):
    sys.path.insert(0, str(source))
    dependencies = source / '.wave_dependencies'
    for wheel in (source / 'mmd_tools' / 'wheels').glob('*.whl'):
        with zipfile.ZipFile(wheel) as archive:
            archive.extractall(dependencies)
    sys.path.insert(0, str(dependencies))
    import mmd_tools
    mmd_tools.register()
    return mmd_tools


def pose_rotation(bone, orientation):
    """Convert an armature-space rotation into the bone's parent/rest space."""
    inherited = bone.bone.matrix_local.copy()
    if bone.parent:
        inherited = (bone.parent.matrix @
                     bone.parent.bone.matrix_local.inverted() @ inherited)
    bone.rotation_mode = 'QUATERNION'
    local = inherited.to_quaternion().inverted() @ orientation
    local.make_compatible(bone.rotation_quaternion)
    bone.rotation_quaternion = local
    bpy.context.view_layer.update()


def aim(bone, direction):
    rest = bone.bone.matrix_local.to_quaternion()
    swing = (rest @ Vector((0, 1, 0))).rotation_difference(Vector(direction).normalized())
    pose_rotation(bone, swing @ rest)


def direction_between(first, last, amount):
    first, last = first.normalized(), last.normalized()
    turn = first.rotation_difference(last)
    return Quaternion().slerp(turn, amount) @ first


def hand_orientation(bones, side, direction, palm_facing):
    """Use the actual finger spread to face the open palm toward the camera."""
    hand = bones[f'{side}手首']
    along = Vector(direction).normalized()
    rest_along = hand.bone.matrix_local.to_quaternion() @ Vector((0, 1, 0))
    across = (bones[f'{side}人指１'].bone.head_local -
              bones[f'{side}小指１'].bone.head_local).normalized()
    rest_normal = rest_along.cross(across).normalized()
    desired_normal = Vector(palm_facing)
    desired_normal -= along * desired_normal.dot(along)
    desired_normal.normalize()
    swing = rest_along.rotation_difference(along)
    normal = swing @ rest_normal
    twist_angle = math.atan2(along.dot(normal.cross(desired_normal)),
                            normal.dot(desired_normal))
    return Quaternion(along, twist_angle) @ swing @ hand.bone.matrix_local.to_quaternion()


def animate(armature, mesh):
    bones = {bone.mmd_bone.name_j: bone for bone in armature.pose.bones}
    required = ('右腕', '右ひじ', '右手首', '左腕', '左ひじ', '左手首', '頭', '上半身2')
    missing = [name for name in required if name not in bones]
    if missing:
        raise ValueError(f'Missing required bones: {missing}')
    animated = set()
    for frame in range(1, 151):
        bpy.context.scene.frame_set(frame)
        t = (frame - 1) / 30.0
        lift = smooth((t - 0.35) / 0.8) * (1.0 - smooth((t - 3.65) / 0.85))
        waving = smooth((t - 1.10) / 0.22) * (1.0 - smooth((t - 3.5) / 0.25))
        phase = 2 * math.pi * 1.5 * (t - 1.15)
        sway = math.sin(phase) * waving
        for name in ('上半身', '上半身2', '首', '頭'):
            bone = bones[name]
            bone.rotation_mode = 'QUATERNION'
            angle = {'上半身': 1.0, '上半身2': 1.2, '首': -1.5, '頭': -3.0}[name]
            bone.rotation_quaternion = Quaternion(Vector((0, 1, 0)), math.radians(angle) * lift)
            bone.keyframe_insert('rotation_quaternion', frame=frame, group=name)
            animated.add(name)
        bpy.context.view_layer.update()
        for side, sign in (('右', -1), ('左', 1)):
            rest_upper = Vector((sign * 0.29, -0.05, -0.956))
            raised_upper = Vector((sign * 0.95, -0.17, -0.26))
            amount = lift if side == '右' else 0.0
            aim(bones[f'{side}腕'], direction_between(rest_upper, raised_upper, amount))
            rest_lower = Vector((sign * 0.12, -0.10, -0.988))
            raised_lower = Vector((sign * (0.18 + 0.12 * sway), -0.16, 0.97))
            aim(bones[f'{side}ひじ'], direction_between(rest_lower, raised_lower, amount))
            neutral_hand = Vector((sign * 0.12, -0.09, -0.988))
            raised_hand = Vector((sign * (0.12 + 0.38 * sway), -0.09, 0.99))
            palm = (0, -1, 0) if side == '右' else (sign, -0.15, 0)
            neutral = hand_orientation(bones, side, neutral_hand, palm)
            raised = hand_orientation(bones, side, raised_hand, palm)
            pose_rotation(bones[f'{side}手首'], neutral.slerp(raised, amount))
            for part in ('腕', 'ひじ', '手首'):
                name = side + part
                bones[name].keyframe_insert('rotation_quaternion', frame=frame, group=name)
                animated.add(name)
    action = armature.animation_data.action
    action.name = 'Citlali_Wave_5s_30fps'
    for curve in action.fcurves:
        for point in curve.keyframe_points:
            point.interpolation = 'LINEAR'
    armature['animation_notes'] = 'Right hand greeting: relaxed / raise / wave / lower / relaxed. 150 frames at 30 fps.'
    # Imported face shape keys are retained for later editing.
    if mesh.data.shape_keys:
        keys = mesh.data.shape_keys.key_blocks
        blink = next((key for key in keys if key.name in ('まばたき', '瞬き')), None)
        smile = next((key for key in keys if key.name in ('口角上げ', '微笑み')), None)
        if smile:
            for frame, value in ((1, 0.0), (35, 0.22), (112, 0.22), (138, 0.0), (150, 0.0)):
                smile.value = value
                smile.keyframe_insert('value', frame=frame)
        if blink:
            for frame, value in ((1, 0), (55, 0), (58, 1), (61, 0), (150, 0)):
                blink.value = value
                blink.keyframe_insert('value', frame=frame)
    return sorted(animated)


def setup_scene():
    scene = bpy.context.scene
    scene.render.engine = 'BLENDER_EEVEE_NEXT'
    scene.eevee.taa_render_samples = 24
    scene.render.resolution_x = 768
    scene.render.resolution_y = 960
    scene.render.resolution_percentage = 100
    scene.render.fps = 30
    scene.frame_start, scene.frame_end = 1, 150
    scene.render.film_transparent = True
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGBA'
    scene.render.image_settings.color_depth = '8'
    scene.view_settings.view_transform = 'Standard'
    scene.view_settings.look = 'None'
    scene.world.use_nodes = True
    scene.world.node_tree.nodes['Background'].inputs['Color'].default_value = (0.72, 0.76, 0.85, 1)
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0.65
    camera_data = bpy.data.cameras.new('Full_Body_Camera')
    camera = bpy.data.objects.new('Full_Body_Camera', camera_data)
    scene.collection.objects.link(camera)
    camera.location = (0, -6, 1.15)
    target = Vector((0, 0, 1.00))
    camera.rotation_euler = (target - camera.location).to_track_quat('-Z', 'Y').to_euler()
    camera.data.type = 'ORTHO'
    camera.data.ortho_scale = 2.25
    scene.camera = camera
    for name, location, energy, size, color in (
        ('Key_softbox', (-2.0, -3.0, 3.4), 110, 4.0, (1.0, 0.94, 0.90)),
        ('Fill_softbox', (2.0, -2.0, 2.2), 65, 3.0, (0.86, 0.90, 1.0)),
        ('Hair_rim', (0.5, 1.5, 3.0), 90, 2.0, (1.0, 0.86, 0.98)),
    ):
        data = bpy.data.lights.new(name, 'AREA')
        data.energy, data.shape, data.size, data.color = energy, 'DISK', size, color
        obj = bpy.data.objects.new(name, data)
        scene.collection.objects.link(obj)
        obj.location = location
        obj.rotation_euler = (Vector((0, 0, 1.2)) - obj.location).to_track_quat('-Z', 'Y').to_euler()
    for area in bpy.context.screen.areas if bpy.context.screen else []:
        if area.type == 'VIEW_3D':
            area.spaces.active.region_3d.view_perspective = 'CAMERA'
            area.spaces.active.shading.type = 'MATERIAL'
    return scene


def check_geometry(scene, mesh, armature):
    bounds = []
    endpoints = []
    previous = {}
    maximum_step = 0.0
    for frame in range(1, 151):
        scene.frame_set(frame)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        obj = mesh.evaluated_get(depsgraph)
        points = [world_to_camera_view(scene, scene.camera, obj.matrix_world @ Vector(point))
                  for point in obj.bound_box]
        entry = {'frame': frame, 'left': min(p.x for p in points),
                 'right': max(p.x for p in points), 'bottom': min(p.y for p in points),
                 'top': max(p.y for p in points)}
        if not (0 < entry['left'] < entry['right'] < 1 and
                0 < entry['bottom'] < entry['top'] < 1):
            raise ValueError(f'Camera crops model: {entry}')
        bounds.append(entry)
        for bone in armature.pose.bones:
            rotation = bone.matrix.to_quaternion()
            if bone.name in previous:
                step = rotation.rotation_difference(previous[bone.name]).angle
                step = min(step, 2 * math.pi - step)
                maximum_step = max(maximum_step, step)
            previous[bone.name] = rotation
        if frame in (1, 150):
            endpoints.append([list(bone.matrix) for bone in armature.pose.bones])
    endpoint_error = max(abs(a - b) for first, last in zip(*endpoints)
                         for row_a, row_b in zip(first, last) for a, b in zip(row_a, row_b))
    if endpoint_error > 1e-5:
        raise ValueError(f'Start/end pose mismatch: {endpoint_error}')
    if maximum_step > math.radians(15):
        raise ValueError(f'Pose discontinuity: {math.degrees(maximum_step):.2f} degrees/frame')
    return {'frames_checked': len(bounds), 'camera_bounds': bounds,
            'endpoint_matrix_max_difference': endpoint_error,
            'maximum_bone_step_degrees': math.degrees(maximum_step)}


def main():
    args = arguments()
    args.output.mkdir(parents=True, exist_ok=True)
    load_addon(args.addon_source)
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    bpy.ops.mmd_tools.import_model(filepath=str(args.model), scale=0.1,
                                  types={'MESH', 'ARMATURE', 'MORPHS'}, log_level='WARNING')
    armature = next(obj for obj in bpy.context.scene.objects if obj.type == 'ARMATURE')
    mesh = next(obj for obj in bpy.context.scene.objects if obj.type == 'MESH')
    scene = setup_scene()
    animated = animate(armature, mesh)
    report = check_geometry(scene, mesh, armature)
    report.update({'model': str(args.model), 'model_sha256': hashlib.sha256(args.model.read_bytes()).hexdigest(),
                   'blender_version': bpy.app.version_string, 'mmd_tools_version': '4.5.14',
                   'fps': 30, 'frames': 150, 'duration_seconds': 5.0, 'animated_bones': animated,
                   'resolution': [768, 960], 'textures': len(bpy.data.images),
                   'model_credits': 'miHoYo; model adaptation: 观海. Original model readme applies; local use only.'})
    bpy.ops.object.select_all(action='DESELECT')
    armature.select_set(True)
    bpy.context.view_layer.objects.active = armature
    scene.frame_set(1)
    bpy.ops.file.pack_all()
    missing = [image.filepath for image in bpy.data.images if image.source == 'FILE' and not image.packed_file]
    if missing:
        raise ValueError(f'Unpacked/missing textures: {missing}')
    scene.render.filepath = str(args.output / 'frames' / 'wave_')
    bpy.ops.wm.save_as_mainfile(filepath=str(args.output / 'Citlali_Wave_5s.blend'))
    bpy.ops.mmd_tools.export_vmd(filepath=str(args.output / 'Citlali_Wave_5s.vmd'),
                              scale=10, use_frame_range=True, log_level='WARNING')
    (args.output / 'validation.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    qa = args.output / 'qa'
    qa.mkdir(exist_ok=True)
    scene.render.resolution_percentage = 60
    for frame in (1, 36, 56, 66, 86, 111, 132, 150):
        scene.frame_set(frame)
        scene.render.filepath = str(qa / f'pose_{frame:03d}.png')
        bpy.ops.render.render(write_still=True)
    scene.render.resolution_percentage = 100
    scene.render.filepath = str(args.output / 'frames' / 'wave_')
    scene.frame_set(1)
    if args.render and not args.qa_only:
        (args.output / 'frames').mkdir(exist_ok=True)
        bpy.ops.render.render(animation=True)
    print('WAVE_COMPLETE', args.output)


if __name__ == '__main__':
    main()
