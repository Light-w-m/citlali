"""Compare runs of held poses and transparency in the staged or installed motion assets."""

import argparse
import json
from pathlib import Path

from smooth_motion import CANVAS, OUT, ROOT, SOURCE, bounds, measure, motion, native, write

# The asset tools above register local imaging dependencies.
# isort: split
import cv2
import numpy as np
from PIL import Image


def frames(folder, name):
    if name in ('standing', 'reading', 'drinking'):
        with Image.open(folder / (name + '-obs.webp')) as video:
            for n in range(video.n_frames):
                video.seek(n)
                pixels = np.asarray(video.convert('RGBA'))
                yield pixels, video.info['duration']
    else:
        base = folder / ('walking' if name.startswith('walking_') else name)
        pack = json.loads((base / 'pet-frames.json').read_text())
        with (base / pack['data']).open('rb') as file:
            for row in pack['animations'][name]['frames']:
                yield native(file, row['native']), row['ms']


def stats(steps):
    steps = np.array(steps)
    # 0.04 separates capture noise from genuine motion in the OBS clips.
    active = np.flatnonzero(steps >= 0.04) + 1
    longest = int(np.diff(np.r_[0, active, len(steps) + 1]).max())
    return {
        'near_repeats': int(sum(steps < 0.04)),
        'longest_pose_frames': longest,
        'max_step': round(float(steps.max()), 4),
        'median_step': round(float(np.median(steps)), 4),
    }


def check_drinking_pillow(alpha, index, previous):
    """Track the last opaque row per column so a small flash cannot hide in a frame mean."""
    if 29 <= index <= 38:
        # The moving flap should remain visible even on the synthetic opening poses.
        bottom = alpha.shape[0] - 1 - np.argmax(alpha[::-1, 431:455] > 128, axis=0)
        assert 3 <= bottom[12:].max() - bottom[0] <= 9, (index, 'missing pillow flap')
    if 48 <= index <= 55:
        assert not alpha[631:685, 290:320].any(), (index, 'pink reflection')
    if 198 <= index <= 245:
        assert alpha[579:609, 410:484].min() == 255, (index, 'hole under highlight')
    if 47 <= index <= 830:
        bottom = alpha.shape[0] - 1 - np.argmax(alpha[::-1, 341:525] > 128, axis=0)
        if previous is not None:
            # The first landing moves faster than the seated bobbing.
            jump = np.abs(bottom - previous).max()
            assert jump <= (7 if index <= 56 else 3), (index, 'pillow edge jump', jump)
        return bottom
    return None


def check_cyan_details(alpha, name, n):
    """Even one keyed frame lets the desktop flash through the costume."""
    if (
        name == 'standing'
        or (name == 'reading' and (n < 12 or n >= 780))
        or (name == 'drinking' and (n < 12 or n >= 932))
        or (name == 'stomping' and n >= 245)
    ):
        # Stomp interpolation rounds some opaque fabric down by one level.
        minimum = 254 if name == 'stomping' else 255
        assert alpha[277:302, 435:462].min() >= minimum, (name, n, 'ribbon')
    if name == 'reading' and 658 <= n <= 660:
        assert alpha[228:242, 476:490].min() == 255, (name, n, 'brooch')
    if name == 'drinking':
        # Test solid interiors over the entire movement, including frames
        # which were intact in the original. Avoid the moving sleeve gaps.
        for start, end, x, y, right, bottom in (
            (19, 32, 399, 365, 440, 405),
            (30, 100, 412, 315, 444, 415),
            (290, 319, 425, 295, 466, 415),
            (320, 759, 420, 325, 470, 415),
            (760, 816, 403, 325, 451, 368),
            (760, 816, 399, 371, 459, 427),
            (817, 836, 390, 380, 427, 424),
            (837, 842, 381, 384, 408, 409),
        ):
            if start <= n <= end:
                assert alpha[y:bottom, x:right].min() == 255, (name, n, 'brooch or emblem')


