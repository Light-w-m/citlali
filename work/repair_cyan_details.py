"""Recover the ribbon, brooch and drink emblem lost to the cyan backdrop key.

Offline only. Use the pre-repair assets and the original OBS captures.
All edits are confined to missing opacity inside the three filmed details.
"""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from checksums import digest
from smooth_motion import DRINK, ROOT, encode_main, signature, write

# The motion tools register the local OpenCV dependency.
# isort: split
import cv2
import numpy as np
from PIL import Image

from extract_obs import AFFINE, CROP, SOURCES
from repair_stomp_handoff import encode, native
from repair_stomp_interior import copy_record, encode_native

VIDEO_SHA = '79e71bfce3df0d01a6ad8b663c6d7826d3c10a4701c3e1f847e9dde3b10c6cb7'
READING_SHA = 'bc215f2f3c1b01579b682f73aaa616c5039b374753655f97abe4c4b562508354'
LEFT, TOP, RIGHT, BOTTOM = 340, 208, 520, 450
TILE = np.s_[TOP:BOTTOM, LEFT:RIGHT]
IDLE = round(SOURCES['standing'][1] * 60)
RIBBON = (435, 277, 462, 302)


def regions(name, i):
    # The same standing pose is baked into the loops and the last stomp.
    if (
        name == 'standing'
        or (name == 'reading' and (i < 12 or i >= 780))
        or (name == 'drinking' and (i < 12 or i >= 932))
        or (name == 'stomping' and i >= 245)
    ):
        yield 'ribbon', RIBBON
    if name == 'reading' and i == 659:
        yield 'brooch', (472, 224, 495, 246)
    if name != 'drinking':
        return
    # Follow the emblem as the hands raise and lower the drink. Leave the
    # open gaps between the can, sleeve and torso connected to the outside.
    if 19 <= i <= 100:
        yield 'emblem', (396, 310, 448, 414)
    if 290 <= i < 320:
        yield 'emblem', (426, 297, 465, 406)
    if 320 <= i < 760:
        yield 'brooch', (425, 325, 467, 368)
        yield 'emblem', (420, 370, 470, 412)
    if 760 <= i < 817:
        yield 'brooch', (403, 325, 451, 368)
        yield 'emblem', (399, 370, 459, 427)
    if 817 <= i <= 842:
        yield 'emblem', (365, 373, 427, 424)


def holes(tile, name, i):
    for part, (x, y, r, b) in regions(name, i):
        area = np.s_[y - TOP : b - TOP, x - LEFT : r - LEFT]
        alpha = tile[area][:, :, 3]
        # The old stomp also has scattered opaque pixels rounded down to 254.
        missing = alpha < (254 if name == 'stomping' and i != 295 else 255)
        count, labels, boxes, _ = cv2.connectedComponentsWithStats(np.uint8(missing))
        mask = np.zeros_like(missing)
        for j in range(1, count):
            u, v, w, h, _ = boxes[j]
            if u and v and u + w < r - x and v + h < b - y:
                assert w <= 21 and h <= 20, (name, i, part, w, h)
                mask |= labels == j
        if mask.any():
            yy, xx = np.where(mask)
            yield part, (yy + y - TOP, xx + x - LEFT)


def recorded_tile(image):
    transform = AFFINE.copy()
    transform[:, 2] -= [LEFT, TOP]
    crop = image[CROP[1] : CROP[3], CROP[0] : CROP[2]]
    tile = cv2.warpAffine(crop, transform, (RIGHT - LEFT, BOTTOM - TOP))
    return cv2.cvtColor(tile, cv2.COLOR_BGR2RGB)


