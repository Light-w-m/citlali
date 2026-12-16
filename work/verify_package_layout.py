"""Verify namespaced frozen modules, wheel metadata and the tested media pack."""

import hashlib
import json
import zipfile
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parent.parent
exe = ROOT / 'work/dist/Citlali.exe'
archive = CArchiveReader(str(exe))
pyz = archive.open_embedded_archive(
    next(name for name, item in archive.toc.items() if item[-1] == 'z')
)
expected = {
    p.relative_to(ROOT / 'src').with_suffix('').as_posix().replace('/', '.')
    for p in (ROOT / 'src/citlali_pet').rglob('*.py')
    if p.name not in ('__init__.py', '__main__.py')
}
assert expected <= set(pyz.toc), expected - set(pyz.toc)
report_path = ROOT / 'work/project-layout-validation.json'
old = {'desktop_pet', *(name.rsplit('.', 1)[-1] for name in expected)}
assert not old & set(pyz.toc), 'Legacy flat modules remain in the executable'
assert 'main' in archive.toc and 'desktop_pet' not in archive.toc
names = {n.replace('\\', '/'): n for n in archive.toc}
pack = json.loads(archive.extract(names['assets/pet-frames.json']))
stage = ROOT / 'work/repaired-assets'
guard = 'CitlaliCursorGuard.exe'
assert archive.extract(names['assets/' + guard]) == (stage / guard).read_bytes()
assert pack == json.loads((stage / 'pet-frames.json').read_text(encoding='utf-8'))
with (stage / pack['data']).open('rb') as source:
    animation_hash = hashlib.file_digest(source, 'sha256').hexdigest()
assert (
    hashlib.sha256(archive.extract(names['assets/' + pack['data']])).hexdigest() == animation_hash
)
wheel = max((ROOT / 'work/sources/package-wheel').glob('*.whl'), key=lambda p: p.stat().st_mtime)
with zipfile.ZipFile(wheel) as package:
    for name in expected:
        assert name.replace('.', '/') + '.py' in package.namelist()
    entries = package.read(
        next(p for p in package.namelist() if p.endswith('.dist-info/entry_points.txt'))
    ).decode()
    assert 'citlali-pet = citlali_pet.app:main' in entries
reports = [
    'drinking-package-validation.json',
    'reading-package-validation.json',
    'exe-dragging-validation.json',
    'walking-package-validation.json',
    'stomp-package-validation.json',
    'standing-package-validation.json',
    'automatic-rotation-validation.json',
    'voice-package-validation.json',
]
assert all((ROOT / 'work' / p).stat().st_mtime >= exe.stat().st_mtime for p in reports)
# Rebuild the report from this EXE. A previous run's install path, PID,
# animation counts and binary checksums say nothing about this build.
with exe.open('rb') as source:
    executable_hash = hashlib.file_digest(source, 'sha256').hexdigest()
report = dict(
    executable=exe.name,
    executable_bytes=exe.stat().st_size,
    executable_sha256=executable_hash,
    animation_data_sha256=animation_hash,
    codec=pack['codec'],
    total_animation_frames=sum(len(a['frames']) for a in pack['animations'].values()),
    embedded_pack_matches_build=True,
    frozen_namespaced_modules=sorted(expected),
    legacy_flat_modules_absent=True,
    wheel_and_gui_entrypoint_verified=True,
    frozen_behavior_reports=reports,
)
report_path.write_text(json.dumps(report, indent=2) + '\n')
print(
    'Verified',
    len(expected),
    'namespaced frozen modules, Python wheel and byte-identical embedded pack.',
)
