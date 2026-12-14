"""Independently validate the scoped idle-blue WebP cleanup against a backup.

Only the verified local removal mask may change, every removed pixel must
become zero RGBA, and all retained bytes and frame timings must stay exact.
The geometry limits and foreground guards below do not use repair constants.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from checksums import digest

ROOT = Path(__file__).resolve().parents[1]
for dependency in (ROOT / 'work/sources/drag-deps',):
    if dependency.is_dir():
        sys.path.insert(0, str(dependency))

import numpy as np
from PIL import Image

REPAIR_IMPORT_SHA256 = hashlib.sha256(
    (ROOT / 'work/repair_standing_blue.py').read_bytes()
).hexdigest()
from repair_standing_blue import standing_blue_mask

EXPECTED = {'standing': (153, 2549), 'reading': (816, 13599), 'drinking': (945, 15749)}
PROTECTED_BOXES = {
    'eyes': (420, 150, 476, 179),
    'chest_cyan_brooch': (437, 225, 460, 244),
    'front_pendant': (433, 372, 462, 415),
    'left_hip_ornament': (350, 350, 415, 448),
    'right_hip_ornament': (480, 350, 550, 448),
}
# Original-canvas probes were independently inspected against the OBS source.
CANONICAL_PROBES = {
    'chest_cyan_brooch': (447, 233),
    'left_cyan_eye': (434, 167),
    'right_cyan_eye': (463, 168),
    'white_sleeve': (502, 260),
    'pink_hair': (516, 260),
}
FRAME_PROBES = (
    ('standing', range(63, 68), 'idle_white_sleeve', (506, 244)),
    ('standing', (37,), 'late_pale_violet_hair_edge', (522, 292)),
    ('standing', range(34, 40), 'late_star_skin_edge_a', (515, 296)),
    ('standing', range(34, 40), 'late_star_skin_edge_b', (515, 297)),
    ('drinking', (5,), 'drinking_nearwhite_sleeve', (506, 248)),
)
BACKGROUND_PROBES = (
    ('standing', 0, 510, 254),
    ('standing', 0, 525, 290),
    ('standing', 24, 508, 254),
    ('standing', 24, 526, 249),
    ('standing', 28, 509, 254),
    ('standing', 28, 529, 265),
    ('standing', 120, 488, 201),
    ('reading', 11, 487, 203),
    ('standing', 37, 522, 291),
    ('standing', 37, 521, 292),
)
PILLOW_PROBES = {
    'reading': (676, (550, 300, 755, 470), 6000),
    'drinking': (833, (343, 485, 525, 590), 4000),
}


def rectangle(mask, box):
    x, y, right, bottom = box
    mask[y:bottom, x:right] = True


def independent_scope(index, with_star):
    scope = np.zeros((720, 840), bool)
    for box in ((500, 240, 535, 305), (483, 192, 494, 216), (398, 194, 411, 214)):
        rectangle(scope, box)
    star = np.zeros_like(scope)
    if with_star and 22 <= index <= 33:
        rectangle(star, (505, 240, 560, 280))
        scope |= star
    if with_star and 34 <= index <= 39:
        rectangle(star, (515, 274, 530, 298))
        scope |= star
    return scope, star


def check_frame(before, after, name, index, count):
    editable = name == 'standing' or index < 12 or index >= count - 12
    if not editable:
        assert np.array_equal(before, after), (name, index, 'non-endpoint frame changed')
        return {'frame': index, 'removed_pixels': 0, 'removed_alpha_sum': 0, 'changed_box': None}
    mask = standing_blue_mask(before, index if name == 'standing' else None)
    scope, star = independent_scope(index, name == 'standing')
    assert not (mask & ~scope).any(), (
        name,
        index,
        'repair mask escaped independently bounded scope',
    )
    expected = before.copy()
    expected[mask] = 0
    assert np.array_equal(expected, after), (
        name,
        index,
        'candidate is not the exact scoped zero-RGBA deletion',
    )
    changed = np.any(before != after, axis=2)
    assert np.array_equal(changed, mask), (name, index, 'unexpected removal/missing deletion')
    assert np.array_equal(before[~mask], after[~mask]), (name, index, 'retained RGBA bytes changed')
    rgb = before[:, :, :3].astype('int16')
    near_white = (rgb.min(axis=2) > 180) & (rgb.max(axis=2) - rgb.min(axis=2) < 45)
    sleeve_scope = np.zeros_like(mask)
    rectangle(sleeve_scope, (500, 240, 535, 305))
    assert not (mask & near_white & sleeve_scope & ~star).any(), (
        name,
        index,
        'true near-white cloth may not be deleted',
    )
    r, g, b = rgb.transpose(2, 0, 1)
    warm_skin = (r > 170) & (r - g > 8) & (r - b > 10) & (before[:, :, 3] > 0)
    assert not (mask & warm_skin).any(), (name, index, 'warm skin was deleted')
    hair = (r > g + 12) & (b > g + 5) & (before[:, :, 3] > 32) & scope
    assert not (mask & hair).any(), (name, index, 'warm pink/violet hair was deleted')
    weak_violet = (r > g + 1) & (b > g + 5) & (before[:, :, 3] > 0) & star
    assert not (mask & weak_violet).any(), (name, index, 'pale lavender hair edge was deleted')
    for label, (x, y, right, bottom) in PROTECTED_BOXES.items():
        assert np.array_equal(before[y:bottom, x:right], after[y:bottom, x:right]), (
            name,
            index,
            label,
        )
    # Fixed pixel positions are meaningful at the common canonical only.
    # Moving hair can expose real sky at the same coordinate in other frames.
    if index in (0, count - 1):
        for label, (x, y) in CANONICAL_PROBES.items():
            assert np.array_equal(before[y, x], after[y, x]), (name, index, label, x, y)
    for animation, indices, label, (x, y) in FRAME_PROBES:
        if name == animation and index in indices:
            assert np.array_equal(before[y, x], after[y, x]), (name, index, label, x, y)
    ys, xs = np.where(mask)
    return {
        'frame': index,
        'removed_pixels': int(mask.sum()),
        'removed_alpha_sum': int(before[:, :, 3][mask].sum()),
        'changed_box': [int(xs.min()), int(ys.min()), int(xs.max() + 1), int(ys.max() + 1)]
        if xs.size
        else None,
    }


def check_fault_rejection(before):
    from unittest.mock import patch

    base = standing_blue_mask(before, 0)
    rejected = []
    for label, (x, y) in (
        ('nearwhite_cloth', (502, 260)),
        ('scope_escape', (20, 20)),
        ('protected_eye', (434, 167)),
    ):
        wrong_mask = base.copy()
        wrong_mask[y, x] = True
        wrong_candidate = before.copy()
        wrong_candidate[wrong_mask] = 0
        with patch(__name__ + '.standing_blue_mask', return_value=wrong_mask):
            try:
                check_frame(before, wrong_candidate, 'standing', 0, 153)
            except AssertionError:
                rejected.append(label)
            else:
                raise AssertionError(('validator accepted an intentionally bad mask', label))
    return rejected


def validate(source, candidate, names=tuple(EXPECTED), output=None, merge=False):
    assert source.resolve() != candidate.resolve(), (
        'Use an immutable backup and a separate candidate directory'
    )
    output = output or (
        candidate.parent / 'validation.json'
        if candidate.name == 'assets'
        else candidate / 'validation.json'
    )
    report = {
        'source': str(source.resolve()),
        'candidate': str(candidate.resolve()),
        'repair_recipe_sha256': REPAIR_IMPORT_SHA256,
        'validation': 'exact zero-RGBA deletion within imported mask plus independent scope/foreground/probe guards',
        'independent_scope_xyxy': {
            'right_curl': [500, 240, 535, 305],
            'right_neck': [483, 192, 494, 216],
            'left_neck': [398, 194, 411, 214],
            'star': [505, 240, 560, 280],
            'star_frames_inclusive': [22, 33],
            'late_star': [515, 274, 530, 298],
            'late_star_frames_inclusive': [34, 39],
        },
        'animations': {},
        'protected_boxes_xyxy': PROTECTED_BOXES,
        'canonical_probes_xy': CANONICAL_PROBES,
        'frame_specific_probes': [
            {'animation': name, 'frames': list(indices), 'purpose': label, 'xy': list(xy)}
            for name, indices, label, xy in FRAME_PROBES
        ],
        'background_probes': [],
    }
    canonical = None
    with Image.open(source / 'standing-obs.webp') as source_idle:
        report['guard_fault_injection_rejected'] = check_fault_rejection(
            np.array(source_idle.convert('RGBA'))
        )
    for name in names:
        source_path, candidate_path = source / f'{name}-obs.webp', candidate / f'{name}-obs.webp'
        count, duration = EXPECTED[name]
        before_hash = digest(source_path)
        candidate_hash = digest(candidate_path)
        rows, durations, endpoints, pillow = [], [], {}, None
        with Image.open(source_path) as original, Image.open(candidate_path) as repaired:
            assert original.size == repaired.size == (840, 720), (name, 'canvas changed')
            assert original.n_frames == repaired.n_frames == count, (name, 'frame count changed')
            assert original.info.get('loop', 0) == repaired.info.get('loop', 0), (
                name,
                'loop metadata changed',
            )
            for index in range(count):
                original.seek(index)
                repaired.seek(index)
                before, after = (
                    np.array(original.convert('RGBA')),
                    np.array(repaired.convert('RGBA')),
                )
                alpha = after[:, :, 3]
                assert not (
                    alpha[:6].any() or alpha[-6:].any() or alpha[:, :6].any() or alpha[:, -6:].any()
                ), (name, index, 'six-pixel transparent margin lost')
                assert original.info['duration'] == repaired.info['duration'], (
                    name,
                    index,
                    'timing changed',
                )
                durations.append(repaired.info['duration'])
                rows.append(check_frame(before, after, name, index, count))
                if index in (0, count - 1):
                    endpoints[index] = after.copy()
                if name in PILLOW_PROBES and index == PILLOW_PROBES[name][0]:
                    _, (x, y, right, bottom), minimum = PILLOW_PROBES[name]
                    old_count = int((before[y:bottom, x:right, 3] > 128).sum())
                    new_count = int((after[y:bottom, x:right, 3] > 128).sum())
                    assert new_count > minimum and old_count == new_count, (
                        name,
                        index,
                        'complete pillow coverage changed',
                    )
                    pillow = {
                        'frame': index,
                        'roi_xyxy': [x, y, right, bottom],
                        'source_alpha_gt_128_pixels': old_count,
                        'candidate_alpha_gt_128_pixels': new_count,
                        'minimum_pixels_exclusive': minimum,
                    }
                for animation, frame, x, y in BACKGROUND_PROBES:
                    if animation == name and frame == index:
                        assert before[y, x, 3] > 0 and not after[y, x].any(), (
                            'confirmed source background remains',
                            name,
                            frame,
                            x,
                            y,
                        )
                        report['background_probes'].append(
                            {
                                'animation': name,
                                'frame': frame,
                                'x': x,
                                'y': y,
                                'source_rgba': before[y, x].tolist(),
                                'candidate_rgba': after[y, x].tolist(),
                            }
                        )
        assert sum(durations) == duration, (name, 'total duration changed')
        assert before_hash == digest(source_path), (
            name,
            'immutable source changed during validation',
        )
        assert candidate_hash == digest(candidate_path), (
            name,
            'candidate changed during validation',
        )
        assert np.array_equal(endpoints[0], endpoints[count - 1]), (
            name,
            'loop canonical endpoints differ',
        )
        if canonical is None:
            canonical = endpoints[0]
        assert np.array_equal(endpoints[0], canonical), (name, 'shared canonical start differs')
        assert np.array_equal(endpoints[count - 1], canonical), (
            name,
            'shared canonical end differs',
        )
        report['animations'][name] = {
            'frames': count,
            'duration_ms': sum(durations),
            'repair_recipe_sha256': REPAIR_IMPORT_SHA256,
            'source_sha256': before_hash,
            'candidate_sha256': candidate_hash,
            'candidate_bytes': candidate_path.stat().st_size,
            'changed_frames': sum(row['removed_pixels'] > 0 for row in rows),
            'removed_pixels': sum(row['removed_pixels'] for row in rows),
            'all_retained_rgba_exact': True,
            'all_timings_exact': True,
            'all_six_pixel_alpha_margins_transparent': True,
            'complete_pillow_probe': pillow,
            'independent_foreground_guards_exact': True,
            'canonical_start_and_end_exact': True,
            'frames_checked': rows,
        }
        print(name, count, 'frames passed independent validation', flush=True)
    report['canonical_rgba_sha256'] = hashlib.sha256(canonical.tobytes()).hexdigest()
    if merge:
        previous = json.loads(output.read_text(encoding='utf-8'))
        assert (
            previous['source'] == report['source'] and previous['candidate'] == report['candidate']
        ), 'Cannot merge different validation roots'
        assert previous['canonical_rgba_sha256'] == report['canonical_rgba_sha256'], (
            'Merged canonical endpoint differs'
        )
        for name, spec in previous['animations'].items():
            if name not in report['animations']:
                assert digest(source / f'{name}-obs.webp') == spec['source_sha256'], (
                    name,
                    'previously validated source changed',
                )
                assert digest(candidate / f'{name}-obs.webp') == spec['candidate_sha256'], (
                    name,
                    'previously validated candidate changed',
                )
                report['animations'][name] = spec
        keys = {
            (row['animation'], row['frame'], row['x'], row['y'])
            for row in report['background_probes']
        }
        report['background_probes'] += [
            row
            for row in previous['background_probes']
            if (row['animation'], row['frame'], row['x'], row['y']) not in keys
        ]
    report['total_frames'] = sum(spec['frames'] for spec in report['animations'].values())
    report['total_changed_frames'] = sum(
        spec['changed_frames'] for spec in report['animations'].values()
    )
    report['total_removed_pixels'] = sum(
        spec['removed_pixels'] for spec in report['animations'].values()
    )
    if 'standing' in names:
        assert report['repair_recipe_sha256'] == digest(ROOT / 'work/repair_standing_blue.py'), (
            'Standing mask recipe changed during validation'
        )
    report['all_requested_animations_passed'] = True
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    summary = {key: value for key, value in report.items() if key != 'animations'}
    summary['full_report'] = str(output.resolve())
    summary['animations'] = {
        name: {key: value for key, value in spec.items() if key != 'frames_checked'}
        for name, spec in report['animations'].items()
    }
    (ROOT / 'work/standing-blue-validation.json').write_text(
        json.dumps(summary, indent=2) + '\n', encoding='utf-8'
    )
    print(
        json.dumps(
            {
                'validated': list(names),
                'report': str(output.resolve()),
                'canonical_rgba_sha256': report['canonical_rgba_sha256'],
            }
        ),
        flush=True,
    )
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--animations', nargs='+', choices=tuple(EXPECTED), default=list(EXPECTED))
    parser.add_argument('--output', type=Path)
    parser.add_argument(
        '--merge',
        action='store_true',
        help='Merge earlier verified files only after rechecking their source/candidate hashes',
    )
    args = parser.parse_args()
    validate(
        args.source.resolve(),
        args.candidate.resolve(),
        tuple(args.animations),
        args.output,
        args.merge,
    )
