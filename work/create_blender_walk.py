"""Create a five-second walk with MMD knee constraints and a clean viewport.

Blender --background --factory-startup --python-exit-code 1 --python
work/create_blender_walk.py -- --model PMX --addon-source MMD_TOOLS --output DIR
Add --render after inspecting the multi-view contact poses.
"""

import argparse
from array import array
import hashlib
import json
import math
import sys
from pathlib import Path

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Matrix, Quaternion, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from create_blender_wave import load_addon, pose_rotation, setup_scene

FPS = 30
FRAMES = 150
SPEED = 0.55
CYCLE = 1.0
STANCE = 0.60


def smooth(value):
    value = max(0.0, min(1.0, value))
    return value * value * (3 - 2 * value)


def curve_between(start, end, initial_speed, final_speed, time, duration):
    return ((2*time**3 - 3*time**2 + 1)*start +
            (time**3 - 2*time**2 + time)*initial_speed*duration +
            (-2*time**3 + 3*time**2)*end +
            (time**3 - time**2)*final_speed*duration)


def foot_motion(phase):
    distance = SPEED * CYCLE * STANCE
    if phase < STANCE:
        position = -distance/2 + SPEED*CYCLE*phase
        height = 0.0
        heel = -8 * (1-smooth(phase/0.10))
        push = 12 * smooth((phase-0.45)/0.15)
        roll = math.radians(heel + push)
    else:
        u = (phase-STANCE)/(1-STANCE)
        position = curve_between(distance/2, -distance/2, SPEED, SPEED,
                                 u, CYCLE*(1-STANCE))
        height = 0.095 * math.sin(math.pi*u)**2
        roll = math.radians(12*(1-smooth(u/0.42)) - 8*smooth((u-0.65)/0.35))
    return position, height, roll


def set_control(bone, head, orientation):
    bone.rotation_mode = 'QUATERNION'
    desired = Matrix.LocRotScale(Vector(head), orientation, Vector((1, 1, 1)))
    bone.matrix = desired
    bpy.context.view_layer.update()


def hand_axes(bones, side):
    hand = bones[side+'手首']
    along = (hand.bone.tail_local-hand.bone.head_local).normalized()
    spread = (bones[side+'人指１'].bone.head_local -
              bones[side+'小指１'].bone.head_local).normalized()
    normal = along.cross(spread).normalized() * (1 if side == '左' else -1)
    thumb = bones[side+'親指０'].bone.head_local-hand.bone.head_local
    thumb -= along*thumb.dot(along)
    inverse = hand.bone.matrix_local.to_quaternion().inverted()
    return inverse @ normal, inverse @ thumb.normalized()


def collect_soles(mesh, bones):
    result = {}
    for side, sign in (('左', 1), ('右', -1)):
        group_names = {bones[side+name].name for name in ('足首D', '足先EX', '足首', 'つま先')}
        indices = {group.index for group in mesh.vertex_groups if group.name in group_names}
        vertices = [vertex.co.copy() for vertex in mesh.data.vertices
                    if vertex.co.x*sign > 0 and vertex.co.z < 0.08 and
                    any(group.group in indices and group.weight > 0.25 for group in vertex.groups)]
        if len(vertices) < 20:
            raise ValueError(f'Could not find sole vertices: {side}: {len(vertices)}')
        result[side] = vertices
    return result


