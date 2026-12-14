"""Independently audit reading repairs against the immutable local backup.

This module never imports the repair recipe. It accepts either reviewed PNG
patches over the backup or an encoded WebP and checks every decoded frame.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from checksums import digest

ROOT = Path(__file__).resolve().parents[1]
for dependency in (ROOT / 'work/sources/build-deps', ROOT / 'work/sources/drag-deps'):
    if dependency.is_dir():
        sys.path.insert(0, str(dependency))

import cv2
import numpy as np
from PIL import Image, ImageDraw

from extract_obs import AFFINE, CROP, SOURCES

CANVAS = (840, 720)
FRAMES = 816
DURATION_MS = 13599
FOOT_SCOPE = (345, 575, 565, 692)
# The original OBS audit identifies clipped shoes at 12..40 and 676..803.
# The already synthetic endpoint bridges occupy 1..11 and 804..814.
FOOT_FRAMES = set(range(1, 41)) | set(range(676, 815))
PILLOW_SCOPE = (400, 575, 575, 650)
PILLOW_FRAMES = set(range(653, 667))
FLYING_PILLOW_SCOPE = (130, 130, 285, 290)
FLYING_PILLOW_FRAMES = set(range(720, 740))
CRITICAL_TRANSITIONS = (6, 12, 804, 810)
AUDITED_TRANSITIONS = (12, 32, 40, 41, 676, 678, 681, 688, 690, 795, 800, 803)
COMPLETE_PILLOW = (676, (550, 300, 755, 470), 6000)
SHOE_PROBES = (
    (12, 'right_gold_sole', 495, 659, (202, 178, 172)),
    (20, 'right_gold_sole', 499, 660, (216, 193, 187)),
    (32, 'right_gold_sole', 494, 647, (201, 188, 188)),
    (40, 'right_gold_sole', 486, 631, (211, 195, 193)),
    (678, 'right_gold_sole', 482, 625, (215, 192, 189)),
    (681, 'left_shoe_outline', 412, 611, (158, 136, 141)),
    (685, 'right_gold_sole', 496, 630, (219, 196, 198)),
    (803, 'right_gold_sole', 500, 659, (213, 190, 179)),
)
PILLOW_PROBES = (
    (653, 'pillow_blue_edge', 443, 595, (82, 145, 206)),
    (656, 'pillow_blue_edge', 462, 616, (81, 110, 169)),
    (657, 'pillow_blue_edge', 459, 627, (50, 100, 166)),
    (660, 'pillow_blue_tip', 500, 637, (86, 132, 212)),
    (663, 'pillow_blue_tip', 540, 630, (63, 107, 195)),
    (666, 'pillow_blue_outline', 523, 623, (20, 58, 161)),
)
FLYING_PILLOW_PROBES = (
    (720, 'flying_pillow_surface', 205, 195, (218, 217, 232)),
    (730, 'flying_pillow_surface', 190, 220, (200, 205, 237)),
    (730, 'flying_pillow_dark_blue', 225, 220, (15, 20, 54)),
    (730, 'flying_pillow_dark_antenna', 214, 165, (17, 10, 38)),
    (739, 'flying_pillow_surface', 170, 230, (209, 207, 229)),
    (739, 'flying_pillow_dark_blue', 210, 210, (14, 20, 73)),
)
BACKGROUND_PROBES = (
    (0, 40, 376, 645),
    (0, 40, 539, 661),
    (0, 40, 510, 675),
    (676, 815, 376, 645),
    (676, 815, 539, 661),
    (676, 815, 510, 675),
    (653, 666, 450, 640),
    (653, 666, 560, 645),
    (720, 739, 135, 220),
    (720, 739, 135, 280),
    (720, 739, 280, 280),
    (698, 698, 450, 600),
    (720, 720, 460, 638),
    (739, 739, 465, 630),
)


def candidate_digest(path: Path) -> str:
    if path.is_file():
        return digest(path)
    value = hashlib.sha256()
    for image in sorted(path.glob('reading-????.png')):
        value.update(image.name.encode('ascii'))
        value.update(bytes.fromhex(digest(image)))
    return value.hexdigest()


def premultiplied_box(pixels: np.ndarray, box: tuple) -> np.ndarray:
    x, y, right, bottom = box
    result = pixels[y:bottom, x:right].astype('float32')
    result[:, :, :3] *= result[:, :, 3:4] / 255
    return result


def premultiplied_bottom(pixels: np.ndarray) -> np.ndarray:
    return premultiplied_box(pixels, FOOT_SCOPE)


def transition(previous: np.ndarray, current: np.ndarray) -> dict:
    difference = np.abs(current - previous)
    maximum = difference.max(axis=2)
    return {
        'premultiplied_rgba_mean_delta': round(float(difference.mean()), 6),
        'premultiplied_rgb_mean_delta': round(float(difference[:, :, :3].mean()), 6),
        'alpha_mean_delta': round(float(difference[:, :, 3].mean()), 6),
        'pixel_max_delta_p95': round(float(np.percentile(maximum, 95)), 6),
        'jump_pixels_gt_35': int((maximum > 35).sum()),
    }


def check_scope(before: np.ndarray, after: np.ndarray, index: int) -> tuple[int, list | None]:
    changed = np.any(before != after, axis=2)
    count = int(changed.sum())
    if not count:
        return 0, None
    permitted = np.zeros(changed.shape, bool)
    for indices, box in (
        (FOOT_FRAMES, FOOT_SCOPE),
        (PILLOW_FRAMES, PILLOW_SCOPE),
        (FLYING_PILLOW_FRAMES, FLYING_PILLOW_SCOPE),
    ):
        if index in indices:
            x, y, right, bottom = box
            permitted[y:bottom, x:right] = True
    assert not (changed & ~permitted).any(), (
        index,
        'repair escaped independently source-audited regions',
    )
    ys, xs = np.where(changed)
    return count, [int(xs.min()), int(ys.min()), int(xs.max() + 1), int(ys.max() + 1)]


def check_restored_components(before: np.ndarray, after: np.ndarray, index: int) -> None:
    """Restored shoe material must remain attached to an existing shoe."""
    if index not in FOOT_FRAMES or index < 12 or index > 803:
        return
    x, y, right, bottom = FOOT_SCOPE
    old = before[y:bottom, x:right, 3] > 32
    new = (after[y:bottom, x:right, 3] > 32).astype('uint8')
    count, labels, stats, _ = cv2.connectedComponentsWithStats(new, 8)
    for label in range(1, count):
        if stats[label, cv2.CC_STAT_AREA] >= 8:
            assert int((old & (labels == label)).sum()) >= 8, (
                index,
                'new detached shoe fragment',
                stats[label].tolist(),
            )


def native_source(index: int, capture) -> np.ndarray:
    """Reuse independently extracted original RGB; fall back to its OBS video."""
    cached = ROOT / f'work/sources/reading-bottom-audit-20261107/source-{index:04d}.png'
    if cached.is_file():
        with Image.open(cached) as frame:
            assert frame.size == CANVAS
            return np.array(frame.convert('RGB'))
    _, start, _ = SOURCES['reading']
    capture.set(cv2.CAP_PROP_POS_FRAMES, round(start * 60) + index)
    ok, bgr = capture.read()
    assert ok, ('Missing original OBS motion evidence', index)
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    x1, y1, x2, y2 = CROP
    return cv2.warpAffine(rgb[y1:y2, x1:x2], AFFINE, CANVAS, flags=cv2.INTER_AREA)


def original_shoe_motion(source: Path) -> dict[int, dict]:
    """Measure real fast movement obscured by the old source matte cut.

    Only these independently reviewed source transitions use this extra
    baseline. Source teal is excluded with HSV rather than the repair's RGB
    key, and foreground components must join an existing opaque boot. Both
    shoe motion is evaluated alongside strict source-material and background
    probes. Frame 667 contains the real moving pillow rather than a shoe.
    """
    video, start, _ = SOURCES['reading']
    assert start == 2.1
    capture = cv2.VideoCapture(str(video))
    baselines, previous, previous_index = {}, None, None
    selected = {32, 40, 41, 667, 676, 678, 681, 688, 690, 795, 800, 803}
    indices = sorted({i for endpoint in selected for i in (endpoint - 1, endpoint)})
    try:
        with Image.open(source) as finished:
            for index in indices:
                if previous_index != index - 1:
                    previous = None
                native = native_source(index, capture)
                hsv = cv2.cvtColor(native, cv2.COLOR_RGB2HSV)
                sky = (hsv[:, :, 0] >= 77) & (hsv[:, :, 0] <= 108) & (hsv[:, :, 1] > 35)
                finished.seek(index)
                old = np.asarray(finished.convert('RGBA'))
                mask = np.zeros(sky.shape, 'uint8')
                for left, right in ((345, 450), (450, 565)):
                    count, labels, stats, _ = cv2.connectedComponentsWithStats(
                        (~sky[575:692, left:right]).astype('uint8'), 8
                    )
                    seed = old[575:692, left:right, 3] > 200
                    for label in range(1, count):
                        part = labels == label
                        if stats[label, cv2.CC_STAT_AREA] > 100 and int((part & seed).sum()) > 100:
                            mask[575:692, left:right][part] = 255
                silhouette = np.dstack((native, mask))
                silhouette[mask == 0] = 0
                value = premultiplied_bottom(silhouette)
                if previous is not None and index in selected:
                    baselines[index] = {
                        'original_obs_frame': round(start * 60) + index,
                        'source_native_rgb_sha256': hashlib.sha256(native.tobytes()).hexdigest(),
                        'silhouette_rgba_sha256': hashlib.sha256(silhouette.tobytes()).hexdigest(),
                        'transition': transition(previous, value),
                    }
                previous = value
                previous_index = index
    finally:
        capture.release()
    return baselines


def original_pillow_motion() -> dict[str, dict[int, dict]]:
    """Measure source-backed pillow movement at each new repair boundary."""
    video, start, _ = SOURCES['reading']
    capture = cv2.VideoCapture(str(video))
    result = {}
    try:
        for name, box, pairs in (
            ('pillow_tip', PILLOW_SCOPE, ((652, 653), (666, 667))),
            ('flying_pillow', FLYING_PILLOW_SCOPE, ((719, 720), (739, 740))),
        ):
            baselines = {}
            x, y, right, bottom = box
            for first, last in pairs:
                previous = None
                for index in (first, last):
                    native = native_source(index, capture)
                    tile = native[y:bottom, x:right]
                    hsv = cv2.cvtColor(tile, cv2.COLOR_RGB2HSV)
                    sky = (hsv[:, :, 0] >= 77) & (hsv[:, :, 0] <= 108) & (hsv[:, :, 1] > 35)
                    count, labels, stats, _ = cv2.connectedComponentsWithStats(
                        (~sky).astype('uint8'), 8
                    )
                    assert count > 1
                    largest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
                    assert stats[largest, cv2.CC_STAT_AREA] > 100, (
                        index,
                        'Original pillow missing',
                    )
                    alpha = np.uint8(labels == largest) * 255
                    pixels = np.dstack((tile, alpha))
                    value = pixels.astype('float32')
                    value[:, :, :3] *= value[:, :, 3:4] / 255
                    if previous is not None:
                        baselines[index] = {
                            'original_obs_frame': round(start * 60) + index,
                            'source_silhouette_rgba_sha256': hashlib.sha256(
                                pixels.tobytes()
                            ).hexdigest(),
                            'transition': transition(previous, value),
                        }
                    previous = value
            result[name] = baselines
    finally:
        capture.release()
    return result


def check_pillow_cadence(rows: list[dict], source_motion: dict) -> list[dict]:
    result = []
    for name, indices in (('pillow_tip', (653, 667)), ('flying_pillow', (720, 740))):
        for index in indices:
            row = rows[index]
            old = row['source_' + name + '_transition']
            new = row['candidate_' + name + '_transition']
            independent = source_motion[name][index]
            limit = max(
                old['premultiplied_rgba_mean_delta'] * 1.05 + 0.05,
                independent['transition']['premultiplied_rgba_mean_delta'] * 1.05 + 0.05,
                2.5,
            )
            assert new['premultiplied_rgba_mean_delta'] <= limit, (
                name,
                index,
                'pillow repair boundary jumps',
                new,
                limit,
            )
            result.append(
                {
                    'region': name,
                    'to_frame': index,
                    'source': old,
                    'candidate': new,
                    'independent_original_obs_motion': independent,
                    'maximum_mean_delta': round(limit, 6),
                }
            )
    return result


def check_cadence(
    rows: list[dict], changed: set[int], source_motion: dict[int, dict]
) -> list[dict]:
    transitions = {row['frame']: row for row in rows if 'source_transition' in row}
    boundaries = {i for i in range(1, FRAMES) if (i in changed) != (i - 1 in changed)}
    selected = sorted(set(CRITICAL_TRANSITIONS) | set(AUDITED_TRANSITIONS) | boundaries)
    result, failures = [], []
    for index in selected:
        row = transitions[index]
        old = row['source_transition']['premultiplied_rgba_mean_delta']
        new = row['candidate_transition']['premultiplied_rgba_mean_delta']
        limit = max(old * 1.05 + 0.05, 2.5)
        if index in source_motion:
            observed = source_motion[index]['transition']['premultiplied_rgba_mean_delta']
            limit = max(limit, observed * 1.05 + 0.05)
        if new > limit:
            failures.append((index, 'new or worsened foot discontinuity', new, limit))
        result.append(
            {
                'to_frame': index,
                'kind': 'reported bridge seam'
                if index in CRITICAL_TRANSITIONS
                else 'source-audited cut or repair boundary',
                'source': row['source_transition'],
                'candidate': row['candidate_transition'],
                'independent_original_obs_motion': source_motion.get(index),
                'maximum_mean_delta': round(limit, 6),
            }
        )
    for start, end in ((0, 12), (803, 815)):
        means = [
            transitions[i]['candidate_transition']['premultiplied_rgba_mean_delta']
            for i in range(start + 1, end + 1)
        ]
        median = float(np.median(means))
        assert max(means) <= max(2.5, median * 2), (
            start,
            end,
            'bridge has a singular foot jump',
            means,
        )
    assert not failures, failures
    return result


def validate(source: Path, candidate: Path, canonical: Path, output: Path, summary: Path) -> dict:
    assert source.resolve() != candidate.resolve(), (
        'Use an immutable backup and a separate candidate'
    )
    source_hash, candidate_hash, canonical_hash = (
        digest(source),
        candidate_digest(candidate),
        digest(canonical),
    )
    with Image.open(canonical) as idle:
        canonical_pixels = np.array(idle.convert('RGBA'))
    assert canonical_pixels.shape == (720, 840, 4)
    encoded = candidate.is_file()
    patches = (
        {}
        if encoded
        else {int(path.stem.split('-')[-1]): path for path in candidate.glob('reading-????.png')}
    )
    if not encoded:
        assert patches, 'No reading PNG patches found'
    rows, changed, durations = [], set(), []
    previous_source = previous_candidate = None
    previous_regions = {}
    complete_pillow, probe_rows, background_rows, samples = None, [], [], {}
    repaired = Image.open(candidate) if encoded else None
    try:
        with Image.open(source) as original:
            assert original.size == CANVAS and original.n_frames == FRAMES
            if repaired:
                assert repaired.size == CANVAS and repaired.n_frames == FRAMES
                assert original.info.get('loop', 0) == repaired.info.get('loop', 0)
            for index in range(FRAMES):
                original.seek(index)
                before = np.array(original.convert('RGBA'))
                if repaired:
                    repaired.seek(index)
                    after = np.array(repaired.convert('RGBA'))
                    assert original.info['duration'] == repaired.info['duration'], (
                        index,
                        'frame timing changed',
                    )
                    durations.append(repaired.info['duration'])
                else:
                    after = before.copy()
                    if index in patches:
                        with Image.open(patches[index]) as patch:
                            after = np.array(patch.convert('RGBA'))
                    durations.append(original.info['duration'])
                assert after.shape == before.shape
                count, box = check_scope(before, after, index)
                if count:
                    changed.add(index)
                    check_restored_components(before, after, index)
                alpha = after[:, :, 3]
                assert not (
                    alpha[:6].any() or alpha[-6:].any() or alpha[:, :6].any() or alpha[:, -6:].any()
                ), (index, 'transparent canvas margin lost')
                if index in (0, FRAMES - 1):
                    assert np.array_equal(after, canonical_pixels), (
                        index,
                        'shared standing endpoint changed',
                    )
                for frame, purpose, px, py, rgb in (
                    *SHOE_PROBES,
                    *PILLOW_PROBES,
                    *FLYING_PILLOW_PROBES,
                ):
                    if frame != index:
                        continue
                    rgba = after[py, px]
                    assert before[py, px, 3] < 32 and rgba[3] > 128, (
                        index,
                        purpose,
                        'source material still missing',
                        rgba.tolist(),
                    )
                    assert tuple(map(int, rgba[:3])) == rgb, (
                        index,
                        purpose,
                        'source RGB changed',
                        rgba.tolist(),
                        rgb,
                    )
                    probe_rows.append(
                        {
                            'frame': index,
                            'purpose': purpose,
                            'xy': [px, py],
                            'source_alpha': int(before[py, px, 3]),
                            'independent_original_obs_rgb': list(rgb),
                            'candidate_rgba': rgba.tolist(),
                        }
                    )
                for first, last, px, py in BACKGROUND_PROBES:
                    if first <= index <= last:
                        assert not after[py, px].any(), (
                            index,
                            px,
                            py,
                            'source-verified background is opaque',
                        )
                        if before[py, px].any():
                            background_rows.append(
                                {
                                    'frame': index,
                                    'xy': [px, py],
                                    'source_rgba': before[py, px].tolist(),
                                }
                            )
                row = {'frame': index, 'changed_pixels': count, 'changed_box': box}
                current_source, current_candidate = (
                    premultiplied_bottom(before),
                    premultiplied_bottom(after),
                )
                if previous_source is not None:
                    row['source_transition'] = transition(previous_source, current_source)
                    row['candidate_transition'] = transition(previous_candidate, current_candidate)
                previous_source, previous_candidate = current_source, current_candidate
                for name, scope, boundary_frames in (
                    ('pillow_tip', PILLOW_SCOPE, {652, 653, 666, 667}),
                    ('flying_pillow', FLYING_PILLOW_SCOPE, {719, 720, 739, 740}),
                ):
                    if index not in boundary_frames:
                        continue
                    old_region, new_region = (
                        premultiplied_box(before, scope),
                        premultiplied_box(after, scope),
                    )
                    if name in previous_regions:
                        previous_index, old_previous, new_previous = previous_regions[name]
                        if previous_index == index - 1:
                            row['source_' + name + '_transition'] = transition(
                                old_previous, old_region
                            )
                            row['candidate_' + name + '_transition'] = transition(
                                new_previous, new_region
                            )
                    previous_regions[name] = (index, old_region, new_region)
                if index in FLYING_PILLOW_FRAMES:
                    x, y, right, bottom = FLYING_PILLOW_SCOPE
                    opaque = int((after[y:bottom, x:right, 3] > 128).sum())
                    assert opaque > 3000, (index, 'Flying pillow still missing', opaque)
                    row['flying_pillow_opaque_pixels'] = opaque
                if index == COMPLETE_PILLOW[0]:
                    x, y, right, bottom = COMPLETE_PILLOW[1]
                    old = before[y:bottom, x:right]
                    new = after[y:bottom, x:right]
                    opaque = int((new[:, :, 3] > 128).sum())
                    assert np.array_equal(old, new) and opaque > COMPLETE_PILLOW[2], (
                        'Complete detached pillow changed'
                    )
                    complete_pillow = {
                        'frame': index,
                        'roi_xyxy': list(COMPLETE_PILLOW[1]),
                        'opaque_pixels': opaque,
                        'source_pixels_exact': True,
                    }
                if index in (
                    0,
                    5,
                    6,
                    11,
                    12,
                    13,
                    677,
                    678,
                    681,
                    690,
                    795,
                    800,
                    803,
                    804,
                    809,
                    810,
                    814,
                    815,
                ):
                    samples[index] = Image.fromarray(after)
                rows.append(row)
    finally:
        if repaired:
            repaired.close()
    assert sum(durations) == DURATION_MS and set(durations) <= {16, 17}
    assert set(range(1, 12)) | set(range(804, 815)) <= changed, (
        'One or more defective bridges were not repaired'
    )
    assert source_hash == digest(source) and candidate_hash == candidate_digest(candidate), (
        'Validation inputs changed'
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    (output.parent / 'frames-before-cadence.json').write_text(
        json.dumps(rows, indent=2) + '\n', encoding='utf-8'
    )
    source_motion = original_shoe_motion(source)
    cadence = check_cadence(rows, changed, source_motion)
    pillow_motion = original_pillow_motion()
    pillow_cadence = check_pillow_cadence(rows, pillow_motion)
    result = {
        'source': str(source.resolve()),
        'candidate': str(candidate.resolve()),
        'candidate_kind': 'encoded WebP' if encoded else 'PNG patches over immutable source',
        'source_sha256': source_hash,
        'candidate_sha256': candidate_hash,
        'canonical_source_sha256': canonical_hash,
        'canonical_rgba_sha256': hashlib.sha256(canonical_pixels.tobytes()).hexdigest(),
        'canvas': list(CANVAS),
        'frames': FRAMES,
        'duration_ms': sum(durations),
        'independent_foot_scope_xyxy': list(FOOT_SCOPE),
        'independent_pillow_scope_xyxy': list(PILLOW_SCOPE),
        'independent_flying_pillow_scope_xyxy': list(FLYING_PILLOW_SCOPE),
        'independent_foot_frames_inclusive': [[1, 40], [676, 814]],
        'independent_pillow_frames_inclusive': [[653, 666]],
        'independent_flying_pillow_frames_inclusive': [[720, 739]],
        'changed_frames': sorted(changed),
        'changed_pixels': sum(row['changed_pixels'] for row in rows),
        'encoded_frame_timings_verified': encoded,
        'all_unmodified_frames_exact': True,
        'all_pixels_outside_audited_scope_exact': True,
        'all_six_pixel_canvas_margins_transparent': True,
        'first_and_last_frames_equal_shared_canonical': True,
        'complete_pillow': complete_pillow,
        'source_verified_restored_material_probes': probe_rows,
        'source_opaque_background_probes_removed': background_rows,
        'restored_shoes_connected_to_existing_surfaces': True,
        'independent_original_obs_restored_bottom_motion': source_motion,
        'independent_original_obs_pillow_boundary_motion': pillow_motion,
        'pillow_repair_boundary_cadence': pillow_cadence,
        'critical_and_new_boundary_cadence': cadence,
        'frames_checked': rows,
        'passed': True,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    short = {key: value for key, value in result.items() if key != 'frames_checked'}
    short['full_report'] = str(output.resolve())
    summary.write_text(json.dumps(short, indent=2) + '\n', encoding='utf-8')
    proof = Image.new('RGB', (6 * 440, 3 * 260), '#34424d')
    draw = ImageDraw.Draw(proof)
    for number, (index, pose) in enumerate(samples.items()):
        tile = pose.crop(FOOT_SCOPE).resize((440, 234), Image.Resampling.NEAREST)
        px, py = number % 6 * 440, number // 6 * 260
        proof.paste(tile, (px, py + 22), tile)
        draw.text((px + 5, py + 4), str(index), fill='white')
    proof.save(output.parent / 'independent-bottom-proof.png')
    print(
        json.dumps(
            {
                'passed': True,
                'kind': result['candidate_kind'],
                'frames': FRAMES,
                'changed_frames': len(changed),
                'report': str(output.resolve()),
            }
        ),
        flush=True,
    )
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--source',
        type=Path,
        default=ROOT / 'backups/before-reading-bottom-fix-20261107/assets/reading-obs.webp',
    )
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--canonical', type=Path, default=ROOT / 'assets/standing-obs.webp')
    parser.add_argument(
        '--output',
        type=Path,
        default=ROOT / 'work/sources/reading-bottom-review-20261107/validation.json',
    )
    parser.add_argument(
        '--summary', type=Path, default=ROOT / 'work/reading-bottom-validation.json'
    )
    args = parser.parse_args()
    validate(args.source, args.candidate, args.canonical, args.output, args.summary)
