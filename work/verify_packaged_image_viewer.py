"""Confirm the EXE embeds the tested image viewer and opens offline native chat."""

import hashlib
import json
import marshal
from pathlib import Path
from types import CodeType

from PyInstaller.archive.readers import CArchiveReader

from checksums import digest
from verify_packaged_input_scroll import verify

ROOT = Path(__file__).resolve().parent.parent


def normalise(code):
    return code.replace(
        co_filename='<source>',
        co_consts=tuple(
            normalise(value) if isinstance(value, CodeType) else value for value in code.co_consts
        ),
    )


def main():
    exe = ROOT / 'work/dist/CitlaliDesktopPet.exe'
    archive = CArchiveReader(str(exe))
    pyz = archive.open_embedded_archive('PYZ.pyz')
    modules = []
    for name in ('chat_images', 'chat_image_viewer', 'chat_transcript', 'chat_window'):
        module = 'citlali_pet.ui.' + name
        path = ROOT / 'src/citlali_pet/ui' / f'{name}.py'
        source = path.read_bytes()
        expected = compile(source, str(path), 'exec', dont_inherit=True, optimize=0)
        packaged = pyz.extract(module)
        assert marshal.dumps(normalise(packaged)) == marshal.dumps(normalise(expected)), module
        modules.append(
            {
                'module': module,
                'source_sha256': hashlib.sha256(source).hexdigest(),
                'tested_source_code_identical': True,
            }
        )
    fixture_report = json.loads(
        (ROOT / 'work/chat-image-viewer-validation.json').read_text(encoding='utf-8')
    )
    assert fixture_report['passed'] and fixture_report['network_calls'] == 0
    native_report = ROOT / 'work/sources/chat-image-viewer-20261112/frozen-input-regression.json'
    verify(exe.resolve(), native_report)
    result = {
        'executable_sha256': digest(exe),
        'embedded_modules': modules,
        'fixture_ui_validation': 'work/chat-image-viewer-validation.json',
        'native_chat_opens_and_long_draft_scrolls': True,
        'api_requests': 0,
        'passed': True,
    }
    (ROOT / 'work/chat-image-viewer-package-validation.json').write_text(
        json.dumps(result, indent=2) + '\n', encoding='utf-8'
    )
    print(json.dumps(result, indent=2), flush=True)


if __name__ == '__main__':
    main()
