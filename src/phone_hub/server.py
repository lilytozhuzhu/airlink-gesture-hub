"""All listeners share one hub on one asyncio loop."""
import asyncio
from collections import Counter, deque
import contextlib
import ipaddress
import math
import struct
import time
import threading

from starlette.applications import Starlette
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocketDisconnect

from .actions import Actions, ROOT, validate_spec
from .certs import CERTS
from .custom_gestures import CustomGestureStore
from .gestures import Gestures, PRESETS, ALL
from .motion import Motion
from .sessions import Events, Session, append_snapshot
from .parsers import parse_json, parse_osc, parse_dsu, subscription

WEB = ROOT/"web"
BAD = (ValueError, TypeError, KeyError, IndexError, AttributeError, OverflowError,
       RecursionError, struct.error)


class Receiver(asyncio.DatagramProtocol):
    def __init__(self, hub, name, parse):
        self.hub, self.name, self.parse = hub, name, parse

    def datagram_received(self, data, addr):
        try:
            source = f"{self.name} {addr[0]}:{addr[1]}"
            frame = (parse_osc(data,source,self.hub.cameras) if self.name == "osc"
                     else self.parse(data))
            if frame and frame.get("active",1):
                self.hub.ingest(frame,source)
        except BAD:
            self.hub.sender(source).stats.bad += 1


def bounded(value, low, high):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("not finite")
    return max(low,min(high,value))


