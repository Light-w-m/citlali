"""Check the repaired embedded idle and several real cold/warm loop cycles."""

import hashlib
import io
import json
import statistics
import subprocess
from pathlib import Path

from PIL import Image
from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parent.parent
exe = ROOT / 'work/dist/Citlali.exe'
archive = CArchiveReader(str(exe))
names = {n.replace('\\', '/'): n for n in archive.toc}
pack = json.loads(archive.extract(names['assets/pet-frames.json']))
manifest = json.loads((ROOT / 'assets/manifest.json').read_text(encoding='utf-8'))
# The compact builder promotes the source manifest to its runtime format.
expected_manifest = {**manifest, 'version': 7, 'runtime_codec': pack['codec']}
assert json.loads(archive.extract(names['assets/manifest.json'])) == expected_manifest
checksums = json.loads((ROOT / 'assets/source-checksums.json').read_text())['files']
for name, expected in checksums.items():
    assert pack['source_files']['assets/' + name] == expected
assert len(pack['animations']['standing']['frames']) == 153
# Every cut back to idle is a standalone lossless tile. Verify the pixels
# in the frozen EXE, including the repaired ribbon, on the full canvas.
payload = archive.extract(names['assets/' + pack['data']])
shared_hash = manifest['cyan_detail_repair']['shared_frame_sha256']
for action in ('standing', 'reading', 'drinking', 'stomping'):
    frames = pack['animations'][action]['frames']
    for number in (-1,) if action == 'stomping' else (0, -1):
        offset, size, x, y, right, bottom = frames[number]['native']
        with Image.open(io.BytesIO(payload[offset : offset + size])) as tile:
            assert tile.size == (right - x, bottom - y)
            pose = Image.new('RGBA', tuple(pack['canvas']))
            pose.paste(tile.convert('RGBA'), (x, y))
            assert hashlib.sha256(pose.tobytes()).hexdigest() == shared_hash, (action, number)
del payload
samples = []
for scale in (1, 1.3):
    subprocess.run(
        [str(exe), '--qa-passive', '--qa-seconds', '13', '--qa-standing', '--qa-scale', str(scale)],
        cwd=exe.parent,
        check=True,
        timeout=45,
    )
    raw = json.loads((exe.parent / 'work/standing-playback-qa.json').read_text())
    draws = raw['draws']
    assert {r[0] for r in draws} == {'standing'}
    gaps = [(b[2] - a[2]) * 1000 for a, b in zip(draws, draws[1:])]
    loops = [(b[2] - a[2]) * 1000 for a, b in zip(draws, draws[1:]) if b[1] < a[1]]
    active = [r for r in draws if r[2] - draws[0][2] < 2.9]
    idle = [r for r in draws if r[2] - draws[0][2] >= 3.1]
    active_fps = (len(active) - 1) / (active[-1][2] - active[0][2])
    idle_fps = (len(idle) - 1) / (idle[-1][2] - idle[0][2])
    p95 = statistics.quantiles(gaps, n=20)[18]
    assert 58.5 < active_fps < 61 and 29 < idle_fps < 31, (scale, active_fps, idle_fps)
    assert all((b[1] - a[1]) % 152 == 1 for a, b in zip(active, active[1:]))
    assert all((b[1] - a[1]) % 152 == 2 for a, b in zip(idle, idle[1:]))
    assert p95 < 42, (scale, p95)
    assert len(loops) >= 4 and max(loops) < 45, (scale, loops)
    assert max(gaps) < 75, (scale, max(gaps))
    assert raw['peak_cache_frames'] <= 12 and raw['peak_cache_bytes'] <= 24 * 1024**2
    assert (
        raw['native_cache_peak_bytes'] <= 16 * 1024**2
        and raw['loop_cache_peak_bytes'] <= 8 * 1024**2
    )
    samples.append(
        {
            'scale': scale,
            'active_fps': active_fps,
            'idle_fps': idle_fps,
            'p95_frame_ms': p95,
            'max_frame_ms': max(gaps),
            'loop_boundary_gaps_ms': loops,
            'cache_peak_bytes': raw['peak_cache_bytes'],
            'loop_cache_peak_bytes': raw['loop_cache_peak_bytes'],
        }
    )
report = {
    'embedded_repaired_assets_match': True,
    'costume_colour_validation': 'standing-ribbon-validation.json',
    'background_cleanup_validation': 'standing-blue-validation.json',
    'shared_endpoint_rgba_sha256': shared_hash,
    'all_cold_and_warm_loops_smooth': True,
    'samples': samples,
}
(ROOT / 'work/standing-package-validation.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps(report, indent=2), flush=True)
