"""Bounded, asynchronous playback of native-size transparent animation packs."""

from __future__ import annotations

import io
import json
import math
import threading
import zlib
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

# Register the idle codec without loading the motion decoder at startup.
from PIL import (
    Image,
    ImageChops,
    WebPImagePlugin,  # noqa: F401
)

SEQUENCE_CODEC = 'webp-avif-444-lossless-alpha'
SEQUENCE_LENGTH = 16


class _ObsoleteFrame(Exception):
    """A background decode no longer belongs to the requested lookahead."""


_decode_state = threading.local()


def _check_required():
    # The worker scopes this callback to one read. Standalone archive/asset
    # callers retain the ordinary synchronous behavior without a callback.
    required = getattr(_decode_state, 'required', None)
    if required is not None and not required():
        raise _ObsoleteFrame()


def pack_frame(rgba):
    _check_required()
    bbox = rgba.getbbox()
    if bbox is None:
        raise ValueError('Empty animation frame')
    tile = rgba.crop(bbox)
    r, g, b, a = tile.split()
    pixels = Image.merge(
        'RGBA', (ImageChops.multiply(r, a), ImageChops.multiply(g, a), ImageChops.multiply(b, a), a)
    ).tobytes('raw', 'BGRA')
    return {'pixels': pixels, 'offset': bbox[:2], 'size': tile.size}