class Hub:
    def __init__(self, ip, ports, actions=None, results=ROOT/"results/sessions.jsonl",
                 custom_path=ROOT/"config/custom_gestures.json"):
        self.ip, self.ports, self.results = ip, ports, results
        self.motion, self.actions = Motion(), actions or Actions()
        self.custom = CustomGestureStore(custom_path)
        self.gestures = Gestures(custom_store=self.custom)
        self.clients = Counter()
        self.serial = self.round = self.saved = 0
        self.target = None
        self.transports = {}
        self.cameras = {}
        self.error = ""
        self.engine_name = None
        self.has_3d = False
        self.last_engine_at = -math.inf
        self.last_custom_saved = None
        self.session = Session()
        self.new_test()
        for tid, tpl in self.custom.templates.items():
            action = tpl.get("action")
            if action:
                try:
                    self.actions.set_action(tid, action)
                except (ValueError, TypeError) as exc:
                    self.error = f"自定义动作 {tid} 无效: {exc}"

    @property
    def stats(self):
        return self.session.stats

    @property
    def mobile_url(self):
        scheme = "https" if self.ports.get("https") else "http"
        return f"{scheme}://{self.ip}:{self.ports[scheme]}/mobile"

    def new_test(self):
        self.round += 1
        self.sessions = {}
        self.session = Session()
        self.events = Events()
        self.probe = None
        self.unknown = deque(maxlen=8)
        self.hand_source = self.motion_source = self.camera = None
        self.last_hand_pkt = self.last_valid_hand = self.last_motion = -math.inf
        self.engine_name = None
        self.has_3d = False
        self.last_engine_at = -math.inf
        if self.custom.recording_status(time.monotonic())["active"]:
            self.custom.cancel_recording()
        self.gestures.reset()
        self.motion.reset()
        self.error = ""
        self.watchdog()

    def sender(self, source):
        if source not in self.sessions:
            if len(self.sessions) >= 8:
                oldest = min(self.sessions,key=lambda k:self.sessions[k].last or 0)
                self.sessions.pop(oldest)
            self.sessions[source] = Session(source)
        return self.sessions[source]

    def event(self, name, source, ms=0, origin="manual", **delta):
        is_custom = self.custom.has(name)
        if name not in self.actions.mapping and name not in ALL and not is_custom:
            return
        if name in ALL and name not in self.gestures.enabled:
            return
        try:
            result = self.actions.trigger(name)
        except (OSError,ValueError,KeyError,TypeError) as exc:
            result = str(exc)
        label = self.custom.get_label(name) if is_custom else None
        if label and "label" not in delta:
            delta["label"] = label
        self.serial += 1
        entry = dict(id=self.serial,name=name,source=source,origin=origin,ms=round(ms,3),
                     time=time.strftime("%H:%M:%S"), result=result, **delta)
        self.events.record(entry,self.session)
        return entry

    def pause(self, source, kind):
        session = self.sessions.get(source)
        if session:
            session.stats.pause(kind)
        if kind == "hand" and self.hand_source == source:
            self.gestures.reset()
            self.events.active_drag = self.hand_source = None
            self.last_hand_pkt = self.last_valid_hand = -math.inf
        if kind == "motion" and self.motion_source == source:
            self.motion_source = None
            self.last_motion = -math.inf
            self.motion.reset()
            self.watchdog()

    def ingest(self, frame, source, manual=False):
        now = time.monotonic()
        for path in frame.get("unknown_osc",()):
            if path not in self.unknown:
                self.unknown.append(path)
        if frame.get("camera_off"):
            self.pause(source,"hand")
        if frame.get("motion_off"):
            self.pause(source,"motion")
        hand = "hand" in frame and not frame.get("camera_off")
        sensor = "gravity" in frame or "quaternion" in frame
        if hand or sensor or "accel" in frame:
            session = self.sender(source)
            stats = session.stats
            kind = "hand" if hand else "motion"
            if not stats.packet(now,source,frame.get("seq"),kind):
                return
            if hand or sensor:
                self.session = session
                session.sample(frame,now)
        if hand:
            w,h = frame.get("frame_w",1),frame.get("frame_h",1)
            camera = (source,w,h,frame.get("mirror"),frame.get("orientation"))
            if camera != self.camera:
                self.gestures.reset()
                self.events.active_drag = None
                self.last_valid_hand = -math.inf
                self.camera = camera
            elif now-self.last_valid_hand > .23:
                self.events.active_drag = None
            self.hand_source, self.last_hand_pkt = source, now
            engine = frame.get("engine") or (
                "trackosc" if source.startswith("osc ") else (
                    "gesture_recognizer" if (frame.get("canned") or frame.get("world"))
                    else "hand_landmarker"
                )
            )
            self.engine_name = engine
            self.has_3d = bool(frame.get("world"))
            self.last_engine_at = now
            session.settings["engine"] = engine
            recording_active = self.custom.recording_status(now)["active"]
            start = time.perf_counter()
            event = self.gestures.feed(
                frame["hand"],now,w,h,
                world=frame.get("world"),
                canned=frame.get("canned"),
                handedness=frame.get("handedness"),
            )
            ms = (time.perf_counter()-start)*1000
            if self.gestures.valid:
                self.last_valid_hand = now
            stats.sample_hand(frame,now,self.gestures.valid,ms)
            if not self.gestures.dragging:
                self.events.active_drag = None
            if recording_active:
                if self.gestures.valid:
                    finished = self.custom.feed_recording(
                        frame["hand"],frame.get("world"),w,h,now
                    )
                    if finished:
                        self._apply_saved_custom(finished)
                event = None
            if event:
                self.event(**event,source=source,ms=ms,origin="vision")
        if sensor or "accel" in frame:
            with self.motion.lock:
                before_samples = self.motion.samples
                shake = self.motion.feed(frame,now,source)
                if sensor:
                    self.motion_source = source
                    self.last_motion = self.motion.last
                    if self.motion.samples != before_samples:
                        stats.motion.add(now)
            if shake:
                self.event("shake",source,origin="motion")
        if "signal" in frame:
            name = frame["signal"]
            button = name in self.actions.labels and not manual
            return self.event(name,source,origin="button" if button else "manual")

    def _apply_saved_custom(self, finished):
        self.last_custom_saved = finished
        tid = finished.get("id")
        action = finished.get("action")
        if tid and action:
            try:
                self.actions.set_action(tid, action)
            except (ValueError, TypeError) as exc:
                self.error = f"自定义动作 {tid} 无效: {exc}"
        self.gestures.reset()

    def _preset_name(self):
        for name, vals in PRESETS.items():
            if self.gestures.enabled == set(vals):
                return name
        return "custom"

    def start_custom(self, payload):
        if not isinstance(payload, dict):
            raise ValueError("参数必须是对象")
        base_gesture = payload.get("base_gesture") or None
        if base_gesture is not None and base_gesture not in ALL:
            raise ValueError(f"未知内置手势: {base_gesture}")
        name = payload.get("name")
        if (not isinstance(name, str) or not name.strip()) and base_gesture:
            name = base_gesture
        if not isinstance(name, str) or not name.strip():
            raise ValueError("请输入手势名称")
        label = payload.get("label")
        if label is not None and not isinstance(label, str):
            raise ValueError("显示名称必须是字符串")
        duration = bounded(payload.get("duration", 2.5), 0.5, 10.0)
        raw_action = payload.get("action", "")
        action = "" if raw_action is None else validate_spec(raw_action)
        self.custom.start_recording(name.strip(), label=label, base_gesture=base_gesture,
                                    duration=duration, action=action)
        return self.custom.recording_status(time.monotonic())

    def cancel_custom(self):
        self.custom.cancel_recording()
        return self.custom.recording_status(time.monotonic())

    def bind_custom(self, gesture_id, raw_action):
        action = "" if raw_action is None else validate_spec(raw_action)
        self.custom.set_action(gesture_id, action)
        if action:
            self.actions.set_action(gesture_id, action)
        else:
            self.actions.restore_action(gesture_id)
        return self.custom.list_public()

    def delete_custom(self, gesture_id):
        deleted = self.custom.delete(gesture_id)
        if deleted:
            self.actions.restore_action(gesture_id)
        return deleted, self.custom.list_public()

    def configure(self, item):
        g,m,a = self.gestures,self.motion,self.actions
        a.configure(**item)
        with m.lock:
            if item.get("center"):
                m.center()
            if "reverse" in item:
                m.reverse = bool(item["reverse"])
            for key,low,high in [("dead",0,20),("full",25,120)]:
                if key in item:
                    setattr(m,key,bounded(item[key],low,high))
        if "trigger_mode" in item:
            g.set_trigger_mode(item["trigger_mode"])
            self.events.active_drag = None
        if "preset" in item:
            g.enabled = set(PRESETS[item["preset"]])
        if "gesture" in item:
            if item["gesture"] not in ALL:
                raise ValueError("未知手势")
            (g.enabled.add if item["enabled"] else g.enabled.discard)(item["gesture"])
        if "gesture" in item or "preset" in item:
            g.reset()
            self.events.active_drag = None
        for key,low,high in [("sensitivity",.5,2),("cooldown",.4,1.5)]:
            if key in item:
                setattr(g,key,bounded(item[key],low,high))
        if "dsu" in item:
            dest = item["dsu"].strip()
            if dest:
                ip,_,port = dest.partition(":")
                port = int(port or 26760)
                if not 1 <= port <= 65535:
                    raise ValueError("DSU 端口不正确")
                self.target = (str(ipaddress.IPv4Address(ip)),port)
                self.subscribe()
            else:
                self.target = None
        self.watchdog()

    def subscribe(self):
        if self.target:
            self.transports["dsu"].sendto(subscription(),self.target)

    def watchdog(self):
        with self.motion.lock:
            try:
                self.actions.steer(self.motion.read(time.monotonic())["steer"])
                self.error = ""
            except OSError as exc:
                self.error = str(exc)

    def monitor(self, stop):
        # Keep releases independent of file I/O, launching programs and WS traffic.
        while not stop.wait(.01):
            self.watchdog()

    async def tick(self):
        while True:
            await asyncio.sleep(2)
            self.subscribe()

    @contextlib.asynccontextmanager
    async def listening(self):
        loop = asyncio.get_running_loop()
        stop = threading.Event()
        worker = threading.Thread(target=self.monitor,args=(stop,),daemon=True)
        worker.start()
        task = None
        try:
            for key,parser in [("osc",parse_osc),("json",parse_json),("dsu",parse_dsu)]:
                try:
                    transport,_ = await loop.create_datagram_endpoint(
                        lambda k=key, p=parser: Receiver(self,k,p),local_addr=(self.ip,self.ports[key]))
                except OSError as exc:
                    raise OSError(f"UDP {key.upper()} 绑定 {self.ip}:{self.ports[key]} 失败（{exc}）") from exc
                self.transports[key] = transport
                self.ports[key] = transport.get_extra_info("sockname")[1]
            task = asyncio.create_task(self.tick())
            yield
        finally:
            stop.set()
            worker.join()
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            for transport in self.transports.values():
                transport.close()
            self.actions.configure(execute=False)
            self.watchdog()

    def state(self, mobile=False):
        now = time.monotonic()
        g,events = self.gestures,self.events
        if now-self.last_valid_hand > .23 and g.frames:
            events.active_drag = None
            g.reset()
        engine_fresh = now-self.last_engine_at < 5
        state = dict(type="state",ip=self.ip,ports=self.ports,
                     execute=self.actions.execute, motion=self.motion.read(now),
                     labels=self.actions.labels, error=self.error, last=self.serial,
                     round=self.round, saved=self.saved, session=self.session.progress(g.enabled),
                     hit=self.session.hit, active_drag=events.active_drag,
                     fsm=g.fsm_status(now), trigger_mode=g.trigger_mode,
                     engine=self.engine_name if engine_fresh else None,
                     has_3d=bool(self.has_3d and engine_fresh),
                     preset=self._preset_name(), cooldown=g.cooldown,
                     custom_gestures=self.custom.list_public(),
                     recording=self.custom.recording_status(now))
        if mobile:
            return state
        return dict(**state, url=self.mobile_url,
                    clients=dict(self.clients), stats=self.stats.read(now), probe=self.probe,
                    enabled=list(g.enabled), sensitivity=g.sensitivity,
                    arrows=self.actions.arrows, logs=list(events.gestures),latest=events.latest,
                    buttons=list(events.buttons), unknown_osc=list(self.unknown),
                    drag=events.drag,dsu="%s:%s"%self.target if self.target else "",
                    dragging=events.active_drag is not None,
                    hand=self.hand_source if now-self.last_hand_pkt < 1 else None,
                    valid_hand=g.valid and now-self.last_valid_hand <= .23,
                    sensor=self.motion_source if now-self.last_motion < 1 else None)

    async def message(self,msg,source,device):
        kind = msg.get("type")
        if kind == "ping":
            return dict(type="pong",id=msg["id"])
        if kind == "config":
            self.configure(msg)
        elif kind == "new":
            self.new_test()
            if not self.session.source and device in ("iphone","pad"):
                self.session = self.sender(source)
        elif kind == "save":
            snapshot = self.session.snapshot(self.gestures,msg.get("label",""))
            await asyncio.to_thread(append_snapshot,self.results,snapshot)
            self.saved += 1
            return dict(type="saved",label=snapshot["label"])
        elif device != "viewer" and kind == "custom_start":
            return dict(type="custom_recording", recording=self.start_custom(msg))
        elif device != "viewer" and kind == "custom_cancel":
            return dict(type="custom_recording", recording=self.cancel_custom())
        elif device != "viewer" and kind == "custom_bind":
            return dict(type="custom_updated",
                        custom_gestures=self.bind_custom(msg["id"], msg["action"]))
        elif device != "viewer" and kind == "custom_delete":
            _, items = self.delete_custom(msg["id"])
            return dict(type="custom_updated", custom_gestures=items)
        elif device != "viewer" and msg.get("round",self.round) == self.round:
            if kind == "probe":
                self.probe = dict(device=device, replies=int(msg["replies"]),
                                  timeouts=int(msg["timeouts"]),p95=msg.get("p95"))
            elif kind in ("rtt","timeout"):
                session = self.sessions.get(source)
                if session and session.last is not None and time.monotonic()-session.last <= 2:
                    stats = session.stats
                    if kind == "rtt":
                        stats.rtt.append(bounded(msg["ms"],0,60000))
                        stats.replies += 1
                    else:
                        stats.timeouts += 1
            else:
                frame = parse_json(msg)
                entry = self.ingest(frame,source,device=="dashboard")
                if "signal" in frame:
                    if entry:
                        return dict(type="receipt",**entry)
                    return dict(type="error",message="动作已禁用或不存在")
            if "sendDropped" in msg and source in self.sessions:
                self.sessions[source].stats.dropped = int(msg["sendDropped"])

    async def websocket(self, ws):
        await ws.accept()
        device = ws.query_params.get("device","dashboard")
        mobile = device != "dashboard"
        source = f"WS {device} {ws.client.host}:{ws.client.port}"
        lock = asyncio.Lock()

        async def send(data):
            async with lock:
                await ws.send_json(data)

        async def stream():
            while True:
                await send(self.state(mobile))
                await asyncio.sleep(.1 if mobile else .066)

        async def receive():
            while True:
                try:
                    msg = await ws.receive_json()
                except BAD as exc:
                    self.sender(source).stats.bad += 1
                    await send(dict(type="error",message=str(exc)))
                    continue
                try:
                    reply = await self.message(msg,source,device)
                except BAD + (OSError,) as exc:
                    self.sender(source).stats.bad += 1
                    reply = dict(type="error",message=str(exc))
                if reply:
                    await send(reply)

        tasks = []
        self.clients[device] += 1
        try:
            tasks.append(asyncio.create_task(stream()))
            tasks.append(asyncio.create_task(receive()))
            await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
        finally:
            self.clients[device] -= 1
            if not self.clients[device]:
                del self.clients[device]
            for task in tasks:
                task.cancel()
            self.pause(source,"hand")
            self.pause(source,"motion")
            self.sessions.pop(source,None)
            results = await asyncio.gather(*tasks,return_exceptions=True)
            with contextlib.suppress(WebSocketDisconnect,OSError,RuntimeError):
                await ws.close()
            for result in results:
                if isinstance(result,Exception) and not isinstance(
                        result,(WebSocketDisconnect,OSError,RuntimeError)):
                    raise result


