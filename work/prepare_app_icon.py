"""Create a rounded Windows icon from the original artwork."""

import json
from pathlib import Path

from PIL import Image, ImageDraw

from checksums import digest

ROOT = Path(__file__).resolve().parent.parent
source = ROOT / 'assets/app-icon-source.jpg'
sizes = [16, 24, 32, 48, 64, 128, 256]
image = Image.open(source).convert('RGBA')
assert image.width == image.height
corner_radius_ratio = 0.22

# Apply the mask at each output size so even the smallest icon has smooth
# corners, while the RGB pixels are exactly the original resized artwork.
supersample = 8
mask_edge = 256 * supersample
mask = Image.new('L', (mask_edge, mask_edge))
ImageDraw.Draw(mask).rounded_rectangle(
    (0, 0, mask_edge - 1, mask_edge - 1), radius=round(mask_edge * corner_radius_ratio), fill=255
)
frames = []
for edge in sizes:
    size = (edge, edge)
    frame = image.resize(size, Image.Resampling.LANCZOS)
    frame.putalpha(mask.resize(size, Image.Resampling.BOX))
    frames.append(frame)

destination = ROOT / 'assets/app.ico'
frames[-1].save(destination, sizes=[frame.size for frame in frames], append_images=frames[:-1])
frames[-1].save(ROOT / 'work/app-icon-preview.png')
metadata = {
    'source': 'app-icon-source.jpg',
    'source_sha256': digest(source),
    'conversion': 'Lanczos resizing with antialiased transparent corners',
    'corner_radius_ratio': corner_radius_ratio,
    'icon': 'app.ico',
    'sizes': sizes,
    'sha256': digest(destination),
}
(ROOT / 'assets/app-icon.json').write_text(json.dumps(metadata, indent=2) + '\n', encoding='utf-8')
print(json.dumps(metadata, indent=2))
