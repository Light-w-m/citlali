"""Verify downloaded source assets and prepare the local frame-pack build."""

import argparse
import json
from pathlib import Path

from checksums import digest

ROOT = Path(__file__).resolve().parent.parent


def prepare(check_only=False):
    assets = ROOT / 'assets'
    manifest = json.loads((assets / 'manifest.json').read_text(encoding='utf-8'))
    checksums = json.loads((assets / 'source-checksums.json').read_text(encoding='utf-8'))['files']
    names = [spec['file'] for spec in manifest['animations'].values()]
    for name in names:
        if Path(name).name != name:
            raise ValueError('Asset filenames must stay inside assets: ' + name)
        path = assets / name
        if not path.is_file():
            raise FileNotFoundError(
                f'Missing assets/{name}. Download CitlaliDesktopPet-source-assets.zip '
                'from GitHub Releases and extract it into the project root. See docs/PUBLISHING.md.'
            )
        expected = checksums[name]
        if path.stat().st_size != expected['bytes'] or digest(path) != expected['sha256']:
            raise ValueError('Source asset does not match its checksum: ' + name)
    for group in ('dragging', 'stomping', 'walking', 'cursors'):
        folder = assets / group
        if (folder / 'source.json').is_file():
            metadata = json.loads((folder / 'source.json').read_text(encoding='utf-8'))
            for name, expected in metadata['files'].items():
                path = folder / name
                if not path.is_file():
                    raise FileNotFoundError(
                        f'Missing assets/{group}/{name}. Extract the matching '
                        'CitlaliDesktopPet-source-assets.zip. See docs/PUBLISHING.md.'
                    )
                if path.stat().st_size != expected['bytes'] or digest(path) != expected['sha256']:
                    raise ValueError(group + ' asset does not match its checksum: ' + name)
    if not check_only:
        from build_compact_pack import build
        from build_cursor_assets import build_cursor_guard, build_cursors

        stage = build(ROOT)
        build_cursor_guard(ROOT, stage)
        build_cursors(ROOT, stage)
    print(
        'Verified source animations and cursors'
        + (' (check only)' if check_only else '; build assets prepared'),
        flush=True,
    )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check-only', action='store_true')
    args = parser.parse_args()
    try:
        prepare(args.check_only)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, str(error) + '\n')