def capture(path, reading):
    assert digest(path) == VIDEO_SHA
    assert digest(reading) == READING_SHA
    video = cv2.VideoCapture(str(reading))
    try:
        video.set(cv2.CAP_PROP_POS_FRAMES, round(SOURCES['reading'][1] * 60) + 659)
        ok, image = video.read()
        if not ok:
            raise ValueError('Cannot decode the reading brooch')
        frames = {'reading': recorded_tile(image)}
    finally:
        video.release()
    video = cv2.VideoCapture(str(path))
    try:
        for i in range(IDLE + 141):
            if not video.grab():
                raise ValueError(f'Missing frame {i}')
            if 15 <= i <= 105 or 285 <= i <= 850 or i >= IDLE:
                ok, image = video.retrieve()
                if not ok:
                    raise ValueError(f'Cannot decode frame {i}')
                frames[i] = recorded_tile(image)
    finally:
        video.release()
    return frames


def registered(tile, points, source):
    # Match the intact border, excluding all keyed pixels. Only translations
    # are needed over a patch this small, including on interpolated frames.
    yy, xx = points
    x, y = int(xx.min()) - 7, int(yy.min()) - 7
    r, b = int(xx.max()) + 8, int(yy.max()) + 8
    target = tile[y:b, x:r]
    mask = np.uint8(target[:, :, 3] >= 254)
    margin = 12
    search = source[y - margin : b + margin, x - margin : r + margin]
    cost = cv2.matchTemplate(search, target[:, :, :3], cv2.TM_SQDIFF, mask=mask)
    error, _, (u, v), _ = cv2.minMaxLoc(cost)
    error = max(0, error) / (3 * mask.sum())
    dx, dy = u - margin, v - margin
    if error < 1:
        return error, source[yy + dy, xx + dx]

    def refine(curve, k):
        if k == 0 or k + 1 == len(curve):
            return 0
        a, b, c = curve[k - 1 : k + 2]
        return 0.5 * (a - c) / max(a + c - 2 * b, 1)

    cx = (x + r - 1) / 2 + dx + refine(cost[v], u)
    cy = (y + b - 1) / 2 + dy + refine(cost[:, u], v)
    rgb = cv2.getRectSubPix(source, (r - x, b - y), (float(cx), float(cy)))
    return error, rgb[yy - y, xx - x]


def shared_ribbon(points, opacity, reference):
    # The dangling ribbon sways independently from the two long tails.
    # Match its keyed inset by its opacity-weighted centre, not by the
    # neighbouring seams. These are the measured coordinates on idle 0.
    yy, xx = points
    weights = 255 - opacity[:, 0]
    x = xx.astype(np.float32) + (447.8 - LEFT - np.average(xx, weights=weights))
    y = yy.astype(np.float32) + (289.2 - TOP - np.average(yy, weights=weights))
    return cv2.remap(reference, np.float32(x), np.float32(y), cv2.INTER_LINEAR).reshape(-1, 3)


def repair(tile, name, i, frames, counts):
    for part, points in holes(tile, name, i):
        old = tile[points].astype(np.float32)
        opacity = old[:, 3:]
        if part == 'ribbon' and (name != 'standing' or i < 11 or i > 140):
            colors = shared_ribbon(points, opacity, frames[IDLE])
        elif name == 'reading':
            loss, colors = registered(tile, points, frames['reading'])
            assert loss < 1, (name, i, loss)
        else:
            if name == 'standing':
                slot = IDLE + i
            else:
                # Account for the redistributed holds in the drink.
                slot = (
                    round(np.interp(i, list(DRINK.values()), list(DRINK.keys())))
                    if i <= 60 or i >= 828
                    else i
                )
            best = float('inf')
            for n in (slot, slot - 1, slot + 1, slot - 2, slot + 2):
                if n not in frames:
                    continue
                loss, samples = registered(tile, points, frames[n])
                if loss < best:
                    best, colors = loss, samples
                if best < 1:
                    break
            assert best < 45**2, (name, i, part, best)
        rgb = (old[:, :3] * opacity + colors.astype(np.float32) * (255 - opacity)) / 255
        tile[points] = np.column_stack((np.rint(rgb), np.full(len(rgb), 255)))
        counts[part] += 1


