"""Bake smooth, fixed-size Windows cursors from the original Citlali_Animated files."""

import io
import shutil
import struct
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from citlali_pet.ui.cursors import CURSOR_IDS, CURSOR_SIZE


def chunks(data):
    offset = 0
    while offset < len(data):
        tag, length = struct.unpack_from('<4sI', data, offset)
        start = offset + 8
        offset = start + length + (length % 2)
        if offset > len(data):
            raise ValueError('Truncated RIFF chunk')
        yield tag, data[start : start + length]


def chunk(tag, data):
    return struct.pack('<4sI', tag, len(data)) + data + bytes(len(data) % 2)


def cursor_frame(data):
    """Resample a single CUR image and its hotspot on the same coordinate grid."""
    if struct.unpack_from('<HHH', data) != (0, 2, 1):
        raise ValueError('Expected one CUR image per frame')
    x, y = struct.unpack_from('<HH', data, 10)
    size = CURSOR_SIZE
    with Image.open(io.BytesIO(data), formats=['CUR']) as image:
        if image.size != (256, 256) or image.mode != 'RGBA' or max(x, y) >= 256:
            raise ValueError('Expected a 256 px RGBA cursor with a valid hotspot')
        # Premultiplied alpha prevents fringes around hair and fine outlines.
        small = image.convert('RGBa').resize((size, size), Image.Resampling.LANCZOS)
    rgba = small.filter(ImageFilter.UnsharpMask(0.8, 35, 3)).convert('RGBA')
    pixels = rgba.tobytes('raw', 'BGRA', 0, -1)
    # A CUR bitmap is bottom-up and includes a DWORD-aligned 1-bit AND mask.
    mask = rgba.getchannel('A').point([255] + [0] * 255, '1')
    stride = ((size + 31) // 32) * 4
    header = struct.pack('<IiiHHIIiiII', 40, size, size * 2, 1, 32, 0, len(pixels), 0, 0, 0, 0)
    bitmap = header + pixels + mask.tobytes('raw', '1', stride, -1)
    hotspot = [min(size - 1, (v * size + 128) // 256) for v in (x, y)]
    directory = struct.pack('<HHHBBxxHHII', 0, 2, 1, size, size, *hotspot, len(bitmap), 22)
    return directory + bitmap


def convert(data):
    [(tag, body)] = chunks(data)
    if tag != b'RIFF' or body[:4] != b'ACON':
        raise ValueError('Expected an animated Windows cursor')
    parts = dict(chunks(body[4:]))
    # This theme uses native frame order, 24 frames at five ticks (1/60 s) each.
    header = struct.pack('<9I', 36, 24, 24, 0, 0, 0, 0, 5, 1)
    rates = struct.pack('<I', 5) * 24
    if parts[b'anih'] != header or parts[b'rate'] != rates or parts[b'LIST'][:4] != b'fram':
        raise ValueError('Unexpected cursor layout or timing')
    frames = list(chunks(parts[b'LIST'][4:]))
    if len(frames) != 24 or any(tag != b'icon' for tag, _ in frames):
        raise ValueError('Unexpected cursor frames')
    icons = b''.join(chunk(b'icon', cursor_frame(frame)) for _, frame in frames)
    return chunk(
        b'RIFF',
        b'ACON' + chunk(b'anih', header) + chunk(b'LIST', b'fram' + icons) + chunk(b'rate', rates),
    )


def build_cursors(root: Path, stage: Path):
    source = root / 'assets' / 'cursors'
    output = stage / 'cursors'
    output.mkdir(parents=True, exist_ok=True)
    paths = []
    for name in CURSOR_IDS:
        path = output / f'{name}.ani'
        path.write_bytes(convert((source / path.name).read_bytes()))
        paths.append(path)
    print(f'Prepared {len(paths)} animated cursors at {CURSOR_SIZE} px', flush=True)
    return paths


def build_cursor_guard(root: Path, stage: Path):
    """Build the small standalone waiter without bundling another Python runtime."""
    source = root / 'src/citlali_pet/ui/cursor_guard.c'
    output = stage / 'CitlaliCursorGuard.exe'
    if shutil.which('cl'):
        command = [
            'cl',
            '/nologo',
            '/O1',
            '/MT',
            str(source),
            'user32.lib',
            f'/Fe:{output}',
            '/link',
            '/SUBSYSTEM:WINDOWS',
        ]
    elif shutil.which('gcc'):
        command = [
            'gcc',
            '-Os',
            '-s',
            '-mwindows',
            '-Wl,--no-insert-timestamp',
            str(source),
            '-o',
            str(output),
        ]
    else:
        raise FileNotFoundError('Building the cursor guard requires x64 MSVC or MinGW-w64 GCC.')
    subprocess.run(command, cwd=stage, check=True)
    return output
