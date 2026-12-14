"""Verify source conversion, embedded ICO and every Windows icon resource."""

import argparse
import ctypes as C
import hashlib
import io
import json
import struct
from ctypes import wintypes as W
from pathlib import Path

from PIL import Image
from PyInstaller.archive.readers import CArchiveReader

from checksums import digest

ROOT = Path(__file__).resolve().parent.parent
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--exe', type=Path, default=ROOT / 'work/dist/CitlaliDesktopPet.exe')
args = parser.parse_args()
exe = args.exe.resolve()
icon = (ROOT / 'assets/app.ico').read_bytes()
source = ROOT / 'assets/app-icon-source.jpg'
metadata = json.loads((ROOT / 'assets/app-icon.json').read_text(encoding='utf-8'))
assert metadata['source_sha256'] == digest(source)
assert metadata['sha256'] == hashlib.sha256(icon).hexdigest()
image = Image.open(source).convert('RGB')
decoded = Image.open(io.BytesIO(icon))
assert set(decoded.ico.sizes()) == {(n, n) for n in (16, 24, 32, 48, 64, 128, 256)}
for size in decoded.ico.sizes():
    frame = decoded.ico.getimage(size).convert('RGBA')
    assert frame.convert('RGB').tobytes() == image.resize(size, Image.Resampling.LANCZOS).tobytes()
    edge = size[0]
    alpha = frame.getchannel('A')
    corners = [(x, y) for x in (0, edge - 1) for y in (0, edge - 1)]
    assert all(alpha.getpixel(point) == 0 for point in corners), size
    sides = [(0, edge // 2), (edge - 1, edge // 2), (edge // 2, 0), (edge // 2, edge - 1)]
    assert all(alpha.getpixel(point) == 255 for point in sides), size
    histogram = alpha.histogram()
    assert sum(histogram[1:255]) > 0, size
    coverage = sum(value * count for value, count in enumerate(histogram)) / (255 * edge**2)
    assert 0.94 < coverage < 0.98, (size, coverage)
assert (
    Image.open(ROOT / 'work/app-icon-preview.png').convert('RGBA').tobytes()
    == decoded.ico.getimage((256, 256)).tobytes()
)
archive = CArchiveReader(str(exe))
names = {name.replace('\\', '/'): name for name in archive.toc}
assert archive.extract(names['assets/app.ico']) == icon
kernel = C.WinDLL('kernel32', use_last_error=True)
kernel.LoadLibraryExW.argtypes = [W.LPCWSTR, W.HANDLE, W.DWORD]
kernel.LoadLibraryExW.restype = W.HMODULE
kernel.FindResourceW.argtypes = [W.HMODULE, C.c_void_p, C.c_void_p]
kernel.FindResourceW.restype = W.HANDLE
kernel.SizeofResource.argtypes = [W.HMODULE, W.HANDLE]
kernel.SizeofResource.restype = W.DWORD
kernel.LoadResource.argtypes = [W.HMODULE, W.HANDLE]
kernel.LoadResource.restype = W.HANDLE
kernel.LockResource.argtypes = [W.HANDLE]
kernel.LockResource.restype = C.c_void_p
kernel.FreeLibrary.argtypes = [W.HMODULE]
module = kernel.LoadLibraryExW(str(exe), None, 0x2 | 0x20)
if not module:
    raise C.WinError(C.get_last_error())


def resource(kind, number):
    found = kernel.FindResourceW(module, C.c_void_p(number), C.c_void_p(kind))
    if not found:
        raise C.WinError(C.get_last_error())
    return C.string_at(
        kernel.LockResource(kernel.LoadResource(module, found)),
        kernel.SizeofResource(module, found),
    )


try:
    group = resource(14, 1)
    count = struct.unpack_from('<H', group, 4)[0]
    assert count == struct.unpack_from('<H', icon, 4)[0] == 7
    sizes = []
    for number in range(count):
        expected = struct.unpack_from('<BBBBHHII', icon, 6 + 16 * number)
        actual = struct.unpack_from('<BBBBHHIH', group, 6 + 14 * number)
        assert actual[:7] == expected[:7]
        assert resource(3, actual[-1]) == icon[expected[-1] : expected[-1] + expected[-2]]
        sizes.append(expected[0] or 256)
finally:
    kernel.FreeLibrary(module)
report = {
    'source_image_preserved': True,
    'all_resolutions_preserve_source_rgb': True,
    'transparent_rounded_corners_at_all_resolutions': True,
    'embedded_runtime_ico_matches': True,
    'windows_exe_resources_match': True,
    'sizes': sizes,
    'icon_sha256': hashlib.sha256(icon).hexdigest(),
}
(ROOT / 'work/app-icon-validation.json').write_text(
    json.dumps(report, indent=2) + '\n', encoding='utf-8'
)
print(json.dumps(report, indent=2))