def scan(folder, name, idle, check):
    first = last = None
    previous_rim = None
    delays, changes, soles, boxes = [], [], [], []
    for n, (image, ms) in enumerate(frames(folder, name)):
        x, y, w, h = bounds(image)
        assert image.shape == (*CANVAS[::-1], 4)
        assert min(x, y, 840 - x - w, 720 - y - h) >= 6, (name, n)
        assert (image[:, :, 3] > 128).sum() > 20000
        boxes.append([x, y, x + w, y + h])
        delays.append(ms)
        if name.startswith('walking_'):
            soles.append(int(np.where(image[:, :, 3] > 128)[0].max()))
        if check:
            check_cyan_details(image[:, :, 3], name, n)
            if name == 'drinking':
                previous_rim = check_drinking_pillow(image[:, :, 3], n, previous_rim)
            if name == 'drinking' and n in range(25, 36):
                assert (image[518:606, 390:475, 3] > 128).sum() > 1100
            if name == 'drinking' and n == 834:
                assert (image[485:590, 343:525, 3] > 128).sum() > 4000
            if name == 'reading' and n == 678:
                assert (image[300:470, 550:755, 3] > 128).sum() > 6000
            if name == 'stomping' and 170 <= n < 210:
                mask = np.uint8(image[600:688, 350:570, 3] > 128)
                _, _, components, _ = cv2.connectedComponentsWithStats(mask)
                assert sum(components[1:, 4] > 300) == 2
            if name == 'standing':
                for x1, y1, x2, y2 in ((310, 462, 398, 509), (518, 462, 598, 509)):
                    r, g, b, a = np.moveaxis(image[y1:y2, x1:x2].astype('int16'), 2, 0)
                    assert not np.any((g > r + 10) & (b > r + 20) & (a > 80)), n
        small = measure(image)
        if first is None:
            first = small
            if name in ('reading', 'standing', 'drinking'):
                assert np.array_equal(image, idle)
        else:
            changes.append(motion(last, small))
        last = small
    if name in ('reading', 'standing', 'drinking', 'stomping'):
        assert np.array_equal(image, idle)
    result = dict(frames=len(delays), duration_ms=sum(delays), **stats(changes))
    result['bounds'] = np.r_[np.min(boxes, axis=0)[:2], np.max(boxes, axis=0)[2:]].tolist()
    if name != 'stomping':
        result['loop_step'] = round(motion(last, first), 4)
    if soles:
        result.update(sole_range=[min(soles), max(soles)], sole_seam=abs(soles[0] - soles[-1]))
    return result, delays, changes


def validate(source, output):
    report = {
        'metric': 'Mean absolute change in half-size premultiplied RGBA, excluding loop seam. Values below 0.04 count as near repeats.',
        'actions': {},
    }
    idle = np.asarray(Image.open(source / 'standing-obs.webp').convert('RGBA'))
    repaired_idle = np.asarray(Image.open(output / 'standing-obs.webp').convert('RGBA'))
    for name in (
        'standing',
        'drinking',
        'reading',
        'stomping',
        'dragging',
        'walking_left',
        'walking_right',
    ):
        before, timing, _ = scan(source, name, idle, False)
        after, new, changes = scan(output, name, repaired_idle, True)
        print(name, before, after, flush=True)
        assert new == (timing[:176] if name == 'dragging' else timing)
        if name in ('standing', 'drinking', 'reading', 'stomping'):
            assert after['near_repeats'] < before['near_repeats'] / 5
            assert after['longest_pose_frames'] <= 3
        if name.startswith('walking_'):
            assert after['sole_seam'] <= 1 and min(changes) > 0.8
        if name == 'dragging':
            assert after['loop_step'] < after['max_step'] and min(changes) > 1
        report['actions'][name] = {'before': before, 'after': after}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    write(OUT.parent / 'cadence-validation.json', report)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=SOURCE)
    parser.add_argument(
        '--output', type=Path, default=OUT if (OUT / 'manifest.json').is_file() else ROOT / 'assets'
    )
    args = parser.parse_args()
    validate(args.source, args.output)
