"""Rebuild just the lower cushion in the retimed drink using the original OBS recording.

Run once on the v1.5.0 source assets. The staged WebP keeps the existing action
timings, character and shared idle frames. No video processing runs in the pet.
"""

import argparse
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from checksums import digest
from extract_obs import AFFINE, CROP, SOURCES
from smooth_motion import DRINK, ROOT, encode_main, premult, signature, straight, write

VIDEO_HASH = '79e71bfce3df0d01a6ad8b663c6d7826d3c10a4701c3e1f847e9dde3b10c6cb7'
SOURCE_HASH = '1555b174eea549873b9144be688c0d747ac54a83d82902a2881d51e4c5b797b7'
FILE = 'drinking-obs.webp'
TILE = np.s_[504:720, 220:620]
# Original recording coordinates relative to the OBS crop, and corresponding sprite tile.
SOURCE_X, SOURCE_Y = 336, 928
SCALE = float(AFFINE[0, 0])
X0, Y0 = AFFINE @ np.array([SOURCE_X, SOURCE_Y, 1]) - [220, 504]
X = np.arange(400, dtype=np.float32)
Y = np.arange(216, dtype=np.float32)[:, None]


def pillow_scale(recorded_index):
    """Measured width relative to the fully expanded cushion."""
    return np.interp(
        recorded_index,
        [35, 36, 38, 42, 44, 47, 49, 53, 55, 58, 59, 61, 62],
        [0.69, 0.73, 0.75, 0.81, 0.83, 0.87, 0.90, 0.94, 0.95, 0.98, 0.99, 1, 1],
    )


def track_rim(rgb, recorded_index):
    """Use the dark outer seam, constrained by the shape measured on clean frames."""
    r, g, b = rgb.transpose(2, 0, 1).astype('int16')
    yy = np.arange(len(b))[:, None]
    blue = (b > 186) & (b - r > 70) & (b - g > 40)
    base_y = np.median(np.max((yy * blue)[:, 230:285], axis=0))
    columns = np.arange(550)
    scale = pillow_scale(recorded_index)
    # Vertical profile relative to the center of the full-size cushion.
    rise = np.interp(
        (columns - 275) / scale,
        np.arange(-220, 221, 20),
        [102, 72, 49, 36, 25, 16, 11, 7, 4, 2, 0, 0, 0, 3, 6, 10, 14, 19, 26, 36, 47, 64, 89],
    )
    prior = base_y + 1.9 - rise * scale
    if recorded_index <= 55:
        side = np.clip((55 - recorded_index) / 20, 0, 1)
        prior -= side * (np.maximum(abs(columns - 275) / scale - 104, 0) * 0.29 + 2)
        if recorded_index in (53, 55):
            prior -= np.clip((abs(columns - 275) - 110) / 70, 0, 1) * 3.8
    distance = yy - prior
    # The blue channel drops sharply at the dark outline. Penalize distant
    # edges so the floor cannot win when the reflection touches the rim.
    edge = np.zeros_like(b)
    edge[1:] = b[:-1] - b[1:]
    signal = edge + np.roll(edge, 1, axis=0) * 0.58 + np.roll(edge, -1, axis=0) * 0.58
    total = signal - 1.1 * distance**2
    track = total.argmax(axis=0)
    smooth = cv2.GaussianBlur(track.astype('float32')[None], (17, 1), 2.5)[0]
    if recorded_index <= 49:
        # Trace the small flap visible below the rim during the landing.
        tips = {
            35: [
                (278, 2),
                (282, 9),
                (290, 11),
                (303, 13),
                (317, 10),
                (330, 4),
                (345, -5),
                (355, -12),
            ],
            36: [
                (281, 2),
                (286, 9),
                (298, 11),
                (306, 12),
                (318, 9),
                (330, 5),
                (345, -4),
                (355, -12),
            ],
            38: [(281, 2), (288, 10), (304, 12), (318, 9), (330, 5), (345, -3), (355, -12)],
            42: [(284, 2), (290, 8), (305, 10), (318, 8), (332, 5), (345, -2), (355, -10)],
            44: [(286, 2), (295, 7), (308, 8), (320, 6), (332, 3), (343, -1), (356, -9)],
            47: [(290, 2), (298, 4), (316, 4), (330, 0), (343, -3), (353, -8)],
            49: [(292, 2), (306, 3), (324, 0), (339, -3), (351, -9)],
        }
        xx, yy = zip(*tips[recorded_index])
        smooth = np.maximum(smooth, base_y + np.interp(columns, xx, yy, left=-200, right=-200))
    # Convert the recorded outline to sprite coordinates.
    line = np.interp((X - X0) / SCALE, columns, smooth) * SCALE + Y0 - 0.25
    return np.float32(line), scale