def resize_native(pixels, box, canvas, size):
    """Resize only the visible tile, retaining the full canvas sampling phase.

    Align output bounds to the rational scale grid so Pillow receives integer
    source coordinates and exactly the same Lanczos coefficients. Zero padding
    preserves edge taps; native-size playback needs no resampling at all.
    """
    _check_required()
    x, y, right, bottom = box
    tile = (
        pixels
        if isinstance(pixels, Image.Image)
        else Image.frombuffer('RGBA', (right - x, bottom - y), pixels, 'raw', 'RGBA', 0, 1)
    )
    if size == canvas:
        result = pack_frame(tile)
        result['offset'] = (x + result['offset'][0], y + result['offset'][1])
        return result
    sx, sy = canvas[0] / size[0], canvas[1] / size[1]
    dx, dy = (size[i] // math.gcd(canvas[i], size[i]) for i in (0, 1))
    left = max(0, math.floor((x / sx - 3) / dx) * dx)
    top = max(0, math.floor((y / sy - 3) / dy) * dy)
    end_x = min(size[0], math.ceil((right / sx + 3) / dx) * dx)
    end_y = min(size[1], math.ceil((bottom / sy + 3) / dy) * dy)
    pad = math.ceil(3 * max(sx, sy) + max(dx * sx, dy * sy)) + 4
    source = (
        max(0, x - pad),
        max(0, y - pad),
        min(canvas[0], right + pad),
        min(canvas[1], bottom + pad),
    )
    padded = Image.new('RGBA', (source[2] - source[0], source[3] - source[1]))
    padded.paste(tile, (x - source[0], y - source[1]))
    crop = (
        round(left * sx) - source[0],
        round(top * sy) - source[1],
        round(end_x * sx) - source[0],
        round(end_y * sy) - source[1],
    )
    resized = padded.resize((end_x - left, end_y - top), Image.Resampling.LANCZOS, box=crop)
    _check_required()
    result = pack_frame(resized)
    result['offset'] = (left + result['offset'][0], top + result['offset'][1])
    return result


class PreparedLoopCache:
    """A capped, lossless cache for already resized standing frames only."""

    def __init__(self, limit=8 * 1024 * 1024):
        self.limit = limit
        self.lock = threading.Lock()
        self.frames = {}
        self.bytes = self.peak_bytes = self.epoch = 0
        self.full = False

    def lookup(self, key):
        with self.lock:
            cached = self.frames.get(key)
            epoch = self.epoch
            writable = not self.full
        if cached is not None:
            payload, offset, size = cached
            return (
                {'pixels': zlib.decompress(payload), 'offset': offset, 'size': size},
                epoch,
                False,
            )
        return None, epoch, writable

    def remember(self, key, frame, epoch):
        _check_required()
        payload = zlib.compress(frame['pixels'], 1)
        _check_required()
        with self.lock:
            if epoch != self.epoch or self.full or key in self.frames:
                return
            if self.bytes + len(payload) > self.limit:
                self.full = True
                return
            self.frames[key] = (payload, frame['offset'], frame['size'])
            self.bytes += len(payload)
            self.peak_bytes = max(self.peak_bytes, self.bytes)

    def clear(self):
        with self.lock:
            self.frames.clear()
            self.bytes = 0
            self.epoch += 1
            self.full = False


class FrameArchive:
    def __init__(self, path):
        path = Path(path)
        data = json.loads(path.read_text(encoding='utf-8'))
        if data['version'] not in (1, 2, 3):
            raise ValueError('Unsupported frame archive')
        codecs = {2: 'webp-lossless-native-delta', 3: SEQUENCE_CODEC}
        if data['version'] in codecs and data.get('codec') != codecs[data['version']]:
            raise ValueError('Unsupported compact frame codec')
        self.path = path.parent / data['data']
        if self.path.stat().st_size != data['data_bytes']:
            raise ValueError('Incomplete frame archive')
        self.canvas = tuple(data['canvas'])
        self.display_canvas = tuple(data['display_canvas'])
        self.animations = {}
        self.sources = {}
        self.formats = {}
        self.sequences = OrderedDict()
        self.raw_cache = OrderedDict()
        self.raw_cache_bytes = self.peak_raw_cache_bytes = 0
        self.raw_lock = threading.RLock()
        self.loop_cache = PreparedLoopCache()
        for name, spec in data['animations'].items():
            endpoints = []
            duration = 0.0
            for frame in spec['frames']:
                duration += max(1, frame['ms']) / 1000
                endpoints.append(duration)
            self.animations[name] = {
                'frames': spec['frames'],
                'endpoints': endpoints,
                'duration': duration,
            }
            self.sources[name] = self.path
            self.formats[name] = data['version']

    def include(self, path):
        other = FrameArchive(path)
        if (other.canvas, other.display_canvas) != (self.canvas, self.display_canvas):
            raise ValueError('Animation canvas sizes must match')
        if self.animations.keys() & other.animations.keys():
            raise ValueError('Duplicate animation in optional archive')
        self.animations.update(other.animations)
        self.sources.update(other.sources)
        self.formats.update(other.formats)

    def _remember(self, key, tile, box, limit=12):
        result = tile, box
        self.raw_cache[key] = result
        self.raw_cache_bytes += tile.width * tile.height * 4
        while len(self.raw_cache) > limit or self.raw_cache_bytes > 16 * 1024 * 1024:
            _, (old, _) = self.raw_cache.popitem(last=False)
            self.raw_cache_bytes -= old.width * old.height * 4
        # A prefetched clip may outlive its raw tiles. Keep its reader at
        # the next frame until the transition ends or is cancelled.
        if self.sequences:
            active = getattr(_decode_state, 'active', ())
            for reader in tuple(self.sequences):
                if reader[0] not in active and not any(n == reader[0] for n, _ in self.raw_cache):
                    del self.sequences[reader]
        self.peak_raw_cache_bytes = max(self.peak_raw_cache_bytes, self.raw_cache_bytes)
        return result

    def _sequence(self, name, number, frame):
        offset, length = frame['native'][:2]
        index, left, top = frame['sequence']
        key = name, offset
        if key not in self.sequences:
            # Use the same decoder as Pillow's AVIF plugin. Its contiguous
            # RGBA buffer can be viewed directly without another full-frame copy.
            from PIL import _avif

            # Two active readers cover the current motion and transition prefetch.
            if len(self.sequences) >= 2:
                self.sequences.popitem(last=False)
            with self.sources[name].open('rb') as source:
                source.seek(offset)
                reader = _avif.AvifDecoder(source.read(length), 'auto', 1)
            self.sequences[key] = reader, 0
        self.sequences.move_to_end(key)
        reader, cursor = self.sequences[key]
        (width, height), count, mode, *_ = reader.get_info()
        if mode != 'RGBA' or not 0 <= index < count <= SEQUENCE_LENGTH or index > number:
            raise ValueError('Invalid animation sequence')
        # Three workers can acquire raw_lock out of order. Save intermediate
        # tiles so a slightly late worker never has to rewind the whole clip.
        start = max(index - 2, cursor) if cursor <= index else index
        for i in range(start, index + 1):
            _check_required()
            n = number - index + i
            record = self.animations[name]['frames'][n]
            x, y, right, bottom = record['native'][2:]
            if (
                record.get('sequence') != [i, left, top]
                or record['native'][:2] != [offset, length]
                or not left <= x < right <= left + width
                or not top <= y < bottom <= top + height
            ):
                raise ValueError('Invalid sequence tile')
            data = reader.get_frame(i)[0]
            self.sequences[key] = reader, i + 1
            if (name, n) not in self.raw_cache:
                image = Image.frombuffer('RGBA', (width, height), data, 'raw', 'RGBA', 0, 1)
                tile = image.crop((x - left, y - top, right - left, bottom - top))
                # Keep the three workers' tiles. During transition prefetch the
                # next three poses must not evict the outgoing decoder mid-clip.
                limit = 6 if n < 3 else 3
                self._remember((name, n), tile, (x, y, right, bottom), limit=limit)
        if index + 1 == count:
            del self.sequences[key]
        return self.raw_cache[name, number]

    def _native(self, name, number):
        image, box = self._tile(name, number)
        return image.tobytes(), box

    def _tile(self, name, number):
        # A short dependency chain shares its native bytes between neighboring
        # reads. Keep this cache bounded, including when resizing or warming a
        # different animation. Resizing runs outside the decoder lock.
        _check_required()
        key = name, number
        with self.raw_lock:
            # Other pool threads can have waited here for an old animation or
            # size. Do not let them perform more obsolete serialized decodes.
            _check_required()
            if key in self.raw_cache:
                self.raw_cache.move_to_end(key)
                return self.raw_cache[key]
            frame = self.animations[name]['frames'][number]
            if 'sequence' in frame:
                # Drop the idle loop only once a long action is underway, never
                # on a speculative prefetch or a short drag/stomp interruption.
                if name in ('drinking', 'reading') and number >= 8 and self.loop_cache.bytes:
                    self.loop_cache.clear()
                return self._sequence(name, number, frame)
            offset, length, x, y, right, bottom = frame['native']
            with self.sources[name].open('rb') as source:
                source.seek(offset)
                encoded = source.read(length)
            _check_required()
            with Image.open(io.BytesIO(encoded)) as source:
                tile = source.convert('RGBA')
            _check_required()
            if tile.size != (right - x, bottom - y):
                raise ValueError('Invalid compact frame dimensions')
            base = frame.get('base')
            if base is not None:
                if (
                    not 0 <= base < number
                    or base != number - 1
                    or frame.get('depth', 0) not in range(1, 8)
                    or frame['depth'] != self.animations[name]['frames'][base].get('depth', 0) + 1
                ):
                    raise ValueError('Invalid compact frame dependency')
                previous, box = self._tile(name, base)
                aligned = Image.new('RGBA', tile.size)
                aligned.paste(previous, (box[0] - x, box[1] - y))
                tile = ImageChops.add_modulo(tile, aligned)
            return self._remember(key, tile, (x, y, right, bottom))

    def read(self, name, number, size):
        _check_required()
        # Reserve the 8 MiB loop cache for the poses shown during quiet
        # standing. At normal scale all 76 fit, including the loop seam.
        if name != 'standing' or number % 2:
            return self._read_frame(name, number, size)
        key = number, size
        cached, epoch, writable = self.loop_cache.lookup(key)
        if cached is not None:
            _check_required()
            return cached
        frame = self._read_frame(name, number, size)
        if writable:
            self.loop_cache.remember(key, frame, epoch)
        return frame

    def _read_frame(self, name, number, size):
        _check_required()
        if self.formats[name] >= 2:
            pixels, box = self._tile(name, number)
            return resize_native(pixels, box, self.canvas, size)
        display = size == self.display_canvas
        record = self.animations[name]['frames'][number]['display' if display else 'native']
        offset, length, x, y, right, bottom = record
        with self.sources[name].open('rb') as source:
            source.seek(offset)
            data = source.read(length)
        _check_required()
        pixels = zlib.decompress(data)
        _check_required()
        width, height = right - x, bottom - y
        if len(pixels) != width * height * 4:
            raise ValueError('Invalid frame record')
        if display:
            return {'pixels': pixels, 'offset': (x, y), 'size': (width, height)}
        return resize_native(pixels, (x, y, right, bottom), self.canvas, size)


class FrameStream:
    """Eight frames of lookahead; at most 12 frames / 24 MiB cached."""

    def __init__(self, archive, timeline=None):
        self.archive = archive
        self.frame_counts = {
            k: len(a['frames']) for k, a in (timeline or archive.animations).items()
        }
        self.cache = OrderedDict()
        self.cache_bytes = 0
        self.peak_cache_bytes = 0
        self.peak_cache_frames = 0
        self.condition = threading.Condition()
        self.plan = None
        self.step = 1
        self.warm = ()
        self.generation = 0
        self.stopped = False
        self.error = None
        self.worker = threading.Thread(target=self._work, name='PetFrameReader', daemon=True)
        self.worker.start()

    def _key(self, name, number, size):
        if not 0 <= number < self.frame_counts[name]:
            raise IndexError(f'Animation frame out of range: {name} {number}')
        return name, number, size

    def try_get(self, name, number, size, *, step=1):
        """Prioritize the requested frame. The UI retries misses on its next wake."""
        key = self._key(name, number, size)
        with self.condition:
            if self.error:
                raise RuntimeError('Animation reader failed') from self.error
            if self.stopped:
                raise RuntimeError('Animation reader closed')
            if self.plan != key or self.step != step:
                self.plan = key
                self.step = step
                self.condition.notify_all()
            frame = self.cache.get(key)
            if frame is not None:
                self.cache.move_to_end(key)
            return frame

    def request(self, name, number, size, *, step=1):
        """Select the playback plan without blocking the window thread."""
        key = self._key(name, number, size)
        with self.condition:
            self.plan = key
            self.step = step
            self.condition.notify_all()

    def prefetch(self, keys=()):
        """Share the 12 slots between incoming and outgoing frames."""
        keys = tuple(dict.fromkeys(self._key(*key) for key in keys))
        if len(keys) > 8:
            raise ValueError('Keep four slots available for the active animation')
        with self.condition:
            if keys != self.warm:
                self.warm = keys
                self.condition.notify_all()

    def peek(self, name, number, size):
        """Return a prepared frame, or None; never switch plans or wait for I/O."""
        key = self._key(name, number, size)
        with self.condition:
            if self.error:
                raise RuntimeError('Animation reader failed') from self.error
            frame = self.cache.get(key)
            if frame is not None:
                self.cache.move_to_end(key)
            return frame

    def get(self, name, number, size, *, prime=False):
        key = self._key(name, number, size)
        # Before showing the window, let the decoder get a short head start.
        # Keep a single plan so the workers never abandon the opening pose.
        count = min(4, self.frame_counts[name] - number) if prime else 1
        required = [(name, number + i, size) for i in range(count)]
        with self.condition:
            self.plan = key
            self.step = 1
            self.condition.notify_all()
            while any(frame not in self.cache for frame in required):
                if self.error:
                    raise RuntimeError('Animation reader failed') from self.error
                if self.stopped:
                    raise RuntimeError('Animation reader closed')
                self.condition.wait()
            self.cache.move_to_end(key)
            return self.cache[key]

    def clear(self):
        with self.condition:
            self.plan = None
            self.warm = ()
            self.generation += 1
            self.cache.clear()
            self.cache_bytes = 0
            loop_cache = getattr(self.archive, 'loop_cache', None)
            if loop_cache is not None:
                loop_cache.clear()
            self.condition.notify_all()

    def close(self):
        with self.condition:
            self.stopped = True
            self.condition.notify_all()
        self.worker.join()

    def _desired(self):
        if self.plan is None:
            return list(self.warm)
        name, start, size = self.plan
        count = self.frame_counts[name]
        # Keep the imminent deadlines ahead of speculative transition reads.
        active = [(name, (start + i * self.step) % count, size) for i in range(9)]
        return list(dict.fromkeys([*active[:3], *self.warm, *active[3:]]))[:12]

    def _wake(self, future):
        with self.condition:
            self.condition.notify_all()

    def _decode(self, key, generation):
        def required():
            with self.condition:
                return not self.stopped and generation == self.generation and key in self._desired()

        with self.condition:
            _decode_state.active = {name for name, _, _ in self._desired()}
        _decode_state.required = required
        try:
            _check_required()
            frame = self.archive.read(*key)
            _check_required()
            return frame
        finally:
            del _decode_state.required
            del _decode_state.active

    def _work(self):
        pending = {}
        pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix='PetFrameDecode')
        try:
            while True:
                with self.condition:
                    if self.stopped:
                        return
                    desired = self._desired()
                    for key, (generation, future) in list(pending.items()):
                        if generation != self.generation or key not in desired:
                            # Queued work can be cancelled outright. A running
                            # native decode stops at its next required check.
                            if future.cancel() or future.done():
                                del pending[key]
                            continue
                        if not future.done():
                            continue
                        del pending[key]
                        try:
                            frame = future.result()
                        except _ObsoleteFrame:
                            continue
                        previous = self.cache.pop(key, None)
                        if previous:
                            self.cache_bytes -= len(previous['pixels'])
                        self.cache[key] = frame
                        self.cache_bytes += len(frame['pixels'])
                        while len(self.cache) > 12 or self.cache_bytes > 24 * 1024 * 1024:
                            victim = next(
                                (k for k in self.cache if k not in desired), next(iter(self.cache))
                            )
                            old = self.cache.pop(victim)
                            self.cache_bytes -= len(old['pixels'])
                        self.peak_cache_bytes = max(self.peak_cache_bytes, self.cache_bytes)
                        self.peak_cache_frames = max(self.peak_cache_frames, len(self.cache))
                        self.condition.notify_all()
                    missing = [
                        key for key in desired if key not in self.cache and key not in pending
                    ]
                    for key in missing[: max(0, 3 - len(pending))]:
                        future = pool.submit(self._decode, key, self.generation)
                        pending[key] = self.generation, future
                        future.add_done_callback(self._wake)
                    # Completion callbacks wake us without waiting on an old
                    # animation's slowest decode after a transition or resize.
                    if not any(future.done() for _, future in pending.values()):
                        self.condition.wait()
        except Exception as error:
            with self.condition:
                self.error = error
                self.condition.notify_all()
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
