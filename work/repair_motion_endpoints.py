"""Preview motion-aligned endpoints without replacing source assets.

Only the first/last 12 source frames are rematted from the original OBS clips.
Unblended source and canonical are first registered to the same intermediate
geometry.  Texture transitions there; one registered silhouette prevents
the two semitransparent outlines produced by an unaligned crossfade.  The
existing standing frame zero remains the common exact endpoint.
"""

from __future__ import annotations

import argparse
import json
import subprocess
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

from extract_obs import CANVAS, SOURCES, layout
from standing_matte import StandingMatte, reference_from_video

BRIDGE = 12
SHOULDER_STAR_BOX = (510, 240, 559, 284)
SHOULDER_STAR_FRAMES = range(23, 31)  # Confirmed against all 153 idle frames.


def feature(pixels: np.ndarray) -> np.ndarray:
    """Track the visible costume texture together with its silhouette."""
    gray = cv2.cvtColor(pixels[:, :, :3], cv2.COLOR_RGB2GRAY).astype('float32')
    alpha = pixels[:, :, 3].astype('float32')
    return np.uint8(np.clip((0.65 * gray / 255 + 0.35) * alpha, 0, 255) + 0.5)


def warp_to_canonical(source: Image.Image, canonical: Image.Image, weight: float, flow_cache=None):
    """Move a single source towards the common pose using a dense inverse map."""
    if weight <= 0:
        return source.copy(), {'weight': 0.0, 'flow_p95_px': 0.0, 'flow_max_px': 0.0}
    source_pixels = np.asarray(source.convert('RGBA'))
    target_pixels = np.asarray(canonical.convert('RGBA'))
    visible = (source_pixels[:, :, 3] > 0) | (target_pixels[:, :, 3] > 0)
    ys, xs = np.where(visible)
    x, y = max(0, int(xs.min()) - 24), max(0, int(ys.min()) - 24)
    right, bottom = min(source.width, int(xs.max()) + 25), min(source.height, int(ys.max()) + 25)
    key = (id(source), id(canonical))
    flow = flow_cache.get(key) if flow_cache is not None else None
    if flow is None:
        reference = np.ascontiguousarray(feature(target_pixels)[y:bottom, x:right])
        moving = np.ascontiguousarray(feature(source_pixels)[y:bottom, x:right])
        # This is the inverse sampling map: target pixels -> original source.
        tracker = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
        tracker.setFinestScale(0)
        tracker.setVariationalRefinementIterations(8)
        local_flow = tracker.calc(reference, moving, None)
        flow = np.zeros((source.height, source.width, 2), 'float32')
        flow[y:bottom, x:right] = np.clip(local_flow, -48, 48)
        if flow_cache is not None:
            flow_cache[key] = flow
    yy, xx = np.mgrid[: source.height, : source.width].astype('float32')
    alpha = source_pixels[:, :, 3:4].astype('float32') / 255
    premultiplied = np.concatenate((source_pixels[:, :, :3] * alpha, alpha * 255), axis=2)
    warped = cv2.remap(
        premultiplied,
        xx + weight * flow[:, :, 0],
        yy + weight * flow[:, :, 1],
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
    )
    out_alpha = np.clip(warped[:, :, 3:4], 0, 255)
    rgb = np.divide(
        warped[:, :, :3] * 255, out_alpha, out=np.zeros_like(warped[:, :, :3]), where=out_alpha > 0
    )
    pixels = np.uint8(np.clip(np.concatenate((rgb, out_alpha), axis=2), 0, 255) + 0.5)
    pixels[pixels[:, :, 3] == 0, :3] = 0
    visible = (source_pixels[:, :, 3] > 32) | (target_pixels[:, :, 3] > 32)
    magnitudes = np.linalg.norm(flow[visible], axis=1)
    return Image.fromarray(pixels), {
        'weight': round(weight, 6),
        'flow_p95_px': round(float(np.percentile(magnitudes, 95)), 3),
        'flow_max_px': round(float(magnitudes.max()), 3),
    }


