"""Check timing, framing, alpha, lossless cuts and visible colour error against source."""

import argparse
import json
import math
import sys
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
from PIL import Image, ImageChops

from citlali_pet.animation.frame_stream import FrameArchive, pack_frame


def compare_display(actual, expected, exact, label):
    assert actual['offset'] == expected['offset'] and actual['size'] == expected['size'], label
    a, b = actual['pixels'], expected['pixels']
    if exact:
        assert a == b, label
        return 0
    assert a[3::4] == b[3::4], (label, 'display alpha')
    # Pixels are premultiplied BGRA. With identical alpha the displayed error
    # is independent of the desktop colour. Exclude empty padding from PSNR.
    images = [Image.frombytes('RGBA', actual['size'], data) for data in (a, b)]
    histogram = ImageChops.difference(*images).histogram()[:768]
    samples = 3 * (len(a) // 4 - images[0].getchannel('A').histogram()[0])
    mse = sum((i % 256) ** 2 * value for i, value in enumerate(histogram)) / samples
    assert mse < 255**2 / 10**3.6, (label, 'visible colour error', mse)
    return mse


def psnr(mse):
    return round(10 * math.log10(255**2 / mse), 2) if mse else None


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--candidate', type=Path, default=ROOT / 'work/repaired-assets/pet-frames.json')
args = parser.parse_args()
manifest = json.loads((ROOT / 'assets/manifest.json').read_text(encoding='utf-8'))
compact = FrameArchive(args.candidate)
report = {}
for name, animation in compact.animations.items():
    if name in manifest['animations']:
        source = Image.open(ROOT / 'assets' / manifest['animations'][name]['file'])
        count = source.n_frames

        def native(number):
            source.seek(number)
            rgba = source.convert('RGBA')
            box = rgba.getbbox()
            return (rgba.crop(box).tobytes(), box), int(source.info['duration'])

        def reference(number, size):
            source.seek(number)
            return pack_frame(source.convert('RGBA').resize(size, Image.Resampling.LANCZOS))
    else:
        folder = 'walking' if name.startswith('walking_') else name
        original = FrameArchive(ROOT / 'assets' / folder / 'pet-frames.json')
        count = len(original.animations[name]['frames'])
        source = original.sources[name].open('rb')

        def native(number):
            frame = original.animations[name]['frames'][number]
            offset, length, *box = frame['native']
            source.seek(offset)
            return (zlib.decompress(source.read(length)), tuple(box)), frame['ms']

        def reference(number, size):
            if size == original.display_canvas:
                return original.read(name, number, size)
            (pixels, box), _ = native(number)
            rgba = Image.new('RGBA', original.canvas)
            rgba.paste(Image.frombytes('RGBA', (box[2] - box[0], box[3] - box[1]), pixels), box[:2])
            return pack_frame(rgba.resize(size, Image.Resampling.LANCZOS))

    assert count == len(animation['frames'])
    other_sizes = 0
    errors = []
    exact_count = 0
    with source:
        for number, frame in enumerate(animation['frames']):
            expected, ms = native(number)
            assert ms == frame['ms']
            actual = compact._native(name, number)
            assert actual[1] == expected[1], (name, number, 'bounds')
            assert actual[0][3::4] == expected[0][3::4], (name, number, 'alpha')
            exact = name == 'standing' or number in (0, count - 1) or 'sequence' not in frame
            if exact:
                assert actual == expected, (name, number, 'lossless')
                exact_count += 1
            error = compare_display(
                compact.read(name, number, (560, 480)),
                reference(number, (560, 480)),
                exact,
                (name, number, 'default'),
            )
            if not exact:
                errors.append(error)
            if number % 97 == 0 or number == count - 1:
                for size in ((336, 288), (392, 336), (728, 624), (840, 720)):
                    compare_display(
                        compact.read(name, number, size),
                        reference(number, size),
                        exact,
                        (name, number, size),
                    )
                    other_sizes += 1
        for number in (count - 1, 0, count // 2, 3):
            compare_display(
                compact.read(name, number, (336, 288)),
                reference(number, (336, 288)),
                name == 'standing' or number in (0, count - 1),
                (name, number, 'seek'),
            )
    if errors:
        assert sum(errors) / len(errors) < 255**2 / 10**4.2, name
    report[name] = {
        'native_and_default_frames_compared': count,
        'exact_rgba_frames': exact_count,
        'motion_display_psnr_db': psnr(sum(errors) / len(errors)) if errors else None,
        'worst_display_psnr_db': psnr(max(errors, default=0)),
        'additional_sizes_compared': other_sizes,
        'random_seeks_compared': 4,
    }
    print(name, json.dumps(report[name]), flush=True)
assert compact.peak_raw_cache_bytes <= 16 * 1024**2
assert compact.loop_cache.peak_bytes <= 8 * 1024**2
result = {
    'animations': report,
    'all_alpha_offsets_and_timings_identical': True,
    'idle_and_all_endpoints_pixel_identical': True,
    'native_cache_peak_bytes': compact.peak_raw_cache_bytes,
    'standing_loop_cache_peak_bytes': compact.loop_cache.peak_bytes,
    'compact_pack_bytes': compact.path.stat().st_size,
}
(ROOT / 'work/compact-quality-validation.json').write_text(
    json.dumps(result, indent=2) + '\n', encoding='utf-8'
)
print('All native alpha, bounds, timings, idle pixels and endpoints match.', flush=True)
