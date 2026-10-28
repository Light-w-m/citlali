"""Different animation poses must never leave simultaneous ghost silhouettes."""
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0,str(Path(__file__).resolve().parent.parent/'src'))
from citlali_pet.animation.drag_motion import blend_frames
from citlali_pet.animation.shake_motion import StompMotion
from citlali_pet.animation.playback import Playback
from citlali_pet import app


class TransitionTests(unittest.TestCase):
    def test_disjoint_poses_never_overlap_and_stay_premultiplied(self):
        base={'pixels':bytes([80,20,10,160]),'offset':(1,2),'size':(1,1)}
        frame={'pixels':bytes([10,30,90,180]),'offset':(5,2),'size':(1,1)}
        for step in range(101):
            result=blend_frames(base,frame,(10,10),step/100)
            self.assertIn(result['offset'],(base['offset'],frame['offset']))
            self.assertEqual(result['size'],(1,1))
            self.assertEqual(len(result['pixels']),4)
            self.assertTrue(all(c<=result['pixels'][3] for c in result['pixels'][:3]))
        self.assertIs(blend_frames(base,frame,(10,10),0),base)
        self.assertIs(blend_frames(base,frame,(10,10),1),frame)

    def test_stomp_entry_uses_the_same_single_pose_transition(self):
        base={'pixels':bytes([50,30,20,255]),'offset':(1,1),'size':(1,1)}
        frame={'pixels':bytes([20,30,50,255]),'offset':(9,1),'size':(1,1)}
        motion=StompMotion()
        motion.start_once(base,base,1)
        motion.preparing=False
        for _ in range(20):
            motion.advance(.01)
            self.assertEqual(motion.blend(frame,(12,4))['size'],(1,1))
        self.assertEqual(motion.weight,1)
        self.assertIs(motion.blend(frame,(12,4)),frame)

    def test_next_main_action_is_warmed_before_boundary_without_advancing_clock(self):
        pet=app.DesktopPet.__new__(app.DesktopPet)
        pet.width,pet.height=560,480
        pet.animations={name:{'frames':range(80)} for name in ('standing','drinking','reading')}
        warmed=[]
        pet.stream=SimpleNamespace(prefetch=lambda keys:warmed.append(keys))
        pet.clock=Playback({'standing':2.55,'drinking':15.75,'reading':13.6})
        pet.clock.position=2.4
        pet.clock.request('reading')
        pet.warm_main_transition()
        self.assertEqual(warmed[-1],[('reading',i,(560,480)) for i in range(3)])
        self.assertEqual((pet.clock.current,pet.clock.position,pet.clock.pending),('standing',2.4,'reading'))
        pet.clock.request('standing')
        pet.warm_main_transition()
        self.assertEqual(warmed[-1],[])


if __name__=='__main__':unittest.main()
