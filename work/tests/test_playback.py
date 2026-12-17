"""Regression checks for switching during poses and repeated menu choices."""

import copy
import math
import unittest

from citlali_pet.animation.playback import Playback


class PlaybackTests(unittest.TestCase):
    def setUp(self):
        self.clock = Playback({'standing': 2.5, 'drinking': 16.0, 'reading': 14.0}, seed=9)

    def test_seated_switch_finishes_return_and_carries_remaining_time(self):
        c = self.clock
        c.request('drinking')
        c.advance(3)
        c.request('reading')
        c.advance(10)
        self.assertEqual((c.current, c.position, c.pending), ('drinking', 10.5, 'reading'))
        c.advance(6)
        self.assertEqual((c.current, c.position, c.pending), ('reading', 0.5, None))

    def test_last_selection_wins_without_restarting_the_pose(self):
        c = self.clock
        c.request('drinking')
        c.advance(5)
        c.request('reading')
        c.request('standing')
        self.assertEqual(c.position, 2.5)
        c.advance(13.5)
        self.assertEqual(c.current, 'standing')

    def test_reselecting_current_pose_cancels_pending_without_reset(self):
        c = self.clock
        c.request('reading')
        c.advance(7)
        c.request('drinking')
        c.request('reading')
        self.assertIsNone(c.pending)
        self.assertEqual(c.position, 4.5)
        c.advance(0)
        self.assertEqual(c.position, 4.5)

    def test_automatic_mode_plays_whole_poses_and_standing_intervals(self):
        c = self.clock
        c.request('standing', True)
        actions, waits = [], set()
        for _ in range(24):
            self.assertTrue(30 <= c.hold <= 45)
            action = c.next_action
            wait = math.ceil(c.hold / 2.5) * 2.5
            waits.add(wait)
            c.advance(wait)
            self.assertEqual(c.current, action)
            actions.append(action)
            c.advance(c.durations[action])
            self.assertEqual((c.current, c.position), ('standing', 0))
        self.assertGreater(len(waits), 1)
        self.assertEqual(set(actions), {'drinking', 'reading'})
        self.assertTrue(any(a == b for a, b in zip(actions, actions[1:])))
        self.assertFalse(any(a == b == d for a, b, d in zip(actions, actions[1:], actions[2:])))

    def test_decoder_lookahead_does_not_change_random_choices(self):
        c = self.clock
        c.request('standing', True)
        c.advance(math.ceil(c.hold / 2.5) * 2.5)
        c.advance(c.durations[c.current] - 0.1)
        reference = copy.copy(c)
        reference.advance(0.25)
        for _ in range(100):
            copy.copy(c).advance(0.25)
        c.advance(0.25)
        self.assertEqual((c.next_action, c.hold), (reference.next_action, reference.hold))

    def test_chat_action_returns_to_idle_on_native_boundaries_in_both_modes(self):
        for auto in (False, True):
            c = self.clock
            c.request('standing', auto)
            c.advance(2)
            self.assertTrue(c.play_once('reading'))
            preview = copy.copy(c)
            preview.advance(14.5)
            self.assertEqual((c.current, c.pending, c.once), ('standing', 'reading', True))
            c.advance(0.5)
            self.assertEqual((c.current, c.position, c.once), ('reading', 0, True))
            c.cancel_queued_once()
            c.advance(13.99)
            self.assertEqual(c.current, 'reading')
            c.advance(0.01)
            self.assertEqual((c.current, c.automatic, c.once), ('standing', auto, False))
            self.assertEqual(c.hold, preview.hold)
            if auto:
                self.assertTrue(30 <= c.hold <= 45)
                c.advance(math.ceil(c.hold / 2.5) * 2.5)
                self.assertIn(c.current, ('reading', 'drinking'))

    def test_manual_request_wins_before_and_during_a_chat_pose(self):
        c = self.clock
        self.assertFalse(c.play_once('walking'))
        self.assertTrue(c.play_once('reading'))
        self.assertFalse(c.play_once('drinking'))
        c.cancel_queued_once()
        c.advance(2.5)
        self.assertFalse(c.once)
        self.assertTrue(c.play_once('reading'))
        c.request('drinking')
        self.assertFalse(c.play_once('reading'))
        c.advance(2.5)
        self.assertEqual(c.current, 'drinking')
        self.assertFalse(c.play_once('reading'))
        c.request('standing')
        c.advance(16)
        self.assertTrue(c.play_once('reading'))
        c.advance(4)
        c.request('reading')
        c.advance(14)
        self.assertEqual((c.current, c.once, c.position), ('reading', False, 1.5))

    def test_manual_choice_supersedes_planned_action(self):
        c = self.clock
        c.request('standing', True)
        c.advance(25)
        c.request('reading')
        c.advance(180)
        self.assertFalse(c.automatic)
        self.assertEqual(c.current, 'reading')

    def test_enabling_automatic_mode_while_lying_waits_for_native_return(self):
        c = self.clock
        c.request('reading')
        c.advance(4)
        c.request('standing', True)
        c.advance(1)
        self.assertEqual(c.current, 'reading')
        c.advance(11.5)
        self.assertEqual(c.current, 'standing')
        self.assertEqual(c.position, 0)

    def test_reselecting_automatic_rotation_returns_to_its_standing_stage(self):
        c = self.clock
        c.request('standing', True)
        c.advance(math.ceil(c.hold / 2.5) * 2.5 + 2)
        self.assertIn(c.current, ('drinking', 'reading'))
        remaining = c.durations[c.current] - c.position
        c.request('standing', True)
        c.advance(remaining)
        self.assertEqual(c.current, 'standing')
        c.advance(2.5)
        self.assertEqual(c.current, 'standing')

    def test_automatic_standing_outlasts_actions_and_waits_for_native_boundary(self):
        c = Playback({'standing': 2.549, 'drinking': 15.749, 'reading': 13.599}, seed=9)
        self.assertGreater(min(c.STANDING_INTERVAL), max(c.durations.values()))
        c.request('standing', True)
        wait = math.ceil(c.hold / 2.549) * 2.549
        target = c.next_action
        c.advance(wait - 0.01)
        self.assertEqual(c.current, 'standing')
        c.advance(0.01)
        self.assertEqual(c.current, target)
        self.assertAlmostEqual(c.position, 0)
        c.advance(c.durations[target])
        self.assertEqual(c.current, 'standing')


if __name__ == '__main__':
    unittest.main()
