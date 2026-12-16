"""Compare every baked badge and picker size with the full-resolution source."""

import hashlib
import json
import sys
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader

from build_stickers import SIZES

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
from citlali_pet.ui.expressions import EXPRESSIONS, HIDDEN_EXPRESSIONS, StickerLibrary

archive = CArchiveReader(str(ROOT / 'work' / 'dist' / 'Citlali.exe'))
names = {name.replace('\\', '/'): name for name in archive.toc}
report = {}
original = StickerLibrary(ROOT / 'assets/expressions', ROOT / 'assets/expressions')
stage = ROOT / 'work/repaired-assets'
baked = StickerLibrary(stage / 'expressions', stage / 'expressions')
for key in [*dict(EXPRESSIONS), *HIDDEN_EXPRESSIONS]:
    path = baked.path(key)
    embedded = archive.extract(names['assets/' + path.relative_to(stage).as_posix()])
    assert embedded == path.read_bytes(), 'Embedded expression differs: ' + key
    for size in SIZES:
        actual = baked.image(key, size)
        expected = original.image(key, size)
        assert actual.mode == expected.mode == 'RGBA' and actual.size == expected.size
        assert actual.tobytes() == expected.tobytes(), (key, size)
    report[key] = {
        'bytes': len(embedded),
        'sha256': hashlib.sha256(embedded).hexdigest(),
    }
(ROOT / 'work' / 'expression-package-validation.json').write_text(
    json.dumps({'pixel_identical_sizes': SIZES, 'stickers': report}, indent=2) + '\n'
)
print(f'Checked {len(report)} stickers at {len(SIZES)} sizes.', flush=True)