def make_animation(armature, mesh, root):
    bones = {bone.mmd_bone.name_j: bone for bone in armature.pose.bones}
    soles = collect_soles(mesh, bones)
    axes = {side: hand_axes(bones, side) for side in ('左', '右')}
    rest = {name: bone.bone.matrix_local.copy() for name, bone in bones.items()}
    for bone in armature.pose.bones:
        for constraint in bone.constraints:
            if constraint.type == 'IK':
                constraint.use_stretch = False
    report = {'frames': [], 'handedness': 'Left palm = along cross finger spread; right palm = its negative.',
              'forward_axis': '-Y', 'root_speed_m_per_second': SPEED,
              'root_travel_m': SPEED*5, 'cycle_seconds': CYCLE, 'stance_fraction': STANCE,
              'source_sole_vertex_counts': {key: len(value) for key, value in soles.items()}}
    animated = set()
    for frame in range(1, FRAMES+2):
        bpy.context.scene.frame_set(frame)
        time = (frame-1)/FPS
        phase = (time/CYCLE) % 1.0
        a = 2*math.pi*phase
        root.location.y = -SPEED*time
        root.keyframe_insert('location', frame=frame)
        groove = bones['グルーブ']
        displacement = Vector((0.012*math.sin(a), 0, -0.016-0.010*math.cos(2*a)))
        groove.location = rest['グルーブ'].to_quaternion().inverted() @ displacement
        groove.keyframe_insert('location', frame=frame, group='Pelvis translation')
        bpy.context.view_layer.update()
        for name, yaw, roll, lean in (
            ('下半身', 2.8*math.cos(a), 1.5*math.sin(a), 0),
            ('上半身', -1.0*math.cos(a), -0.6*math.sin(a), 1.8),
            ('上半身2', -2.0*math.cos(a), -0.7*math.sin(a), 0.8),
            ('首', 0, 0, -0.5), ('頭', 0, 0, -0.5),
        ):
            rotation = (Quaternion((0, 0, 1), math.radians(yaw)) @
                        Quaternion((0, 1, 0), math.radians(roll)) @
                        Quaternion((1, 0, 0), math.radians(lean)))
            pose_rotation(bones[name], rotation @ rest[name].to_quaternion())
            bones[name].keyframe_insert('rotation_quaternion', frame=frame, group=name)
            animated.add(name)
        frame_report = {'frame': frame, 'feet': {}, 'hands': {}}
        for side, sign, shift in (('右', -1, 0), ('左', 1, 0.5)):
            u = (phase+shift) % 1.0
            y, clearance, roll = foot_motion(u)
            ankle = bones[side+'足首'].bone.head_local
            rotation = Quaternion((1, 0, 0), roll)
            # Ground the actual shoe vertices, rather than guessing an ankle height.
            lowest = min((rotation @ (point-ankle)).z for point in soles[side])
            target = Vector((sign*0.075, ankle.y+y, -lowest+clearance+0.003))
            if u >= STANCE:
                target.x += sign*0.008*math.sin(math.pi*(u-STANCE)/(1-STANCE))**2
            control = bones[side+'足ＩＫ']
            set_control(control, target, rotation @ rest[side+'足ＩＫ'].to_quaternion())
            control.keyframe_insert('location', frame=frame, group=side+' foot IK')
            control.keyframe_insert('rotation_quaternion', frame=frame, group=side+' foot IK')
            animated.add(side+'足ＩＫ')
            # Swing the shoulder and flex the elbow in the same forward/backward plane.
            # Keep wrist and twist bones in their anatomical rest relation to the forearm.
            leg_forward = math.cos(2*math.pi*u)
            shoulder_swing = math.radians(13.0*leg_forward)
            elbow_flex = math.radians(10.0 + 3.0*(1-leg_forward)/2)
            for part, extra in (('腕', 0.0), ('ひじ', -elbow_flex)):
                bone = bones[side+part]
                rest_direction = rest[side+part].to_quaternion() @ Vector((0, 1, 0))
                down = Vector((sign*0.20, 0, -0.98)).normalized()
                relaxed = rest_direction.rotation_difference(down) @ rest[side+part].to_quaternion()
                pose_rotation(bone, Quaternion((1, 0, 0), shoulder_swing+extra) @ relaxed)
                bone.keyframe_insert('rotation_quaternion', frame=frame, group=side+part)
                animated.add(side+part)
            wrist = bones[side+'手首']
            wrist.rotation_mode = 'QUATERNION'
            wrist.rotation_quaternion = (1, 0, 0, 0)
            wrist.keyframe_insert('rotation_quaternion', frame=frame, group=side+'手首')
            animated.add(side+'手首')
            bpy.context.view_layer.update()
            hip, knee, actual_ankle = (bones[side+part].head.copy() for part in ('足', 'ひざ', '足首'))
            line = actual_ankle-hip
            projection = hip + line*((knee-hip).dot(line)/line.length_squared)
            knee_forward = -(knee-projection).y
            error = (actual_ankle-target).length
            upper = (knee-hip).normalized()
            lower = (actual_ankle-knee).normalized()
            flexion = math.degrees(upper.angle(lower))
            palm_local, thumb_local = axes[side]
            palm = wrist.matrix.to_quaternion() @ palm_local
            thumb = wrist.matrix.to_quaternion() @ thumb_local
            frame_report['feet'][side] = {'phase': u, 'stance': u < STANCE,
                'ankle_target_error_m': error, 'knee_forward_m': knee_forward,
                'knee_flexion_degrees': flexion, 'ankle': list(actual_ankle),
                'target_clearance_m': clearance, 'foot_roll_degrees': math.degrees(roll)}
            frame_report['hands'][side] = {'palm_inward_dot': palm.dot(Vector((-sign, 0, 0))),
                'thumb_forward_dot': thumb.dot(Vector((0, -1, 0))), 'palm': list(palm)}
            if error > 0.006 or knee_forward < -0.002 or not 0.5 < flexion < 90:
                raise ValueError(f'Leg anatomy or IK problem: frame {frame}, {side}: {frame_report["feet"][side]}')
            if frame_report['hands'][side]['palm_inward_dot'] < 0.70 or frame_report['hands'][side]['thumb_forward_dot'] < 0.60:
                raise ValueError(f'Hand faces the wrong way: frame {frame}, {side}: {frame_report["hands"][side]}')
        report['frames'].append(frame_report)
    for obj in (armature, root):
        for curve in obj.animation_data.action.fcurves:
            for point in curve.keyframe_points:
                point.interpolation = 'LINEAR'
    armature.animation_data.action.name = 'Citlali_Walk_5s_30fps'
    root.animation_data.action.name = 'Forward_travel_0.55mps'
    if mesh.data.shape_keys:
        blink = mesh.data.shape_keys.key_blocks.get('まばたき')
        if blink:
            for frame, value in ((1, 0), (51, 0), (54, 1), (57, 0), (112, 0), (115, 1), (118, 0), (151, 0)):
                blink.value = value
                blink.keyframe_insert('value', frame=frame)
    report['animated_bones'] = sorted(animated)
    return report


