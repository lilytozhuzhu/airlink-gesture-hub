import asyncio
import json
from pathlib import Path
import socket
import ssl
import tempfile
import unittest
from urllib.parse import quote
from urllib.request import build_opener, ProxyHandler, HTTPSHandler

from websockets import connect
from phone_hub.actions import ROOT
from phone_hub.certs import generate
from phone_hub.custom_gestures import CustomGestureStore
from phone_hub.main import serve
from phone_hub.server import Hub
from test_gestures import skeleton
from test_geometry import project
from test_parsers import track, report
from local_transport import LocalLoop, connect_local, http, handshake, loopback_denied
from unittest.mock import patch
from urllib.error import HTTPError

LOCAL = loopback_denied()


async def receive(ws, condition):
    async with asyncio.timeout(3):
        while True:
            message = json.loads(await ws.recv())
            if condition(message):
                return message


class IntegrationTests(unittest.IsolatedAsyncioTestCase):
    if LOCAL:
        loop_factory = LocalLoop

    def client(self,url,**kw):
        return connect_local(self.hub,url) if LOCAL else connect(url,**kw)

    def transmit(self,name,data):
        if LOCAL:
            self.hub.transports[name].get_protocol().datagram_received(data,self.sock.getsockname())
        else:
            self.sock.sendto(data,(self.ip,self.ports[name]))

    async def asyncSetUp(self):
        self.ip = "127.0.0.1"
        self.ports = dict.fromkeys(["http","https","osc","json","dsu"],0)
        certs = Path(self.enterContext(tempfile.TemporaryDirectory(dir=ROOT)))
        generate(self.ip,certs)
        ca = (certs/"ca.cer").read_bytes()
        generate(self.ip,certs)
        self.assertEqual((certs/"ca.cer").read_bytes(),ca)
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.tls.load_verify_locations(cadata=ca)
        handshake(self.tls,certs,self.ip)
        self.stop = asyncio.Event()
        self.loop = asyncio.get_running_loop()
        ready = self.loop.create_future()
        self.server = asyncio.create_task(serve(self.ip,self.ports,self.stop,ready,certs))
        self.addAsyncCleanup(self.shutdown)
        await asyncio.wait((ready,self.server),timeout=6,return_when=asyncio.FIRST_COMPLETED)
        if self.server.done():
            self.server.result()
        self.hub = ready.result()
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory(dir=ROOT)))
        self.hub.results = self.tmp/"results/sessions.jsonl"
        self.custom_path = self.tmp/"custom_gestures.json"
        self.hub.custom = CustomGestureStore(self.custom_path)
        self.hub.gestures.custom_store = self.hub.custom
        self.sock = self.enterContext(socket.socket(type=socket.SOCK_DGRAM))
        self.sock.bind((self.ip,0))
        self.sock.setblocking(False)

    async def shutdown(self):
        self.stop.set()
        await asyncio.wait_for(self.server,5)

    def url(self,scheme):
        return f"{scheme}://{self.ip}:{self.ports[scheme.replace('ws','http')]}"

    async def test_pages_ws_udp_and_release(self):
        opener = build_opener(ProxyHandler({}),HTTPSHandler(context=self.tls))
        for scheme,path,marker in [("http","/","Phone Hub"),("https","/mobile","playsinline"),
                                   ("http","/qr.svg","<svg"),("https","/assets/link.js","WebSocket")]:
            if LOCAL:
                reply = await http(self.hub,path)
                self.assertTrue(reply.startswith(b"HTTP/1.1 200"),reply[:100])
                self.assertIn(marker.encode(),reply)
                continue
            def fetch(url=self.url(scheme)+path):
                with opener.open(url,None,3) as r:
                    return r.status, r.read()
            status, body = await asyncio.to_thread(fetch)
            self.assertEqual(status,200)
            self.assertIn(marker.encode(),body)
            if path == "/mobile":
                self.assertIn(b"render, pong,feedback",body)
        model_asset = ROOT / "web/assets/gesture_recognizer.task"
        if model_asset.exists():
            if LOCAL:
                model_reply = await http(self.hub,"/assets/gesture_recognizer.task")
                self.assertTrue(model_reply.startswith(b"HTTP/1.1 200"),model_reply[:100])
                header, _, model_body = model_reply.partition(b"\r\n\r\n")
                self.assertGreater(len(model_body),8_000_000)
            else:
                def fetch_model(url=self.url("http")+"/assets/gesture_recognizer.task"):
                    with opener.open(url,None,5) as r:
                        return r.status, len(r.read())
                m_status, m_size = await asyncio.to_thread(fetch_model)
                self.assertEqual(m_status,200)
                self.assertGreater(m_size,8_000_000)
        else:
            if LOCAL:
                icon_reply = await http(self.hub,"/assets/icon.svg")
                self.assertTrue(icon_reply.startswith(b"HTTP/1.1 200"),icon_reply[:100])
            else:
                def fetch_icon(url=self.url("http")+"/assets/icon.svg"):
                    with opener.open(url,None,5) as r:
                        return r.status, len(r.read())
                i_status, i_size = await asyncio.to_thread(fetch_icon)
                self.assertEqual(i_status,200)
                self.assertGreater(i_size,0)
        keys = []
        self.hub.actions.key = lambda *args: keys.append(args)
        async with self.client(self.url("ws")+"/ws") as ws, self.client(
                self.url("wss")+"/ws?device=iphone",ssl=self.tls) as mobile:
            self.assertFalse(json.loads(await ws.recv())["execute"])
            await mobile.send('{"type":"ping","id":47}')
            self.assertEqual((await receive(mobile,lambda m:m["type"]=="pong"))["id"],47)
            await ws.send('{"type":"config","execute":true,"arrows":true,"sensitivity":1.2}')
            await receive(ws,lambda m:m["execute"] and m["clients"].get("iphone")==1)
            for p in [b"bad",b'{"gravity":[1,0,0],"seq":1}',b'{"gravity":[1,1,0],"seq":3}']:
                self.transmit("json",p)
            state = await receive(ws,lambda m:m["motion"]["angle"]>40)
            self.assertGreater(state["stats"]["loss"],0)
            self.assertEqual(state["stats"]["errors"],1)
            for _ in range(12):
                self.transmit("osc",track(project(skeleton(),720,1280)))
                await asyncio.sleep(.04)
            state = await receive(ws,lambda m:m["last"]>0)
            self.assertEqual(state["logs"][0]["name"],"open_palm")
            self.assertEqual(state["motion"]["angle"],0)
            self.assertEqual(keys,[("right",True),("right",False)])
            await mobile.send('{"signal":"button1"}')
            await receive(ws,lambda m:m["last"]==2)
            self.assertEqual(keys[-2:],[("play",True),("play",False)])
            await ws.send('{"type":"config","preset":"low_false_positive","execute":false}')
            await receive(ws,lambda m:len(m["enabled"])==7 and not m["execute"])

    async def test_subscription_keepalive(self):
        queue = asyncio.Queue()
        if LOCAL:
            self.enterContext(patch.object(self.hub.transports["dsu"],"sendto",
                              lambda data,addr:queue.put_nowait((data,addr))))
        async with self.client(self.url("ws")+"/ws") as ws:
            dest = "%s:%d"%self.sock.getsockname()
            await ws.send(json.dumps(dict(type="config",dsu=dest)))
            for i in range(2):
                data,addr = await asyncio.wait_for(queue.get() if LOCAL else self.loop.sock_recvfrom(self.sock,100),3)
                self.assertEqual(data[:4],b"DSUC")
                self.transmit("dsu",report(i))
            await receive(ws,lambda m:m["motion"]["live"] and m["sensor"].startswith("dsu"))
            await ws.send('{"type":"config","dsu":""}')
            await receive(ws,lambda m:not m["dsu"])

    async def test_mobile_round_viewer_and_snapshot(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory(dir=ROOT))
        self.hub.results = Path(tmp)/"results/sessions.jsonl"
        url = self.url("ws")+"/ws?device="
        async with self.client(url+"iphone") as phone,self.client(url+"viewer") as viewer:
            state = json.loads(await phone.recv())
            await viewer.send('{"type":"new"}')
            state = await receive(phone,lambda m:m["round"]>state["round"])
            await phone.send('{"signal":"button4"}')
            receipt = await receive(phone,lambda m:m["type"]=="receipt")
            self.assertEqual((receipt["origin"],receipt["result"]),("button","观察"))
            for i in range(11):
                await phone.send(json.dumps(dict(points=project(skeleton(),720,1280),
                    frameWidth=720,frameHeight=1280,seq=i,mirror=True,delegate="CPU",
                    infer_fps=25,infer_ms=12,round=state["round"])))
                await asyncio.sleep(.04)
            state = await receive(viewer,lambda m:m["session"]["coverage"]==1)
            self.assertEqual(state["hit"]["name"],"open_palm")
            self.assertEqual(state["session"]["label"],"iPhone-Safari")
            await viewer.send('{"type":"save","label":"Safari-test"}')
            await receive(viewer,lambda m:m["type"]=="saved")
            snapshot = json.loads(self.hub.results.read_text("utf8"))
            self.assertEqual(snapshot["hits"],{"open_palm":1})
            self.assertEqual(snapshot["settings"]["frame_h"],1280)
            self.assertEqual(snapshot["label"],"Safari-test")
            await viewer.send('{"type":"new"}')
            await receive(phone,lambda m:m["round"]>state["round"] and m["session"]["coverage"]==0)
        async with asyncio.timeout(2):
            while any(self.hub.clients.values()):
                await asyncio.sleep(.01)

    async def req(self, method, path, body=None):
        if LOCAL:
            from local_transport import Transport
            raw_body = b"" if body is None else json.dumps(body).encode("utf-8")
            hdrs = f"{method} {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n"
            if raw_body:
                hdrs += f"Content-Type: application/json\r\nContent-Length: {len(raw_body)}\r\n"
            transport = Transport(self.hub)
            transport.protocol.data_received(hdrs.encode()+b"\r\n"+raw_body)
            data = bytearray()
            async with asyncio.timeout(3):
                while (part:=await transport.received.get()) is not None:
                    data.extend(part)
                await asyncio.gather(*tuple(transport.protocol.tasks))
            head, _, payload = bytes(data).partition(b"\r\n\r\n")
            status = int(head.split(b" ",2)[1])
            return status, json.loads(payload.decode("utf-8"))
        import urllib.request
        def call():
            raw = None if body is None else json.dumps(body).encode("utf-8")
            headers = {"Content-Type": "application/json"} if raw is not None else {}
            r = urllib.request.Request(self.url("http")+path,data=raw,headers=headers,method=method)
            opener = build_opener(ProxyHandler({}))
            try:
                with opener.open(r,timeout=3) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))
            except HTTPError as err:
                try:
                    return err.code, json.loads(err.read().decode("utf-8"))
                finally:
                    err.close()
        return await asyncio.to_thread(call)

    async def test_config_modes_presets_and_cooldown_clamp(self):
        async with self.client(self.url("ws")+"/ws") as ws:
            init = json.loads(await ws.recv())
            self.assertEqual(init["preset"],"core_12")
            self.assertEqual(len(init["enabled"]),12)
            self.assertEqual(init["cooldown"],0.85)
            self.assertEqual(init["trigger_mode"],"direct")
            await ws.send('{"type":"config","trigger_mode":"hover_clutch"}')
            await receive(ws,lambda m:m.get("type")=="state" and m["trigger_mode"]=="hover_clutch")
            await ws.send('{"type":"config","preset":"all_stress","cooldown":0.1}')
            s = await receive(ws,lambda m:m.get("type")=="state" and m["preset"]=="all_stress" and m["cooldown"]==0.4)
            self.assertEqual(len(s["enabled"]),26)
            await ws.send('{"type":"config","preset":"low_false_positive","cooldown":5.0,"trigger_mode":"direct"}')
            s = await receive(ws,lambda m:m.get("type")=="state" and m["preset"]=="low_false_positive" and m["cooldown"]==1.5 and m["trigger_mode"]=="direct")
            self.assertEqual(len(s["enabled"]),7)
            await ws.send('{"type":"config","trigger_mode":"invalid_mode"}')
            err = await receive(ws,lambda m:m.get("type")=="error")
            self.assertIn("trigger_mode",err["message"])

    async def test_custom_gesture_rest_ws_reload_and_delete(self):
        # Construct a clean 2D+3D "双指并拢 (剑指)" hand pose.
        def sword_pose():
            p = [
                (0,.88,0),(-.28,.65,0),(-.32,.40,0),(-.18,.28,0),(-.06,.22,0),
                (-.10,0,0),(-.10,-.45,0),(-.10,-.76,0),(-.10,-1.05,0),
                (.06,0,0),(.06,-.45,0),(.06,-.76,0),(.06,-1.05,0),
                (.20,0,0),(.20,-.24,.08),(.20,-.08,.16),(.20,.20,.14),
                (.42,0,0),(.42,-.24,.08),(.42,-.08,.16),(.42,.20,.14),
            ]
            pts = [(.5+0.15*a,.52+0.15*b,1.) for a,b,_ in p]
            world = [(0.05*a,0.05*b,0.05*c) for a,b,c in p]
            return pts, world

        pts, world = sword_pose()
        async with self.client(self.url("ws")+"/ws?device=iphone") as phone:
            await phone.recv()
            await phone.send(json.dumps(dict(type="custom_start",name="双指并拢",label="双指并拢",duration=0.8)))
            started = await receive(phone,lambda m:m.get("type")=="custom_recording")
            self.assertTrue(started["recording"]["active"])
            for i in range(25):
                await phone.send(json.dumps(dict(
                    points=pts,world=world,engine="gesture_recognizer",
                    frameWidth=720,frameHeight=1280,seq=i,
                )))
                await asyncio.sleep(.04)
            done = await receive(phone,lambda m:m.get("type")=="state" and not m["recording"]["active"] and m["recording"]["last_result"])
            self.assertTrue(done["recording"]["last_result"]["ok"])
            gid = done["recording"]["last_result"]["id"]

            status, listed = await self.req("GET","/custom")
            self.assertEqual(status,200)
            self.assertTrue(any(g["id"]==gid and g["has_3d"] and g["samples"]>=15 for g in listed["custom_gestures"]))

            gid_url = quote(gid, safe="")
            status, bound = await self.req("POST",f"/custom/{gid_url}/bind",{"action":"ctrl+shift+k"})
            self.assertEqual(status,200)
            self.assertEqual(next(g for g in bound["custom_gestures"] if g["id"]==gid)["action"],"ctrl+shift+k")

            bad_status, _ = await self.req("POST",f"/custom/{gid_url}/bind",{"action":"badkey_xyz"})
            self.assertEqual(bad_status,400)
            miss_status, _ = await self.req("POST","/custom/nonexistent/bind",{"action":"ctrl+c"})
            self.assertEqual(miss_status,404)

            # Reload into a fresh Hub pointing at the same temp store and verify recognition + hotkey.
            keys = []
            fresh = Hub("127.0.0.1",dict.fromkeys(("http","osc","json","dsu"),0),
                        results=self.tmp/"fresh.jsonl",custom_path=self.custom_path)
            fresh.actions.key = lambda *a: keys.append(a)
            fresh.configure(dict(execute=True))
            for i in range(12):
                fresh.ingest(dict(hand=pts,world=world,engine="gesture_recognizer",frame_w=720,frame_h=1280,seq=i),"WS iphone 127.0.0.1:0")
                await asyncio.sleep(.04)
            st = fresh.state()
            self.assertEqual(st["hit"]["name"],gid)
            self.assertEqual(st["session"]["coverage"],0)
            self.assertEqual(keys,[("ctrl",True),("shift",True),("k",True),("k",False),("shift",False),("ctrl",False)])

            await phone.send(json.dumps(dict(type="custom_delete",id=gid)))
            deleted = await receive(phone,lambda m:m.get("type")=="custom_updated")
            self.assertEqual(deleted["custom_gestures"],[])
            status, after = await self.req("GET","/custom")
            self.assertEqual((status,after["custom_gestures"]),(200,[]))
            del_status, _ = await self.req("DELETE",f"/custom/{gid_url}")
            self.assertEqual(del_status,404)

    async def test_no_stale_link_js_cache_headers(self):
        opener = build_opener(ProxyHandler({}),HTTPSHandler(context=self.tls))
        for path, expect_cc, marker in [
            ("/mobile", "no-store", b"/assets/link.js?v="),
            ("/", "no-store", b"/assets/link.js?v="),
            ("/assets/link.js", "no-cache", b"platformGravitySign"),
        ]:
            if LOCAL:
                reply = await http(self.hub, path)
                self.assertIn(f"cache-control: {expect_cc}".encode(), reply.lower())
                self.assertIn(marker, reply)
                continue
            def fetch(url=self.url("http")+path):
                with opener.open(url, None, 3) as r:
                    return r.status, dict(r.headers.items()), r.read()
            status, headers, body = await asyncio.to_thread(fetch)
            self.assertEqual(status, 200)
            cc = {k.lower(): v for k, v in headers.items()}.get("cache-control", "")
            self.assertIn(expect_cc, cc.lower())
            self.assertIn(marker, body)

    async def test_mobile_state_includes_ip_ports_and_clean_https_failure(self):
        st = self.hub.state(mobile=True)
        self.assertEqual(st["ip"], self.ip)
        self.assertIn("http", st["ports"])
        bad_certs = Path(self.enterContext(tempfile.TemporaryDirectory(dir=ROOT)))
        ports = dict.fromkeys(["http","https","osc","json","dsu"],0)
        with self.assertRaises(OSError):
            await serve(self.ip, ports, asyncio.Event(), None, bad_certs)