def corrected_frames(source, name, frames, counts):
    with Image.open(source) as animation:
        for i in range(animation.n_frames):
            animation.seek(i)
            pose = np.array(animation.convert('RGBA'))
            repair(pose[TILE], name, i, frames, counts)
            yield pose


def sync_stomp(source, output, frames, canonical, counts):
    output.mkdir(exist_ok=True)
    meta = json.loads((source / 'source.json').read_text(encoding='utf-8'))
    for filename, expected in meta['files'].items():
        assert signature(source / filename) == expected
    pack = json.loads((source / 'pet-frames.json').read_text())
    assert pack['version'] == 1 and pack['data'] == 'pet-frames.bin'
    changes = pack['animations']['stomping']['frames']
    assert len(changes) == 296
    with (
        (source / pack['data']).open('rb') as original,
        (output / pack['data']).open('wb') as packed,
    ):
        for i, row in enumerate(changes):
            previous = counts['ribbon']
            if i >= 245:
                pose = native(original, row['native'])
                repair(pose[TILE], 'stomping', i, frames, counts)
            if counts['ribbon'] == previous:
                for key in ('native', 'display'):
                    row[key] = copy_record(original, row[key], packed)
            else:
                canvas = Image.fromarray(pose)
                row['native'] = encode_native(packed, canvas, row['native'][2:])
                row['display'] = encode(
                    packed, canvas.resize((560, 480), Image.Resampling.LANCZOS), True
                )
        assert pose.tobytes() == canonical
        pack['data_bytes'] = packed.tell()
    write(output / 'pet-frames.json', pack, compact=True)
    meta['handoff_repair']['reference_frame0_sha256'] = hashlib.sha256(canonical).hexdigest()
    meta['cyan_detail_repair'] = {
        'script': 'work/repair_cyan_details.py',
        'source_pack_sha256': meta['files'][pack['data']]['sha256'],
        'ribbon_frames': counts['ribbon'],
    }
    meta['files'] = {filename: signature(output / filename) for filename in meta['files']}
    write(output / 'source.json', meta)


def bake(source, output, video, reading):
    if output in (source, ROOT / 'assets') or source in output.parents:
        raise ValueError('Use a separate staging folder')
    output.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))
    checks = json.loads((source / 'source-checksums.json').read_text())
    assert 'cyan_detail_repair' not in manifest
    details = {
        'script': 'work/repair_cyan_details.py',
        'recording_sha256': VIDEO_SHA,
        'reading_recording_sha256': READING_SHA,
        'source_sha256': {k: v['sha256'] for k, v in checks['files'].items()},
        'method': 'Restore only missing opacity with registered OBS colours inside the ribbon, brooch and drink emblem.',
        'repaired_frames': {},
    }
    frames = capture(video, reading)
    print('Loaded the original drink, reading and standing poses', flush=True)
    for name, spec in manifest['animations'].items():
        filename = spec['file']
        assert signature(source / filename) == checks['files'][filename]
        counts = Counter()
        encode_main(
            output / filename,
            corrected_frames(source / filename, name, frames, counts),
            spec['frames'],
        )
        checks['files'][filename] = signature(output / filename)
        details['repaired_frames'][name] = dict(counts)
        print(name, counts, flush=True)
    with Image.open(output / manifest['animations']['standing']['file']) as idle:
        canonical = idle.convert('RGBA').tobytes()
    details['shared_frame_sha256'] = hashlib.sha256(canonical).hexdigest()
    sync_stomp(source / 'stomping', output / 'stomping', frames, canonical, Counter())
    manifest['cyan_detail_repair'] = details
    write(output / 'manifest.json', manifest)
    write(output / 'source-checksums.json', checks)
    print('Repaired the shared standing pose', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / 'assets')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--video', type=Path, default=SOURCES['drinking'][0])
    parser.add_argument('--reading', type=Path, default=SOURCES['reading'][0])
    args = parser.parse_args()
    bake(args.source.resolve(), args.output.resolve(), args.video, args.reading)
