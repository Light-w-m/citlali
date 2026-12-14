"""Reconstruct held video frames offline. Never rerun on already repaired media.

Uses the original transparent videos and motion packs, NumPy, OpenCV and ffmpeg.
Run with --source pointing at the saved assets directory. Output is staged
separately for review before installing. No optical flow in the desktop app.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / 'work/sources/drag-deps'))

import cv2
import numpy as np
from PIL import Image

from checksums import digest
from repair_stomp_handoff import encode, native

cv2.setNumThreads(3)
CANVAS = (840, 720)
OUT = ROOT / 'work/sources/smooth-1214/assets'
SOURCE = ROOT / 'backups/before-smooth-playback-20261214/assets'


def signature(path):
    return {'bytes': path.stat().st_size, 'sha256': digest(path)}


def write(path, data, compact=False):
    options = {'separators': (',', ':')} if compact else {'indent': 2}
    path.write_text(json.dumps(data, ensure_ascii=False, **options) + '\n', encoding='utf-8')


def premult(image):
    p = image.astype(np.float32)
    p[:, :, :3] *= p[:, :, 3:4] / 255
    return p


def straight(p):
    a = p[:, :, 3:4]
    p[:, :, :3] = np.divide(p[:, :, :3] * 255, a, out=np.zeros_like(p[:, :, :3]), where=a >= 0.5)
    return np.uint8(np.clip(p + 0.5, 0, 255))


def measure(image):
    """Compare half-resolution, alpha-weighted texture as well as the silhouette."""
    p = image.copy()
    for i in range(3):
        p[:, :, i] = cv2.multiply(image[:, :, i], image[:, :, 3], scale=1 / 255)
    return cv2.resize(p, (420, 360), interpolation=cv2.INTER_AREA)


def motion(previous, current):
    return cv2.norm(previous, current, cv2.NORM_L1) / current.size


def bounds(image):
    return cv2.boundingRect(image[:, :, 3])


def field(a, b):
    def feature(p):
        g = cv2.cvtColor(p[:, :, :3], cv2.COLOR_RGB2GRAY)
        return np.uint8(0.74 * g + 0.26 * p[:, :, 3] + 0.5)

    tracker = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    tracker.setFinestScale(0)
    tracker.setVariationalRefinementIterations(6)
    f = tracker.calc(feature(a), feature(b), None)
    return cv2.GaussianBlur(f, (5, 5), 0.85)


def warp(p, flow, grid, t):
    # Invert the displacement at the intermediate time. One correction is
    # sufficient for these small, tightly spaced key poses.
    mapped = grid - flow * t
    shift = cv2.remap(flow, mapped, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return cv2.remap(p, grid - shift * t, None, cv2.INTER_LINEAR)


def separate_pillow(p, n):
    # Recorded knee/boot contours in the drinking clip. The cushion grows
    # while the boots move in the opposite direction, invalidating one flow.
    borders = {
        19: [(412, 526), (427, 515), (444, 521), (449, 532)],
        23: [(382, 527), (403, 516), (422, 510), (437, 508), (453, 513), (470, 520), (484, 528)],
        25: [
            (380, 524),
            (395, 514),
            (417, 510),
            (429, 506),
            (436, 502),
            (444, 502),
            (456, 510),
            (476, 515),
            (487, 525),
        ],
        34: [
            (354, 530),
            (370, 523),
            (377, 504),
            (390, 500),
            (409, 506),
            (419, 507),
            (429, 504),
            (436, 493),
            (441, 493),
            (448, 503),
            (470, 509),
            (481, 510),
            (499, 520),
            (503, 530),
        ],
        35: [
            (317, 540),
            (341, 530),
            (358, 517),
            (362, 508),
            (384, 503),
            (410, 508),
            (420, 502),
            (431, 485),
            (442, 485),
            (450, 505),
            (462, 510),
            (478, 510),
            (491, 504),
            (511, 515),
            (517, 525),
            (535, 530),
            (545, 538),
        ],
        831: [
            (241, 519),
            (307, 496),
            (358, 489),
            (372, 474),
            (401, 467),
            (427, 470),
            (450, 454),
            (485, 461),
            (509, 479),
            (550, 485),
            (613, 498),
        ],
        833: [(321, 511), (375, 485), (490, 485), (526, 509)],
    }
    if n in (675, 676):
        mask = np.zeros(p.shape[:2], np.uint8)
        if n == 675:
            pts = [
                (596, 290),
                (596, 320),
                (565, 351),
                (554, 369),
                (525, 387),
                (497, 403),
                (498, 453),
                (479, 458),
                (479, 484),
                (500, 501),
                (740, 501),
                (740, 290),
            ]
            cv2.fillPoly(mask, [np.int32(pts)], 1)
        else:
            _, labels = cv2.connectedComponents(np.uint8(p[:, :, 3] > 0))
            mask[labels == labels[370, 651]] = 1
        result = p.copy()
        result[mask > 0] = 0
        return result, p * mask[:, :, None]
    if n not in borders:
        return p, None
    pts = borders[n]
    region = np.zeros(p.shape[:2], np.uint8)
    polygon = pts + [(pts[-1][0], 690), (pts[0][0], 690)]
    cv2.fillPoly(region, [np.int32(polygon)], 1)
    result = p.copy()
    result[region > 0] = 0
    return result, p * region[:, :, None]


def pillow_layer(p, q, t):
    # Resize a single recorded texture behind the moving boots. The last
    # floating pillow provides a complete outline even under occluded knees.
    def extent(part):
        if part is None:
            return np.float32([433, 532, 1, 1])
        return np.float32(bounds(part))

    x, y, w, h = np.rint(extent(p) * (1 - t) + extent(q) * t).astype(int)
    source = q if q is not None else p
    u, v, width, height = bounds(source)
    layer = np.zeros((720, 840, 4), np.float32)
    layer[y : y + h, x : x + w] = cv2.resize(premult(source[v : v + height, u : u + width]), (w, h))
    return layer


def interpolate(first, last, count, split=None):
    if count <= 1:
        return
    pillow = None
    if split:
        first, p = separate_pillow(first, split[0])
        last, q = separate_pillow(last, split[1])
        if split == (675, 676):
            # The tassel covers the shin in frame 675. Restore that small
            # disoccluded patch from the very next filmed leg.
            first[451:482, 477:500] = last[451:482, 474:497]
            first[360:374, 555:563] = 0
        pillow = (p, q)
    x, y, w, h = cv2.boundingRect(cv2.max(first[:, :, 3], last[:, :, 3]))
    region = np.s_[max(y - 20, 0) : y + h + 20, max(x - 20, 0) : x + w + 20]
    a, b = premult(first[region]), premult(last[region])
    grid = np.indices(a.shape[:2], dtype=np.float32)[::-1].transpose(1, 2, 0).copy()
    forward, backward = field(a, b), field(b, a)
    for i in range(1, count):
        t = i / int(count)
        left = warp(a, forward, grid, t)
        right = warp(b, backward, grid, 1 - t)
        # Only mix registered surfaces. At an occlusion stick to one outline,
        # including its alpha, instead of overlapping two translucent edges.
        error = np.max(cv2.absdiff(left, right), axis=2)
        confidence = cv2.GaussianBlur(np.clip((error - 20) / 44, 0, 1), (3, 3), 0.6)
        weight = (t + (float(t >= 0.5) - t) * confidence)[:, :, None]
        local = left + (right - left) * weight
        result = np.zeros_like(first)
        if pillow:
            layer = pillow_layer(*pillow, t)
            layer[region] = local + layer[region] * (1 - local[:, :, 3:4] / 255)
            result = straight(layer)
        else:
            result[region] = straight(local)
        yield result


# Map source pose -> output slot. Spread a long hold over its moving
# neighbours, keeping the main action duration and the shared endpoints.
DRINK = {
    12: 11,
    14: 13,
    15: 16,
    16: 17,
    18: 19,
    19: 20,
    23: 23,
    25: 25,
    34: 29,
    35: 33,
    36: 35,
    38: 37,
    42: 40,
    44: 42,
    47: 45,
    49: 47,
    53: 51,
    55: 53,
    58: 56,
    59: 58,
    61: 60,
    828: 828,
    830: 829,
    831: 830,
    833: 834,
    834: 837,
    836: 838,
    837: 839,
    839: 840,
    840: 841,
    842: 843,
    843: 844,
    845: 846,
    846: 847,
    848: 848,
    849: 849,
    854: 851,
    855: 854,
    856: 856,
}
SPLIT = {(19, 23), (23, 25), (25, 34), (34, 35), (831, 833), (833, 834)}


READ = {676: 678, 677: 680, 679: 682, 680: 683, 681: 684, 683: 685}


def clear_reading_gap(image, n):
    if not 675 <= n <= 711:
        return image
    cleaned = image.copy()
    if n == 675:
        tile = cleaned[310:410, 490:600]
        r, g, b, a = np.moveaxis(tile.astype('int16'), 2, 0)
        sky = (g > r + 20) & (b > r + 22) & (g > 151) & (a > 40)
        _, labels = cv2.connectedComponents(sky.astype('uint8'))
        assert labels[60, 25] > 0
        tile[labels == labels[60, 25]] = 0
    if n >= 677:
        # Blue sky connected to the opening between the socks and the
        # outside of the right boot. Keep purple costume texture and stars.
        tile = cleaned[491:610, 420:543]
        r, g, b, a = np.moveaxis(tile.astype('int16'), 2, 0)
        sky = (g > r + 6) & (b > r + 45) & (b > g + 12) & (a > 0)
        _, labels, stats, _ = cv2.connectedComponentsWithStats(sky.astype('uint8'))
        all_cuts = np.zeros_like(sky)
        for k, (x, y, w, h, area) in enumerate(stats[1:], 1):
            if area < 50:
                continue
            cut = labels == k
            if x + 420 >= 488:
                # Light around the star can be white, so clip only outside
                # the outer seam of the sock at the level of the flare.
                edge = {
                    679: 501,
                    680: 503,
                    681: 504,
                    683: 505,
                    688: 504,
                    689: 502,
                    690: 502,
                    691: 500,
                    694: 494,
                    695: 493,
                }.get(n)
                if edge:
                    cut[32:81, edge - 420 :] = True
                    cut[32:81, : edge - 420] = False
            all_cuts |= cut
        # Keep the cyan glint in the bright shoe ornament.
        if n in (694, 695):
            all_cuts[46:73, 45:72] = False
        elif n in (677, 679, 680, 681, 683, 688):
            all_cuts[42:73, 60:77] = False
        tile[all_cuts] = 0
    return cleaned


def main_frames(source, name):
    previous = last_key = None
    for n in range(source.n_frames):
        source.seek(n)
        image = np.asarray(source.convert('RGBA'))
        current = measure(image)
        delta = motion(previous, current) if previous is not None else 1
        previous = current
        if name == 'drinking' and n in (11, 52):
            continue
        if delta < 0.04 and n < source.n_frames - 1:
            continue
        slot = n
        if name == 'drinking':
            slot = DRINK.get(n, n)
        if name == 'reading':
            image = clear_reading_gap(image, n)
            slot = READ.get(n, n)
        if last_key is not None:
            start, anchor, prior = last_key
            assert slot > start, (name, n, slot, start)
            pair = (anchor, n)
            split = pair if name == 'drinking' and pair in SPLIT else None
            if name == 'reading' and pair == (675, 676):
                split = pair
            yield from interpolate(prior, image, slot - start, split)
        yield image
        last_key = slot, n, image


def bake_main(source, output, name, spec):
    target = output / spec['file']
    with (
        Image.open(source / target.name) as video,
        subprocess.Popen(
            [
                'ffmpeg',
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
        ) as process,
    ):
        for index, image in enumerate(main_frames(video, name)):
            process.stdin.write(image.tobytes())
        process.stdin.close()
        assert process.wait() == 0 and index + 1 == spec['frames']
    with Image.open(target) as encoded:
        assert encoded.n_frames == spec['frames'], (name, encoded.n_frames)
    print(name, signature(target), flush=True)


def plant_feet(image):
    # The source camera slowly zooms out, especially in the left walk.
    # Correct below the waist, keeping the original head and torso movement.
    sole = int(np.where(image[:, :, 3] > 128)[0].max())
    target = 666
    if sole == target:
        return image
    y0 = 348
    x, _, width, _ = bounds(image)
    result = image.copy()
    region = result[y0:, x : x + width]
    lower = premult(region)
    y, xx = np.indices(lower.shape[:2], np.float32)
    yy = y * ((sole - y0) / (target - y0))
    region[:] = straight(cv2.remap(lower, xx, yy, cv2.INTER_LINEAR))
    return result


def resample(frames, positions):
    # Share a single flow solve across all in-betweens of each pair.
    for (left, a), (right, b) in zip(positions, positions[1:]):
        yield frames[left]
        yield from interpolate(frames[left], frames[right], b - a)
    yield frames[positions[-1][0]]


def motion_frames(name, frames):
    if name == 'dragging':
        # The last 10 frames were an artificial 180 ms hold on a repeated
        # GIF pose. Frame 175 already flows directly into frame zero.
        yield from frames[:176]
    elif name == 'stomping':
        # The original recovery ends in a half-second frozen pose. Extend
        # the final settling movement into this interval. Keep idle exact.
        yield from frames[:219]
        poses = [*range(219, 232), *range(264, 294), 295]
        timeline = np.interp(
            poses, [219, 231, 264, 270, 286, 293, 295], [219, 246, 248, 255, 287, 294, 295]
        )
        yield from resample(frames, list(zip(poses, np.rint(timeline).astype(int))))
    elif name in ('walking_left', 'walking_right'):
        if name == 'walking_left':
            # Two pairs of duplicated footfalls and their compensating
            # double steps in the 120 Hz capture.
            frames[37] = next(interpolate(frames[36], frames[38], 2))
            frames[44] = next(interpolate(frames[43], frames[45], 2))
        for image in frames:
            yield plant_feet(image)
    else:
        yield from frames


def bake_pack(source, output, folder):
    old, new = source / folder, output / folder
    new.mkdir(exist_ok=True, parents=True)
    meta = json.loads((old / 'source.json').read_text(encoding='utf-8'))
    pack = json.loads((old / 'pet-frames.json').read_text())
    assert 'motion_cadence' not in meta
    method = {
        'dragging': 'Close on the last moving GIF pose without the padded hold.',
        'stomping': 'Redistribute settled poses over the frozen tail, retaining the full filmed recovery and idle endpoint.',
        'walking': 'Match planted soles across both loops and reconstruct two missing left steps.',
    }
    meta['motion_cadence'] = {
        'script': 'work/smooth_motion.py',
        'source_sha256': meta['files']['pet-frames.bin']['sha256'],
        'method': method[folder],
    }
    assert signature(old / 'pet-frames.bin') == meta['files']['pet-frames.bin']
    with (old / pack['data']).open('rb') as original, (new / pack['data']).open('wb') as stream:
        for name, spec in pack['animations'].items():
            poses = [native(original, row['native']) for row in spec['frames']]
            rows = []
            for i, frame in enumerate(motion_frames(name, poses)):
                image = Image.fromarray(frame)
                small = image.resize((560, 480), Image.Resampling.LANCZOS)
                rows.append(
                    {
                        'ms': spec['frames'][i]['ms'],
                        'native': encode(stream, image),
                        'display': encode(stream, small, True),
                    }
                )
            spec['frames'] = rows
            if name == 'dragging':
                meta.update(output_frames=len(rows), duration_ms=sum(f['ms'] for f in rows))
            print(name, len(rows), flush=True)
        pack['data_bytes'] = stream.tell()
    write(new / 'pet-frames.json', pack, compact=True)
    meta['files'] = {file: signature(new / file) for file in meta['files']}
    if folder == 'walking':
        meta.update(
            one_original_frame_per_output=False,
            rgb_temporal_blending=True,
            synthetic_interpolation=True,
        )
        meta['motion_cadence']['interpolated_frames'] = {'left': [37, 44], 'right': []}
    write(new / 'source.json', meta)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=SOURCE)
    parser.add_argument('--output', type=Path, default=OUT)
    parser.add_argument('--only', nargs='+')
    args = parser.parse_args()
    source, output = args.source.resolve(), args.output.resolve()
    if source == output or output == (ROOT / 'assets').resolve():
        raise ValueError('Use a separate staging directory')
    output.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))
    checks = json.loads((source / 'source-checksums.json').read_text())
    assert 'motion_cadence' not in manifest
    manifest['motion_cadence'] = {
        'script': 'work/smooth_motion.py',
        'method': 'Bidirectional motion compensation for repeated poses, registered RGBA with single-edge occlusion selection.',
        'source_sha256': {k: v['sha256'] for k, v in checks['files'].items()},
        'original_timing_preserved': True,
        'shared_standing_endpoint_preserved': True,
    }
    for name, spec in manifest['animations'].items():
        path = source / spec['file']
        assert signature(path) == checks['files'][spec['file']]
        if not args.only or name in args.only:
            bake_main(source, output, name, spec)
        checks['files'][spec['file']] = signature(output / spec['file'])
        spec['native_frames'] = False
    write(output / 'manifest.json', manifest)
    write(output / 'source-checksums.json', checks)
    for name in ('dragging', 'walking', 'stomping'):
        if not args.only or name in args.only:
            bake_pack(source, output, name)


if __name__ == '__main__':
    main()
