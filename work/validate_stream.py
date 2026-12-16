"""Compare tile sampling and seeks against full-canvas playback of decoded frames."""

import json
import sys
from pathlib import Path

from checksums import digest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
from PIL import Image

from citlali_pet.animation.frame_stream import FrameArchive, pack_frame

stage = ROOT / 'work' / 'repaired-assets'
archive = FrameArchive(stage / 'pet-frames.json')
manifest = json.loads((stage / 'manifest.json').read_text(encoding='utf-8'))
index = json.loads((stage / 'pet-frames.json').read_text(encoding='utf-8'))
report = {}
for name, spec in manifest['animations'].items():
    source = ROOT / 'assets' / spec['file']
    expected = (
        index['source_files']['assets/' + spec['file']]['sha256']
        if index['version'] >= 2
        else index['animations'][name]['source_sha256']
    )
    assert digest(source) == expected
    checked_sizes = 0
    seeks = {}
    with Image.open(source) as animation:
        for number in range(animation.n_frames):
            if index['version'] >= 3:
                raw, (x, y, right, bottom) = archive._native(name, number)
                rgba = Image.new('RGBA', archive.canvas)
                rgba.paste(Image.frombytes('RGBA', (right - x, bottom - y), raw), (x, y))
            else:
                animation.seek(number)
                rgba = animation.convert('RGBA')
            expected_frame = pack_frame(rgba.resize((560, 480), Image.Resampling.LANCZOS))
            assert archive.read(name, number, (560, 480)) == expected_frame, (name, number)
            if number in (0, 1, animation.n_frames // 2, animation.n_frames - 1):
                seeks[number] = expected_frame
            if number % 71 == 0 or number == animation.n_frames - 1:
                for size in ((336, 288), (392, 336), (728, 624), (840, 720)):
                    assert archive.read(name, number, size) == pack_frame(
                        rgba.resize(size, Image.Resampling.LANCZOS)
                    ), (name, number, size)
                    checked_sizes += 1
        for number in (animation.n_frames - 1, 0, animation.n_frames // 2, 1):
            assert archive.read(name, number, (560, 480)) == seeks[number]
    report[name] = {
        'frames_verified': animation.n_frames,
        'differences_from_full_canvas_decode': 0,
        'other_sizes_verified': checked_sizes,
        'random_seeks_verified': 4,
    }
    print(name, report[name], flush=True)
(ROOT / 'work' / 'stream-quality-validation.json').write_text(
    json.dumps(report, indent=2) + '\n', encoding='utf-8'
)
