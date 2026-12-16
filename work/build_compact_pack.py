"""Keep idle and cuts lossless, and encode short motion sequences with exact alpha."""

import io
import json
import sys
import zlib
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from checksums import digest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
from PIL import Image, ImageChops

from citlali_pet.animation.frame_stream import SEQUENCE_CODEC, SEQUENCE_LENGTH, FrameArchive

GROUP = 8
STANDING_ENTRY_KEYS = 24  # Cover the full .24-second return and its decoder lookahead.


def inputs(root):
    manifest = json.loads((root / 'assets/manifest.json').read_text(encoding='utf-8'))
    paths = [root / 'assets/manifest.json', Path(__file__)]
    paths += [root / 'assets' / spec['file'] for spec in manifest['animations'].values()]
    for name in ('dragging', 'stomping', 'walking'):
        paths += [
            root / 'assets' / name / file
            for file in ('pet-frames.json', 'pet-frames.bin', 'source.json')
        ]
    return {
        str(path.relative_to(root)).replace('\\', '/'): {
            'bytes': path.stat().st_size,
            'sha256': digest(path),
        }
        for path in paths
    }


def encode(number, raw, box, previous, previous_box):
    image = Image.frombytes('RGBA', (box[2] - box[0], box[3] - box[1]), raw)

    def webp(source):
        buffer = io.BytesIO()
        source.save(buffer, format='WEBP', lossless=True, exact=True, method=3, quality=90)
        encoded = buffer.getvalue()
        # Preserve RGB beneath transparency too; this matters before resizing.
        with Image.open(io.BytesIO(encoded)) as decoded:
            assert decoded.convert('RGBA').tobytes() == source.tobytes()
        return encoded

    full = webp(image)
    if number % GROUP == 0:
        return full, False
    aligned = Image.new('RGBA', image.size)
    aligned.paste(
        Image.frombytes(
            'RGBA', (previous_box[2] - previous_box[0], previous_box[3] - previous_box[1]), previous
        ),
        (previous_box[0] - box[0], previous_box[1] - box[1]),
    )
    delta = webp(ImageChops.subtract_modulo(image, aligned))
    return (delta, True) if len(delta) < len(full) else (full, False)


def source_frames(root, manifest, name):
    if name in manifest['animations']:
        spec = manifest['animations'][name]
        with Image.open(root / 'assets' / spec['file']) as animation:
            for number in range(animation.n_frames):
                animation.seek(number)
                rgba = animation.convert('RGBA')
                box = rgba.getbbox()
                yield int(animation.info['duration']), rgba.crop(box).tobytes(), box
    else:
        folder = 'walking' if name.startswith('walking_') else name
        archive = FrameArchive(root / 'assets' / folder / 'pet-frames.json')
        with archive.sources[name].open('rb') as source:
            for frame in archive.animations[name]['frames']:
                offset, length, *box = frame['native']
                source.seek(offset)
                yield frame['ms'], zlib.decompress(source.read(length)), tuple(box)


def encode_sequence(group):
    # Keep each source tile at its original canvas position, even as bounds move.
    left = min(box[0] for _, _, box in group)
    top = min(box[1] for _, _, box in group)
    right = max(box[2] for _, _, box in group)
    bottom = max(box[3] for _, _, box in group)
    images = []
    for _, raw, (x, y, r, b) in group:
        tile = Image.frombytes('RGBA', (r - x, b - y), raw)
        # RGB outside the silhouette can contain unrelated capture noise.
        tile.paste((0, 0, 0, 0), mask=tile.getchannel('A').point([255] + [0] * 255))
        image = Image.new('RGBA', (right - left, bottom - top))
        image.paste(tile, (x - left, y - top))
        images.append(image)
    buffer = io.BytesIO()
    images[0].save(
        buffer,
        format='AVIF',
        save_all=True,
        append_images=images[1:],
        duration=[ms for ms, _, _ in group],
        quality=85,
        subsampling='4:4:4',
        speed=4,
        max_threads=1,
        advanced={'alpha:lossless': '1'},
    )
    return buffer.getvalue(), left, top


