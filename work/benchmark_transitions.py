"""Compare the removed full-canvas dissolve with the single-pose transition."""

import json
import statistics
import sys
import time
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
from citlali_pet.animation.drag_motion import blend_frames
from citlali_pet.animation.frame_stream import FrameArchive


def old_dissolve(base, frame, size, weight):
    layers = []
    for item in (base, frame):
        layer = Image.new('RGBA', size)
        layer.paste(
            Image.frombytes('RGBA', item['size'], item['pixels'], 'raw', 'BGRA'), item['offset']
        )
        layers.append(layer)
    mixed = Image.blend(*layers, weight * weight * (3 - 2 * weight))
    box = mixed.getbbox()
    return mixed.crop(box).tobytes('raw', 'BGRA')


if __name__ == '__main__':
    archive = FrameArchive(ROOT / 'work/repaired-assets/pet-frames.json')
    size = (728, 624)
    base = archive.read('standing', 0, size)
    report = {}
    for name in ('dragging', 'stomping'):
        frame = archive.read(name, 12, size)
        samples = {}
        for label, operation in (('old_full_canvas', old_dissolve), ('single_pose', blend_frames)):
            timings = []
            for iteration in range(100):
                weight = 0.1 + (iteration % 80) / 100
                started = time.perf_counter()
                operation(base, frame, size, weight)
                timings.append((time.perf_counter() - started) * 1000)
            samples[label] = round(statistics.median(timings), 4)
        samples['median_reduction_percent'] = round(
            100 * (1 - samples['single_pose'] / samples['old_full_canvas']), 2
        )
        report[name] = samples
    (ROOT / 'work/motion-transition-validation.json').write_text(
        json.dumps(report, indent=2) + '\n'
    )
    print(json.dumps(report, indent=2))
