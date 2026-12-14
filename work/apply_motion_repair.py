"""Validate full-frame repair candidates before updating local source assets."""

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from checksums import digest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
from citlali_pet.animation.frame_stream import FrameArchive, pack_frame


def validate(candidate, backup, apply=False):
    manifest = json.loads((ROOT / 'assets/manifest.json').read_text(encoding='utf-8'))
    recipe = json.loads((candidate / 'endpoint-warp.json').read_text(encoding='utf-8'))
    cleanup = json.loads((candidate / 'shoulder-star-cleanup.json').read_text(encoding='utf-8'))
    canonical = Image.open(backup / 'assets/standing-obs.webp').convert('RGBA')
    report = {
        'canvas': [840, 720],
        'canonical_frame0_sha256': hashlib.sha256(canonical.tobytes()).hexdigest(),
        'method': recipe['method'],
        'animations': {},
        'full_character_and_props_preserved': True,
        'shoulder_star_cleanup': cleanup,
        'source_capture_holds_preserved': True,
    }
    for name, spec in manifest['animations'].items():
        filename = spec['file']
        original, repaired = backup / 'assets' / filename, candidate / filename
        assert digest(original) == recipe['animations'][name]['input_sha256']
        assert digest(ROOT / 'assets' / filename) in (digest(original), digest(repaired)), (
            'Source changed after candidate creation'
        )
        endpoints = set(recipe['animations'][name]['replaced_indices'])
        changed = []
        removed = {}
        durations = []
        with Image.open(original) as before, Image.open(repaired) as after:
            assert before.n_frames == after.n_frames == spec['frames']
            for index in range(before.n_frames):
                before.seek(index)
                after.seek(index)
                a, b = (
                    np.asarray(before.convert('RGBA')).copy(),
                    np.asarray(after.convert('RGBA')).copy(),
                )
                assert a.shape == b.shape == (720, 840, 4)
                assert before.info['duration'] == after.info['duration']
                durations.append(after.info['duration'])
                difference = np.any(a != b, axis=2)
                if difference.any():
                    changed.append(index)
                if index not in endpoints:
                    if name == 'standing' and str(index) in cleanup['removed_pixels_per_frame']:
                        x, y, right, bottom = cleanup['box']
                        assert not difference[:y].any() and not difference[bottom:].any()
                        assert not difference[:, :x].any() and not difference[:, right:].any()
                        assert np.all(b[difference] == 0), (
                            'Background repair changed retained character colours'
                        )
                        removed[index] = int(difference.sum())
                        assert removed[index] == cleanup['removed_pixels_per_frame'][str(index)]
                    else:
                        assert not difference.any(), (
                            name,
                            index,
                            'Pixels outside repair scope changed',
                        )
                if index in (0, before.n_frames - 1):
                    assert np.array_equal(b, np.asarray(canonical)), (
                        name,
                        index,
                        'Canonical endpoint changed',
                    )
                alpha = b[:, :, 3]
                assert (alpha > 128).sum() > 2000, (name, index, 'Character missing')
                assert (
                    max(alpha[:6].max(), alpha[-6:].max(), alpha[:, :6].max(), alpha[:, -6:].max())
                    == 0
                ), (name, index, 'Canvas clipping')
                if name == 'drinking' and index == 833:
                    assert (alpha[485:590, 343:525] > 128).sum() > 4000, 'Detached cushion missing'
                if name == 'reading' and index == 676:
                    assert (alpha[300:470, 550:755] > 128).sum() > 6000, 'Sideways cushion missing'
        assert sum(durations) == spec['duration_ms'] and set(durations) <= {16, 17}
        report['animations'][name] = {
            'frames': spec['frames'],
            'duration_ms': sum(durations),
            'changed_frames': changed,
            'untouched_frames_pixel_identical': spec['frames'] - len(changed),
            'canonical_start_and_end_exact': True,
            'six_pixel_transparent_margin_all_frames': True,
            'sha256': digest(repaired),
            'bytes': repaired.stat().st_size,
        }
        print(name, spec['frames'], 'full frames verified;', len(changed), 'changed', flush=True)
    archive = FrameArchive(ROOT / 'assets/stomping/pet-frames.json')
    last = len(archive.animations['stomping']['frames']) - 1
    assert archive.read('stomping', last, (840, 720)) == pack_frame(canonical), (
        'Stomp return needs another canonical'
    )
    report['stomp_final_frame_still_exact_idle'] = True
    if apply:
        for name, spec in manifest['animations'].items():
            shutil.copy2(candidate / spec['file'], ROOT / 'assets' / spec['file'])
            spec['endpoint_transition'] = (
                'motion-aligned constant-speed bridge, one registered silhouette'
            )
        manifest['motion_cleanup'] = {
            'version': 1,
            'date': '2026-10-28',
            'endpoint_frames_each_side': 12,
            'canonical_unchanged': True,
            'shoulder_star_frames': [23, 30],
            'source_capture_holds_preserved': True,
        }
        (ROOT / 'assets/manifest.json').write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
        )
        files = {
            spec['file']: {
                'bytes': (ROOT / 'assets' / spec['file']).stat().st_size,
                'sha256': digest(ROOT / 'assets' / spec['file']),
            }
            for spec in manifest['animations'].values()
        }
        (ROOT / 'assets/source-checksums.json').write_text(
            json.dumps({'version': 1, 'files': files}, indent=2) + '\n', encoding='utf-8'
        )
        path = ROOT / 'assets/stomping/source.json'
        metadata = json.loads(path.read_text(encoding='utf-8'))
        metadata['handoff_repair']['reference_frame0_sha256'] = report['canonical_frame0_sha256']
        path.write_text(json.dumps(metadata, indent=2) + '\n', encoding='utf-8')
    (ROOT / 'work/motion-asset-validation.json').write_text(
        json.dumps(report, indent=2) + '\n', encoding='utf-8'
    )
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--backup', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    validate(args.candidate.resolve(), args.backup.resolve(), args.apply)
