import json
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, copy_metadata

sys.path.insert(0, SPECPATH)
from build_compact_pack import build
from build_cursor_assets import build_cursors
from prepare_voices import prepare as prepare_voices

root = Path(SPECPATH).parent
stage = build(root)
manifest = json.loads((stage / 'manifest.json').read_text(encoding='utf-8'))
pack = json.loads((stage / manifest['playback_pack']).read_text(encoding='utf-8'))
datas = [
    (str(stage / name), 'assets')
    for name in ['manifest.json', manifest['playback_pack'], pack['data']]
]
datas += [(str(root / 'assets/app.ico'), 'assets')]
datas += [(str(path), 'assets/cursors') for path in build_cursors(root, stage)]
datas += [
    (str(path), 'assets/expressions') for path in (root / 'assets' / 'expressions').glob('*.png')
]
for package in ('ziamath', 'ziafont', 'latex2mathml'):
    datas += collect_data_files(package)
for distribution in ('ziamath', 'ziafont', 'resvg-py', 'markdown-it-py', 'mdurl'):
    datas += copy_metadata(distribution)
datas += [(str(path), 'licenses') for path in (root / 'docs' / 'latex-licenses').glob('*.txt')]
for motion in ('dragging', 'stomping', 'walking'):
    folder = root / 'assets' / motion
    assert (folder / 'pet-frames.json').is_file(), f'Missing {motion} animation in source assets'
    datas.append((str(folder / 'source.json'), f'assets/{motion}'))
secret = root / 'assets' / 'easter-eggs'
assert (secret / 'shake-angry.png').is_file(), 'Missing hidden shake sticker'
datas += [
    (str(path), 'assets/easter-eggs')
    for path in secret.iterdir()
    if path.suffix in ('.png', '.json')
]
assert len(list((root / 'assets' / 'expressions').glob('*.png'))) == 9, (
    'Missing expression stickers'
)
voice_folder = prepare_voices(root)
if voice_folder:
    voice_catalog = json.loads((voice_folder / 'catalog.json').read_text(encoding='utf-8'))
    datas += [
        (str(voice_folder / name), 'assets/voices')
        for name in ['catalog.json'] + [record['file'] for record in voice_catalog['records']]
    ]
a = Analysis(
    [str(root / 'main.py')],
    pathex=[str(root / 'src')],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['numpy', 'tkinter', 'matplotlib', 'torch', 'PIL.AvifImagePlugin', 'PIL._avif'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='CitlaliDesktopPet',
    icon=str(root / 'assets/app.ico'),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
)
