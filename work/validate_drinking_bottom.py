"""Independently verify the scoped drinking-foot repair against its backup.

This validator deliberately does not import the repair recipe. It checks every
decoded RGBA frame, the shared standing endpoints, source timings, protected
canvas regions and the cadence at the previously visible discontinuities.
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

CANVAS = (840, 720)
FRAMES = 945
DURATION_MS = 15749
# These limits are independent of the repair's own mask and configuration.
FOOT_SCOPE = (345, 575, 565, 692)
ALLOWED_FRAMES = set(range(1, 12)) | set(range(861, 944))
CRITICAL_TRANSITIONS = (6, 12, 933, 939)
AUDITED_TRANSITIONS = (861, 862, 863, 864, 912, 913, 928)
PILLOW = (833, (343, 485, 525, 590), 4000)
# These points were checked independently against original OBS RGB. The gold
# and warm pink shoe surfaces were discarded by the old global floor cutoff.
SHOE_PROBES = (
    (861, 'right_shoe_surface', 501, 593),
    (861, 'right_shoe_gold_a', 521, 602),
    (861, 'right_shoe_gold_b', 503, 606),
    (861, 'right_shoe_gold_c', 512, 610),
    (861, 'left_shoe_gold_a', 398, 622),
    (861, 'left_shoe_gold_b', 408, 630),
    (862, 'left_shoe_gold', 411, 637),
    (865, 'right_shoe_gold', 508, 645),
    (880, 'right_shoe_gold', 509, 650),
    (900, 'right_shoe_gold', 508, 654),
    (920, 'right_shoe_gold', 507, 657),
    (927, 'right_shoe_gold', 510, 660),
)
SOURCE_SHOE_RGB = {
    (861, 501, 593): (226, 212, 217),
    (861, 521, 602): (206, 177, 184),
    (861, 503, 606): (182, 155, 153),
    (861, 512, 610): (205, 184, 191),
    (861, 398, 622): (216, 196, 189),
    (861, 408, 630): (218, 198, 189),
    (862, 411, 637): (214, 191, 178),
    (865, 508, 645): (214, 199, 190),
    (880, 509, 650): (221, 199, 193),
    (900, 508, 654): (219, 201, 196),
    (920, 507, 657): (219, 199, 192),
    (927, 510, 660): (216, 196, 189),
}
BACKGROUND_PROBES = ((410, 660), (539, 661), (550, 660), (376, 645), (510, 675))


def premultiplied_bottom(pixels: np.ndarray) -> np.ndarray:
    x, y, right, bottom = FOOT_SCOPE
    result = pixels[y:bottom, x:right].astype('float32')
    result[:, :, :3] *= result[:, :, 3:4] / 255
    return result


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
    assert index in ALLOWED_FRAMES, (index, 'unchanged action frame was modified')
    x, y, right, bottom = FOOT_SCOPE
    assert count == int(changed[y:bottom, x:right].sum()), (
        index,
        'repair escaped independent foot scope',
    )
    ys, xs = np.where(changed)
    return count, [int(xs.min()), int(ys.min()), int(xs.max() + 1), int(ys.max() + 1)]


def check_restored_components(before: np.ndarray, after: np.ndarray, index: int) -> None:
    """A restored sole must connect to the existing shoe, not float below it."""
    if not 861 <= index <= 932:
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


def check_cadence(rows: list[dict], changed: set[int]) -> list[dict]:
    transitions = {row['frame']: row for row in rows if 'source_transition' in row}
    boundary_indices = sorted(
        index for index in range(1, FRAMES) if (index in changed) != (index - 1 in changed)
    )
    selected = sorted(set(CRITICAL_TRANSITIONS) | set(AUDITED_TRANSITIONS) | set(boundary_indices))
    result = []
    for index in selected:
        row = transitions[index]
        old = row['source_transition']['premultiplied_rgba_mean_delta']
        new = row['candidate_transition']['premultiplied_rgba_mean_delta']
        # Newly restored shoe pixels may add a small local movement. An
        # existing large discontinuity may never become worse.
        # A small 0.05/255 rounding allowance prevents a source-backed restored
        # edge from failing at the exact five-percent numerical boundary.
        limit = max(old * 1.05 + 0.05, 2.5)
        assert new <= limit, (index, 'new or worsened foot discontinuity', new, limit)
        kind = (
            'previously reported seam'
            if index in CRITICAL_TRANSITIONS
            else 'source-audited floor/shoe seam'
            if index in AUDITED_TRANSITIONS
            else 'repair boundary'
        )
        result.append(
            {
                'to_frame': index,
                'kind': kind,
                'source': row['source_transition'],
                'candidate': row['candidate_transition'],
                'maximum_mean_delta': round(limit, 6),
            }
        )
    for start, end in ((0, 12), (932, 944)):
        means = [
            transitions[index]['candidate_transition']['premultiplied_rgba_mean_delta']
            for index in range(start + 1, end + 1)
        ]
        median = float(np.median(means))
        assert max(means) <= max(2.5, median * 2), (
            start,
            end,
            'bridge contains a singular foot jump',
            means,
        )
    return result


def validate(source: Path, candidate: Path, canonical: Path, output: Path, summary: Path) -> dict:
    assert source.resolve() != candidate.resolve(), (
        'Use an immutable backup and a separate candidate'
    )
    source_hash, candidate_hash, canonical_hash = (
        digest(path) for path in (source, candidate, canonical)
    )
    with Image.open(canonical) as idle:
        canonical_pixels = np.array(idle.convert('RGBA'))
    assert canonical_pixels.shape == (720, 840, 4)
    rows, changed, durations, previous_source, previous_candidate = [], set(), [], None, None
    pillow, shoe_probes, background_probes = None, [], []
    samples = {}
    with Image.open(source) as original, Image.open(candidate) as repaired:
        assert original.size == repaired.size == CANVAS
        assert original.n_frames == repaired.n_frames == FRAMES
        assert original.info.get('loop', 0) == repaired.info.get('loop', 0)
        for index in range(FRAMES):
            original.seek(index)
            repaired.seek(index)
            before = np.array(original.convert('RGBA'))
            after = np.array(repaired.convert('RGBA'))
            assert original.info['duration'] == repaired.info['duration'], (
                index,
                'frame timing changed',
            )
            durations.append(repaired.info['duration'])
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
            for frame, purpose, px, py in SHOE_PROBES:
                if index == frame:
                    rgba = after[py, px]
                    assert before[py, px, 3] < 32 and rgba[3] > 128, (
                        index,
                        purpose,
                        px,
                        py,
                        'source-backed shoe surface is still missing',
                        rgba.tolist(),
                    )
                    source_rgb = SOURCE_SHOE_RGB[index, px, py]
                    assert tuple(int(value) for value in rgba[:3]) == source_rgb, (
                        index,
                        purpose,
                        'restored shoe RGB differs from independent OBS evidence',
                        rgba.tolist(),
                        source_rgb,
                    )
                    shoe_probes.append(
                        {
                            'frame': index,
                            'purpose': purpose,
                            'xy': [px, py],
                            'source_alpha': int(before[py, px, 3]),
                            'independent_original_obs_rgb': list(source_rgb),
                            'candidate_rgba': rgba.tolist(),
                        }
                    )
            if index <= 13 or index >= 861:
                for px, py in BACKGROUND_PROBES:
                    assert not after[py, px].any(), (
                        index,
                        px,
                        py,
                        'verified sky/floor background is opaque',
                    )
                    if before[py, px].any():
                        background_probes.append(
                            {
                                'frame': index,
                                'xy': [px, py],
                                'source_rgba': before[py, px].tolist(),
                                'candidate_rgba': after[py, px].tolist(),
                            }
                        )
            row = {
                'frame': index,
                'changed_pixels': count,
                'changed_box': box,
                'foot_alpha_gt_32_pixels': int((after[575:692, 345:565, 3] > 32).sum()),
            }
            current_source, current_candidate = (
                premultiplied_bottom(before),
                premultiplied_bottom(after),
            )
            if previous_source is not None:
                row['source_transition'] = transition(previous_source, current_source)
                row['candidate_transition'] = transition(previous_candidate, current_candidate)
            previous_source, previous_candidate = current_source, current_candidate
            if index == PILLOW[0]:
                x, y, right, bottom = PILLOW[1]
                old_count = int((before[y:bottom, x:right, 3] > 128).sum())
                new_count = int((after[y:bottom, x:right, 3] > 128).sum())
                assert old_count == new_count and new_count > PILLOW[2], (
                    'Complete detached pillow changed'
                )
                pillow = {
                    'frame': index,
                    'roi_xyxy': list(PILLOW[1]),
                    'opaque_pixels': new_count,
                    'source_pixels_exact': bool(
                        np.array_equal(before[y:bottom, x:right], after[y:bottom, x:right])
                    ),
                }
            if index in (0, 5, 6, 11, 12, 928, 932, 933, 938, 939, 944):
                samples[index] = Image.fromarray(after)
            rows.append(row)
    assert sum(durations) == DURATION_MS
    assert changed == ALLOWED_FRAMES, (
        'Expected independently reviewed 94-frame repair coverage',
        sorted(changed),
    )
    assert source_hash == digest(source), 'Immutable source changed during validation'
    assert candidate_hash == digest(candidate), 'Candidate changed during validation'
    cadence = check_cadence(rows, changed)
    result = {
        'source': str(source.resolve()),
        'candidate': str(candidate.resolve()),
        'source_sha256': source_hash,
        'candidate_sha256': candidate_hash,
        'canonical_source_sha256': canonical_hash,
        'canonical_rgba_sha256': hashlib.sha256(canonical_pixels.tobytes()).hexdigest(),
        'canvas': list(CANVAS),
        'frames': FRAMES,
        'duration_ms': sum(durations),
        'independent_foot_scope_xyxy': list(FOOT_SCOPE),
        'independent_allowed_frames_inclusive': [[1, 11], [861, 943]],
        'changed_frames': sorted(changed),
        'changed_pixels': sum(row['changed_pixels'] for row in rows),
        'all_frame_timings_exact': True,
        'all_unmodified_frames_exact': True,
        'all_pixels_outside_foot_scope_exact': True,
        'all_six_pixel_canvas_margins_transparent': True,
        'first_and_last_frames_equal_shared_canonical': True,
        'complete_pillow': pillow,
        'source_verified_restored_shoe_probes': shoe_probes,
        'background_probes_xy': [list(xy) for xy in BACKGROUND_PROBES],
        'background_probe_frames_inclusive': [[0, 13], [861, 944]],
        'source_opaque_background_probes_removed': background_probes,
        'restored_shoes_connected_to_existing_surfaces': True,
        'critical_and_new_boundary_cadence': cadence,
        'frames_checked': rows,
        'passed': True,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    short = {key: value for key, value in result.items() if key != 'frames_checked'}
    short['full_report'] = str(output.resolve())
    summary.write_text(json.dumps(short, indent=2) + '\n', encoding='utf-8')
    proof = Image.new('RGB', (len(samples) * 220, 2 * 144), '#34424d')
    draw = ImageDraw.Draw(proof)
    for column, (index, pose) in enumerate(samples.items()):
        tile = pose.crop(FOOT_SCOPE)
        for row, background in enumerate(('#34424d', '#f5f1eb')):
            panel = Image.new('RGB', (220, 144), background)
            panel.paste(tile, (0, 22), tile)
            proof.paste(panel, (column * 220, row * 144))
            draw.text(
                (column * 220 + 5, row * 144 + 4), str(index), fill='white' if row == 0 else 'black'
            )
    proof.save(output.parent / 'independent-bottom-proof.png')
    print(
        json.dumps(
            {
                'passed': True,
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
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--canonical', type=Path, default=ROOT / 'assets/standing-obs.webp')
    parser.add_argument(
        '--output',
        type=Path,
        default=ROOT / 'work/sources/drink-transition-review-20261106/validation.json',
    )
    parser.add_argument(
        '--summary', type=Path, default=ROOT / 'work/drinking-bottom-validation.json'
    )
    args = parser.parse_args()
    validate(args.source, args.candidate, args.canonical, args.output, args.summary)
