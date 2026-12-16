"""Exercise the real sequence encoder and decoder without downloaded assets."""

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw

from build_compact_pack import write_motion
from citlali_pet.animation.frame_stream import (
    SEQUENCE_CODEC,
    SEQUENCE_LENGTH,
    FrameArchive,
    FrameStream,
)


class CompactMotionTests(unittest.TestCase):
    def make_archive(self, count):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name)
        source = []
        for n in range(count):
            w, h = 35 + n % 5, 39 + n % 3
            x, y = n % 7, n % 4
            image = Image.new('RGBA', (w, h))
            draw = ImageDraw.Draw(image)
            draw.ellipse((0, 0, w - 1, h - 1), fill=(240, 145, 193, 255))
            draw.line((1, 1, w - 2, h - 1), fill=(173, 201, 232, 33 + n))
            source.append((16 + n % 2, image.tobytes(), (x, y, x + w, y + h)))
        with (path / 'pack.bin').open('wb') as f, ThreadPoolExecutor(max_workers=2) as pool:
            frames = write_motion(f, pool, iter(source))
            size = f.tell()
        index = {
            'version': 3,
            'codec': SEQUENCE_CODEC,
            'data': 'pack.bin',
            'data_bytes': size,
            'canvas': [48, 48],
            'display_canvas': [32, 32],
            'animations': {'motion': {'frames': frames}},
        }
        (path / 'index.json').write_text(json.dumps(index), encoding='utf-8')
        return FrameArchive(path / 'index.json'), source

    def test_moving_bounds_exact_alpha_and_random_access(self):
        count = 2 * SEQUENCE_LENGTH + 5
        archive, source = self.make_archive(count)
        frames = archive.animations['motion']['frames']
        self.assertEqual(len(frames), count)
        decoded = []
        for n, (ms, original, box) in enumerate(source):
            raw, actual_box = archive._native('motion', n)
            self.assertEqual(ms, frames[n]['ms'])
            self.assertEqual(actual_box, box)
            self.assertEqual(raw[3::4], original[3::4])
            if 'sequence' in frames[n]:
                self.assertLessEqual(len(archive.raw_cache), 3)
            if n in (0, count - 1):
                self.assertEqual(raw, original)
            decoded.append(raw)
        for n in [14, 13, 15, 16, 17, 31, 3, 1, 2, 0, 18, 34, 7]:
            self.assertEqual(archive._native('motion', n)[0], decoded[n])
            self.assertLessEqual(len(archive.raw_cache), 12)
            self.assertLessEqual(len(archive.sequences), 2)

    def test_long_motion_releases_idle_cache_only_after_prefetch(self):
        archive, _ = self.make_archive(14)
        archive.animations['reading'] = archive.animations['motion']
        archive.sources['reading'] = archive.path
        cache = archive.loop_cache
        cache.remember(1, {'pixels': b'a' * 40, 'offset': (0, 0), 'size': (5, 2)}, cache.epoch)
        archive._native('reading', 2)
        self.assertGreater(cache.bytes, 0)
        archive._native('reading', 8)
        self.assertEqual(cache.bytes, 0)
        reader = next(iter(archive.sequences.values()))[0]
        for i in range(3):
            archive._native('motion', i)
        self.assertIn(reader, [item[0] for item in archive.sequences.values()])
        self.assertLessEqual(len(archive.raw_cache), 6)
        archive._native('motion', 6)
        archive._native('motion', 7)
        archive._native('motion', 8)
        self.assertEqual({name for name, _ in archive.sequences}, {'motion'})

    def test_prefetched_reader_survives_raw_tile_eviction_until_turn(self):
        archive, _ = self.make_archive(18)
        archive.animations['other'] = archive.animations['motion']
        archive.sources['other'] = archive.path
        archive.formats['other'] = 3
        stream = FrameStream(archive)
        self.addCleanup(stream.close)
        size = (32, 32)
        warm = [('other', i, size) for i in range(6)]
        stream.get('other', 0, size, prime=True)
        stream.prefetch(warm)
        offset = archive.animations['other']['frames'][1]['native'][0]
        with archive.raw_lock:
            reader = archive.sequences['other', offset][0]
        for i in range(10):
            stream.get('motion', i, size)
        with archive.raw_lock:
            self.assertFalse(any(n == 'other' for n, _ in archive.raw_cache))
            self.assertIs(archive.sequences['other', offset][0], reader)
        self.assertTrue(all(stream.peek(*k) is not None for k in warm))
        self.assertLessEqual(stream.peak_cache_frames, 12)
        stream.prefetch()
        stream.get('motion', 16, size)
        with archive.raw_lock:
            self.assertNotIn(('other', offset), archive.sequences)

    def test_malformed_coordinates_rejected_before_cropping(self):
        archive, _ = self.make_archive(6)
        archive.animations['motion']['frames'][1]['native'][2] = -1
        with self.assertRaisesRegex(ValueError, 'Invalid sequence tile'):
            archive.read('motion', 1, (32, 32))

    def test_short_clips_and_partial_groups_retain_both_cuts(self):
        for count in (1, 2, 3, SEQUENCE_LENGTH + 2, SEQUENCE_LENGTH + 3):
            archive, source = self.make_archive(count)
            self.assertEqual(len(archive.animations['motion']['frames']), count)
            for n in (0, count - 1):
                self.assertEqual(archive._native('motion', n), source[n][1:])