def sample_rim(anchor, target_line, scale):
    """Match the changing width and follow the contour at each column."""
    source_line, source_scale, rgb = anchor
    xx = np.float32(215 + (X - 215) * source_scale / scale)
    yy = Y + np.interp(xx, X, source_line).astype('float32') - target_line
    return cv2.remap(rgb, np.broadcast_to(xx, yy.shape), yy, cv2.INTER_LINEAR)


def repair_tile(old, index, left, right, fraction):
    """Align both textures on the same contour before interpolating in-between poses."""
    left_line, left_scale, texture = left
    if fraction:
        right_line, right_scale, _ = right
        scale = left_scale + (right_scale - left_scale) * fraction
        line = np.float32(
            (1 - fraction) * np.interp(215 + (X - 215) * left_scale / scale, X, left_line)
            + fraction * np.interp(215 + (X - 215) * right_scale / scale, X, right_line)
        )
        texture = cv2.addWeighted(
            sample_rim(left, line, scale), 1 - fraction, sample_rim(right, line, scale), fraction, 0
        )
    else:
        line, scale = left_line, left_scale
    delta = Y - line
    offset = (X - 215) / scale
    side_weight = np.clip(
        (np.interp(index, [33, 42, 48, 51, 58], [93, 98, 111, 120, 124]) - abs(offset)) / 11, 0, 1
    )
    rim_weight = np.clip((delta + 15) / 5, 0, 1)
    # Restore pinholes left by the highlight moving across the cushion.
    if 198 <= index <= 245:
        rim_weight[:, 162:283] = np.maximum(rim_weight[:, 162:283], np.clip((Y - 65) / 5, 0, 1))
    weight = side_weight * rim_weight
    # The pink reflection touches the left flank as the cushion lands.
    if 48 <= index <= 55:
        weight[:, 94:132] = np.maximum(
            weight[:, 94:132],
            rim_weight[:, 94:132] * np.clip((line[94:132] - line[215] + 62) / 7, 0, 1),
        )
    alpha = np.clip(0.5 - delta / np.sqrt(1 + np.gradient(line) ** 2) / 1.35, 0, 1)
    new = old.copy()
    opacity = old[..., 3] * (1 - weight) + alpha * (255 * weight)
    mix = weight * alpha * 255 / np.maximum(opacity, 1)
    new[..., :3] = np.uint8(
        old[..., :3] + (texture.astype(np.float32) - old[..., :3]) * mix[..., None] + 0.5
    )
    new[..., 3] = np.uint8(opacity + 0.5)
    if 48 <= index <= 55:
        new[(X < 115) & (Y > line[215] - 44) & (delta > 0.6)] = 0
    new[new[..., 3] == 0] = 0
    return new


def opening(tile, index, anchor):
    """Carry the flap through the same 34 -> 35 split as smooth_motion.pillow_layer."""
    progress = (index - 29) / 4
    x, y, width, height = (
        np.rint(
            np.array([361, 493, 141, 83]) * (1 - progress)
            + np.array([325, 485, 214, 113]) * progress
        )
        .astype(int)
        .tolist()
    )
    xx = (X + 220 - x + 0.5) * 214 / width + 105 - 0.5
    yy = (Y + 504 - y + 0.5) * 113 / height - 19 - 0.5
    layer = cv2.remap(
        premult(anchor),
        np.broadcast_to(xx, tile.shape[:2]),
        np.broadcast_to(yy, tile.shape[:2]),
        cv2.INTER_LINEAR,
    )
    weight = np.clip((yy - 78) / 4, 0, 1) * np.clip((57 - abs(xx - 215)) / 8, 0, 1)
    return straight(premult(tile) * (1 - weight[..., None]) + layer * weight[..., None])


