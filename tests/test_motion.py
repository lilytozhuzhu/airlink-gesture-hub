import unittest
import math
from phone_hub.motion import Motion


class MotionTests(unittest.TestCase):
    def test_landscape_wrap_and_center(self):
        m = Motion()
        for i,angle in enumerate([175,179,-179,-155]):
            a = math.radians(angle)
            m.feed({"gravity":[math.cos(a),math.sin(a),0]},.01*i)
        self.assertEqual(m.read(.04)["angle"],30)
        m.center()
        self.assertEqual(m.read(.04)["steer"],0)
        m.feed({"gravity":[-1,0,0]},.05)
        self.assertEqual(m.read(.05)["angle"],-25)
        m.reverse = True
        self.assertGreater(m.read(.05)["steer"],0)

    def test_quaternion_landscape(self):
        m = Motion()
        # World down rotated into the screen plane.
        c = math.sqrt(.5)
        m.feed({"quaternion":[0,c,0,c]},0)
        m.feed({"quaternion":[-c,0,0,c]},.02)
        self.assertEqual(m.read(.02)["angle"],90)
        self.assertEqual(m.read(.02)["steer"],1)
        m.feed({"quaternion":[c,0,0,-c]},.04)
        self.assertEqual(m.read(.04)["angle"],90)

    def test_watchdog_ignores_other_packets(self):
        m = Motion()
        m.feed({"gravity":[1,0,0]},0)
        m.feed({"gravity":[1,.01,0]},.01)
        self.assertEqual(m.read(.01)["steer"],0)
        m.feed({"gravity":[1,1,0]},.02)
        m.feed({"gyro":[0,1,0]},.14)
        m.feed({"gravity":[0,0,1]},.15)
        self.assertEqual(m.read(.12)["angle"],45)
        self.assertEqual(m.read(.17)["angle"],22.5)
        self.assertEqual(m.read(.22)["steer"],0)
        self.assertFalse(m.read(.25)["live"])

    def test_shake(self):
        m = Motion()
        self.assertEqual([m.feed({"accel":[a,0,0]},t) for a,t in [(1,0),(2,.1),(3,.3),(3,1)]],
                         [False,True,False,True])

    def test_switch_invalid_and_recovery(self):
        m = Motion()
        m.feed(dict(gravity=(1,0,0)),0,"old")
        m.feed(dict(gravity=(0,1,0)),.02,"old")
        self.assertEqual(m.read(.05)["angle"],90)
        m.feed(dict(gravity=(0,0,1)),.06,"new")
        self.assertEqual((m.raw,m.offset,m.angle,m.last),(None,None,0,-math.inf))
        m.feed(dict(gravity=(0,-1,0)),.07,"new")
        self.assertEqual(m.read(.08)["angle"],0)
        m.feed(dict(gravity=(1,0,0)),.09,"new")
        self.assertEqual(m.read(.24)["angle"],45)
        m.feed(dict(gravity=(-1,0,0)),.4,"new")
        self.assertEqual(m.read(.41)["angle"],0)
        m.read(.7)
        self.assertEqual((m.raw,m.offset,m.angle,m.last),(None,None,0,-math.inf))
