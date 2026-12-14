"""Small color/mask regressions for source-confirmed standing matte repair."""

import unittest

import numpy as np
from PIL import Image

from repair_standing_blue import repair_frame, standing_blue_mask


class StandingBlueTests(unittest.TestCase):
    def test_local_sky_preserves_near_white_costume(self):
        frame = np.zeros((720, 840, 4), dtype='uint8')
        frame[244, 506] = [184, 192, 208, 255]  # Real shoulder material.
        frame[253, 508] = [80, 160, 185, 255]  # Sky inside right curl.
        frame[203, 487] = [181, 201, 202, 190]  # Bright floating neck sky.
        mask = standing_blue_mask(frame)
        self.assertFalse(mask[244, 506])
        self.assertTrue(mask[253, 508])
        self.assertTrue(mask[203, 487])

    def test_late_star_preserves_warm_skin_and_pale_hair(self):
        frame = np.zeros((720, 840, 4), dtype='uint8')
        colors = {
            (515, 296): [195, 177, 180, 255],
            (515, 297): [231, 216, 213, 255],
            (522, 292): [215, 213, 248, 239],
            (522, 291): [195, 194, 235, 239],
            (521, 292): [196, 196, 251, 255],
        }
        for (x, y), color in colors.items():
            frame[y, x] = color
        mask = standing_blue_mask(frame, 37)
        for x, y in ((515, 296), (515, 297), (522, 292)):
            self.assertFalse(mask[y, x], (x, y))
        for x, y in ((522, 291), (521, 292)):
            self.assertTrue(mask[y, x], (x, y))
        self.assertFalse(standing_blue_mask(frame, 40)[291, 522])

    def test_actual_eyes_and_pale_hair_are_unchanged(self):
        frame = np.zeros((720, 840, 4), dtype='uint8')
        points = {
            (447, 234): [30, 180, 220, 255],  # Chest/face outside mask.
            (515, 247): [161, 150, 186, 242],
            (516, 273): [119, 112, 165, 252],
        }
        for (x, y), color in points.items():
            frame[y, x] = color
        original = Image.fromarray(frame)
        repaired, _ = repair_frame(original, 24)
        for point in points:
            self.assertEqual(repaired.getpixel(point), original.getpixel(point))
        self.assertEqual(original.tobytes(), frame.tobytes())


if __name__ == '__main__':
    unittest.main()
