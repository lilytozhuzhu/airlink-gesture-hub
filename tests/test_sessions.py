import asyncio
import json
from pathlib import Path
import socket
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from starlette.websockets import WebSocketDisconnect
from phone_hub.actions import ROOT
from phone_hub.gestures import ALL
from phone_hub.network_diag import Stats, lan_ip
from phone_hub.parsers import parse_osc
from phone_hub.server import Hub, Receiver
from phone_hub.sessions import default_label
from test_gestures import skeleton
from test_parsers import osc, track
from local_transport import LocalLoop, http
from test_server_e2e import LOCAL

PHONE = "WS iphone 127.0.0.1:0"


def make_hub(custom_path=None):
    kw = {"custom_path": custom_path} if custom_path is not None else {}
    return Hub("127.0.0.1",dict.fromkeys(("http","osc","json","dsu"),0),**kw)


class StatsTests(unittest.TestCase):
    def test_separate_sequences_and_validity(self):
        h = make_hub()
        with patch("phone_hub.server.time.monotonic", return_value=100.0):
            for seq in (17,0,18,18,17):
                h.ingest(dict(hand=skeleton(),seq=seq,infer_fps=13,infer_ms=30),PHONE)
                h.ingest(dict(gravity=(1,0,0),seq=seq),PHONE)
            h.ingest(dict(hand=[],seq=19),PHONE)
            h.ingest(dict(gravity=(0,0,1),seq=21),PHONE)
            h.ingest(dict(signal="button1"),PHONE)
            s = h.state()["stats"]
        self.assertEqual((s["hand_hz"],s["valid_hand_hz"],s["motion_hz"]),(3,2,2))
        self.assertEqual((s["hand_loss"],s["motion_loss"]),(0,40))
        self.assertEqual((s["infer_fps"],s["infer_p95_ms"]),(13,30))
        self.assertFalse(h.state()["valid_hand"])

    def test_pauses_stalls_and_summary(self):
        s = Stats()
        for t in (0,.05,.1,.5):
            s.packet(t,PHONE)
            s.sample_hand({},t,True,.04)
        s.pause("hand")
        for t in (712,712.05,1424):
            s.packet(t,PHONE)
            s.sample_hand({},t,True,.04)
        live = s.read(1500)
        self.assertEqual(live["valid_hand_hz"],0)
        result = s.read(1500,True)
        self.assertEqual(result["interruptions"],2)
        self.assertEqual(result["max_frame_gap_ms"],400)
        self.assertEqual(result["frame_gap_p95_ms"],400)
        self.assertAlmostEqual(result["valid_hand_hz"],4/.55,places=2)
        self.assertEqual(result["geometry_p95_ms"],.04)
        self.assertIsNone(result["loss"])

    def test_origin_coverage_drag_and_reset(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory(dir=ROOT))
        h = make_hub(custom_path=Path(tmp)/"custom_gestures.json")
        for name in ALL:
            h.ingest(dict(signal=name),PHONE)
        self.assertEqual(h.state()["session"]["coverage"],0)
        self.assertEqual({l["origin"] for l in h.events.gestures},{"manual"})
        h.ingest(dict(accel=[2,0,0]),PHONE)
        self.assertEqual(h.events.gestures[0]["origin"],"motion")
        h.new_test()
        h.ingest(dict(hand=skeleton(),engine="gesture_recognizer",handedness="Right"),PHONE)
        self.assertEqual(h.state()["engine"],"gesture_recognizer")
        self.assertEqual(h.state()["trigger_mode"],"direct")
        self.assertEqual(h.session.settings["handedness"],"Right")
        for _ in range(70):
            h.event("fist",PHONE,origin="vision")
        for _ in range(12):
            h.ingest(dict(signal="button4"),PHONE)
        h.gestures.enabled.add("pinch_drag")
        for _ in range(1000):
            h.event("pinch_drag",PHONE,origin="vision",dx=.0002,dy=-.0001)
        state = h.state()
        self.assertEqual(len(state["logs"]),64)
        self.assertEqual(state["logs"][0]["name"],"fist")
        self.assertEqual(state["buttons"][0]["count"],12)
        self.assertEqual(state["active_drag"]["frames"],1000)
        self.assertAlmostEqual(state["drag"][0],.2)
        self.assertEqual(state["session"]["hits"],{"fist":70,"pinch_drag":1})
        # Under default core_12, point_up is disabled so suggestion skips to victory.
        self.assertEqual(state["session"]["suggestion"],"victory")
        h.gestures.enabled = set(ALL)
        self.assertEqual(h.state()["session"]["suggestion"],"point_up")
        # Custom vision hits must NOT increment 26-item coverage, but update hit/latest/logs.
        tpl = h.custom.upsert_from_samples("剑指",[],[[0.1]*29],label="剑指")
        custom_entry = h.event(tpl["id"],PHONE,origin="vision",ms=1.2)
        state = h.state()
        self.assertEqual(state["session"]["coverage"],2)
        self.assertEqual(state["hit"]["name"],tpl["id"])
        self.assertEqual(state["hit"]["label"],"剑指")
        self.assertIn(tpl["id"],state["latest"])
        self.assertEqual(state["logs"][0]["id"],custom_entry["id"])
        snap = h.session.snapshot(h.gestures)
        self.assertEqual(snap["settings"]["engine"],"gesture_recognizer")
        self.assertEqual(snap["settings"]["handedness"],"Right")
        self.assertEqual(snap["settings"]["trigger_mode"],"direct")
        h.gestures.until["fist"] = time.monotonic()+2
        h.new_test()
        s = h.state()
        self.assertEqual(s["drag"],[0,0])
        self.assertFalse(s["session"]["coverage"] or s["logs"] or s["buttons"] or s["active_drag"])
        self.assertFalse(h.gestures.until or h.stats.previous or h.stats.hand.total)

    def test_lost_drag_and_explicit_camera_off(self):
        h = make_hub()
        missing = skeleton()
        missing[8] = (0,1,0)
        clock = [10.0]
        def tick():
            clock[0] += 0.04
            return clock[0]
        with patch("phone_hub.server.time.monotonic",side_effect=tick):
            for end in (dict(hand=[]),dict(hand=missing),dict(camera_off=True),dict(hand=skeleton())):
                h.new_test()
                h.gestures.enabled.add("pinch_drag")
                for x in (.45,.5,.55,.60):
                    h.ingest(dict(hand=skeleton("pinch",x=x)),PHONE)
                self.assertTrue(h.state()["dragging"])
                valid = h.last_valid_hand
                h.ingest(end,PHONE)
                self.assertFalse(h.state()["dragging"] or h.gestures.dragging)
                if "camera_off" in end:
                    self.assertFalse(h.gestures.frames)
                elif not h.gestures.valid:
                    self.assertEqual(h.last_valid_hand,valid)
                    self.assertGreaterEqual(h.last_hand_pkt,valid)

    def test_unknown_osc_and_bounded_caches(self):
        h = make_hub()
        r = Receiver(h,"osc",parse_osc)
        for i in range(40):
            addr = ("127.0.0.1",i)
            r.datagram_received(osc("/camerainfo",720,1280,90,1),addr)
            r.datagram_received(osc(f"/custom/{i}",1),addr)
            r.datagram_received(track(skeleton()),addr)
        self.assertEqual(h.state()["stats"]["errors"],0)
        self.assertEqual(len(h.unknown),8)
        self.assertLessEqual(len(h.cameras),32)
        self.assertLessEqual(len(h.sessions),8)
        self.assertEqual(h.stats.hand.total,1)

    def test_labels(self):
        for source, hand, label in [(PHONE,True,"iPhone-Safari"),("osc x",True,"iPhone-TrackOSC"),
                ("osc x",False,"iPhone-ZIGSIM"),("json x",False,"iPhone-ZIGSIM"),
                ("WS pad x",True,"Pad-Web")]:
            self.assertEqual(default_label(source,hand),label)


