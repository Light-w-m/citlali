"""Bake verified local standing-sky removal into candidate assets only.

The supplied source folder is read-only.  This never installs candidates in
the project's formal assets folder.  Encoding and validation stream one frame
at a time, preserving the existing 60 Hz frame count and duration sequence.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

from checksums import digest
from repair_standing_blue import (
    LATE_STAR_BOX,
    LATE_STAR_FRAMES,
    LEFT_NECK_BOX,
    RIGHT_NECK_BOX,
    ROOT,
    SKY_HOLE_BOX,
    STAR_BOX,
    STAR_FRAMES,
    repair_frame,
)

# The asset tools above register local imaging dependencies.
# isort: split
import numpy as np
from PIL import Image, ImageDraw


def needs_repair(name, index, count):
    return name == 'standing' or index < 12 or index >= count - 12


def repaired_pose(pose, name, index, count):
    if needs_repair(name, index, count):
        return repair_frame(pose, index if name == 'standing' else None)[0]
    return pose


def encode(source, target, name, expected):
    with Image.open(source) as animation, tempfile.TemporaryFile(dir=target.parent) as errors:
        assert animation.size == (840, 720)
        assert animation.n_frames == expected['frames']
        process = subprocess.Popen(
            [
                'ffmpeg',
                '-hide_banner',
                '-loglevel',
                'error',
                '-y',
                '-f',
                'rawvideo',
                '-pix_fmt',
                'rgba',
                '-s',
                '840x720',
                '-framerate',
                '60',
                '-i',
                'pipe:0',
                '-an',
                '-c:v',
                'libwebp_anim',
                '-lossless',
                '1',
                '-compression_level',
                '0',
                '-loop',
                '0',
                str(target),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=errors,
        )
        try:
            for index in range(animation.n_frames):
                animation.seek(index)
                pose = animation.convert('RGBA')
                ready = repaired_pose(pose, name, index, animation.n_frames)
                process.stdin.write(ready.tobytes())
                if index % 120 == 0:
                    print(name, 'encode', index, '/', animation.n_frames, flush=True)
            process.stdin.close()
            code = process.wait()
            if code:
                errors.seek(0)
                raise RuntimeError(errors.read().decode('utf-8', 'replace'))
        except BaseException:
            if process.poll() is None:
                process.terminate()
                process.wait()
            raise


def validate(source, target, name, expected, canonical):
    changed_frames, removed_pixels, durations = [], 0, []
    with Image.open(source) as before, Image.open(target) as after:
        assert before.n_frames == after.n_frames == expected['frames']
        assert before.size == after.size == (840, 720)
        for index in range(before.n_frames):
            before.seek(index)
            after.seek(index)
            old = before.convert('RGBA')
            original, actual = np.asarray(old), np.asarray(after.convert('RGBA'))
            wanted = np.asarray(repaired_pose(old, name, index, before.n_frames))
            assert np.array_equal(actual, wanted), (
                name,
                index,
                'Encoded pixels differ from the repair',
            )
            assert before.info['duration'] == after.info['duration'], (
                name,
                index,
                'Frame duration changed',
            )
            durations.append(after.info['duration'])
            difference = np.any(original != actual, axis=2)
            if difference.any():
                changed_frames.append(index)
                removed_pixels += int(difference.sum())
                assert needs_repair(name, index, before.n_frames)
                assert np.all(actual[difference] == 0), 'Retained pixels must not be recolored'
            r, g, b, alpha = original.astype('int16').transpose(2, 0, 1)
            pink = (r > g + 12) & (b > g + 5) & (r > 65) & (alpha > 32)
            assert not np.any(difference & pink), (name, index, 'Magenta hair changed')
            if index in (0, before.n_frames - 1):
                assert actual.tobytes() == canonical, (name, index, 'Common endpoint differs')
            if index % 120 == 0:
                print(name, 'validate', index, '/', before.n_frames, flush=True)
    assert sum(durations) == expected['duration_ms']
    assert set(durations) <= {16, 17}
    return {
        'frames': expected['frames'],
        'duration_ms': sum(durations),
        'changed_frames': changed_frames,
        'removed_pixels': removed_pixels,
        'rgba_exact_to_repair': True,
        'duration_sequence_unchanged': True,
        'unselected_frames_pixel_identical': True,
        'strict_magenta_hair_pixels_preserved': True,
        'shared_first_last_frame_exact': True,
        'bytes': target.stat().st_size,
        'sha256': digest(target),
        'input_sha256': digest(source),
    }


def comparison(source, candidate, destination):
    """Save compact before/after evidence for the four repaired locations."""
    samples = [
        ('Left neck particle', 140, (388, 174, 423, 220)),
        ('Right neck particle', 120, (472, 180, 507, 226)),
        ('Sky inside back hair', 0, (493, 232, 539, 307)),
        ('Shoulder star ray', 28, (499, 236, 557, 287)),
    ]
    sheet = Image.new('RGB', (4 * 320, 640), '#343943')
    draw = ImageDraw.Draw(sheet)
    with (
        Image.open(source / 'standing-obs.webp') as before,
        Image.open(candidate / 'standing-obs.webp') as after,
    ):
        for column, (label, index, crop) in enumerate(samples):
            x = column * 320
            for y, animation, name in ((0, before, 'before'), (320, after, 'after')):
                animation.seek(index)
                pose = animation.convert('RGBA').crop(crop)
                factor = min(300 / pose.width, 280 / pose.height)
                size = (round(pose.width * factor), round(pose.height * factor))
                pose = pose.resize(size, Image.Resampling.NEAREST)
                sheet.paste(pose, (x + (320 - size[0]) // 2, y + 40 + (280 - size[1]) // 2), pose)
                draw.text((x + 8, y + 7), label, fill='white')
                draw.text((x + 8, y + 22), f'frame {index} - {name}', fill='white')
    sheet.save(destination)


def bake(source, output):
    source, output = source.resolve(), output.resolve()
    formal = (ROOT / 'assets').resolve()
    if output == formal or formal in output.parents:
        raise ValueError('Output must be a candidate folder, outside formal assets')
    if source == output:
        raise ValueError('Source and output must differ')
    output.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))
    checksums = json.loads((source / 'source-checksums.json').read_text(encoding='utf-8'))
    for filename, record in checksums['files'].items():
        assert digest(source / filename) == record['sha256'], 'Backup checksum differs: ' + filename
    with Image.open(source / 'standing-obs.webp') as animation:
        canonical = repair_frame(animation.convert('RGBA'), 0)[0].tobytes()
    canonical_hash = hashlib.sha256(canonical).hexdigest()
    report = {
        'version': 1,
        'date': '2026-11-06',
        'canvas': [840, 720],
        'canonical_rgba_sha256': canonical_hash,
        'animations': {},
    }
    for name, expected in manifest['animations'].items():
        filename = expected['file']
        if Path(filename).name != filename:
            raise ValueError('Asset filename leaves the assets directory')
        target = output / filename
        partial = output / (target.stem + '.partial.webp')
        encode(source / filename, partial, name, expected)
        result = validate(source / filename, partial, name, expected, canonical)
        partial.replace(target)
        report['animations'][name] = result
        print(name, 'verified', result['sha256'], flush=True)
    manifest['standing_background_cleanup'] = {
        'version': 1,
        'date': '2026-11-06',
        'repair_script': 'work/repair_standing_blue.py',
        'bake_script': 'work/bake_standing_blue.py',
        'method': 'Remove source-confirmed cyan sky and white stars in verified local standing regions; no global color key',
        'mask_regions': {
            'right_curl_sky': list(SKY_HOLE_BOX),
            'right_neck_particle': list(RIGHT_NECK_BOX),
            'left_neck_particle': list(LEFT_NECK_BOX),
            'shoulder_star': list(STAR_BOX),
        },
        'shoulder_star_standing_indices': list(STAR_FRAMES),
        'late_star_curl_region': list(LATE_STAR_BOX),
        'late_star_standing_indices': list(LATE_STAR_FRAMES),
        'standing_all_frames': True,
        'reading_drinking_endpoint_frames_each_side': 12,
        'shared_endpoint_rgba_sha256': canonical_hash,
        'shared_endpoints_updated': True,
        'near_white_cloth_protected_in_curl_region': True,
        'neck_regions_contain_only_hair_and_verified_sky': True,
        'pale_violet_hair_antialias_protected_from_star_cleanup': True,
        'warm_skin_tones_protected_from_star_cleanup': True,
        'real_cyan_face_eyes_chest_jewels_and_costume_unchanged': True,
        'magenta_hair_preserved': True,
        'retained_pixels_not_recolored': True,
        'frame_counts_and_duration_sequences_unchanged': True,
        'original_character_and_pillow_framing_unchanged': True,
    }
    (output / 'manifest.json').write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
    )
    files = {
        spec['file']: {
            'bytes': report['animations'][name]['bytes'],
            'sha256': report['animations'][name]['sha256'],
        }
        for name, spec in manifest['animations'].items()
    }
    (output / 'source-checksums.json').write_text(
        json.dumps({'version': 1, 'files': files}, indent=2) + '\n', encoding='utf-8'
    )
    (output.parent / 'bake-validation.json').write_text(
        json.dumps(report, indent=2) + '\n', encoding='utf-8'
    )
    comparison(source, output, ROOT / 'work/standing-blue-comparison.png')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--source', type=Path, default=ROOT / 'backups/before-standing-blue-cleanup-20261106/assets'
    )
    parser.add_argument(
        '--output', type=Path, default=ROOT / 'work/sources/standing-blue-release-20261106/assets'
    )
    args = parser.parse_args()
    bake(args.source, args.output)