def clean_presentation(armature, mesh):
    bpy.ops.object.select_all(action='DESELECT')
    for obj in bpy.context.scene.objects:
        if obj.type != 'MESH':
            obj.hide_set(True)
        if obj.type == 'ARMATURE':
            obj.show_in_front = False
        obj.show_wire = False
        obj.show_all_edges = False
    mesh.hide_set(False)
    bpy.context.view_layer.objects.active = mesh
    for material in mesh.data.materials:
        material.mmd_material.enabled_toon_edge = False
    bpy.context.scene.render.use_freestyle = False
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == 'VIEW_3D':
                view = area.spaces.active
                view.overlay.show_overlays = False
                view.show_gizmo = False
                view.region_3d.view_perspective = 'CAMERA'
                view.shading.type = 'MATERIAL'


def bake_model_only(scene, source_mesh):
    """Bake all evaluated vertices to absolute shape keys and remove the rig.

    This preserves the five-second deformation, UVs, materials and blinking in
    a self-contained file. No bone, controller, empty or driver is needed.
    """
    scene.frame_set(1)
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = source_mesh.evaluated_get(depsgraph)
    data = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True, depsgraph=depsgraph)
    model = bpy.data.objects.new('Citlali_Walking_Model', data)
    scene.collection.objects.link(model)
    model.matrix_world = evaluated.matrix_world.copy()
    basis = model.shape_key_add(name='Walk_001', from_mix=False)
    data.shape_keys.use_relative = False
    basis.interpolation = 'KEY_LINEAR'
    data.shape_keys.eval_time = basis.frame
    data.shape_keys.keyframe_insert('eval_time', frame=1)
    model.keyframe_insert('location', frame=1)
    coordinates = array('f', [0.0]) * (len(data.vertices)*3)
    maximum_error = 0.0
    for frame in range(2, FRAMES+2):
        scene.frame_set(frame)
        evaluated = source_mesh.evaluated_get(bpy.context.evaluated_depsgraph_get())
        evaluated.data.vertices.foreach_get('co', coordinates)
        key = model.shape_key_add(name=f'Walk_{frame:03d}', from_mix=False)
        key.data.foreach_set('co', coordinates)
        key.interpolation = 'KEY_LINEAR'
        data.shape_keys.eval_time = key.frame
        data.shape_keys.keyframe_insert('eval_time', frame=frame)
        model.matrix_world = evaluated.matrix_world.copy()
        model.keyframe_insert('location', frame=frame)
    for owner in (model, data.shape_keys):
        for curve in owner.animation_data.action.fcurves:
            for point in curve.keyframe_points:
                point.interpolation = 'LINEAR'
    for frame in (1, 8, 16, 24, 54, 115, 150, 151):
        scene.frame_set(frame)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        original = source_mesh.evaluated_get(depsgraph)
        baked = model.evaluated_get(depsgraph)
        maximum_error = max(maximum_error, max((a.co-b.co).length for a, b in zip(original.data.vertices, baked.data.vertices)))
    if maximum_error > 1e-5:
        raise ValueError(f'Baked model differs from evaluated rig: {maximum_error}')
    for obj in list(scene.objects):
        if obj.type in {'CAMERA', 'LIGHT'}:
            obj.parent = model
        elif obj != model:
            bpy.data.objects.remove(obj, do_unlink=True)
    scene.frame_set(1)
    bpy.context.view_layer.objects.active = model
    model.select_set(False)
    return model, {'baked_pose_max_error_m': maximum_error, 'baked_mesh_keys': len(data.shape_keys.key_blocks),
                   'clean_export_armatures': sum(obj.type == 'ARMATURE' for obj in scene.objects),
                   'clean_export_controllers': sum(obj.type == 'EMPTY' for obj in scene.objects)}