class SessionTests(unittest.IsolatedAsyncioTestCase):
    if LOCAL:
        loop_factory = LocalLoop

    async def test_round_storage_source_and_rtt(self):
        h = make_hub()
        tmp = self.enterContext(tempfile.TemporaryDirectory(dir=ROOT))
        h.results = Path(tmp)/"results/sessions.jsonl"
        self.assertIn(b"200 OK",await http(h,"/sessions"))
        for i in range(10):
            await h.message(dict(points=skeleton(),seq=i,delegate="CPU",infer_fps=20,
                                 sendDropped=2),PHONE,"iphone")
        h.event("fist",PHONE,origin="vision")
        await h.message(dict(type="rtt",ms=12),PHONE,"iphone")
        await h.message(dict(type="timeout"),PHONE,"iphone")
        await h.message(dict(type="probe",replies=30,timeouts=3,p95=600),PHONE,"iphone")
        self.assertEqual(h.state()["probe"]["p95"],600)
        await h.message(dict(type="rtt",ms=500),"WS pad x","pad")
        await h.message(dict(points=skeleton()),"WS viewer x","viewer")
        self.assertEqual(h.stats.hand.total,10)
        self.assertEqual(h.stats.read(time.monotonic())["timeout_pct"],50)
        await h.message(dict(type="save",label="手机 · 第一轮"),PHONE,"iphone")
        old = h.round
        await h.message(dict(type="new"),PHONE,"iphone")
        self.assertIsNone(h.state()["probe"])
        self.assertIsNone(h.stats.read(0)["rtt"])
        # Starting a new round from dashboard/viewer clears stale sender label.
        await h.message(dict(type="new"),"WS dashboard 127.0.0.1:0","dashboard")
        self.assertEqual(h.state()["session"]["label"],"等待输入")
        await h.message(dict(points=skeleton(),round=old),PHONE,"iphone")
        self.assertEqual(h.stats.hand.total,0)
        await h.message(dict(points=skeleton()),PHONE,"iphone")
        await h.message(dict(type="rtt",ms=9),PHONE,"iphone")
        h.ingest(dict(hand=skeleton()),"osc x")
        await h.message(dict(type="rtt",ms=300),PHONE,"iphone")
        self.assertIsNone(h.stats.read(0)["rtt"])
        await h.message(dict(type="save"),"WS viewer x","viewer")
        content = h.results.read_text("utf8")
        self.assertNotIn('"points"',content)
        self.assertNotIn('"hand":',content)
        self.assertIn("手机 · 第一轮",content)
        first,second = map(json.loads,content.splitlines())
        self.assertEqual((first["coverage"],second["coverage"]),(1,0))
        self.assertEqual(first["settings"]["delegate"],"CPU")
        self.assertEqual(first["stats"]["send_dropped"],2)
        self.assertEqual(first["stats"]["rtt_p95_ms"],12)
        self.assertEqual(second["label"],"iPhone-TrackOSC")
        for key in ("loss","rtt","timeout_pct","infer_fps","motion_hz"):
            self.assertIsNone(second["stats"][key])
        self.assertIn(content.encode(),await http(h,"/sessions"))

    async def test_receipts_without_key_injection(self):
        h = make_hub()
        h.actions.key = lambda *_:None
        async def button():
            return await h.message(dict(signal="button4"),PHONE,"iphone")
        r = await button()
        self.assertEqual((r["type"],r["origin"],r["result"]),("receipt","button","观察"))
        h.configure(dict(execute=True))
        self.assertEqual((await button())["result"],"已执行")
        self.assertEqual(h.actions.labels["button4"].encode("gbk"),"音量 -".encode("gbk"))
        self.assertEqual(h.session.hits,{})

    async def test_ws_either_side_cleanup(self):
        for fail_send in (True,False):
            h = make_hub()
            h.ingest(dict(hand=skeleton(),seq=9),PHONE)
            ws = SimpleNamespace(accept=AsyncMock(),client=SimpleNamespace(host="127.0.0.1",port=0),
                                 query_params={"device":"iphone"},close=AsyncMock())
            async def blocked(*args):
                await asyncio.Future()
            ws.send_json = AsyncMock(side_effect=OSError() if fail_send else blocked)
            ws.receive_json = AsyncMock(side_effect=blocked if fail_send else WebSocketDisconnect())
            await asyncio.wait_for(h.websocket(ws),1)
            self.assertEqual(h.clients["iphone"],0)
            self.assertFalse(h.stats.previous)
            self.assertNotIn(PHONE,h.sessions)

    async def test_selected_udp_adapter(self):
        ip = lan_ip()
        h = Hub(ip,dict.fromkeys(("http","osc","json","dsu"),0))
        async with h.listening():
            for t in h.transports.values():
                self.assertEqual(t.get_extra_info("sockname")[0],ip)
            packet = b'{"gravity":[1,0,0]}'
            with socket.socket(type=socket.SOCK_DGRAM) as sender:
                sender.bind((ip,0))
                if LOCAL:
                    h.transports["json"].get_protocol().datagram_received(packet,sender.getsockname())
                else:
                    sender.sendto(packet,(ip,h.ports["json"]))
                    await asyncio.sleep(.05)
            self.assertEqual(h.stats.motion.total,1)
