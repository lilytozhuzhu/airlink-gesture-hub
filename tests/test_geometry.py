import math
import unittest
from phone_hub.gestures import Gestures, ALL, STATIC, measure
from phone_hub.parsers import parse_json, parse_osc
from test_gestures import skeleton, run, all_gestures
from test_parsers import osc, track, bundle


def project(points,w,h):
    return [(.5+(x-.5)*min(w,h)/w,.5+(y-.5)*min(w,h)/h,c) for x,y,c in points]


def replay(path, fps=25, size=(1,1), enabled=None):
    g = Gestures()
    g.enabled = set(ALL) if enabled is None else set(enabled)
    return [e["name"] for i,p in enumerate(path)
            if (e:=g.feed(project(p,*size),i/fps,*size))]


def rotate(points, angle):
    c,s = math.cos(angle),math.sin(angle)
    return [(.5+c*(x-.5)-s*(y-.5),.5+s*(x-.5)+c*(y-.5),v) for x,y,v in points]


class GeometryTests(unittest.TestCase):
    def test_camera_cache_bundle_and_safari_parity(self):
        cameras = {}
        for facing in (1,0):
            info = osc("/camerainfo",720,1280,90,facing)
            parse_osc(info,"A",cameras)
            for i in range(10):
                p = project(skeleton(x=.32+.03*i),720,1280)
                a = parse_osc(track(p),"A",cameras)
                b = parse_json(dict(points=p,frameWidth=720,frameHeight=1280,
                                    mirror=bool(facing),ts=i,seq=i,infer_ms=18,delegate="GPU"))
                self.assertEqual((a["frame_w"],a["frame_h"],a["orientation"]),(720,1280,90))
                self.assertEqual(b["hand"][0][0],1-p[0][0] if facing else p[0][0])
                for x,y in zip(a["hand"],b["hand"]):
                    self.assertLess(math.dist(x,y),1e-6)
                self.assertAlmostEqual(parse_osc(track(p),"B",cameras)["hand"][0][0],p[0][0])
                self.assertEqual(parse_osc(bundle(track(p),info))["hand"],a["hand"])
        self.assertEqual(parse_osc(osc("/faces/arr",1))["unknown_osc"],["/faces/arr"])

    def test_aspect_and_low_fps(self):
        for size in [(1,1),(3,4),(9,16),(16,9)]:
            for pose in STATIC:
                self.assertEqual(replay([skeleton(pose)]*12,size=size),[pose])
            for fps in (10,12,15,20,25):
                for side,dx,dy in [("up",0,-1),("down",0,1),("left",-1,0),("right",1,0)]:
                    n = round(.3*fps)
                    path = [skeleton(x=.5+dx*.225*(i/n-.5),y=.5+dy*.225*(i/n-.5))
                            for i in range(n+1)]
                    with self.subTest(size=size,fps=fps,side=side):
                        self.assertEqual(replay(path,fps,size),["swipe_"+side])
                        self.assertEqual(replay(path+[path[-1]],fps,size),["swipe_"+side])
                for sign,turn in [(1,"cw"),(-1,"ccw")]:
                    n = round(.8*fps)
                    path = [skeleton("point_up" if i!=n//2 else "fist",
                                     x=.5+.105*math.cos(i*math.tau/n),
                                     y=.52+sign*.105*math.sin(i*math.tau/n)) for i in range(n+1)]
                    with self.subTest(size=size,fps=fps,turn=turn):
                        self.assertEqual(replay(path,fps,size),["circle_"+turn])

    def test_front_and_back_motion_signs(self):
        paths = [
            [skeleton(x=.35+.025*i) for i in range(13)],
            [skeleton("point_up",x=.5+.12*math.cos(i*math.pi/6),
                      y=.5+.12*math.sin(i*math.pi/6)) for i in range(13)],
            [skeleton("pinch",x=.4+.024*i) for i in range(5)]]
        for front in (0,1):
            cameras = {}
            parse_osc(osc("/camerainfo",720,1280,90,front),"A",cameras)
            for path,expected in zip(paths,["swipe_left" if front else "swipe_right",
                                           "circle_ccw" if front else "circle_cw","pinch_drag"]):
                web,native = all_gestures(),all_gestures()
                hits = []
                for i,points in enumerate(path):
                    p = project(points,720,1280)
                    a = parse_json(dict(points=p,frameWidth=720,frameHeight=1280,mirror=front))
                    b = parse_osc(track(p),"A",cameras)
                    x = web.feed(a["hand"],i*.04,a["frame_w"],a["frame_h"])
                    y = native.feed(b["hand"],i*.04,b["frame_w"],b["frame_h"])
                    self.assertEqual(x and x["name"],y and y["name"])
                    if x:
                        hits.append(x["name"])
                        if "dx" in x:
                            self.assertAlmostEqual(x["dx"],y["dx"],places=5)
                            self.assertEqual(x["dx"]<0,bool(front))
                self.assertEqual(set(hits),{expected})

    def test_grab_transition_and_disabled(self):
        path = [skeleton()]*5+[skeleton(name) for name in
                               ("four_fingers","three_fingers","victory","point_up")]
        path += [skeleton("fist")]*12
        self.assertEqual(run(path,all_gestures()),["grab_close"])
        self.assertEqual(run(path,all_gestures(),dt=.1),["open_palm","fist"])
        g = Gestures()
        g.enabled = {"fist"}
        self.assertEqual(run(path,g),["fist"])
        self.assertEqual(run([skeleton()]*5+[skeleton("point_up")]+[skeleton("fist")]*6,all_gestures()),
                         ["grab_close"])

    def test_pinch_jitter_drag_and_drop(self):
        still = [skeleton("pinch",x=.5+.009*(-1)**i) for i in range(14)]
        self.assertEqual(run(still,all_gestures()),["pinch"])
        g = all_gestures()
        path = [skeleton("pinch",x=x) for x in (.5,.54,.52,.56,.59,.592)]
        self.assertEqual(run(path,g),["pinch_drag"]*3)
        self.assertTrue(g.dragging)
        g.feed([], .25)
        self.assertFalse(g.dragging)

    def test_trend_noise_and_nonpalm(self):
        for bad in ("clipped","jitter"):
            path = [skeleton(scale=.14+.04*i/12) for i in range(13)]
            path[5] = skeleton(x=.04) if bad=="clipped" else skeleton(scale=.11)
            self.assertEqual(run(path,all_gestures()),["push_forward"])
            self.assertEqual(run(path[::-1],all_gestures()),["pull_back"])
        self.assertNotIn("push_forward",run([skeleton("fist",scale=.12+.008*i) for i in range(12)],all_gestures()))

    def test_scale_jump_and_edge_outliers(self):
        for i in range(13):
            jump = [skeleton()]*13
            jump[i] = skeleton(scale=.26)
            self.assertFalse(set(run(jump,all_gestures())) & {"push_forward","pull_back"})
            path = [skeleton(scale=.14+.04*j/12) for j in range(13)]
            path[i] = skeleton(x=.04)
            self.assertEqual(run(path,all_gestures()),["push_forward"])
            self.assertEqual(run(path[::-1],all_gestures()),["pull_back"])
        path = [skeleton(scale=.14*(1+.26*i/12)) for i in range(13)]
        self.assertEqual(run(path,all_gestures()),["push_forward"])
        self.assertEqual(run(path[::-1],all_gestures()),["pull_back"])

    def test_rotation_and_tilt(self):
        for pose in ("thumbs_up","thumbs_down"):
            for a in (-math.pi/4,math.pi/4):
                self.assertEqual(measure(rotate(skeleton(pose),a),0,1).pose,pose)
        for direction in (-1,1):
            path = [rotate(skeleton(),direction*math.pi*i/12) for i in range(13)]
            self.assertNotIn("palm_flip",run(path,all_gestures()))

    def test_cooldown_gap_and_stop(self):
        g = all_gestures()
        g.cooldown = 2
        # Global refractory FSM blocks cross-gesture bypass during cooldown.
        self.assertEqual(run([skeleton()]*10+[skeleton(x=.5+i*.03) for i in range(10)],g),
                         ["open_palm"])
        self.assertEqual(g.fsm_status(0.8)["state"],"COOLDOWN")
        g.reset()
        self.assertFalse(g.until)
        self.assertEqual(g.cooldown_until,0.0)
        self.assertFalse(g.neutral_required)
        self.assertEqual(g.fsm_status(0.0)["state"],"IDLE")
        self.assertEqual(run([skeleton()]*10,g),["open_palm"])
        g.feed([], .4, camera_off=True)
        self.assertFalse(g.frames)
        g.feed(skeleton(),.5)
        g.feed([], .74)
        self.assertFalse(g.frames)
        # Default 0.85s refractory blocks immediate push_forward inside 0.76s sequence.
        self.assertEqual(run([skeleton()]*10+[skeleton(scale=.16+.007*i) for i in range(10)],all_gestures()),
                         ["open_palm"])
        # With minimum 0.4s refractory and neutral pause, push_forward triggers cleanly afterward.
        g2 = all_gestures()
        g2.cooldown = 0.4
        seq = [skeleton()]*10 + [skeleton()]*13 + [skeleton(scale=.16+.008*i) for i in range(13)]
        self.assertEqual(run(seq,g2),["open_palm","push_forward"])

    def test_same_gesture_cooldown(self):
        g = Gestures()
        g.cooldown = 1.5
        g.enabled = {"fist"}
        hold = [skeleton("fist")]*10
        self.assertEqual(run(hold+[skeleton("victory")]+hold,g),["fist"])
        g.reset()
        self.assertEqual(run(hold,g),["fist"])
