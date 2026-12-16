"""Different animation poses must never leave simultaneous ghost silhouettes."""

import unittest
from types import SimpleNamespace

from citlali_pet import app
from citlali_pet.animation.drag_motion import blend_frames
from citlali_pet.animation.playback import Playback, presentation_timeline
from citlali_pet.animation.shake_motion import StompMotion


class TransitionTests(unittest.TestCase):
    def test_disjoint_poses_never_overlap_and_stay_premultiplied(self):
        base = {'pixels': bytes([80, 20, 10, 160]), 'offset': (1, 2), 'size': (1, 1)}
        frame = {'pixels': bytes([10, 30, 90, 180]), 'offset': (5, 2), 'size': (1, 1)}
        for step in range(101):
            result = blend_frames(base, frame, (10, 10), step / 100)
            self.assertIn(result['offset'], (base['offset'], frame['offset']))
            self.assertEqual(result['size'], (1, 1))
            self.assertEqual(len(result['pixels']), 4)
            self.assertGreater(result['pixels'][3], 50, 'Pose flashed transparent at midpoint')
            self.assertTrue(all(c <= result['pixels'][3] for c in result['pixels'][:3]))
        self.assertIs(blend_frames(base, frame, (10, 10), 0), base)
        self.assertIs(blend_frames(base, frame, (10, 10), 1), frame)

    def test_shared_pose_is_presented_once_and_duration_is_preserved(self):
        recording = {'frames': [{'ms': ms} for ms in (17, 16, 17, 17, 16, 17)], 'duration': 0.1}
        for name in (
            'standing',
            'reading',
            'drinking',
            'dragging',
            'stomping',
            'walking_left',
            'walking_right',
        ):
            timeline = presentation_timeline(name, recording)
            count = 5 if name in ('standing', 'reading', 'drinking') else 6
            self.assertEqual(len(timeline['frames']), count)
            self.assertEqual(timeline['endpoints'][-1], 0.1)
            for i, t in enumerate(timeline['endpoints'], 1):
                self.assertAlmostEqual(t, 0.1 * i / count)
        self.assertEqual(len(recording['frames']), 6)
        irregular = {'frames': [{'ms': 17}, {'ms': 50}], 'duration': 0.067}
        self.assertIs(presentation_timeline('reading', irregular), irregular)

    def test_drag_return_preloads_distinct_frames_across_the_queued_cut(self):
        pet = app.DesktopPet.__new__(app.DesktopPet)
        pet.width, pet.height, pet.paused = 560, 480, False
        pet.stomp_motion = StompMotion()
        pet.animations = {
            name: presentation_timeline(name, {'frames': [{'ms': 17}] * count, 'duration': d})
            for name, count, d in [('standing', 153, 2.549), ('reading', 816, 13.599)]
        }
        pet.clock = Playback({name: a['duration'] for name, a in pet.animations.items()})
        pet.clock.position = 2.54
        pet.clock.request('reading')
        self.assertEqual(
            [k[:2] for k in pet.return_keys(0)], [('standing', 151), ('reading', 0), ('reading', 1)]
        )
        self.assertEqual(pet.clock.position, 2.54)

    def test_stomp_entry_uses_the_same_single_pose_transition(self):
        base = {'pixels': bytes([50, 30, 20, 255]), 'offset': (1, 1), 'size': (1, 1)}
        frame = {'pixels': bytes([20, 30, 50, 255]), 'offset': (9, 1), 'size': (1, 1)}
        motion = StompMotion()
        motion.start_once(base, base, 1)
        motion.preparing = False
        for _ in range(20):
            motion.advance(0.01)
            self.assertEqual(motion.blend(frame, (12, 4))['size'], (1, 1))
        self.assertEqual(motion.weight, 1)
        self.assertIs(motion.blend(frame, (12, 4)), frame)

    def test_stomp_keeps_only_visible_outgoing_drag_poses_across_loop(self):
        pet = app.DesktopPet.__new__(app.DesktopPet)
        pet.width, pet.height = 560, 480
        pet.drag_motion = SimpleNamespace(elapsed=78 / 60)
        pet.stomp_motion = StompMotion()
        pet.animations = {
            'dragging': {
                'frames': range(80),
                'endpoints': [(n + 1) / 60 for n in range(80)],
                'duration': 80 / 60,
            }
        }
        self.assertEqual([k[1] for k in pet.drag_keys(0)], [78, 79, 0, 1, 2, 3])
        pet.stomp_motion.elapsed = 0.09
        self.assertEqual(pet.drag_keys(0.017), [])

    def test_next_main_action_is_warmed_before_boundary_without_advancing_clock(self):
        pet = app.DesktopPet.__new__(app.DesktopPet)
        pet.width, pet.height = 560, 480
        pet.animations = {
            name: {'frames': range(80)} for name in ('standing', 'drinking', 'reading')
        }
        warmed = []
        pet.stream = SimpleNamespace(prefetch=lambda keys: warmed.append(keys))
        pet.clock = Playback({'standing': 2.55, 'drinking': 15.75, 'reading': 13.6})
        pet.clock.position = 2.4
        pet.clock.request('reading')
        pet.warm_main_transition()
        self.assertEqual(warmed[-1], [('reading', i, (560, 480)) for i in range(3)])
        self.assertEqual(
            (pet.clock.current, pet.clock.position, pet.clock.pending), ('standing', 2.4, 'reading')
        )
        pet.clock.request('standing')
        pet.warm_main_transition()
        self.assertEqual(warmed[-1], [])


if __name__ == '__main__':
    unittest.main()
