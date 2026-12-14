"""Prepare a scoped alpha repair for rock left inside the stomp recovery pose.

Run against an immutable backup. Candidates are written separately; --apply
copies them only after validate_stomp_interior.py accepts every native frame.
No generated colour, retiming, or runtime colour-keying is used.
"""

import argparse
import copy
import json
import shutil
import sys
import zlib
from pathlib import Path

from checksums import digest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'work/sources/drag-deps'))
import cv2
import numpy as np
from PIL import Image, ImageDraw

from repair_stomp_handoff import encode, native

cv2.setNumThreads(1)
Y, X = np.mgrid[:720, :840]
VERSION = 1


def background_mask(rgba, index):
    mask = np.zeros((720, 840), bool)
    if not 120 <= index < 295:
        return mask
    r, g, b = rgba[:, :, :3].astype('int16').transpose(2, 0, 1)
    alpha = rgba[:, :, 3]
    strict = (
        (r - b > 24) & (r - g > 26) & (r >= 65) & (r < 160) & (g < 120) & (b < 130) & (alpha > 0)
    )
    loose = (
        (r - b > 10) & (r - g > 12) & (r >= 40) & (r < 185) & (g < 135) & (b < 150) & (alpha > 0)
    )
    skin = (
        (r > 175)
        & (g > 140)
        & (b > 115)
        & (r - b > 15)
        & (r - g > 10)
        & (alpha > 180)
        & (Y >= 375)
        & (Y < 560)
    )
    # Erode only the locator. Final protection below uses the ORIGINAL skin
    # mask, expanded by one pixel, including its original inner-leg edges.
    locator = cv2.erode(skin.astype('uint8'), np.ones((5, 5), 'uint8'))
    count, labels, stats, centers = cv2.connectedComponentsWithStats(locator, 8)
    legs = [
        k for k in range(1, count) if stats[k, 4] > 500 and stats[k, 3] > 70 and centers[k, 1] > 430
    ]
    if len(legs) >= 2:
        legs = sorted(
            sorted(legs, key=lambda k: stats[k, 4], reverse=True)[:2], key=lambda k: centers[k, 0]
        )
        rows = [np.flatnonzero(np.any(labels == leg, axis=1)) for leg in legs]
        gap = np.zeros(mask.shape, bool)
        for y in range(380, 560):
            samples = []
            for leg, available in zip(legs, rows):
                row = int(available[np.argmin(np.abs(available - y))])
                samples.append(
                    np.flatnonzero(labels[row] == leg)
                    if abs(row - y) <= 50
                    else np.array([], dtype=int)
                )
            left, right = samples
            if left.size and right.size and right.min() - left.max() > 6:
                gap[y, left.max() + 2 : right.min() - 1] = True
                # Also inspect the holes between the thighs and outer skirt.
                gap[y, max(350, left.min() - 50) : left.min() - 1] = True
                gap[y, right.max() + 2 : min(560, right.max() + 50)] = True
        foreground = (
            (b >= r + 3)
            | (
                (np.minimum(np.minimum(r, g), b) > 115)
                & (np.maximum(np.maximum(r, g), b) > 150)
                & (r - b < 22)
            )
            | skin
        )
        foreground = cv2.dilate(foreground.astype('uint8'), np.ones((3, 3), 'uint8')) > 0
        count, parts, areas, _ = cv2.connectedComponentsWithStats(
            (gap & ~foreground).astype('uint8'), 4
        )
        for part in range(1, count):
            region = parts == part
            brown = np.count_nonzero(region & strict)
            open_gap = np.count_nonzero(region & (alpha == 0)) >= 3
            if (open_gap and brown >= 3) or (areas[part, 4] >= 40 and brown >= 16):
                mask |= region & (alpha > 0)
    # The other confirmed hole is bounded by the right sleeve and torso.
    # This small window excludes the head/hair, fingers and shoe ornaments.
    zone = (X >= 480) & (X < 558) & (Y >= 280) & (Y < 355)
    count, labels, stats, _ = cv2.connectedComponentsWithStats((loose & zone).astype('uint8'), 8)
    for part in range(1, count):
        region = labels == part
        seeds = region & strict & (Y >= 308) & (Y < 345)
        if stats[part, 4] >= 100 and np.count_nonzero(seeds) >= 18:
            mask |= region
    return mask


def copy_record(source, record, destination):
    offset, length, *box = record
    source.seek(offset)
    data = source.read(length)
    assert len(data) == length
    result = [destination.tell(), length, *box]
    destination.write(data)
    return result


def encode_native(destination, canvas, box):
    # Preserve the original tile bounds, including RGB stored under fully
    # transparent edge pixels. Removing rock must not alter unrelated bytes.
    data = zlib.compress(canvas.crop(tuple(box)).tobytes(), 3)
    record = [destination.tell(), len(data), *box]
    destination.write(data)
    return record


