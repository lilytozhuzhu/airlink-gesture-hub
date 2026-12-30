import math
import unittest
from phone_hub.gestures import Gestures, ALL, STATIC, DYNAMIC, PRESETS


def skeleton(pose="open_palm", x=.5, y=.52, scale=.16, flip=1):
    # Coordinates in palm lengths, then project onto the camera frame.
    p = [(0,.88),(-.32,.65),(-.55,.43),(-.35,.38),(-.16,.36)]
    count = dict(point_up=1,victory=2,three_fingers=3,four_fingers=4,open_palm=4).get(pose,0)
    for i,u in enumerate((-.46,-.14,.16,.45)):
        straight = i<count or (pose=="call_me" and i==3) or (pose=="ok_sign" and i>0)
        p.extend([(u,0),(u,-.45),(u,-.75),(u,-1.04)] if straight else
                 [(u,0),(u,-.25),(u,-.09),(u,.23)])
    if pose in ("call_me","open_palm"):
        p[3:5] = [(-.78,.26),(-1.1,.15)]
    if pose in ("thumbs_up","thumbs_down"):
        sign = 1 if pose=="thumbs_down" else -1
        p[3:5] = [(-.8,.43+.4*sign),(-.97,.43+.8*sign)]
    if pose in ("ok_sign","pinch"):
        p[4] = p[8] = (-.59,-.38)
    return [(x+flip*scale*a,y+scale*b,1.) for a,b in p]


def run(frames, engine=None, dt=.04):
    g = engine or Gestures()
    return [e["name"] for i,p in enumerate(frames) if (e:=g.feed(p,i*dt))]


def all_gestures():
    g = Gestures()
    g.enabled = set(ALL)
    return g


class GestureTests(unittest.TestCase):
    def test_static_holds(self):
        self.assertEqual(len(STATIC),11)
        for name in STATIC:
            with self.subTest(name=name):
                self.assertEqual(run([skeleton(name)]*30,all_gestures()),[name])
                self.assertEqual(run([skeleton(name)]*7,all_gestures()),[])

    def test_dynamic_exclusivity(self):
        paths = {}
        steps = [i/12 for i in range(13)]
        for axis,dx,dy in [("left",-1,0),("right",1,0),("up",0,-1),("down",0,1)]:
            paths["swipe_"+axis] = [skeleton(x=.5+dx*(t-.5)*.34,y=.5+dy*(t-.5)*.34) for t in steps]
        paths["wave"] = [skeleton(x=.5+.14*math.sin(t*math.tau*1.6)) for t in steps]
        paths["palm_flip"] = [skeleton(flip=1-2*t) for t in steps]
        paths["push_forward"] = [skeleton(scale=.115+.08*t) for t in steps]
        paths["pull_back"] = paths["push_forward"][::-1]
        for name,start,end in [("grab_close","open_palm","fist"),
                               ("release_open","fist","open_palm"),("finger_hook","point_up","fist")]:
            paths[name] = [skeleton(start)]*5+[skeleton(end)]*8
        paths["hand_beckon"] = [skeleton("open_palm")]*4+[skeleton("fist")]*3+[skeleton()]*6
        for name,sign in [("circle_cw",1),("circle_ccw",-1)]:
            paths[name] = [skeleton("point_up",x=.5+.125*math.cos(t*math.tau),
                                    y=.52+.125*sign*math.sin(t*math.tau)) for t in steps]
        self.assertEqual(set(paths),set(DYNAMIC))
        for name,path in paths.items():
            with self.subTest(name=name):
                self.assertEqual(run(path,all_gestures()),[name])
        # Human transition: open_palm -> point_up -> fist must recognize finger_hook, not grab_close.
        seq = [skeleton("open_palm")]*3 + [skeleton("point_up")]*5 + [skeleton("fist")]*6
        self.assertEqual(run(seq,all_gestures()),["finger_hook"])

    def test_drag_release(self):
        engine = all_gestures()
        self.assertIsNone(engine.feed(skeleton("pinch"),0))
        self.assertIsNone(engine.feed(skeleton("pinch",x=.52,y=.51),.04))
        for i in range(2,10):
            event = engine.feed(skeleton("pinch",x=.5+i*.02,y=.52-i*.01),.04*i)
            self.assertEqual(event["name"],"pinch_drag")
            if i == 2:
                self.assertGreater(event["dx"],0.015)
                self.assertLess(event["dy"],-0.008)
            else:
                self.assertAlmostEqual(event["dx"],.02,delta=0.006)
                self.assertAlmostEqual(event["dy"],-.01,delta=0.004)
        self.assertIsNone(engine.feed(skeleton(),.4))
        self.assertIsNone(engine.feed(skeleton("pinch"),.44))

    def test_drag_does_not_replay_as_swipe(self):
        path = [skeleton("pinch",x=.3+i*.03) for i in range(13)]
        path += [skeleton(x=.66)]*4
        self.assertEqual(run(path,all_gestures()),["pinch_drag"]*11)

    def test_invalid_confidence_and_clipping(self):
        for i in (0,5,9,17,8):
            p = skeleton()
            p[i] = (0,1,0)
            self.assertEqual(run([p]*10,all_gestures()),[])
        self.assertNotIn("push_forward",run([skeleton(x=.06,scale=.12+i*.008) for i in range(12)],all_gestures()))
        self.assertEqual(run([skeleton()]*5+[[]]+[skeleton()]*5,all_gestures()),["open_palm"])
        # Single-frame occluded joint flicker must not wipe an in-progress gesture.
        bad_frame = skeleton("open_palm")
        bad_frame[8] = (0,1,0)
        flicker_path = [skeleton("open_palm")]*5 + [bad_frame] + [skeleton("open_palm")]*5
        self.assertEqual(run(flicker_path,all_gestures()),["open_palm"])

    def test_switches_cooldown_and_threshold(self):
        self.assertEqual(list(PRESETS),["core_12","all_stress","cockpit_core","low_false_positive"])
        self.assertEqual([len(p) for p in PRESETS.values()],[12,26,13,7])
        self.assertEqual(len(set(ALL)),26)
        default = Gestures()
        self.assertEqual(default.enabled,set(PRESETS["core_12"]))
        self.assertEqual(default.cooldown,0.85)
        self.assertEqual(default.trigger_mode,"direct")
        g = Gestures()
        g.enabled = set(PRESETS["low_false_positive"])
        self.assertEqual(run([skeleton()]*15,g),[])
        frames = [skeleton(x=.4+i*.012) for i in range(13)]
        self.assertEqual(run(frames),[])
        g = Gestures()
        g.sensitivity = 1.6
        self.assertEqual(run(frames,g),["swipe_right"])
        g = Gestures()
        g.cooldown = 1
        # Global refractory lockout blocks grab_close during the 1s cooldown window.
        self.assertEqual(run([skeleton()]*10+[skeleton("fist")]*12,g),["open_palm"])
        # After cooldown elapses and hand rests still, another gesture fires again.
        g2 = Gestures()
        g2.cooldown = 1
        self.assertEqual(run([skeleton()]*10+[skeleton("fist")]*40,g2),["open_palm","fist"])