def motion_groups(source):
    # Reserve both endpoints for lossless WebP, including shared transitions.
    yield [next(source)]
    group = []
    for frame in source:
        group.append(frame)
        if len(group) > SEQUENCE_LENGTH:
            yield group[:-1]
            group = group[-1:]
    if len(group) > 1:
        yield group[:-1]
    if group:
        yield group[-1:]


def write_motion(packed, pool, source):
    frames, jobs = [], deque()

    def write_group():
        records, job = jobs.popleft()
        if len(records) == 1:
            payload, _ = job.result()
        else:
            payload, left, top = job.result()
        offset = packed.tell()
        packed.write(payload)
        for i, (ms, box) in enumerate(records):
            record = {'ms': ms, 'native': [offset, len(payload), *box]}
            if len(records) > 1:
                record['sequence'] = [i, left, top]
            frames.append(record)

    for group in motion_groups(source):
        if len(group) == 1:
            _, raw, box = group[0]
            job = pool.submit(encode, 0, raw, box, None, None)
        else:
            job = pool.submit(encode_sequence, group)
        jobs.append(([(ms, box) for ms, _, box in group], job))
        if len(jobs) >= 8:
            write_group()
    while jobs:
        write_group()
    return frames


def write_one(packed, jobs, frames):
    number, ms, box, future = jobs.popleft()
    encoded, delta = future.result()
    depth = frames[-1]['depth'] + 1 if delta else 0
    record = {
        'ms': ms,
        'native': [packed.tell(), len(encoded), *box],
        'base': number - 1 if delta else None,
        'depth': depth,
    }
    assert depth < GROUP
    packed.write(encoded)
    frames.append(record)


def write_idle(packed, pool, source):
    frames, jobs = [], deque()
    previous = previous_box = None
    for number, (ms, raw, box) in enumerate(source):
        key = 0 if number < STANDING_ENTRY_KEYS else number
        jobs.append((number, ms, box, pool.submit(encode, key, raw, box, previous, previous_box)))
        previous, previous_box = raw, box
        if len(jobs) >= 8:
            write_one(packed, jobs, frames)
    while jobs:
        write_one(packed, jobs, frames)
    return frames


def build(root=ROOT, output=None):
    output = output or root / 'work' / 'repaired-assets'
    output.mkdir(parents=True, exist_ok=True)
    signature = inputs(root)
    existing = output / 'pet-frames.json'
    if existing.is_file():
        current = json.loads(existing.read_text(encoding='utf-8'))
        data = output / current['data']
        if (
            current.get('version') == 3
            and current.get('source_files') == signature
            and data.is_file()
            and data.stat().st_size == current['data_bytes']
        ):
            print('Compact pack is up to date.', flush=True)
            return output
    manifest = json.loads((root / 'assets/manifest.json').read_text(encoding='utf-8'))
    index = {
        'version': 3,
        'codec': SEQUENCE_CODEC,
        'canvas': manifest['canvas'],
        'display_canvas': manifest['display_canvas'],
        'data': 'pet-frames.bin',
        'animations': {},
        'source_files': signature,
        'max_dependency_depth': SEQUENCE_LENGTH - 1,
    }
    temporary = output / 'pet-frames.part.bin'
    with temporary.open('wb') as packed, ThreadPoolExecutor(max_workers=6) as pool:
        for name in (
            *manifest['animations'],
            'dragging',
            'stomping',
            'walking_left',
            'walking_right',
        ):
            writer = write_idle if name == 'standing' else write_motion
            frames = writer(packed, pool, source_frames(root, manifest, name))
            index['animations'][name] = {'frames': frames}
            print(
                f'{name}: {len(frames)} frames, cumulative {packed.tell() / 1024**2:.1f} MiB',
                flush=True,
            )
    index['data_bytes'] = temporary.stat().st_size
    temporary.replace(output / 'pet-frames.bin')
    (output / 'pet-frames.json').write_text(
        json.dumps(index, separators=(',', ':')) + '\n', encoding='utf-8'
    )
    manifest['version'] = 7
    manifest['playback_pack'] = 'pet-frames.json'
    manifest['runtime_codec'] = index['codec']
    (output / 'manifest.json').write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8'
    )
    print(f'Compact pack complete: {index["data_bytes"] / 1024**2:.1f} MiB', flush=True)
    return output


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    build(output=args.output.resolve() if args.output else None)