def aligned_transition(native, canonical, canonical_weight, flow_cache=None):
    if canonical_weight <= 0:
        return native.copy(), {'weight': 0.0, 'exact_native': True}
    if canonical_weight >= 1:
        return canonical.copy(), {'weight': 1.0, 'exact_canonical': True}
    t = 1 - canonical_weight
    canonical_warp, first_metrics = warp_to_canonical(canonical, native, t, flow_cache)
    native_warp, second_metrics = warp_to_canonical(native, canonical, canonical_weight, flow_cache)
    a, b = np.asarray(canonical_warp), np.asarray(native_warp)
    aa = a[:, :, 3:4].astype('float32') / 255
    ba = b[:, :, 3:4].astype('float32') / 255
    alpha_weight = aa * (1 - t) + ba * t
    colour = a[:, :, :3] * aa * (1 - t) + b[:, :, :3] * ba * t
    rgb = np.divide(colour, alpha_weight, out=np.zeros_like(colour), where=alpha_weight > 0)
    # Fingers/props with no correspondence must retain one texture instead
    # of two misregistered dark contours.  Matching surfaces still transition.
    residual = np.max(np.abs(a[:, :, :3].astype('int16') - b[:, :, :3].astype('int16')), axis=2)
    uncertain = (residual > 45) & (a[:, :, 3] > 40) & (b[:, :, 3] > 40)
    uncertain = cv2.dilate(uncertain.astype('uint8'), np.ones((3, 3), 'uint8')) > 0
    chosen = a if t < 0.5 else b
    usable = uncertain & (chosen[:, :, 3] > 20)
    rgb[usable] = chosen[:, :, :3][usable]
    # Keep one complete registered alpha at occluded hands/props too.  A
    # distance-field average can erode mismatched fingers into small holes.
    alpha = chosen[:, :, 3]
    pixels = np.uint8(np.clip(np.dstack((rgb, alpha)), 0, 255) + 0.5)
    pixels[pixels[:, :, 3] == 0, :3] = 0
    return Image.fromarray(pixels), {
        'weight': round(canonical_weight, 6),
        'flow_p95_px': max(first_metrics['flow_p95_px'], second_metrics['flow_p95_px']),
        'flow_max_px': max(first_metrics['flow_max_px'], second_metrics['flow_max_px']),
        'single_texture_pixels': int(usable.sum()),
    }


def shoulder_body_guard(canonical):
    """Protect the unchanged body's contour plus eight native canvas pixels."""
    alpha = np.asarray(canonical.convert('RGBA'))[:, :, 3]
    return cv2.dilate((alpha > 5).astype('uint8'), np.ones((17, 17), 'uint8')) > 0


def clean_confirmed_shoulder_star(pose, index, body_guard):
    """Remove only the OBS star ray identified in idle f23..30.

    The local near-white component must reach the verified background seed
    x>=535.  Pink hair separates that ray from costume whites.  The body guard
    and small spatial/time windows make this unsuitable for general matting.
    """
    if index not in SHOULDER_STAR_FRAMES:
        return pose, 0
    pixels = np.asarray(pose.convert('RGBA'))
    x, y, right, bottom = SHOULDER_STAR_BOX
    tile = pixels[y:bottom, x:right].astype('int16')
    red, green, blue, alpha = np.moveaxis(tile, 2, 0)
    white = (
        (red > 150)
        & (green > 200)
        & (blue > 200)
        & (green >= red - 4)
        & (blue >= red - 4)
        & (alpha > 0)
    ).astype('uint8')
    _, labels = cv2.connectedComponents(white, 8)
    seeded = set(np.unique(labels[:, 535 - x :])) - {0}
    if not seeded:
        return pose, 0
    mask = np.isin(labels, list(seeded)).astype('uint8')
    mask = cv2.dilate(mask, np.ones((3, 3), 'uint8')) > 0
    mask &= ~body_guard[y:bottom, x:right]
    mask &= alpha > 0
    count = int(mask.sum())
    if not count:
        return pose, 0
    result = pixels.copy()
    result[y:bottom, x:right][mask] = 0
    return Image.fromarray(result), count


