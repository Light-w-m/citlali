"""Encode reviewed reading-foot and cushion patches into a lossless WebP.

The source backup remains read-only. This never installs formal assets.
"""

import argparse
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

from checksums import digest
from repair_reading_bottom import ROOT

# The asset tools above register local imaging dependencies.
# isort: split
import numpy as np
from PIL import Image


def bake(source, patches, output):
    source, patches, output = source.resolve(), patches.resolve(), output.resolve()
    formal = (ROOT / 'assets').resolve()
    if output == formal or formal in output.parents or source == output:
        raise ValueError('Prepare candidates separately from formal assets and the source backup')
    output.mkdir(parents=True, exist_ok=True)
    recipe = json.loads((patches / 'candidate.json').read_text(encoding='utf-8'))
    indices = set(recipe['modified_indices'])
    assert indices and all(isinstance(i, int) and 0 < i < 815 for i in indices)
    assert indices == {int(path.stem.split('-')[-1]) for path in patches.glob('reading-????.png')}
    regions = recipe['regions']
    assert {region['name'] for region in regions} == {'feet', 'pillow_tip', 'flying_pillow'}
    for region in regions:
        x, y, right, bottom = region['scope_xyxy']
        assert 6 <= x < right <= 834 and 6 <= y < bottom <= 714
        assert all(isinstance(i, int) and 0 < i < 815 for i in region['frames'])
    assert indices == {i for region in regions for i in region['frames']}
    manifest = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))
    checksums = json.loads((source / 'source-checksums.json').read_text(encoding='utf-8'))
    original = source / 'reading-obs.webp'
    assert digest(original) == checksums['files'][original.name]['sha256']
    assert recipe['source_sha256'] == digest(original), 'Patches belong to a different source'
    spec = manifest['animations']['reading']
    assert spec['frames'] == 816 and spec['duration_ms'] == 13599
    target = output / 'reading-obs.webp'
    partial = output / 'reading-obs.partial.webp'
    with Image.open(original) as animation, tempfile.TemporaryFile(dir=output) as errors:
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
                str(partial),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=errors,
        )
        try:
            for index in range(animation.n_frames):
                animation.seek(index)
                pose = (
                    Image.open(patches / f'reading-{index:04d}.png').convert('RGBA')
                    if index in indices
                    else animation.convert('RGBA')
                )
                assert pose.size == (840, 720), ('Invalid patch canvas', index)
                process.stdin.write(pose.tobytes())
            process.stdin.close()
            if process.wait():
                errors.seek(0)
                raise RuntimeError(errors.read().decode('utf-8', 'replace'))
        except BaseException:
            if process.poll() is None:
                process.terminate()
                process.wait()
            raise
    durations, changes = [], []
    canonical = Image.open(source / 'standing-obs.webp').convert('RGBA').tobytes()
    with Image.open(original) as before, Image.open(partial) as after:
        assert before.n_frames == after.n_frames == 816
        for index in range(816):
            before.seek(index)
            after.seek(index)
            a, b = np.asarray(before.convert('RGBA')), np.asarray(after.convert('RGBA'))
            expected = (
                np.asarray(Image.open(patches / f'reading-{index:04d}.png').convert('RGBA'))
                if index in indices
                else a
            )
            assert np.array_equal(b, expected), ('Lossless encoding', index)
            scope = np.zeros((720, 840), bool)
            for region in regions:
                if index in region['frames']:
                    x, y, right, bottom = region['scope_xyxy']
                    scope[y:bottom, x:right] = True
            assert np.array_equal(a[~scope], b[~scope]), ('Outside reviewed regions', index)
            assert before.info['duration'] == after.info['duration']
            durations.append(after.info['duration'])
            if np.any(a != b):
                changes.append(index)
            if index in (0, 815):
                assert b.tobytes() == canonical, ('Common endpoint changed', index)
    assert set(changes) == indices and sum(durations) == 13599 and set(durations) <= {16, 17}
    partial.replace(target)
    manifest['reading_bottom_repair'] = {
        'version': 1,
        'date': '2026-11-07',
        'recipe': 'work/repair_reading_bottom.py',
        'bake_script': 'work/bake_reading_bottom.py',
        'source_sha256': digest(original),
        'regions': regions,
        'modified_indices': sorted(indices),
        'anchors': recipe['anchors'],
        'method': recipe['method'],
        'canonical_frame0_sha256': hashlib.sha256(canonical).hexdigest(),
        'canonical_unchanged': True,
        'outside_repair_regions_rgba_unchanged': True,
        'frame_count_and_duration_sequence_unchanged': True,
        'original_framing_and_relative_positions_unchanged': True,
        'validation': 'work/reading-bottom-validation.json',
    }
    checksums['files'][target.name] = {'bytes': target.stat().st_size, 'sha256': digest(target)}
    (output / 'manifest.json').write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
    )
    (output / 'source-checksums.json').write_text(
        json.dumps(checksums, indent=2) + '\n', encoding='utf-8'
    )
    report = {
        'lossless_frames_verified': 816,
        'duration_ms': sum(durations),
        'changed_frames': changes,
        'outside_repair_regions_rgba_unchanged': True,
        'canonical_unchanged': True,
        'source_sha256': digest(original),
        'candidate_sha256': digest(target),
    }
    (output.parent / 'bake-validation.json').write_text(
        json.dumps(report, indent=2) + '\n', encoding='utf-8'
    )
    print(json.dumps(report), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--source', type=Path, default=ROOT / 'backups/before-reading-bottom-fix-20261107/assets'
    )
    parser.add_argument(
        '--patches', type=Path, default=ROOT / 'work/sources/reading-bottom-candidate-20261107'
    )
    parser.add_argument(
        '--output', type=Path, default=ROOT / 'work/sources/reading-bottom-release-20261107/assets'
    )
    args = parser.parse_args()
    bake(args.source, args.patches, args.output)
