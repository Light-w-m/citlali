"""Validate every embedded voice against the selection used for this build."""

import hashlib
import json
import sys
import tempfile
from array import array
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'src'))
from citlali_pet.audio.voice_library import runtime_folder
from citlali_pet.audio.voice_output import read_voice

folder = runtime_folder(ROOT)
catalog = json.loads((folder / 'catalog.json').read_text(encoding='utf-8'))
archive = CArchiveReader(str(ROOT / 'work' / 'dist' / 'Citlali.exe'))
names = {name.replace('\\', '/'): name for name in archive.toc}
embedded = json.loads(archive.extract(names['assets/voices/catalog.json']))
max_error = 0
with tempfile.TemporaryDirectory() as temporary:
    for record, source in zip(embedded['records'], catalog['records'], strict=True):
        for key in source.keys() - {'file', 'bytes', 'sha256'}:
            assert record[key] == source[key], (record['id'], key)
        payload = archive.extract(names['assets/voices/' + record['file']])
        assert len(payload) == record['bytes']
        assert hashlib.sha256(payload).hexdigest() == record['sha256']
        path = Path(temporary) / Path(record['file']).name
        path.write_bytes(payload)
        if path.suffix == '.ogg':
            assert record['sha256'] == source['source_sha256']
        channels, rate, pcm = read_voice(path)
        original_channels, original_rate, reference = read_voice(folder / source['file'])
        assert channels == original_channels == record['channels']
        assert rate == original_rate == record['sample_rate']
        assert len(pcm) == len(reference)
        # Native Vorbis decoders can round the last bit of a 16-bit sample differently.
        error = max(abs(a - b) for a, b in zip(array('h', pcm), array('h', reference), strict=True))
        assert error <= 1, (record['id'], error)
        max_error = max(max_error, error)
report = {
    'embedded_voices': len(catalog['records']),
    'selection_matches': True,
    'hashes_and_sample_counts_verified': True,
    'max_difference_in_16_bit_samples': max_error,
}
(ROOT / 'work' / 'voice-package-validation.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps(report, indent=2), flush=True)
