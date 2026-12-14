"""Build local, source-backed foot repairs and continuous drinking bridges.

Outputs candidate PNGs only.  Source shoes are tracked independently so the
global floor cutoff cannot trim the lower shoe; cyan is excluded before
resampling.  Only the foot area is merged into the existing finished asset.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from checksums import digest

ROOT = Path(__file__).resolve().parents[1]
for dependency in (ROOT / 'work/sources/build-deps', ROOT / 'work/sources/drag-deps'):
    if dependency.is_dir():
        sys.path.insert(0, str(dependency))

import cv2
import numpy as np
from PIL import Image, ImageDraw

from extract_obs import AFFINE, CANVAS, CROP, SOURCES, layout
from repair_motion_endpoints import warp_to_canonical
from standing_matte import StandingMatte, crop_rect, reference_from_video

ROI = (345, 575, 565, 692)
RECOVERY = range(861, 933)
REFLECTION = (912, 928, 929, 930, 931, 932)
OPEN_END = 12
TAIL_START = 932


def premultiply(pixels):
    result = pixels.astype('float32')
    result[..., :3] *= result[..., 3:4] / 255
    return result


def straight(pixels):
    alpha = np.clip(pixels[..., 3:4], 0, 255)
    rgb = np.divide(
        pixels[..., :3] * 255, alpha, out=np.zeros_like(pixels[..., :3]), where=alpha > 0
    )
    result = np.uint8(np.clip(np.concatenate((rgb, alpha), -1), 0, 255) + 0.5)
    result[result[..., 3] == 0, :3] = 0
    return result


def source_feet(rgb, repair):
    """The existing independent sole curves, with current-frame sky excluded.

    No full-character matte is run here.  It would impose the horizontal
    floor cutoff that caused the missing right sole in the first place.
    """
    x1, y1, x2, y2 = CROP
    original = rgb[y1:y2, x1:x2]
    alpha = np.zeros(original.shape[:2], 'float32')
    for rect, reference, template, _ in repair.parts:
        cx, cy, rx, ry = rect
        tile = crop_rect(rgb, rect)
        current = cv2.cvtColor(tile, cv2.COLOR_RGB2GRAY)
        flow = cv2.calcOpticalFlowFarneback(current, reference, None, 0.5, 4, 25, 4, 7, 1.5, 0)
        core = cv2.erode((template > 220).astype('uint8'), np.ones((7, 7), 'uint8')) > 0
        offset = np.clip(np.round(np.median(flow[core], axis=0) * 4) / 4, -40, 40)
        yy, xx = np.mgrid[: template.shape[0], : template.shape[1]].astype('float32')
        tracked = cv2.remap(
            template,
            xx + offset[0],
            yy + offset[1],
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
        )
        r, g, b = np.moveaxis(tile.astype('int16'), -1, 0)
        near_white = (tile.min(-1) > 180) & (np.ptp(tile.astype('int16'), axis=-1) < 45)
        tracked[(g > r + 7) & (b > r + 12) & ~near_white] = 0
        alpha[cy - y1 : ry - y1, cx - x1 : rx - x1] = tracked
    pixels = np.dstack((original, np.uint8(alpha + 0.5)))
    pixels[pixels[..., 3] == 0, :3] = 0
    return np.asarray(layout(pixels)).copy()


def onset_feet(rgb, current, tracked):
    """Recover the two early frames while the right foot is still raised.

    At 861 the real right slipper is above the standing template's top. Its
    local non-sky connected component joins the already visible upper foot
    to the real toe, without including the isolated floor reflection below.
    """
    x1, y1, x2, y2 = CROP
    native_rgb = cv2.warpAffine(rgb[y1:y2, x1:x2], AFFINE, CANVAS, flags=cv2.INTER_AREA)
    r, g, b = np.moveaxis(native_rgb.astype('int16'), -1, 0)
    near_white = (native_rgb.min(-1) > 180) & (np.ptp(native_rgb.astype('int16'), axis=-1) < 45)
    sky = (g > r + 7) & (b > r + 12) & ~near_white
    region = np.zeros(sky.shape, 'uint8')
    region[575:645, 365:455] = 1
    region[575:645, 475:555] = 1
    seed = (current[..., 3] > 180) | (tracked[..., 3] > 180)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(
        ((~sky) & (region > 0)).astype('uint8'), 8
    )
    foreground = np.zeros(sky.shape, 'uint8')
    for label in range(1, len(stats)):
        selected = labels == label
        if stats[label, cv2.CC_STAT_AREA] > 80 and (selected & seed).sum() > 20:
            foreground[selected] = 1
    alpha = cv2.GaussianBlur(foreground.astype('float32') * 255, (3, 3), 0.5)
    alpha[sky] = 0
    alpha[region == 0] = 0
    result = tracked.copy()
    add = alpha > result[..., 3]
    result[add, :3] = native_rgb[add]
    result[add, 3] = np.uint8(alpha[add] + 0.5)
    return result


def recover_sole(current, source, index):
    """Add authentic missing sole pixels; only remove confirmed floor pixels."""
    result = current.copy()
    # During the return the slippers are still shrinking into place.  Their
    # existing pixels stay; the independent source mask only fills the
    # authentic pixels discarded by the global horizontal floor line.
    fill = source[..., 3] > current[..., 3]
    fill[: 575 if index in (861, 862) else 610] = False
    fill[:, :345] = False
    fill[:, 565:] = False
    fill[692:] = False
    if index not in (861, 862):
        # The left shoe is already complete after the two damaged onset
        # frames.  Only the lower right shoe was horizontally trimmed.
        # Never add left-side pixels from a tracked mask: small flow errors
        # there could otherwise restore the purple floor reflection.
        fill[:, :475] = False
    result[fill] = source[fill]
    if index in REFLECTION:
        # The source audit identified reflection at 912 and 928..932.
        # Apply its independently tracked curved sole, not one y cutoff.
        x1, y1, x2, y2 = (375, 638, 460, 680)
        a = result[y1:y2, x1:x2, 3]
        b = source[y1:y2, x1:x2, 3]
        lower = b < a
        a[lower] = b[lower]
        result[y1:y2, x1:x2][a == 0] = 0
    return result


def continuous_bridge(first, last, amount, flow_cache):
    """Both registered textures and alpha move continuously, with no .5 cut."""
    if amount <= 0:
        return first.copy()
    if amount >= 1:
        return last.copy()
    # Keep PIL anchor identities alive: the existing flow helper keys its
    # cache by image identity, so temporary PIL wrappers would reuse IDs.
    image_key = ('images', id(first), id(last))
    if image_key not in flow_cache:
        flow_cache[image_key] = (Image.fromarray(first), Image.fromarray(last))
    first_image, last_image = flow_cache[image_key]
    a, _ = warp_to_canonical(first_image, last_image, amount, flow_cache)
    b, _ = warp_to_canonical(last_image, first_image, 1 - amount, flow_cache)
    return straight(premultiply(np.asarray(a)) * (1 - amount) + premultiply(np.asarray(b)) * amount)


def merge_feet(current, feet):
    """A short top feather joins the existing upper leg without a hard seam."""
    x1, y1, x2, y2 = ROI
    result = current.copy()
    weight = np.ones((y2 - y1, 1, 1), 'float32')
    weight[:10, 0, 0] = np.linspace(0, 1, 10)
    old = premultiply(current[y1:y2, x1:x2])
    new = premultiply(feet[y1:y2, x1:x2])
    result[y1:y2, x1:x2] = straight(old * (1 - weight) + new * weight)
    return result


def prepare(source: Path, output: Path):
    cv2.setNumThreads(1)
    output.mkdir(parents=True, exist_ok=True)
    current = {}
    needed = set(range(14)) | set(RECOVERY) | set(range(TAIL_START, 945))
    with Image.open(source) as animation:
        assert animation.n_frames == 945
        for index in sorted(needed):
            animation.seek(index)
            current[index] = np.array(animation.convert('RGBA'))
    canonical = current[0]
    assert np.array_equal(current[944], canonical)
    repairs = {}
    repair = StandingMatte(reference_from_video())
    video, start, _ = SOURCES['drinking']
    cap = cv2.VideoCapture(str(video))
    cap.set(cv2.CAP_PROP_POS_FRAMES, round(start * 60) + RECOVERY.start)
    for index in RECOVERY:
        ok, bgr = cap.read()
        assert ok, index
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        authentic = source_feet(rgb, repair)
        if index in (861, 862):
            authentic = onset_feet(rgb, current[index], authentic)
        repairs[index] = recover_sole(current[index], authentic, index)
    cap.release()
    # Use ordinary source mattes for both anchors.  They retain the authentic
    # cool blue costume outlines; the standing-template 11/933 anchors had
    # opaque background sky.  No color key is applied to finished footwear.
    opening = current[OPEN_END].copy()
    ending = repairs[TAIL_START].copy()
    cache = {}
    for index in range(1, OPEN_END):
        feet = continuous_bridge(canonical, opening, index / OPEN_END, cache)
        repairs[index] = merge_feet(current[index], feet)
    for index in range(TAIL_START, 944):
        feet = continuous_bridge(
            ending, canonical, (index - TAIL_START) / (944 - TAIL_START), cache
        )
        repairs[index] = merge_feet(current[index], feet)
    # Keep all common endpoints exact.  Preserve the ordinary source anchor.
    repairs.pop(0, None)
    repairs.pop(944, None)
    rows, patches = [], {}
    for index, result in sorted(repairs.items()):
        old = current[index]
        changed = np.any(old != result, -1)
        if not changed.any():
            continue
        outside = changed.copy()
        x1, y1, x2, y2 = ROI
        outside[y1:y2, x1:x2] = False
        assert not outside.any(), (index, 'Out of foot scope')
        pose = Image.fromarray(result)
        pose.save(output / f'drinking-{index:04d}.png')
        patches[index] = pose
        ys, xs = np.where(changed)
        rows.append(
            {
                'frame': index,
                'changed_pixels': int(changed.sum()),
                'deleted_pixels': int(((old[..., 3] > 0) & (result[..., 3] == 0)).sum()),
                'restored_pixels': int(((old[..., 3] == 0) & (result[..., 3] > 0)).sum()),
                'changed_box': [int(xs.min()), int(ys.min()), int(xs.max() + 1), int(ys.max() + 1)],
            }
        )
    report = {
        'version': 1,
        'source_sha256': digest(source),
        'scope_xyxy': list(ROI),
        'modified_indices': list(patches),
        'recovery_frames': list(RECOVERY),
        'reflection_frames': list(REFLECTION),
        'anchors': {'opening': OPEN_END, 'return': TAIL_START, 'common': [0, 944]},
        'method': 'Source-tracked complete soles, local reflection removal, continuous registered premultiplied foot bridges.',
        'canonical_rgba_sha256': hashlib.sha256(canonical.tobytes()).hexdigest(),
        'source_video': str(video),
        'rows': rows,
    }
    (output / 'candidate.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    selections = [0, 5, 6, 11, 12, 860, 861, 865, 880, 900, 927, 928, 932, 933, 938, 939, 943, 944]
    sheet = Image.new('RGB', (6 * 440, 3 * 520), '#34424d')
    draw = ImageDraw.Draw(sheet)
    with Image.open(source) as animation:
        for j, index in enumerate(selections):
            animation.seek(index)
            old = animation.convert('RGBA')
            new = patches.get(index, old)
            x, y = (j % 6) * 440, (j // 6) * 520
            for off, label, pose in ((20, 'before', old), (280, 'after', new)):
                tile = pose.crop(ROI).resize((440, 234), Image.Resampling.NEAREST)
                sheet.paste(tile, (x, y + off), tile)
                draw.text((x + 4, y + off - 17), f'{index}: {label}', fill='white')
    sheet.save(output / 'bottom-comparison.png')
    return patches, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--source',
        type=Path,
        default=ROOT / 'backups/before-drinking-bottom-fix-20261106/assets/drinking-obs.webp',
    )
    parser.add_argument(
        '--output', type=Path, default=ROOT / 'work/sources/drink-bottom-candidate-20261106'
    )
    args = parser.parse_args()
    _, report = prepare(args.source, args.output)
    print(json.dumps({key: report[key] for key in ('modified_indices', 'scope_xyxy')}))


if __name__ == '__main__':
    main()
