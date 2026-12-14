"""Verify the bundled Markdown and math renderers and native chat in the EXE."""

import json
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader

from checksums import digest
from verify_packaged_image_viewer import normalise
from verify_packaged_input_scroll import verify

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / 'work/sources/chat-markdown-20261202'


def main():
    exe = ROOT / 'work/dist/CitlaliDesktopPet.exe'
    reports = {}
    for name, directory in (
        ('latex', ROOT / 'work/sources/chat-latex-20261201'),
        ('markdown', OUTPUT),
    ):
        report = json.loads((directory / 'ui-validation.json').read_text(encoding='utf-8'))
        assert report['network_calls'] == 0 and not report['native_callback_errors']
        assert {sample['dpi'] for sample in report['scales']} == {96, 144}
        reports[name] = report
    archive = CArchiveReader(str(exe))
    python = archive.open_embedded_archive('PYZ.pyz')
    for name in ('chat_latex', 'chat_reply', 'chat_transcript', 'deepseek'):
        source = ROOT / 'src/citlali_pet/ui' / f'{name}.py'
        expected = compile(source.read_bytes(), str(source), 'exec', dont_inherit=True, optimize=0)
        actual = python.extract('citlali_pet.ui.' + name)
        assert normalise(actual) == normalise(expected), name
    for package in (
        'ziamath.zmath',
        'ziafont.font',
        'latex2mathml.converter',
        'resvg_py',
        'markdown_it.main',
        'markdown_it.rules_block.table',
        'mdurl',
    ):
        assert package in python.toc, package
    files = {path.replace('\\', '/'): path for path in archive.toc}
    for path in ('ziamath/fonts/STIXTwoMath-Regular.ttf', 'latex2mathml/unimathsymbols.txt'):
        assert archive.extract(files[path]), path
    assert any(path.startswith('resvg_py/') and path.endswith('.pyd') for path in files)
    verify(exe, OUTPUT / 'frozen-input-regression.json')
    result = {
        'executable_sha256': digest(exe),
        'tested_ui': reports,
        'embedded_renderer_and_data': True,
        'frozen_native_chat_and_input_scroll': True,
        'passed': True,
    }
    (OUTPUT / 'package-validation.json').write_text(
        json.dumps(result, indent=2) + '\n', encoding='utf-8'
    )
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