def reconstruct(names, output: Path, native_cache: Path | None = None):
    """Return replacements and write temporary PNGs/metrics only."""
    cv2.setNumThreads(1)
    output.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((ROOT / 'assets/manifest.json').read_text(encoding='utf-8'))
    with Image.open(ROOT / 'assets/standing-obs.webp') as standing:
        canonical = standing.convert('RGBA')
    canonical.save(output / 'canonical.png')
    repair = StandingMatte(reference_from_video()) if native_cache is None else None
    patches, report = (
        {},
        {
            'bridge_frames': BRIDGE,
            'method': 'constant-speed bridge from unblended boundary pose to unchanged canonical; DIS-registered textures and one registered alpha',
            'canonical': 'unchanged assets/standing-obs.webp frame 0',
            'animations': {},
        },
    )
    for name in names:
        spec = manifest['animations'][name]
        count = spec['frames']
        path, start, _ = SOURCES[name]
        cap = cv2.VideoCapture(str(path)) if native_cache is None else None
        indices = list(range(BRIDGE)) + list(range(count - BRIDGE, count))
        replacements, rows, native_frames, flow_cache = {}, [], {}, {}
        position = None
        for index in indices:
            wanted = round(start * 60) + index
            if native_cache is None:
                if wanted != position:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, wanted)
                ok, bgr = cap.read()
                if not ok:
                    raise RuntimeError(f'Missing original source: {name} / {index}')
                position = wanted + 1
                native = layout(repair.apply(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)))
            else:
                with Image.open(native_cache / f'{name}-{index:04d}-native.png') as cached:
                    native = cached.convert('RGBA')
            native_frames[index] = native
            native.save(output / f'{name}-{index:04d}-native.png')
        for index in indices:
            wanted = round(start * 60) + index
            # Only the already artificial bridge is resynthesized.  Anchoring
            # it at its real unblended boundary avoids replaying OBS stalls.
            anchor_index = BRIDGE - 1 if index < BRIDGE else count - BRIDGE
            native = native_frames[anchor_index]
            # StandingMatte uses current-frame ribbon segmentation, rather
            # than the old warped-sky template repaired by the ribbon patch.
            if index < BRIDGE:
                weight = 1 - index / (BRIDGE - 1)
            else:
                weight = (index - (count - BRIDGE)) / (BRIDGE - 1)
            if index in (0, count - 1):
                patched, metrics = canonical.copy(), {'weight': 1.0, 'exact_canonical': True}
            else:
                patched, metrics = aligned_transition(native, canonical, weight, flow_cache)
            patched.save(output / f'{name}-{index:04d}-warp.png')
            bbox = patched.getchannel('A').getbbox()
            assert (
                bbox and bbox[0] > 0 and bbox[1] > 0 and bbox[2] < CANVAS[0] and bbox[3] < CANVAS[1]
            )
            rows.append(
                {
                    'frame': index,
                    'source_frame': wanted,
                    'anchor_frame': anchor_index,
                    'bbox': bbox,
                    **metrics,
                }
            )
            replacements[index] = patched
        if cap is not None:
            cap.release()
        patches[name] = replacements
        report['animations'][name] = {
            'input_sha256': digest(ROOT / 'assets' / spec['file']),
            'frames': count,
            'duration_ms': spec['duration_ms'],
            'replaced_indices': indices,
            'replacements': rows,
        }
        print(name, 'reconstructed', len(replacements), 'unblended endpoint frames', flush=True)
    (output / 'endpoint-warp.json').write_text(
        json.dumps(report, indent=2) + '\n', encoding='utf-8'
    )
    return patches, report


