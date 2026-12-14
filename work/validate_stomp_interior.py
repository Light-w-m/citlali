"""Validate the stomp alpha repair against its immutable original frame pack."""

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
import numpy as np
from PIL import Image

from citlali_pet.animation.frame_stream import FrameArchive, pack_frame
from repair_stomp_handoff import native


def validate(source, candidate):
    before_index = json.loads((source / 'pet-frames.json').read_text(encoding='utf-8'))
    after_index = json.loads((candidate / 'pet-frames.json').read_text(encoding='utf-8'))
    metadata = json.loads((candidate / 'source.json').read_text(encoding='utf-8'))
    arows = before_index['animations']['stomping']['frames']
    brows = after_index['animations']['stomping']['frames']
    assert len(arows) == len(brows) == 296
    assert before_index['canvas'] == after_index['canvas'] == [840, 720]
    assert before_index['display_canvas'] == after_index['display_canvas'] == [560, 480]
    allowed = np.zeros((720, 840), bool)
    allowed[380:560, 350:560] = True
    allowed[280:355, 480:558] = True
    counts, durations = [], []
    canonical = np.asarray(Image.open(ROOT / 'assets/standing-obs.webp').convert('RGBA'))
    # Manually confirmed rock points, selected from the original-video proof.
    probes = {
        144: [(460, 400), (457, 410), (457, 420)],
        160: [(535, 320)],
        176: [(522, 320)],
        192: [(503, 320)],
    }
    probe_results = []
    with (
        (source / before_index['data']).open('rb') as af,
        (candidate / after_index['data']).open('rb') as bf,
    ):
        for number, (arow, brow) in enumerate(zip(arows, brows)):
            a, b = native(af, arow['native']), native(bf, brow['native'])
            assert arow['ms'] == brow['ms']
            durations.append(brow['ms'])
            changed = np.any(a != b, axis=2)
            assert not (changed & ~allowed).any(), (
                number,
                'outside confirmed recovery-hole windows',
            )
            if number < 120 or number == 295:
                assert not changed.any(), (number, 'opening or exact idle endpoint changed')
            assert np.all(b[changed] == 0), (number, 'repair must only clear background')
            retained = b[:, :, 3] > 0
            assert np.array_equal(a[retained], b[retained]), (number, 'retained RGB/alpha changed')
            r, g, blue = a[:, :, :3].astype('int16').transpose(2, 0, 1)
            bright_skin = (
                (r > 195) & (g > 150) & (blue > 120) & (r - blue > 18) & (a[:, :, 3] > 220)
            )
            purple = (blue > r + 12) & (a[:, :, 3] > 220)
            assert not (changed & bright_skin).any(), (number, 'solid skin changed')
            assert not (changed & purple).any(), (number, 'solid purple costume changed')
            if number == 176:
                assert np.array_equal(a[411:434, 437:457], b[411:434, 437:457]), (
                    'Confirmed gold ornament changed'
                )
            for x, y in probes.get(number, []):
                assert a[y, x, 3] > 100, (number, x, y, 'probe was not visible in original')
                assert b[y, x, 3] == 0, (number, x, y, 'confirmed rock remains')
                probe_results.append([number, x, y])
            count = int(changed.sum())
            counts.append(count)
            assert (
                count == metadata['internal_background_cleanup']['removed_pixels_per_frame'][number]
            )
            alpha = b[:, :, 3]
            assert (
                max(alpha[:6].max(), alpha[-6:].max(), alpha[:, :6].max(), alpha[:, -6:].max()) == 0
            )
            assert (alpha > 128).sum() > 20000, (number, 'character missing')
            if number == 295:
                assert np.array_equal(b, canonical), 'Idle canonical no longer exact'
    assert sum(durations) == 4933 and set(durations) == {16, 17}
    archive = FrameArchive(candidate / 'pet-frames.json')
    for size in ((336, 288), (560, 480), (728, 624), (840, 720)):
        assert archive.read('stomping', 295, size) == pack_frame(
            Image.fromarray(canonical).resize(size, Image.Resampling.LANCZOS)
        )
    report = {
        'frames': 296,
        'duration_ms': 4933,
        'changed_frames': [i for i, n in enumerate(counts) if n],
        'removed_pixels': sum(counts),
        'canvas_and_frame_timings_exact': True,
        'outside_recovery_holes_pixel_exact': True,
        'retained_rgb_and_alpha_pixel_exact': True,
        'solid_skin_and_purple_cloth_preserved': True,
        'frame176_gold_ornament_pixel_exact': True,
        'head_above_y270_boots_below_y560_and_opening_pixel_exact': True,
        'full_canvas_framing_unchanged': True,
        'confirmed_rock_probes_now_transparent': probe_results,
        'six_pixel_transparent_border_all_frames': True,
        'idle_endpoint_pixel_exact_at_four_sizes': True,
        'canonical_rgba_sha256': hashlib.sha256(canonical.tobytes()).hexdigest(),
    }
    (candidate / 'validation.json').write_text(
        json.dumps(report, indent=2) + '\n', encoding='utf-8'
    )
    print(
        'All 296 frames: timing, retained pixels, skin, gold, purple cloth, margins and idle endpoint verified.',
        flush=True,
    )
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--candidate', type=Path, required=True)
    args = parser.parse_args()
    validate(args.source.resolve(), args.candidate.resolve())