def prepare(source_folder, output, apply=False):
    assert source_folder.resolve() != output.resolve(), (
        'Candidate output must differ from the source backup'
    )
    output.mkdir(parents=True, exist_ok=True)
    metadata = json.loads((source_folder / 'source.json').read_text(encoding='utf-8'))
    assert not metadata.get('internal_background_cleanup'), 'Use the original pre-repair backup'
    for name, expected in metadata['files'].items():
        assert digest(source_folder / name) == expected['sha256'], ('Backup checksum', name)
    original = json.loads((source_folder / 'pet-frames.json').read_text(encoding='utf-8'))
    index = copy.deepcopy(original)
    assert original['version'] == 1 and len(original['animations']['stomping']['frames']) == 296
    rows, samples = [], {}
    with (
        (source_folder / original['data']).open('rb') as source,
        (output / 'pet-frames.bin').open('wb') as destination,
    ):
        for number, record in enumerate(original['animations']['stomping']['frames']):
            before = native(source, record['native'])
            mask = background_mask(before, number)
            after = before.copy()
            after[mask] = 0
            changed = int(mask.sum())
            rows.append(changed)
            if changed:
                canvas = Image.fromarray(after)
                new = {
                    'ms': record['ms'],
                    'native': encode_native(destination, canvas, record['native'][2:]),
                    'display': encode(
                        destination, canvas.resize((560, 480), Image.Resampling.LANCZOS), True
                    ),
                }
            else:
                new = {
                    'ms': record['ms'],
                    **{
                        key: copy_record(source, record[key], destination)
                        for key in ('native', 'display')
                    },
                }
            index['animations']['stomping']['frames'][number] = new
            if number in (128, 144, 160, 176, 192, 208):
                samples[number] = before, after
    index['data_bytes'] = (output / 'pet-frames.bin').stat().st_size
    (output / 'pet-frames.json').write_text(
        json.dumps(index, separators=(',', ':')) + '\n', encoding='utf-8'
    )
    metadata['version'] = 4
    metadata['internal_background_cleanup'] = {
        'version': VERSION,
        'date': '2026-10-29',
        'source_pack_sha256': digest(source_folder / original['data']),
        'method': 'recovery-only connected rock removal; skin-located leg gaps and scoped right-arm hole',
        'frames_inclusive': [120, 294],
        'leg_scope_xyxy': [350, 380, 560, 560],
        'arm_scope_xyxy': [480, 280, 558, 355],
        'foreground_guard': 'original skin expanded 1px, purple cloth, pale and gold costume edges',
        'retained_rgb_and_alpha_unchanged': True,
        'canonical_idle_endpoint_unchanged': True,
        'removed_pixels_per_frame': rows,
        'removed_pixels': sum(rows),
        'recipe': 'work/repair_stomp_interior.py',
    }
    for name in ('pet-frames.bin', 'pet-frames.json'):
        metadata['files'][name] = {
            'bytes': (output / name).stat().st_size,
            'sha256': digest(output / name),
        }
    (output / 'source.json').write_text(json.dumps(metadata, indent=2) + '\n', encoding='utf-8')
    sheet = Image.new('RGB', (6 * 260, 2 * 430), '#bce4e9')
    draw = ImageDraw.Draw(sheet)
    for col, (number, pair) in enumerate(samples.items()):
        for row, pixels in enumerate(pair):
            tile = Image.fromarray(pixels).crop((350, 270, 610, 680))
            sheet.paste(tile, (col * 260, row * 430 + 20), tile)
            draw.text(
                (col * 260 + 6, row * 430 + 3),
                f'f{number} ' + ('before' if row == 0 else 'after'),
                fill='#151525',
            )
    sheet.save(output / 'comparison.png')
    from validate_stomp_interior import validate

    validate(source_folder, output)
    if apply:
        target = ROOT / 'assets/stomping'
        assert digest(target / 'pet-frames.bin') in (
            digest(source_folder / 'pet-frames.bin'),
            digest(output / 'pet-frames.bin'),
        )
        for name in ('pet-frames.bin', 'pet-frames.json', 'source.json'):
            shutil.copy2(output / name, target / name)
        shutil.copy2(output / 'comparison.png', ROOT / 'work/stomp-interior-comparison.png')
        shutil.copy2(output / 'validation.json', ROOT / 'work/stomp-interior-validation.json')
    print(
        json.dumps(
            {
                'frames': 296,
                'changed_frames': sum(n > 0 for n in rows),
                'background_pixels_removed': sum(rows),
                'applied': apply,
            }
        ),
        flush=True,
    )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    prepare(args.source.resolve(), args.output.resolve(), args.apply)