def validate_mesh(scene, mesh):
    bounds = []
    snapshots = []
    for frame in range(1, FRAMES+2):
        scene.frame_set(frame)
        evaluated = mesh.evaluated_get(bpy.context.evaluated_depsgraph_get())
        points = [world_to_camera_view(scene, scene.camera, evaluated.matrix_world @ Vector(corner))
                  for corner in evaluated.bound_box]
        box = [min(point.x for point in points), min(point.y for point in points),
               max(point.x for point in points), max(point.y for point in points)]
        if not (0 < box[0] < box[2] < 1 and 0 < box[1] < box[3] < 1):
            raise ValueError(f'Camera crops model at frame {frame}: {box}')
        if frame in (1, FRAMES+1):
            snapshots.append([vertex.co.copy() for vertex in evaluated.data.vertices])
        bounds.append(box)
    seam = max((first-last).length for first, last in zip(*snapshots))
    if seam > 0.001:
        raise ValueError(f'Walk cycle geometry seam: {seam}')
    return {'camera_bounds': bounds, 'loop_mesh_max_error_m': seam}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model', required=True, type=Path)
    parser.add_argument('--addon-source', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--render', action='store_true')
    parser.add_argument('--skip-qa', action='store_true')
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    args.output.mkdir(exist_ok=True, parents=True)
    load_addon(args.addon_source)
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    bpy.ops.mmd_tools.import_model(filepath=str(args.model), scale=0.1,
                                  types={'MESH', 'ARMATURE', 'MORPHS'}, log_level='WARNING')
    armature = next(obj for obj in bpy.context.scene.objects if obj.type == 'ARMATURE')
    mesh = next(obj for obj in bpy.context.scene.objects if obj.type == 'MESH')
    root = armature.parent
    scene = setup_scene()
    scene.camera.location = (3.2, -6, 1.60)
    scene.camera.rotation_euler = (Vector((0, 0, 1))-scene.camera.location).to_track_quat('-Z', 'Y').to_euler()
    scene.camera.parent = root
    scene.camera.data.ortho_scale = 2.30
    scene.eevee.taa_render_samples = 24
    for obj in scene.objects:
        if obj.type == 'LIGHT':
            obj.parent = root
    report = make_animation(armature, mesh, root)
    report.update(validate_mesh(scene, mesh))
    report.update({'model': str(args.model), 'model_sha256': hashlib.sha256(args.model.read_bytes()).hexdigest(),
                   'blender_version': bpy.app.version_string, 'mmd_tools_version': '4.5.14',
                   'fps': FPS, 'rendered_frame_count': FRAMES, 'duration_seconds': 5.0,
                   'resolution': [768, 960], 'credits': 'miHoYo; model adaptation: 观海. Local use only.',
                   'presentation': 'Only the textured character; hidden skeleton, controllers, wire overlays and outlines.'})
    clean_presentation(armature, mesh)
    scene.frame_set(1)
    scene.render.filepath = str(args.output/'frames'/'walk_')
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(args.output/'Citlali_Walk_5s_Rig.blend'))
    mesh, baked_report = bake_model_only(scene, mesh)
    report.update(baked_report)
    bpy.ops.wm.save_as_mainfile(filepath=str(args.output/'Citlali_Walk_5s.blend'), compress=True)
    (args.output/'validation.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    qa = args.output/'qa'
    qa.mkdir(exist_ok=True)
    camera = scene.camera
    initial = camera.location.copy(), camera.rotation_euler.copy()
    scene.render.resolution_percentage = 60
    views = () if args.skip_qa else (('main', initial[0]), ('side', Vector((6, 0, 1.45))), ('front', Vector((0, -6, 1.45))))
    for view, position in views:
        camera.location = position
        camera.rotation_euler = (Vector((0, 0, 1))-position).to_track_quat('-Z', 'Y').to_euler()
        for frame in (1, 9, 16, 24):
            scene.frame_set(frame)
            scene.render.filepath = str(qa/f'{view}_{frame:03d}.png')
            bpy.ops.render.render(write_still=True)
    camera.location, camera.rotation_euler = initial
    scene.render.resolution_percentage = 100
    scene.render.filepath = str(args.output/'frames'/'walk_')
    scene.frame_set(1)
    if args.render:
        (args.output/'frames').mkdir(exist_ok=True)
        bpy.ops.render.render(animation=True)
    print('WALK_COMPLETE', args.output)


if __name__ == '__main__':
    main()
