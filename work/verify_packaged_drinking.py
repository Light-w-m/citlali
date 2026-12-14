"""Exercise a complete drink and the real queued return to idle in the EXE."""

import json
import statistics
import subprocess
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parent.parent
exe = ROOT / 'work/dist/CitlaliDesktopPet.exe'
archive = CArchiveReader(str(exe))
names = {name.replace('\\', '/'): name for name in archive.toc}
pack = json.loads(archive.extract(names['assets/pet-frames.json']))
manifest = json.loads((ROOT / 'assets/manifest.json').read_text(encoding='utf-8'))
expected_manifest = {**manifest, 'version': 7, 'runtime_codec': pack['codec']}
assert json.loads(archive.extract(names['assets/manifest.json'])) == expected_manifest
expected = json.loads((ROOT / 'assets/source-checksums.json').read_text())['files'][
    'drinking-obs.webp'
]
assert pack['source_files']['assets/drinking-obs.webp'] == expected
assert len(pack['animations']['drinking']['frames']) == 945
duration = manifest['animations']['drinking']['duration_ms'] / 1000
samples = []
for scale in (1, 1.3):
    qa_path = exe.parent / 'work/drinking-playback-qa.json'
    qa_path.unlink(missing_ok=True)
    subprocess.run(
        [
            str(exe),
            '--qa-passive',
            '--qa-seconds',
            '20.5',
            '--qa-drinking',
            '--qa-scale',
            str(scale),
        ],
        cwd=exe.parent,
        check=True,
        timeout=45,
    )
    raw = json.loads(qa_path.read_text())
    draws = raw['draws']
    positions = [i for i, row in enumerate(draws) if row[0] == 'drinking']
    assert positions and positions[0] > 0 and positions[-1] + 1 < len(draws)
    drinks = [draws[i] for i in positions]
    assert all(a[1] <= b[1] for a, b in zip(drinks, drinks[1:])), (
        'Drink looped before the queued return'
    )
    elapsed = drinks[-1][2] - drinks[0][2]
    fps = (len(drinks) - 1) / elapsed
    gaps = [(b[2] - a[2]) * 1000 for a, b in zip(drinks, drinks[1:])]
    p95 = statistics.quantiles(gaps, n=20)[18]
    assert duration - 0.12 < elapsed < duration + 0.1
    assert fps > 58.5 and p95 < 27 and max(gaps) < 75, (scale, fps, p95, max(gaps))
    indices = {row[1] for row in drinks}
    assert len(indices) >= 945 * 0.95
    assert len(indices & set(range(12))) >= 10 and len(indices & set(range(933, 945))) >= 10
    entry_gap = (draws[positions[0]][2] - draws[positions[0] - 1][2]) * 1000
    exit_gap = (draws[positions[-1] + 1][2] - draws[positions[-1]][2]) * 1000
    assert draws[positions[0] - 1][0] == draws[positions[-1] + 1][0] == 'standing'
    assert max(entry_gap, exit_gap) < 75, (scale, entry_gap, exit_gap)
    assert raw['peak_cache_frames'] <= 12 and raw['peak_cache_bytes'] <= 24 * 1024**2
    assert (
        raw['native_cache_peak_bytes'] <= 16 * 1024**2
        and raw['loop_cache_peak_bytes'] <= 8 * 1024**2
    )
    samples.append(
        {
            'scale': scale,
            'rendered_frames': len(indices),
            'rendered_fps': fps,
            'visible_seconds': elapsed,
            'p95_frame_ms': p95,
            'max_frame_ms': max(gaps),
            'entry_gap_ms': entry_gap,
            'exit_gap_ms': exit_gap,
            'opening_frames_drawn': len(indices & set(range(12))),
            'outro_frames_drawn': len(indices & set(range(933, 945))),
            'first_returned_idle_frame': draws[positions[-1] + 1][1],
            'cache_peak_bytes': raw['peak_cache_bytes'],
        }
    )
report = {
    'embedded_repaired_drink_matches': True,
    'complete_drink_and_queued_idle_return': True,
    'bottom_asset_validation': 'work/drinking-bottom-validation.json',
    'samples': samples,
}
(ROOT / 'work/drinking-package-validation.json').write_text(
    json.dumps(report, indent=2) + '\n', encoding='utf-8'
)
print(json.dumps(report, indent=2), flush=True)
