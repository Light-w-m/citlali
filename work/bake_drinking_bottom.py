"""Encode reviewed drinking-foot PNG patches into a lossless candidate WebP.

The source backup remains read-only. This never installs formal assets.
"""

import argparse
import hashlib
import json
import subprocess
import tempfile
from pathlib import Path

from checksums import digest
from repair_drinking_bottom import ROOT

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
    assert indices and all(isinstance(i, int) and 0 < i < 944 for i in indices)
    x, y, right, bottom = recipe['scope_xyxy']
    assert 330 <= x < right <= 580 and 560 <= y < bottom <= 700
    manifest = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))
    checksums = json.loads((source / 'source-checksums.json').read_text(encoding='utf-8'))
    original = source / 'drinking-obs.webp'
    assert digest(original) == checksums['files'][original.name]['sha256']
    assert recipe['source_sha256'] == digest(original), 'Patches belong to a different source'
    spec = manifest['animations']['drinking']
    assert spec['frames'] == 945 and spec['duration_ms'] == 15749
    target = output / 'drinking-obs.webp'
    partial = output / 'drinking-obs.partial.webp'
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
                    Image.open(patches / f'drinking-{index:04d}.png').convert('RGBA')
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
    scope = np.zeros((720, 840), bool)
    scope[y:bottom, x:right] = True
    canonical = Image.open(source / 'standing-obs.webp').convert('RGBA').tobytes()
    with Image.open(original) as before, Image.open(partial) as after:
        assert before.n_frames == after.n_frames == 945
        for index in range(945):
            before.seek(index)
            after.seek(index)
            a, b = np.asarray(before.convert('RGBA')), np.asarray(after.convert('RGBA'))
            expected = (
                np.asarray(Image.open(patches / f'drinking-{index:04d}.png').convert('RGBA'))
                if index in indices
                else a
            )
            assert np.array_equal(b, expected), ('Lossless encoding', index)
            assert np.array_equal(a[~scope], b[~scope]), ('Outside feet', index)
            assert before.info['duration'] == after.info['duration']
            durations.append(after.info['duration'])
            if np.any(a != b):
                changes.append(index)
            if index in (0, 944):
                assert b.tobytes() == canonical, ('Common endpoint changed', index)
    assert set(changes) == indices and sum(durations) == 15749 and set(durations) <= {16, 17}
    partial.replace(target)
    manifest['drinking_bottom_repair'] = {
        'version': 1,
        'date': '2026-11-06',
        'recipe': 'work/repair_drinking_bottom.py',
        'bake_script': 'work/bake_drinking_bottom.py',
        'source_sha256': digest(original),
        'scope_xyxy': recipe['scope_xyxy'],
        'modified_indices': sorted(indices),
        'method': recipe['method'],
        'canonical_frame0_sha256': hashlib.sha256(canonical).hexdigest(),
        'canonical_unchanged': True,
        'outside_feet_rgba_unchanged': True,
        'frame_count_and_duration_sequence_unchanged': True,
        'full_character_and_pillow_preserved': True,
        'validation': 'work/drinking-bottom-validation.json',
    }
    checksums['files'][target.name] = {'bytes': target.stat().st_size, 'sha256': digest(target)}
    (output / 'manifest.json').write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
    )
    (output / 'source-checksums.json').write_text(
        json.dumps(checksums, indent=2) + '\n', encoding='utf-8'
    )
    report = {
        'lossless_frames_verified': 945,
        'duration_ms': sum(durations),
        'changed_frames': changes,
        'outside_feet_rgba_unchanged': True,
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
        '--source', type=Path, default=ROOT / 'backups/before-drinking-bottom-fix-20261106/assets'
    )
    parser.add_argument(
        '--patches', type=Path, default=ROOT / 'work/sources/drink-bottom-candidate-20261106'
    )
    parser.add_argument(
        '--output', type=Path, default=ROOT / 'work/sources/drink-bottom-release-20261106/assets'
    )
    args = parser.parse_args()
    bake(args.source, args.patches, args.output)
