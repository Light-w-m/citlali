"""Bake the exact badge and high-DPI picker images into one PNG per sticker."""

import json

from PIL import Image, ImageOps, PngImagePlugin

# Badge scale steps from 60% through 150%, plus the picker's supersampled icons.
SIZES = sorted({round(136 * (i / 10)) - 8 for i in range(6, 16)} | set(range(80, 321, 40)))


def bake(source, target):
    with Image.open(source) as image:
        rgba = image.convert('RGBA')
    tile = rgba.crop(rgba.getbbox())
    images = [ImageOps.contain(tile, (s, s), Image.Resampling.LANCZOS) for s in SIZES]
    sheet = Image.new('RGBA', (max(SIZES), sum(i.height for i in images)))
    boxes = {}
    y = 0
    for size, image in zip(SIZES, images, strict=True):
        sheet.paste(image, (0, y))
        boxes[size] = [0, y, image.width, y + image.height]
        y += image.height
    meta = PngImagePlugin.PngInfo()
    meta.add_text('sticker_tiles', json.dumps(boxes))
    target.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(target, pnginfo=meta)


def build_stickers(root, stage):
    paths = sorted((root / 'assets/expressions').glob('*.png'))
    assert len(paths) == 9, 'Missing expression stickers'
    paths.append(root / 'assets/easter-eggs/shake-angry.png')
    for source in paths:
        target = stage / source.parent.name / source.name
        bake(source, target)
        yield str(target), 'assets/' + source.parent.name