def contact(names, output, patches):
    proof_cache = ROOT / 'work/sources/idle-audit-20261028'
    columns = [('standing', 147), ('reading', 809), ('drinking', 5), ('drinking', 938)]
    columns = [(name, index) for name, index in columns if name in names]
    sheet = Image.new('RGB', (len(columns) * 500, 1050), '#343a46')
    draw = ImageDraw.Draw(sheet)
    for col, (name, index) in enumerate(columns):
        cached = proof_cache / f'{name}-{index:04d}.png'
        if cached.exists():
            before = Image.open(cached).convert('RGBA')
        else:
            with Image.open(ROOT / 'assets' / f'{name}-obs.webp') as animation:
                animation.seek(index)
                before = animation.convert('RGBA')
        native = Image.open(output / f'{name}-{index:04d}-native.png').convert('RGBA')
        for row, (label, pose) in enumerate(
            [
                ('current crossfade', before),
                ('unblended source', native),
                ('registered texture + single contour', patches[name][index]),
            ]
        ):
            tile = pose.crop((320, 315, 570, 485)).resize((500, 340), Image.Resampling.NEAREST)
            sheet.paste(tile, (col * 500, row * 350 + 10), tile)
            draw.text((col * 500 + 5, row * 350 + 1), f'{name} f{index}: {label}', fill='white')
    sheet.save(output / 'endpoint-warp-comparison.png')


def encode(patches, output):
    """Optionally create candidate WebPs in output, never overwrite assets."""
    manifest = json.loads((ROOT / 'assets/manifest.json').read_text(encoding='utf-8'))
    with Image.open(ROOT / 'assets/standing-obs.webp') as standing:
        canonical = standing.convert('RGBA')
    body_guard = shoulder_body_guard(canonical)
    cleanup = {}
    for name, replacements in patches.items():
        spec = manifest['animations'][name]
        destination = output / spec['file']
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
                str(destination),
            ],
            stdin=subprocess.PIPE,
        )
        with Image.open(ROOT / 'assets' / spec['file']) as animation:
            for index in range(animation.n_frames):
                if index in replacements:
                    pose = replacements[index]
                else:
                    animation.seek(index)
                    pose = animation.convert('RGBA')
                if name == 'standing':
                    pose, removed = clean_confirmed_shoulder_star(pose, index, body_guard)
                    if removed:
                        cleanup[str(index)] = removed
                process.stdin.write(pose.tobytes())
        process.stdin.close()
        if process.wait():
            raise RuntimeError('Candidate encoding failed: ' + name)
        with Image.open(destination) as encoded:
            assert encoded.n_frames == spec['frames'], (name, 'frame count changed')
            durations = []
            for index in range(encoded.n_frames):
                encoded.seek(index)
                encoded.load()
                durations.append(encoded.info['duration'])
            assert sum(durations) == spec['duration_ms'], (name, 'duration changed')
        print(name, 'candidate encoded with original frame count/duration', flush=True)
    (output / 'shoulder-star-cleanup.json').write_text(
        json.dumps(
            {
                'box': SHOULDER_STAR_BOX,
                'verified_frame_window': [23, 30],
                'guard_dilation_px': 8,
                'right_background_seed_x': 535,
                'removed_pixels_per_frame': cleanup,
            },
            indent=2,
        )
        + '\n',
        encoding='utf-8',
    )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--names', nargs='+', choices=list(SOURCES), default=list(SOURCES))
    parser.add_argument(
        '--output', type=Path, default=ROOT / 'work/sources/endpoint-aligned-20261028'
    )
    parser.add_argument(
        '--native-cache', type=Path, help='Reuse previously reconstructed unblended endpoint PNGs'
    )
    parser.add_argument('--encode', action='store_true')
    args = parser.parse_args()
    replacements, report = reconstruct(args.names, args.output.resolve(), args.native_cache)
    contact(args.names, args.output.resolve(), replacements)
    if args.encode:
        encode(replacements, args.output.resolve())
