"""Remove locally verified OBS sky from standing poses; emit PNG candidates.

This is a build-time matte repair, not a global blue color key.  The only
editable regions are the verified sky holes in the right hair curl, floating
neck particles, and the white star ray outside the right shoulder hair.
Original RGB/alpha outside the removal mask is retained byte-for-byte.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from checksums import digest

ROOT = Path(__file__).resolve().parents[1]
for dependency in (ROOT / 'work/sources/build-deps', ROOT / 'work/sources/drag-deps'):
    if dependency.is_dir():
        sys.path.insert(0, str(dependency))

import numpy as np
from PIL import Image, ImageDraw

SKY_HOLE_BOX = (500, 240, 535, 305)
RIGHT_NECK_BOX = (483, 192, 494, 216)
LEFT_NECK_BOX = (398, 194, 411, 214)
STAR_FRAMES = range(22, 34)
STAR_BOX = (505, 240, 560, 280)
LATE_STAR_FRAMES = range(34, 40)
LATE_STAR_BOX = (515, 274, 530, 298)


def star_background(tile: np.ndarray):
    """Classify only the source-confirmed star colors, retaining pale hair."""
    tile = tile.astype('int16')
    r, g, b, alpha = np.moveaxis(tile, -1, 0)
    violet_hair = (r > g + 1) & (b > g + 5)
    cyan = (g > r + 7) & (b > r + 12)
    white = (
        (tile[..., :3].min(axis=-1) > 170)
        & (tile[..., :3].max(axis=-1) - tile[..., :3].min(axis=-1) < 65)
        & (b >= r - 3)
    )
    return (alpha > 0) & (cyan | white) & ~violet_hair


def remove_local_sky(
    pixels: np.ndarray, box: tuple[int, int, int, int], protect_white: bool = True
):
    x1, y1, x2, y2 = box
    tile = pixels[y1:y2, x1:x2].astype('int16')
    r, g, b, alpha = np.moveaxis(tile, 2, 0)
    # Confirmed source sky remains cyan even across its animated brightness.
    # Hair is magenta/violet and does not pass this green-over-red condition.
    near_white = (tile[:, :, :3].min(axis=2) > 180) & (
        tile[:, :, :3].max(axis=2) - tile[:, :, :3].min(axis=2) < 45
    )
    local = (g > r + 7) & (b > r + 12) & (g > 65) & (alpha > 0)
    if protect_white:
        local &= ~near_white
    result = np.zeros(pixels.shape[:2], bool)
    result[y1:y2, x1:x2] = local
    return result


def standing_blue_mask(pixels: np.ndarray, index: int | None = None):
    """Return a removal mask; index enables the transient shoulder-star fix."""
    if pixels.shape != (720, 840, 4):
        raise ValueError('Expected the original 840 x 720 straight RGBA canvas')
    mask = remove_local_sky(pixels, SKY_HOLE_BOX)
    # Neither neck box contains a white costume detail: source review
    # confirms its bright near-white cyan speck is also recorded sky.
    mask |= remove_local_sky(pixels, RIGHT_NECK_BOX, protect_white=False)
    mask |= remove_local_sky(pixels, LEFT_NECK_BOX, protect_white=False)
    if index in STAR_FRAMES:
        x1, y1, x2, y2 = STAR_BOX
        for y in range(y1, y2):
            row = pixels[y, 490:540].astype('int16')
            r, g, b, alpha = np.moveaxis(row, 1, 0)
            hair = (r > g + 12) & (b > g + 5) & (r > 65) & (alpha > 32)
            xs = np.flatnonzero(hair)
            if len(xs) and xs[-1] + 490 >= 502:
                # The source ray is white/cyan and sticks out beyond the
                # last true magenta hair pixel. Its mixed white root is
                # background as well, so do not retain a bright spare pixel.
                boundary = max(x1, int(xs[-1]) + 491)
                # Restrict the ray cleanup to white/cyan source colors.
                # Pale lavender AA on the curved hair must stay, even when
                # it falls outside the stronger magenta contour above.
                mask[y, boundary:x2] |= star_background(pixels[y, boundary:x2])
    if index in LATE_STAR_FRAMES:
        # The same source ray later crosses the open space inside the curl.
        # This source-verified narrow box stops before the real hand/cuff.
        x1, y1, x2, y2 = LATE_STAR_BOX
        mask[y1:y2, x1:x2] |= star_background(pixels[y1:y2, x1:x2])
    return mask


def repair_frame(frame: Image.Image, index: int | None = None):
    pixels = np.array(frame.convert('RGBA'))
    mask = standing_blue_mask(pixels, index)
    output = pixels.copy()
    output[mask] = 0
    return Image.fromarray(output), mask


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / 'assets/standing-obs.webp')
    parser.add_argument(
        '--output', type=Path, default=ROOT / 'work/sources/standing-blue-candidate-20261106'
    )
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    selections = [0, 12, 24, 28, 40, 64, 88, 112, 120, 136, 140, 152]
    sheet = Image.new('RGB', (6 * 390, 4 * 320), '#343943')
    draw = ImageDraw.Draw(sheet)
    curls = Image.new('RGB', (6 * 200, 4 * 340), '#343943')
    curl_draw = ImageDraw.Draw(curls)
    rows = []
    with Image.open(args.source) as animation:
        for index in range(animation.n_frames):
            animation.seek(index)
            original = animation.convert('RGBA')
            repaired, mask = repair_frame(original, index)
            pixels = np.asarray(original)
            removed = np.argwhere(mask)
            rows.append(
                {
                    'frame': index,
                    'removed_pixels': int(mask.sum()),
                    'removed_alpha_sum': int(pixels[:, :, 3][mask].sum()),
                    'changed_box': [
                        int(removed[:, 1].min()),
                        int(removed[:, 0].min()),
                        int(removed[:, 1].max() + 1),
                        int(removed[:, 0].max() + 1),
                    ]
                    if len(removed)
                    else None,
                }
            )
            repaired.save(args.output / f'frame-{index:03d}.png')
            if index in selections:
                j = selections.index(index)
                x, y = (j % 6) * 390, (j // 6) * 640
                old = original.crop((470, 185, 600, 285)).resize(
                    (390, 300), Image.Resampling.NEAREST
                )
                new = repaired.crop((470, 185, 600, 285)).resize(
                    (390, 300), Image.Resampling.NEAREST
                )
                sheet.paste(old, (x, y + 20), old)
                sheet.paste(new, (x, y + 340), new)
                draw.text((x + 5, y + 3), f'{index}: before', fill='white')
                draw.text((x + 5, y + 323), f'{index}: after', fill='white')
                cx, cy = (j % 6) * 200, (j // 6) * 680
                for delta, pose, label in ((20, original, 'before'), (360, repaired, 'after')):
                    crop = pose.crop((495, 235, 545, 315)).resize(
                        (200, 320), Image.Resampling.NEAREST
                    )
                    curls.paste(crop, (cx, cy + delta), crop)
                    curl_draw.text((cx + 5, cy + delta - 17), f'{index}: {label}', fill='white')
    sheet.save(args.output / 'candidate-comparison.png')
    curls.save(args.output / 'curl-comparison.png')
    report = {
        'source_sha256': digest(args.source),
        'canvas': [840, 720],
        'scope': {
            'sky_hole': SKY_HOLE_BOX,
            'right_neck': RIGHT_NECK_BOX,
            'left_neck': LEFT_NECK_BOX,
            'star': STAR_BOX,
            'star_frames': list(STAR_FRAMES),
            'late_star': LATE_STAR_BOX,
            'late_star_frames': list(LATE_STAR_FRAMES),
        },
        'frames': rows,
    }
    (args.output / 'candidate-report.json').write_text(
        json.dumps(report, indent=2), encoding='utf-8'
    )
    print(
        json.dumps(
            {
                'frames': len(rows),
                'changed_frames': sum(r['removed_pixels'] > 0 for r in rows),
                'total_removed': sum(r['removed_pixels'] for r in rows),
            }
        )
    )


if __name__ == '__main__':
    main()
