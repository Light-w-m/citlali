"""Timing and cancellation for pet clicks without controlling the system mouse."""

import unittest

from citlali_pet.ui.pet_interaction import PetClicks, hit_region


class PetClickTests(unittest.TestCase):
    def test_double_click_supersedes_one_pending_tap(self):
        clicks = PetClicks()
        self.assertIsNone(clicks.release(0, 'face', False))
        self.assertIsNone(clicks.poll(0.1))
        self.assertEqual(clicks.release(0.15, 'face', True), 'double_click')
        self.assertIsNone(clicks.poll(1))

    def test_drag_or_alt_cancels_both_tap_and_streak(self):
        clicks = PetClicks()
        for i in range(3):
            clicks.release(i * 0.2, 'head', False)
        clicks.cancel()
        self.assertIsNone(clicks.poll(0.7))
        self.assertIsNone(clicks.release(0.8, 'pillow', False))
        self.assertEqual(clicks.poll(1.1), 'pillow')
        self.assertIsNone(clicks.poll(1.2))

    def test_only_four_quick_releases_trigger_anger(self):
        clicks = PetClicks()
        for t in (0, 1, 1.3, 1.8):
            self.assertIsNone(clicks.release(t, 'body', False))
        self.assertEqual(clicks.release(2, 'body', True), 'angry')
        self.assertIsNone(clicks.release(2.2, 'body', False))

    def test_alpha_and_pose_limit_hits_to_visible_regions(self):
        frame = {'offset': (274, 100), 'size': (2, 1), 'pixels': bytes(7) + b'\xff'}
        self.assertIsNone(hit_region('standing', 0, frame, (274, 100), (560, 480)))
        self.assertEqual(hit_region('standing', 0, frame, (275, 100), (560, 480)), 'head')
        frame['offset'] = (298, 330)
        for pose, index in (('standing', 0), ('reading', 789), ('drinking', 891)):
            self.assertEqual(hit_region(pose, index, frame, (299, 330), (560, 480)), 'body')
