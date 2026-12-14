"""Synchronize the existing stomp return with the repaired standing matte.

Only the already synthesized 36-frame idle handoff is eligible. Clear the
same verified neck/curl sky pixels directly in each existing frame, retaining
all other pixels and the earlier leg-gap repair. No optical flow is rerun.
"""

import argparse
import copy
import hashlib
import json
import shutil
from pathlib import Path

from checksums import digest
from repair_standing_blue import ROOT, repair_frame, standing_blue_mask
from repair_stomp_handoff import encode, native
from repair_stomp_interior import copy_record, encode_native

# The asset tools above register local imaging dependencies.
# isort: split
import numpy as np
from PIL import Image


def prepare(source, standing, output, apply=False):
    assert source.resolve() != output.resolve()
    formal = (ROOT / 'assets').resolve()
    if output.resolve() == formal or formal in output.resolve().parents:
        raise ValueError('Prepare candidates outside formal assets; use --apply after validation')
    output.mkdir(parents=True, exist_ok=True)
    metadata = json.loads((source / 'source.json').read_text(encoding='utf-8'))
    for name, expected in metadata['files'].items():
        assert digest(source / name) == expected['sha256'], ('Source changed', name)
    old = json.loads((source / 'pet-frames.json').read_text(encoding='utf-8'))
    index = copy.deepcopy(old)
    records = old['animations']['stomping']['frames']
    assert old['version'] == 1 and len(records) == 296
    canonical = np.asarray(Image.open(standing).convert('RGBA'))
    rows = []
    with (
        (source / old['data']).open('rb') as original,
        (output / 'pet-frames.bin').open('wb') as packed,
    ):
        for number, record in enumerate(records):
            before = native(original, record['native'])
            if number >= 260:
                result, mask = repair_frame(Image.fromarray(before))
                after = np.asarray(result)
                if number == 295:
                    assert np.array_equal(after, canonical), 'Common standing endpoint differs'
            else:
                after, mask = before, np.zeros(before.shape[:2], bool)
            count = int(mask.sum())
            rows.append(count)
            if count:
                canvas = Image.fromarray(after)
                updated = {
                    'ms': record['ms'],
                    'native': encode_native(packed, canvas, record['native'][2:]),
                    'display': encode(
                        packed, canvas.resize((560, 480), Image.Resampling.LANCZOS), True
                    ),
                }
            else:
                updated = {
                    'ms': record['ms'],
                    **{
                        key: copy_record(original, record[key], packed)
                        for key in ('native', 'display')
                    },
                }
            index['animations']['stomping']['frames'][number] = updated
    index['data_bytes'] = (output / 'pet-frames.bin').stat().st_size
    (output / 'pet-frames.json').write_text(
        json.dumps(index, separators=(',', ':')) + '\n', encoding='utf-8'
    )
    canonical_sha = hashlib.sha256(canonical.tobytes()).hexdigest()
    metadata['version'] = 5
    metadata['handoff_repair']['reference_frame0_sha256'] = canonical_sha
    metadata['standing_background_sync'] = {
        'version': 1,
        'date': '2026-11-06',
        'frames_inclusive': [260, 295],
        'method': 'same local cyan mask in existing idle handoff; no rewarping or retiming',
        'source_pack_sha256': digest(source / old['data']),
        'canonical_frame0_sha256': canonical_sha,
        'outside_mask_rgba_unchanged': True,
        'earlier_recovery_and_rock_cleanup_preserved': True,
        'removed_pixels_per_frame': rows,
        'removed_pixels': sum(rows),
        'recipe': 'work/sync_stomp_standing_blue.py',
    }
    for name in ('pet-frames.bin', 'pet-frames.json'):
        metadata['files'][name] = {
            'bytes': (output / name).stat().st_size,
            'sha256': digest(output / name),
        }
    (output / 'source.json').write_text(json.dumps(metadata, indent=2) + '\n', encoding='utf-8')
    # Decode the written pack: every retained byte and all earlier frames must
    # survive encoding, not merely look equal when composited.
    with (
        (source / old['data']).open('rb') as original,
        (output / index['data']).open('rb') as repaired,
    ):
        for number, (a, b) in enumerate(zip(records, index['animations']['stomping']['frames'])):
            before, after = native(original, a['native']), native(repaired, b['native'])
            mask = standing_blue_mask(before) if number >= 260 else np.zeros(before.shape[:2], bool)
            assert a['ms'] == b['ms']
            assert np.array_equal(before[~mask], after[~mask]), ('Retained pixels', number)
            assert np.all(after[mask] == 0), ('Sky left over', number)
            rgb = before[:, :, :3].astype('int16')
            near_white = (rgb.min(axis=2) > 180) & (rgb.max(axis=2) - rgb.min(axis=2) < 45)
            cloth_scope = np.zeros(before.shape[:2], bool)
            cloth_scope[240:305, 500:535] = True
            assert not np.any(mask & near_white & cloth_scope), ('White cloth removed', number)
            r, g, blue = rgb.transpose(2, 0, 1)
            violet = (r > g + 1) & (blue > g + 5)
            assert not np.any(mask & violet), ('Purple hair removed', number)
            if number == 295:
                assert np.array_equal(after, canonical)
    report = {
        'passed': True,
        'frames': len(records),
        'changed_frames': sum(n > 0 for n in rows),
        'removed_pixels': sum(rows),
        'frames_before_260_identical': True,
        'outside_mask_rgba_identical': True,
        'timing_unchanged': True,
        'canonical_endpoint_exact': True,
        'canonical_frame0_sha256': canonical_sha,
    }
    (output / 'validation.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    if apply:
        for name in ('pet-frames.bin', 'pet-frames.json', 'source.json'):
            target = ROOT / 'assets/stomping' / name
            assert digest(target) in (digest(source / name), digest(output / name)), (
                'Target changed',
                name,
            )
        for name in ('pet-frames.bin', 'pet-frames.json', 'source.json'):
            shutil.copy2(output / name, ROOT / 'assets/stomping' / name)
        shutil.copy2(output / 'validation.json', ROOT / 'work/stomp-standing-blue-validation.json')
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--standing', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    prepare(args.source.resolve(), args.standing.resolve(), args.output.resolve(), args.apply)