def anchors(animation, video):
    """Skip synthetic frames by matching the opaque pillow to the retimed recording."""
    remap = {slot: frame for frame, slot in DRINK.items()}
    capture = cv2.VideoCapture(str(video))
    next_frame = 0
    x, y = CROP[0] + SOURCE_X, CROP[1] + SOURCE_Y
    try:
        for slot in range(33, 831):
            n = remap.get(slot, slot)
            if n < next_frame:
                continue
            while next_frame <= n:
                if not capture.grab():
                    raise RuntimeError(f'Missing OBS frame {n}')
                next_frame += 1
            ok, frame = capture.retrieve()
            if not ok:
                raise RuntimeError(f'Cannot decode OBS frame {n}')
            rgb = cv2.cvtColor(frame[y : y + 256, x : x + 550], cv2.COLOR_BGR2RGB)
            tile = cv2.warpAffine(rgb, np.float32([[SCALE, 0, X0], [0, SCALE, Y0]]), (400, 216))
            animation.seek(slot)
            patch = np.asarray(animation.convert('RGBA'))[TILE][52:160, 93:332]
            mask = np.uint8(patch[..., 3] == 255)
            error = cv2.norm(patch[..., :3], tile[52:160, 93:332], cv2.NORM_L1, mask)
            # Original poses differ by <0.004 from sampling roundoff, interpolations by >0.28.
            if error < 0.1 * 3 * mask.sum():
                line, scale = track_rim(rgb, n)
                yield slot, (line, scale, tile)
    finally:
        capture.release()


def repair(source, video):
    with Image.open(source) as animation, Image.open(source) as reference:

        def original(index):
            animation.seek(index)
            return np.array(animation.convert('RGBA'))

        for index in range(30):
            yield original(index)
        poses = anchors(reference, video)
        start, left = next(poses)
        assert start == 33
        onset = [original(index) for index in range(30, start)]
        first = original(start)
        first[TILE] = repair_tile(first[TILE], start, left, left, 0)
        for index, frame in enumerate(onset, start=30):
            frame[TILE] = opening(frame[TILE], index, first[TILE])
            yield frame
        yield first
        count = 1
        for stop, right in poses:
            assert 1 <= stop - start <= 5, (start, stop)
            for index in range(start + 1, stop + 1):
                frame = original(index)
                if index == stop:
                    frame[TILE] = repair_tile(frame[TILE], index, right, right, 0)
                else:
                    frame[TILE] = repair_tile(
                        frame[TILE], index, left, right, (index - start) / (stop - start)
                    )
                yield frame
            start, left = stop, right
            count += 1
        assert count == 470 and start == 830, (count, start)
        for index in range(831, animation.n_frames):
            yield original(index)


def bake(source, video, output):
    if output.resolve() in {source.resolve(), (ROOT / 'assets').resolve()}:
        raise ValueError('Choose a separate staging directory')
    if digest(source / FILE) != SOURCE_HASH or digest(video) != VIDEO_HASH:
        raise ValueError('Use the original OBS recording and the v1.5.0 drink')
    manifest = json.loads((source / 'manifest.json').read_text(encoding='utf-8'))
    checks = json.loads((source / 'source-checksums.json').read_text(encoding='utf-8'))
    output.mkdir(parents=True, exist_ok=True)
    target = output / FILE
    encode_main(target, repair(source / FILE, video), manifest['animations']['drinking']['frames'])
    manifest['drinking_pillow_repair'] = {
        'script': 'work/repair_drinking_pillow.py',
        'source_sha256': SOURCE_HASH,
        'recording_sha256': VIDEO_HASH,
        'frames_inclusive': [30, 830],
        'method': 'Track the original blue rim, restore occluded details and remove the floor reflection before packing.',
    }
    checks['files'][FILE] = signature(target)
    write(output / 'manifest.json', manifest)
    write(output / 'source-checksums.json', checks)
    print(checks['files'][FILE], flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / 'assets')
    parser.add_argument('--video', type=Path, default=SOURCES['drinking'][0])
    parser.add_argument('--output', type=Path, default=ROOT / 'work/sources/drink-flicker/assets')
    args = parser.parse_args()
    bake(args.source, args.video, args.output)