def make_app(hub):
    qr_svg = None

    async def qr(request):
        nonlocal qr_svg
        if qr_svg:
            return qr_svg
        import qrcode
        code = qrcode.QRCode(border=3)
        code.add_data(hub.mobile_url)
        grid = code.get_matrix()
        path = "".join(f"M{x} {y}h1v1h-1z" for y,row in enumerate(grid)
                       for x,bit in enumerate(row) if bit)
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {len(grid)} {len(grid)}">'
               f'<rect width="100%" height="100%" fill="white"/><path d="{path}"/></svg>')
        qr_svg = Response(svg,media_type="image/svg+xml")
        return qr_svg

    async def page(request):
        name = "mobile" if request.url.path == "/mobile" else "dashboard"
        return Response((WEB/(name+".html")).read_bytes(),media_type="text/html",
                        headers={"Cache-Control":"no-store"})

    async def link_js(request):
        return FileResponse(WEB/"assets/link.js",media_type="application/javascript",
                            headers={"Cache-Control":"no-cache"})

    async def state(request):
        return JSONResponse(hub.state())

    async def snapshots(request):
        headers = {"Cache-Control":"no-store"}
        if hub.results.exists():
            return FileResponse(hub.results, media_type="application/x-ndjson",headers=headers)
        return Response("",headers=headers)

    async def ca(request):
        if not (CERTS/"ca.cer").exists():
            return Response("请先运行 python run_hub.py --gen-cert",404)
        return FileResponse(CERTS/"ca.cer",media_type="application/x-x509-ca-cert",filename="PhoneHub.cer")

    async def custom_list(request):
        return JSONResponse(dict(custom_gestures=hub.custom.list_public(),
                                 recording=hub.custom.recording_status(time.monotonic())))

    async def custom_start(request):
        try:
            body = await request.json()
            rec = hub.start_custom(body)
        except (ValueError, TypeError) as exc:
            return JSONResponse(dict(error=str(exc)), status_code=400)
        return JSONResponse(dict(recording=rec))

    async def custom_cancel(request):
        return JSONResponse(dict(recording=hub.cancel_custom()))

    async def custom_bind(request):
        try:
            body = await request.json()
        except ValueError as exc:
            return JSONResponse(dict(error=str(exc)), status_code=400)
        if not isinstance(body, dict) or "action" not in body:
            return JSONResponse(dict(error="请求体必须包含 action 字段"), status_code=400)
        gid = request.path_params["gesture_id"]
        try:
            items = hub.bind_custom(gid, body["action"])
        except KeyError:
            return JSONResponse(dict(error="未找到该自定义手势"), status_code=404)
        except (ValueError, TypeError) as exc:
            return JSONResponse(dict(error=str(exc)), status_code=400)
        return JSONResponse(dict(custom_gestures=items))

    async def custom_delete(request):
        gid = request.path_params["gesture_id"]
        deleted, items = hub.delete_custom(gid)
        if not deleted:
            return JSONResponse(dict(error="未找到该自定义手势"), status_code=404)
        return JSONResponse(dict(custom_gestures=items))

    app = Starlette(routes=[Route("/",page),Route("/mobile",page),Route("/assets/link.js",link_js),
                            Route("/state",state),
                            Route("/sessions",snapshots),
                            Route("/custom",custom_list),
                            Route("/custom/start",custom_start,methods=["POST"]),
                            Route("/custom/cancel",custom_cancel,methods=["POST"]),
                            Route("/custom/{gesture_id}/bind",custom_bind,methods=["POST"]),
                            Route("/custom/{gesture_id}",custom_delete,methods=["DELETE"]),
                            Route("/ca.cer",ca),Route("/qr.svg",qr),WebSocketRoute("/ws",hub.websocket)])
    app.mount("/assets",StaticFiles(directory=WEB/"assets"))
    return app
