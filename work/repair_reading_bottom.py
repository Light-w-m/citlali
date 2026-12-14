"""Prepare source-backed reading soles and continuous local endpoint bridges.

The finished action is kept verbatim outside the independently audited foot
and pillow-tip regions.  This writes candidate PNGs, never formal assets.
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
from repair_drinking_bottom import continuous_bridge, merge_feet
from standing_matte import StandingMatte, crop_rect, fill_holes, reference_from_video

ROI = (345, 575, 565, 692)
OPEN_END = 12
TAIL_START = 803
OPEN_RECOVERY = range(12, 41)
RECOVERY = range(676, 804)
PILLOW_ROI = (400, 575, 575, 650)
PILLOW_RECOVERY = range(653, 667)
FLYING_ROI = (130, 130, 285, 290)
FLYING_RECOVERY = range(720, 740)
GAP_ROI = (420, 575, 490, 650)


def sky_mask(rgb):
    r, g, b = np.moveaxis(rgb.astype('int16'), -1, 0)
    white = (rgb.min(-1) > 180) & (np.ptp(rgb.astype('int16'), axis=-1) < 45)
    return (g > r + 7) & (b > r + 12) & ~white


def tracked_source_feet(rgb, repair):
    """Return authentic source feet and the independent geometric sole mask.

    Sky exclusion is used only when restoring missing original pixels.  The
    geometric mask, which preserves costume blues, is used to remove floor
    reflection without color-keying the finished footwear.
    """
    x1, y1, x2, y2 = CROP
    original = rgb[y1:y2, x1:x2]
    alpha = np.zeros(original.shape[:2], 'float32')
    geometric = alpha.copy()
    for rect, reference, template, _ in repair.parts:
        cx, cy, rx, ry = rect
        tile = crop_rect(rgb, rect)
        gray = cv2.cvtColor(tile, cv2.COLOR_RGB2GRAY)
        flow = cv2.calcOpticalFlowFarneback(gray, reference, None, 0.5, 4, 25, 4, 7, 1.5, 0)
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
        geometric[cy - y1 : ry - y1, cx - x1 : rx - x1] = tracked
        tracked[sky_mask(tile)] = 0
        alpha[cy - y1 : ry - y1, cx - x1 : rx - x1] = tracked
    pixels = np.dstack((original, np.uint8(alpha + 0.5)))
    pixels[pixels[..., 3] == 0, :3] = 0
    source = np.asarray(layout(pixels)).copy()
    # Warp the geometric alpha independently, so no sky or cool blue costume
    # color can decide whether an existing edge is retained.
    geometry = cv2.warpAffine(geometric, AFFINE, CANVAS, flags=cv2.INTER_AREA)
    return source, np.uint8(np.clip(geometry, 0, 255) + 0.5)


def suspended_source_feet(rgb, current, index):
    """Recover moving toes while sky still separates them from reflection.

    Each source component must join the existing opaque leg.  Grounded feet
    are handled by curved sole tracking instead, because their reflected
    component touches the real foot.
    """
    x1, y1, x2, y2 = CROP
    native = cv2.warpAffine(rgb[y1:y2, x1:x2], AFFINE, CANVAS, flags=cv2.INTER_AREA)
    non_sky = ~sky_mask(native)
    mask = np.zeros(current.shape[:2], 'uint8')
    for left, right, last in ((345, 450, 690), (450, 550, 740)):
        if index >= last and index not in OPEN_RECOVERY:
            continue
        local = non_sky[520:692, left:right].astype('uint8')
        _, labels, stats, _ = cv2.connectedComponentsWithStats(local, 8)
        seed = current[520:692, left:right, 3] > 180
        for label in range(1, len(stats)):
            x, y, w, h, area = stats[label]
            selected = labels == label
            if area > 200 and y < 60 and (selected & seed).sum() > 50:
                mask[520:692, left:right][selected] = 1
    alpha = cv2.GaussianBlur(mask.astype('float32') * 255, (3, 3), 0.45)
    alpha[~non_sky] = 0
    result = np.dstack((native, np.uint8(alpha + 0.5)))
    result[result[..., 3] == 0, :3] = 0
    return result


def repair_soles(current, rgb, repair, index):
    source, geometry = tracked_source_feet(rgb, repair)
    moving = (
        suspended_source_feet(rgb, current, index)
        if index in RECOVERY or 32 <= index <= 40
        else None
    )
    result = current.copy()
    for left, right, planted in ((345, 450, 690), (450, 565, 740)):
        suspended = moving is not None and (index < planted or index in OPEN_RECOVERY)
        authentic = moving if suspended else source
        top = 575 if suspended else 635
        fill = np.zeros(current.shape[:2], bool)
        fill[top:692, left:right] = True
        fill &= authentic[..., 3] > result[..., 3]
        result[fill] = authentic[fill]
        if not suspended or (index == 32 and left == 450):
            # At f32 the moving right foot is above the fixed template's
            # upper edge but still touches the reflection below. Restore
            # its full connected toe, then use only the lower sole curve
            # to reject the reflection.
            # Limit subtraction to the lower sole; the actual white boot and
            # all of its cool colored outline above it remain untouched.
            tile = result[645:692, left:right]
            a = geometry[645:692, left:right]
            reduce = tile[..., 3] > a
            tile[..., 3][reduce] = a[reduce]
            tile[tile[..., 3] == 0] = 0
    if index in RECOVERY:
        # These blocks were verified as empty cyan sky in the original
        # recording. Erosion protects the genuine antialiased boot edges.
        x1, y1, x2, y2 = CROP
        native = cv2.warpAffine(rgb[y1:y2, x1:x2], AFFINE, CANVAS, flags=cv2.INTER_AREA)
        hsv = cv2.cvtColor(native, cv2.COLOR_RGB2HSV)
        sky = ((hsv[..., 0] >= 77) & (hsv[..., 0] <= 108) & (hsv[..., 1] > 35)).astype('uint8')
        interior = cv2.erode(sky, np.ones((3, 3), 'uint8')) > 0
        x, y, right, bottom = GAP_ROI
        result[y:bottom, x:right][interior[y:bottom, x:right]] = 0
    return result


def restore_pillow_tip(current, rgb):
    """Reinstate the real blue hanging cloth discarded by the floor line.

    This small, source-confirmed region contains the cushion rather than a
    planted shoe.  Its royal blue is foreground; use the original HSV sky
    range and a component joined to existing opaque cloth, never a blue key.
    """
    x1, y1, x2, y2 = CROP
    native = cv2.warpAffine(rgb[y1:y2, x1:x2], AFFINE, CANVAS, flags=cv2.INTER_AREA)
    x, y, right, bottom = PILLOW_ROI
    tile = native[y:bottom, x:right]
    hsv = cv2.cvtColor(tile, cv2.COLOR_RGB2HSV)
    sky = (hsv[..., 0] >= 77) & (hsv[..., 0] <= 108) & (hsv[..., 1] > 35)
    # The light blue border of the real cloth has H105, overlapping the
    # general sky range. Its much brighter blue channel and local adjacency
    # to the royal fabric distinguish it from the audited dark teal sky.
    r, g, b = np.moveaxis(tile.astype('int16'), -1, 0)
    bright_trim = (b > 130) & (b > g + 40) & (b > r + 65)
    sky &= ~bright_trim
    royal = (hsv[..., 0] > 108) & (hsv[..., 0] < 130) & (hsv[..., 1] > 65)
    _, labels, stats, _ = cv2.connectedComponentsWithStats((~sky).astype('uint8'), 8)
    seed = current[y:bottom, x:right, 3] > 180
    selected = np.zeros(sky.shape, 'uint8')
    for label in range(1, len(stats)):
        part = labels == label
        if (
            stats[label, cv2.CC_STAT_AREA] > 20
            and (part & seed).sum() > 5
            and (part & royal).sum() > 10
        ):
            selected[part] = 1
    # Pale decorative facets may share the sky hue but are enclosed by the
    # actual royal-blue outline. Preserve those bounded interior details.
    selected = fill_holes(selected)
    alpha = cv2.GaussianBlur(selected.astype('float32') * 255, (3, 3), 0.45)
    alpha[sky & (selected == 0)] = 0
    result = current.copy()
    old = result[y:bottom, x:right]
    add = alpha > old[..., 3]
    old[add, :3] = tile[add]
    old[add, 3] = np.uint8(alpha[add] + 0.5)
    return result


def restore_flying_pillow(current, rgb):
    """Restore the detached real pillow rejected by the old matte classifier."""
    x1, y1, x2, y2 = CROP
    native = cv2.warpAffine(rgb[y1:y2, x1:x2], AFFINE, CANVAS, flags=cv2.INTER_AREA)
    x, y, right, bottom = FLYING_ROI
    tile = native[y:bottom, x:right]
    hsv = cv2.cvtColor(tile, cv2.COLOR_RGB2HSV)
    sky = (hsv[..., 0] >= 77) & (hsv[..., 0] <= 108) & (hsv[..., 1] > 35)
    # The black antenna's shaded pixels sometimes have the same hue as
    # cyan sky. Their source value is below 100, far darker than this local
    # backdrop; retain the actual attachment when choosing the pillow.
    sky &= ~(tile.max(-1) < 100)
    _, labels, stats, _ = cv2.connectedComponentsWithStats((~sky).astype('uint8'), 8)
    largest = 1 + np.argmax(stats[1:, cv2.CC_STAT_AREA])
    assert stats[largest, cv2.CC_STAT_AREA] > 500, 'Missing detached pillow source component'
    selected = (labels == largest).astype('uint8')
    nearby = cv2.dilate(selected, np.ones((61, 61), 'uint8')) > 0
    dark = tile.max(-1) < 100
    for label in range(1, len(stats)):
        part = labels == label
        if (
            stats[label, cv2.CC_STAT_AREA] >= 15
            and (part & nearby).any()
            and dark[part].mean() > 0.8
        ):
            selected[part] = 1
    selected = fill_holes(selected)
    alpha = cv2.GaussianBlur(selected.astype('float32') * 255, (3, 3), 0.45)
    alpha[sky & (selected == 0)] = 0
    result = current.copy()
    old = result[y:bottom, x:right]
    add = alpha > old[..., 3]
    old[add, :3] = tile[add]
    old[add, 3] = np.uint8(alpha[add] + 0.5)
    return result


def prepare(source: Path, output: Path):
    cv2.setNumThreads(1)
    output.mkdir(parents=True, exist_ok=True)
    needed = (
        set(range(14))
        | set(OPEN_RECOVERY)
        | set(RECOVERY)
        | set(PILLOW_RECOVERY)
        | set(FLYING_RECOVERY)
        | set(range(TAIL_START, 816))
    )
    current = {}
    with Image.open(source) as animation:
        assert animation.n_frames == 816
        for index in sorted(needed):
            animation.seek(index)
            current[index] = np.array(animation.convert('RGBA'))
    canonical = current[0]
    assert np.array_equal(current[815], canonical)
    repair = StandingMatte(reference_from_video())
    video, start, _ = SOURCES['reading']
    cap = cv2.VideoCapture(str(video))
    repairs, position = {}, None
    flying_samples = (719, 720, 725, 730, 735, 739, 740)
    flying_sources = {}
    for index in sorted(set(OPEN_RECOVERY) | set(RECOVERY) | set(PILLOW_RECOVERY)):
        wanted = round(start * 60) + index
        if wanted != position:
            cap.set(cv2.CAP_PROP_POS_FRAMES, wanted)
        ok, bgr = cap.read()
        assert ok, index
        position = wanted + 1
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        if index in flying_samples:
            x1, y1, x2, y2 = CROP
            native = cv2.warpAffine(rgb[y1:y2, x1:x2], AFFINE, CANVAS, flags=cv2.INTER_AREA)
            flying_sources[index] = Image.fromarray(native)
        repairs[index] = (
            restore_pillow_tip(current[index], rgb)
            if index in PILLOW_RECOVERY
            else repair_soles(current[index], rgb, repair, index)
        )
        if index in FLYING_RECOVERY:
            repairs[index] = restore_flying_pillow(repairs[index], rgb)
    cap.release()
    opening = repairs[OPEN_END]
    ending = repairs[TAIL_START]
    cache = {}
    for index in range(1, OPEN_END):
        feet = continuous_bridge(canonical, opening, index / OPEN_END, cache)
        repairs[index] = merge_feet(current[index], feet)
    for index in range(TAIL_START, 815):
        feet = continuous_bridge(
            ending, canonical, (index - TAIL_START) / (815 - TAIL_START), cache
        )
        repairs[index] = merge_feet(current[index], feet)
    patches, rows = {}, []
    for index, result in sorted(repairs.items()):
        old = current[index]
        changed = np.any(old != result, -1)
        if not changed.any():
            continue
        scope = np.zeros(canonical.shape[:2], bool)
        x1, y1, x2, y2 = PILLOW_ROI if index in PILLOW_RECOVERY else ROI
        scope[y1:y2, x1:x2] = True
        if index in FLYING_RECOVERY:
            x1, y1, x2, y2 = FLYING_ROI
            scope[y1:y2, x1:x2] = True
        assert not (changed & ~scope).any(), (index, 'Outside audited scope')
        pose = Image.fromarray(result)
        pose.save(output / f'reading-{index:04d}.png')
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
        'scope_xyxy': [130, 130, 575, 692],
        'modified_indices': list(patches),
        'regions': [
            {
                'name': 'feet',
                'scope_xyxy': list(ROI),
                'frames': [i for i in patches if i not in PILLOW_RECOVERY],
            },
            {
                'name': 'pillow_tip',
                'scope_xyxy': list(PILLOW_ROI),
                'frames': [i for i in patches if i in PILLOW_RECOVERY],
            },
            {
                'name': 'flying_pillow',
                'scope_xyxy': list(FLYING_ROI),
                'frames': [i for i in patches if i in FLYING_RECOVERY],
            },
        ],
        'recovery_frames': list(RECOVERY),
        'opening_recovery_frames': list(OPEN_RECOVERY),
        'gap_cleanup': {
            'frames': list(RECOVERY),
            'scope_xyxy': list(GAP_ROI),
            'source_hsv_sky': [77, 108, 35],
            'sky_mask_erosion_px': 1,
            'costume_edge_protection': '3x3 erosion before removing confirmed source sky',
        },
        'pillow_recovery_frames': list(PILLOW_RECOVERY),
        'flying_pillow_recovery_frames': list(FLYING_RECOVERY),
        'flying_pillow_recovery': {
            'scope_xyxy': list(FLYING_ROI),
            'source_component': 'largest pillow plus nearby dark antenna components',
            'antenna_min_area': 15,
            'antenna_dark_ratio': 0.8,
            'antenna_distance_px': 30,
            'preserved_source_value_below': 100,
            'existing_pixels_retained': True,
        },
        'anchors': {'opening': OPEN_END, 'return': TAIL_START, 'common': [0, 815]},
        'method': 'Source-backed soles and pillow details, confirmed sky-gap cleanup, continuous registered premultiplied foot bridges.',
        'canonical_rgba_sha256': hashlib.sha256(canonical.tobytes()).hexdigest(),
        'source_video': str(video),
        'rows': rows,
    }
    (output / 'candidate.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    selections = [
        0,
        5,
        6,
        11,
        12,
        13,
        20,
        31,
        32,
        33,
        39,
        40,
        41,
        675,
        676,
        681,
        687,
        690,
        720,
        739,
        740,
        799,
        800,
        803,
        804,
        809,
        810,
        814,
        815,
    ]
    sheet = Image.new('RGB', (5 * 440, 6 * 160), '#34424d')
    draw = ImageDraw.Draw(sheet)
    with Image.open(source) as animation:
        for j, index in enumerate(selections):
            animation.seek(index)
            old = animation.convert('RGBA')
            new = patches.get(index, old)
            x, y = (j % 5) * 440, (j // 5) * 160
            for offset, label, pose in ((0, 'before', old), (220, 'after', new)):
                tile = pose.crop(ROI)
                sheet.paste(tile, (x + offset, y + 20), tile)
                draw.text((x + offset + 4, y + 3), f'{index}: {label}', fill='white')
    sheet.save(output / 'bottom-comparison.png')
    sheet = Image.new('RGB', (len(flying_samples) * 310, 3 * 350), '#34424d')
    draw = ImageDraw.Draw(sheet)
    for j, index in enumerate(flying_samples):
        old = Image.fromarray(current[index])
        poses = (flying_sources[index], old, patches.get(index, old))
        for row, (label, pose) in enumerate(zip(('original source', 'before', 'after'), poses)):
            tile = pose.crop(FLYING_ROI).resize((310, 320), Image.Resampling.NEAREST)
            if tile.mode == 'RGBA':
                sheet.paste(tile, (j * 310, row * 350 + 20), tile)
            else:
                sheet.paste(tile, (j * 310, row * 350 + 20))
            draw.text((j * 310 + 4, row * 350 + 3), f'{index}: {label}', fill='white')
    sheet.save(output / 'flying-pillow-comparison.png')
    pillow_samples = (653, 656, 657, 660, 663, 666)
    sheet = Image.new('RGB', (6 * 350, 2 * 180), '#34424d')
    draw = ImageDraw.Draw(sheet)
    for j, index in enumerate(pillow_samples):
        old = Image.fromarray(current[index])
        for row, (label, pose) in enumerate((('before', old), ('after', patches.get(index, old)))):
            tile = pose.crop(PILLOW_ROI).resize((350, 150), Image.Resampling.NEAREST)
            sheet.paste(tile, (j * 350, row * 180 + 20), tile)
            draw.text((j * 350 + 4, row * 180 + 3), f'{index}: {label}', fill='white')
    sheet.save(output / 'pillow-comparison.png')
    return patches, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--source',
        type=Path,
        default=ROOT / 'backups/before-reading-bottom-fix-20261107/assets/reading-obs.webp',
    )
    parser.add_argument(
        '--output', type=Path, default=ROOT / 'work/sources/reading-bottom-candidate-20261107'
    )
    args = parser.parse_args()
    _, report = prepare(args.source, args.output)
    print(json.dumps({key: report[key] for key in ('modified_indices', 'scope_xyxy')}))


if __name__ == '__main__':
    main()
