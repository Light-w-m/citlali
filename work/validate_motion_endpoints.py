"""Check candidate WebPs against the authorized endpoint/local-cleanup scope."""

import argparse
import json
import sys
from pathlib import Path

from checksums import digest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'work/sources/build-deps'))
import numpy as np
from PIL import Image, ImageFilter


def difference(a, b):
    visible = (a[:, :, 3] > 0) | (b[:, :, 3] > 0)
    return (a[:, :, 3] != b[:, :, 3]) | (np.any(a[:, :, :3] != b[:, :, :3], axis=2) & visible)


def validate(output, source_assets):
    plan = json.loads((output / 'endpoint-warp.json').read_text())
    manifest = json.loads((ROOT / 'assets/manifest.json').read_text(encoding='utf-8'))
    cleanup = json.loads((output / 'shoulder-star-cleanup.json').read_text())[
        'removed_pixels_per_frame'
    ]
    with Image.open(source_assets / 'standing-obs.webp') as im:
        canonical = np.asarray(im.convert('RGBA')).copy()
    # The agreed safety margin is eight canvas pixels on each side.
    protected = (
        np.array(
            Image.fromarray(np.uint8(canonical[:, :, 3] > 5) * 255).filter(
                ImageFilter.MaxFilter(17)
            )
        )
        > 0
    )
    scope = np.zeros((720, 840), bool)
    scope[240:284, 510:559] = True
    report = {
        'method': plan['method'],
        'all_source_files_unchanged': True,
        'allowed_local_cleanup': {
            'animation': 'standing',
            'frames': list(range(23, 31)),
            'box_xyxy': [510, 240, 559, 284],
            'right_background_seed_x': 535,
            'canonical_body_guard_px': 8,
        },
        'animations': {},
    }
    for name, spec in manifest['animations'].items():
        source_path = source_assets / spec['file']
        candidate_path = output / spec['file']
        source_hash = digest(source_path)
        assert source_hash == plan['animations'][name]['input_sha256'], (
            name,
            'source changed during candidate generation',
        )
        endpoints = set(range(12)) | set(range(spec['frames'] - 12, spec['frames']))
        changed_frames, deleted, durations, all_bounds = [], {}, [], []
        with Image.open(source_path) as before, Image.open(candidate_path) as after:
            assert before.size == after.size == (840, 720)
            assert before.n_frames == after.n_frames == spec['frames']
            for index in range(before.n_frames):
                before.seek(index)
                after.seek(index)
                a, b = np.asarray(before.convert('RGBA')), np.asarray(after.convert('RGBA'))
                assert before.info['duration'] == after.info['duration'], (
                    name,
                    index,
                    'frame timing',
                )
                durations.append(after.info['duration'])
                changed = difference(a, b)
                if changed.any():
                    changed_frames.append(index)
                if index in endpoints:
                    with Image.open(output / f'{name}-{index:04d}-warp.png') as im:
                        expected = np.asarray(im.convert('RGBA'))
                    assert not difference(expected, b).any(), (
                        name,
                        index,
                        'encoded endpoint differs from approved PNG',
                    )
                elif name == 'standing' and 23 <= index <= 30:
                    assert not (changed & ~scope).any(), (
                        index,
                        'cleanup outside small approved ROI',
                    )
                    assert not (changed & protected).any(), (
                        index,
                        'cleanup touched protected body',
                    )
                    assert np.all(b[:, :, 3][changed] == 0), (
                        index,
                        'cleanup must only make confirmed ray pixels transparent',
                    )
                    deleted[str(index)] = int(changed.sum())
                    assert deleted[str(index)] == cleanup.get(str(index), 0), (
                        index,
                        'unexpected deletion count',
                    )
                else:
                    assert not changed.any(), (name, index, 'unapproved frame changed')
                if index in (0, spec['frames'] - 1):
                    assert not difference(canonical, b).any(), (
                        name,
                        index,
                        'common canonical endpoint changed',
                    )
                bbox = Image.fromarray(b[:, :, 3]).getbbox()
                assert bbox and bbox[0] > 0 and bbox[1] > 0 and bbox[2] < 840 and bbox[3] < 720, (
                    name,
                    index,
                    'clipped alpha bounds',
                )
                all_bounds.append(bbox)
        assert sum(durations) == spec['duration_ms']
        report['animations'][name] = {
            'file': spec['file'],
            'frames': spec['frames'],
            'duration_ms': sum(durations),
            'candidate_bytes': candidate_path.stat().st_size,
            'candidate_sha256': digest(candidate_path),
            'source_sha256': source_hash,
            'changed_frames': changed_frames,
            'deleted_star_pixels': deleted,
            'non_endpoint_frames_exact_except_approved_cleanup': True,
            'cleanup_outside_roi_pixel_exact': True,
            'canonical_visible_pixels_and_alpha_exact': True,
            'frame_timings_exact': True,
            'alpha_bounds_all_inside_canvas': True,
            'alpha_bounds_union': [
                min(b[i] for b in all_bounds) if i < 2 else max(b[i] for b in all_bounds)
                for i in range(4)
            ],
        }
        print(name, 'all', spec['frames'], 'frames validated', flush=True)
    (output / 'candidate-validation.json').write_text(
        json.dumps(report, indent=2) + '\n', encoding='utf-8'
    )
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--output', type=Path, default=ROOT / 'work/sources/endpoint-aligned-20261028'
    )
    parser.add_argument(
        '--source-assets',
        type=Path,
        default=ROOT / 'assets',
        help='Original assets directory, or its backup after applying the repair',
    )
    args = parser.parse_args()
    validate(args.output.resolve(), args.source_assets.resolve())
