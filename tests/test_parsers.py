import json
import struct
import unittest
import zlib
from phone_hub.parsers import parse_osc, parse_json, parse_dsu, subscription
from phone_hub.network_diag import Stats
from test_gestures import skeleton


def string(s):
    b = s.encode()+b"\0"
    return b.ljust((len(b)+3)//4*4,b"\0")


def osc(path, *args):
    tags = "".join("i" if isinstance(v,int) else "f" for v in args)
    return string(path)+string(","+tags)+struct.pack(">"+tags,*args)


def bundle(*parts):
    return b"#bundle\0"+bytes(8)+b"".join(struct.pack(">I",len(p))+p for p in parts)


def track(p):
    return osc("/hands/arr",720,1280,1,1.,*(v for x,y,c in p for v in (720*x,1280*y,c)))


def report(seq=3):
    b = bytearray(100)
    struct.pack_into("<4sHHIII",b,0,b"DSUS",1001,84,0,123,0x100002)
    struct.pack_into("<4B6sBBI",b,20,0,2,2,1,b"123456",4,1,seq)
    struct.pack_into("<BBHH",b,56,1,3,1234,567)
    struct.pack_into("<Q6f",b,68,1234567,1,2,3,4,5,6)
    struct.pack_into("<I",b,8,zlib.crc32(b))
    return bytes(b)


class WireTests(unittest.TestCase):
    def test_track_pixels_variants(self):
        points = skeleton()
        variants = [track(points),osc("/hand/0",*(v for p in points for v in p)),
                    bundle(*(osc(f"/hand/0/{i}",*p) for i,p in enumerate(points)))]
        for packet in variants:
            result = parse_osc(packet)["hand"]
            self.assertEqual(len(result),21)
            for p,q in zip(result,points):
                self.assertAlmostEqual(p[0],q[0],places=5)
                self.assertAlmostEqual(p[1],q[1],places=5)
        self.assertEqual(parse_osc(osc("/hands/arr",720,1280,0)),
                         {"hand":[], "frame_w":720, "frame_h":1280})

    def test_zig_bundle_and_json(self):
        sensors = dict(gravity=[1,0,0],gyro=[2,3,4],accel=[0,0,1],quaternion=[0,1,0,0])
        packet = bundle(*(bundle(osc("/zigsim/device/"+name,*v)) for name,v in sensors.items()))
        sensors["gravity"] = dict(x=1,y=0,z=0)
        self.assertEqual(parse_osc(packet),parse_json(json.dumps(dict(sensordata=sensors))))
        self.assertEqual(parse_json(b'{"action":"button1"}'),dict(signal="button1"))
        self.assertEqual(parse_json(dict(points=[dict(x=.2,y=.25,z=-.1)]*21,y_up=True))["hand"][0],
                         (.2,.75,1))

    def test_bad_packets(self):
        for packet in (b"garbage",bundle(b"abcd"),osc("/hand",1,2),track(skeleton())[:-4],
                       osc("/hands/arr",720,1280,1),osc("/gyro",0,0,float("nan"))):
            with self.assertRaises((ValueError,struct.error)):
                parse_osc(packet)
        for msg in [b"{",dict(accel=[1]),dict(points=[1]),dict(gravity=[1,2,float("inf")])]:
            with self.assertRaises(ValueError):
                parse_json(msg)

    def test_dsu_crc_and_layout(self):
        request = subscription(2)
        self.assertEqual((request[:4],len(request)),(b"DSUC",28))
        self.assertEqual(struct.unpack_from("<IBB",request,16),(0x100002,1,2))
        self.assertEqual(struct.unpack_from("<I",request,8)[0],zlib.crc32(request[:8]+bytes(4)+request[12:]))
        packet = report()
        out = parse_dsu(packet)
        self.assertEqual(out["touches"][0],(1,3,1234,567))
        self.assertEqual((out["accel"],out["gyro"],out["timestamp"]),((1,2,3),(4,5,6),1234567))
        for bad in (request,packet[:-1],packet[:-1]+b"x",b"DSUC"+packet[4:]):
            with self.assertRaises(ValueError):
                parse_dsu(bad)

    def test_stats_wrap_loss(self):
        s = Stats()
        self.assertIsNone(s.read(0)["loss"])
        for i,n in enumerate((0xfffffffe,0xffffffff,0,2)):
            s.packet(i/10,"phone",n)
            s.sample_hand({},i/10,True,.04)
        self.assertFalse(s.packet(.4,"phone",2))
        self.assertEqual(s.read(.5)["loss"],20)
        self.assertEqual(s.read(2)["hz"],0)
        self.assertEqual(s.read(2)["gap"],100)
        self.assertTrue(s.packet(3,"phone",1))

    def test_world_canned_handedness_engine(self):
        world = [(0.01*i, -0.02*i, 0.005*i) for i in range(21)]
        msg = dict(
            points=skeleton(),
            world=world,
            canned={"name": " Open_Palm ", "score": 0.91},
            handedness="Right",
            engine="gesture_recognizer",
            mirror=True,
        )
        parsed = parse_json(msg)
        self.assertEqual(len(parsed["world"]), 21)
        self.assertAlmostEqual(parsed["world"][5][0], -0.05)
        self.assertAlmostEqual(parsed["world"][5][1], -0.10)
        self.assertAlmostEqual(parsed["world"][5][2], 0.025)
        self.assertEqual(parsed["canned"], {"name": "Open_Palm", "score": 0.91})
        self.assertEqual(parsed["handedness"], "Right")
        self.assertEqual(parsed["engine"], "gesture_recognizer")

        # Unmirrored preserves X sign; empty world returns [].
        unmirrored = parse_json(dict(points=skeleton(), world=world, mirror=False))
        self.assertAlmostEqual(unmirrored["world"][5][0], 0.05)
        self.assertEqual(parse_json(dict(points=skeleton(), world=[]))["world"], [])
        # Blank handedness/engine are ignored cleanly.
        blank = parse_json(dict(points=skeleton(), handedness="", engine=None))
        self.assertNotIn("handedness", blank)
        self.assertNotIn("engine", blank)

        for bad in (
            dict(points=skeleton(), world=world[:20]),
            dict(points=skeleton(), world=world + [(0, 0, 0)]),
            dict(points=skeleton(), world=[(0, 0, float("nan"))] * 21),
            dict(points=skeleton(), canned="Open_Palm"),
            dict(points=skeleton(), canned={"name": "   ", "score": 0.8}),
            dict(points=skeleton(), canned={"name": "x" * 65, "score": 0.8}),
            dict(points=skeleton(), canned={"name": "Open_Palm", "score": -0.01}),
            dict(points=skeleton(), canned={"name": "Open_Palm", "score": 1.01}),
            dict(points=skeleton(), canned={"name": "Open_Palm", "score": float("nan")}),
            dict(points=skeleton(), handedness="Both"),
            dict(points=skeleton(), engine="bad engine!"),
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    parse_json(bad)
