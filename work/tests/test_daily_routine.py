"""Exercise local time changes, session idleness and the native input timestamp."""

import ctypes as C
import unittest
from unittest.mock import patch

from citlali_pet.animation.playback import Playback
from citlali_pet.ui import win32
from citlali_pet.ui.daily_routine import DailyRoutine, welcome


class DailyTests(unittest.TestCase):
    def setUp(self):
        self.routine = DailyRoutine()

    def sample(self, now, idle=0, hour=12, available=True):
        return self.routine.sample(now, hour, idle, available=available)

    def test_local_quiet_hours_and_single_boundary_greetings(self):
        self.assertIsNone(self.sample(0, hour=22))
        self.assertEqual(self.sample(1, hour=23).sticker, 'sleep')
        for hour in (23, 0, 1, 6):
            self.assertIsNone(self.sample(2, hour=hour))
            self.assertTrue(self.routine.quiet)
        self.assertEqual(self.sample(3, hour=7).sticker, 'wake')
        self.assertFalse(self.routine.quiet)
        self.assertIsNone(self.sample(4, hour=7))

    def test_return_needs_session_wide_idle_then_fresh_input(self):
        for now in range(0, 3600, 20):
            self.assertIsNone(self.sample(now))
        self.assertIsNone(self.sample(4779, 1199))
        self.assertFalse(self.routine.quiet)
        self.assertIsNone(self.sample(4780, 1200))
        self.assertTrue(self.routine.quiet)
        self.assertIsNone(self.sample(4782, 1202))
        self.assertEqual(self.sample(4783, 0.25), welcome(12))
        self.assertFalse(self.routine.quiet)
        self.assertIsNone(self.sample(4784))

    def test_short_break_long_break_cooldown_and_sleep_between_polls(self):
        self.assertIsNone(self.sample(0))
        self.assertIsNone(self.sample(1199))
        self.assertEqual(self.sample(2399), welcome(12))
        self.assertIsNone(self.sample(4798))
        self.assertEqual(self.sample(5999, hour=23), welcome(23))
        self.assertTrue(self.routine.quiet)

    def test_return_during_interaction_does_not_queue_or_spend_cooldown(self):
        self.sample(0)
        self.assertIsNone(self.sample(1300, available=False))
        self.assertIsNone(self.sample(1301))
        self.assertEqual(self.sample(2600, hour=19), welcome(19))

    def test_no_credit_before_launch_after_fullscreen_or_failed_poll(self):
        self.assertIsNone(self.sample(0, 9000))
        self.assertIsNone(self.sample(1))
        self.sample(1500, 1499)
        self.routine.reset_presence()
        self.assertIsNone(self.sample(6000))
        self.assertIsNone(self.sample(8000, None))
        self.assertIsNone(self.sample(8001))
        self.assertIsNone(self.sample(9600, 120))  # Stale return.
        self.assertIsNone(self.sample(9601))

    def test_native_input_wrap_and_failure(self):
        def read(info):
            data = C.cast(info, C.POINTER(win32.LASTINPUTINFO)).contents
            self.assertEqual(data.cbSize, C.sizeof(data))
            data.dwTime = 0xFFFFFFFF - 499
            return True

        with (
            patch.object(win32.user, 'GetLastInputInfo', side_effect=read),
            patch.object(win32.kernel, 'GetTickCount', return_value=500),
        ):
            self.assertEqual(win32.idle_seconds(), 1.0)
        with patch.object(win32.user, 'GetLastInputInfo', return_value=False):
            self.assertIsNone(win32.idle_seconds())

    def test_night_scales_the_plan_without_restarting_or_changing_manual_poses(self):
        clock = Playback({'standing': 2.5, 'reading': 14, 'drinking': 16}, seed=9)
        clock.request('standing', automatic=True)
        delay, action = clock.hold, clock.next_action
        clock.advance(29)
        clock.night = True
        self.assertEqual(clock.hold, delay * 3)
        clock.advance(60)
        self.assertEqual(clock.current, 'standing')
        clock.night = False
        clock.advance(0.99)
        self.assertEqual(clock.current, 'standing')
        clock.advance(0.01)
        self.assertEqual(clock.current, action)
        clock.night = True
        clock.advance(clock.durations[action])
        self.assertTrue(90 <= clock.hold <= 135)
        clock.advance(137.5)
        self.assertIn(clock.current, ('reading', 'drinking'))
        clock.request('reading')
        clock.advance(300)
        self.assertEqual(clock.current, 'reading')


if __name__ == '__main__':
    unittest.main()
