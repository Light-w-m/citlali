"""Check transition prefetch, invalidation and the shared memory bounds."""

import threading
import time
import unittest

from citlali_pet.animation.frame_stream import FrameStream, _check_required


def wait_until(predicate):
    deadline = time.perf_counter() + 3
    while not predicate():
        if time.perf_counter() > deadline:
            raise AssertionError('Frame worker did not finish')
        time.sleep(0.001)


class Archive:
    animations = {name: {'frames': range(80)} for name in ('standing', 'dragging', 'stomping')}

    def read(self, name, number, size):
        time.sleep(0.003)
        return {'pixels': bytes(4096), 'offset': (0, 0), 'size': (32, 32)}


class FrameStreamTests(unittest.TestCase):
    def test_idle_lookahead_wraps_and_interaction_restores_every_frame(self):
        stream = FrameStream(Archive())
        try:
            key = ('standing', 78, (32, 32))
            stream.request(*key, step=2)
            self.assertEqual([k[1] for k in stream._desired()][:4], [78, 0, 2, 4])
            stream.try_get(*key)
            self.assertEqual([k[1] for k in stream._desired()][:4], [78, 79, 0, 1])
            stream.request(*key, step=2)
            stream.get('standing', 0, (32, 32), prime=True)
            self.assertEqual([k[1] for k in stream._desired()][:4], [0, 1, 2, 3])
        finally:
            stream.close()

    def test_startup_buffers_four_frames_without_advancing_the_plan(self):
        size = (32, 32)
        stream = FrameStream(Archive())
        try:
            first = stream.get('standing', 0, size, prime=True)
            self.assertIs(stream.peek('standing', 0, size), first)
            for i in range(1, 4):
                self.assertIsNotNone(stream.peek('standing', i, size))
            self.assertEqual(stream.plan, ('standing', 0, size))
            # A short clip or a seek near the last pose must still complete.
            self.assertIsNotNone(stream.get('standing', 79, size, prime=True))
        finally:
            stream.close()

    def test_plan_switch_skips_old_reads_waiting_for_the_native_decoder(self):
        entered, release = threading.Event(), threading.Event()

        class SerializedArchive(Archive):
            def __init__(self):
                self.decoder = threading.Lock()
                self.started = []
                self.heavy = []
                self.started_lock = threading.Lock()
                self.first_decoder = threading.Event()

            def read(self, name, number, size):
                with self.started_lock:
                    self.started.append((name, number))
                    if len(self.started) == 3:
                        entered.set()
                if name == 'standing' and number != 0:
                    self.first_decoder.wait(3)
                with self.decoder:
                    # Same cancellation point as FrameArchive._native after
                    # acquiring raw_lock; waiting threads have not decoded yet.
                    _check_required()
                    self.heavy.append((name, number))
                    if (name, number) == ('standing', 0):
                        self.first_decoder.set()
                        self.released = release.wait(3)
                    _check_required()
                    return super().read(name, number, size)

        archive = SerializedArchive()
        stream = FrameStream(archive)
        try:
            stream.request('standing', 0, (32, 32))
            self.assertTrue(entered.wait(2))
            stream.request('dragging', 0, (32, 32))
            release.set()
            self.assertEqual(stream.get('dragging', 0, (32, 32))['size'], (32, 32))
            self.assertTrue(archive.released)
            self.assertEqual(
                [key for key in archive.heavy if key[0] == 'standing'], [('standing', 0)]
            )
            self.assertIsNone(stream.error)
            self.assertLessEqual(stream.peak_cache_frames, 12)
            self.assertLessEqual(stream.peak_cache_bytes, 24 * 1024**2)
        finally:
            release.set()
            stream.close()

    def test_failure_from_an_obsolete_plan_does_not_break_its_replacement(self):
        entered, release = threading.Event(), threading.Event()

        class OldFailureArchive(Archive):
            def read(self, name, number, size):
                if (name, number) == ('standing', 0):
                    entered.set()
                    release.wait(3)
                    raise ValueError('An obsolete frame failed')
                return super().read(name, number, size)

        stream = FrameStream(OldFailureArchive())
        try:
            stream.request('standing', 0, (32, 32))
            self.assertTrue(entered.wait(2))
            stream.request('dragging', 0, (32, 32))
            release.set()
            self.assertEqual(stream.get('dragging', 0, (32, 32))['size'], (32, 32))
            self.assertIsNone(stream.error)
        finally:
            release.set()
            stream.close()

    def test_warming_does_not_interrupt_active_plan_and_switch_is_ready(self):
        stream = FrameStream(Archive())
        try:
            stream.get('dragging', 0, (32, 32))
            plan = stream.plan
            keys = [('stomping', i, (32, 32)) for i in range(3)]
            start = time.perf_counter()
            stream.prefetch(keys)
            self.assertLess(time.perf_counter() - start, 0.02)
            wait_until(lambda: all(stream.peek(*key) is not None for key in keys))
            self.assertEqual(stream.plan, plan)
            self.assertIsNotNone(stream.peek(*plan))
            stream.request(*keys[0])
            self.assertIsNotNone(stream.peek(*keys[0]))
            for index in range(30):
                stream.get('stomping', index, (32, 32))
            self.assertLessEqual(stream.peak_cache_frames, 12)
            self.assertLessEqual(stream.peak_cache_bytes, 24 * 1024**2)
        finally:
            stream.close()

    def test_clear_rejects_old_inflight_decodes_even_with_the_same_plan(self):
        entered, release = threading.Event(), threading.Event()

        class SlowArchive(Archive):
            version = 1

            def read(self, *args):
                version = self.version
                entered.set()
                if version == 1:
                    release.wait(3)
                return {'pixels': bytes([version]) * 4096, 'offset': (0, 0), 'size': (32, 32)}

        archive = SlowArchive()
        stream = FrameStream(archive)
        try:
            key = ('standing', 0, (32, 32))
            stream.request(*key)
            self.assertTrue(entered.wait(2))
            stream.clear()
            archive.version = 2
            stream.request(*key)
            release.set()
            wait_until(lambda: stream.peek(*key) is not None)
            self.assertEqual(stream.get(*key)['pixels'][0], 2)
            for _ in range(5):
                stream.clear()
                self.assertEqual(stream.get(*key)['pixels'][0], 2)
        finally:
            release.set()
            stream.close()

    def test_cold_realtime_read_returns_immediately_and_wraps_at_visible_frame_count(self):
        gate = threading.Event()

        class ColdArchive(Archive):
            def read(self, *args):
                if not gate.wait(2):
                    raise TimeoutError('UI blocked on a decoder')
                return super().read(*args)

        stream = FrameStream(ColdArchive(), {'standing': {'frames': range(79)}})
        key = ('standing', 78, (32, 32))
        try:
            self.assertIsNone(stream.try_get(*key))
            self.assertEqual([n for _, n, _ in stream._desired()][:3], [78, 0, 1])
            gate.set()
            wait_until(lambda: stream.try_get(*key) is not None)
            self.assertEqual(stream.try_get(*key)['size'], (32, 32))
        finally:
            gate.set()
            stream.close()

    def test_worker_failure_reaches_waiter_and_nonblocking_peek(self):
        class BrokenArchive(Archive):
            def read(self, *args):
                raise ValueError('Broken frame')

        stream = FrameStream(BrokenArchive())
        try:
            with self.assertRaises(RuntimeError):
                stream.get('standing', 0, (32, 32))
            with self.assertRaises(RuntimeError):
                stream.peek('standing', 0, (32, 32))
        finally:
            stream.close()


if __name__ == '__main__':
    unittest.main()
