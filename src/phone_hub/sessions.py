"""Per-sender measurements and small, append-only comparison records."""
from collections import Counter, deque
import json
import time

from .gestures import ALL
from .network_diag import Stats


def default_label(source, hand=False):
    if source.startswith("WS iphone "):
        return "iPhone-Safari"
    if source.startswith("WS "):
        return "Pad-Web"
    if source.startswith("osc ") and hand:
        return "iPhone-TrackOSC"
    if source.startswith("dsu "):
        return "iPhone-DSU"
    return "iPhone-ZIGSIM" if source else "等待输入"


class Session:
    def __init__(self, source="", label=""):
        self.source = source
        self.label = label or default_label(source)
        self.stats = Stats()
        self.settings = {}
        self.hits = Counter()
        self.hit = None
        self.started = None
        self.last = None

    def sample(self, frame, now):
        if self.started is None:
            self.started = now
            self.label = default_label(self.source,"hand" in frame)
        self.last = now
        if "hand" in frame:
            for key in ("frame_w","frame_h","mirror","orientation","delegate","engine","handedness"):
                if key in frame and frame[key] is not None:
                    self.settings[key] = frame[key]

    def progress(self, enabled):
        remaining = [name for name in ALL if not self.hits[name]]
        return dict(label=self.label, coverage=len(self.hits), hits=dict(self.hits),
                    remaining=remaining, suggestion=next((k for k in remaining if k in enabled),None))

    def snapshot(self, gestures, label=""):
        stats = self.stats.read(time.monotonic(),summary=True)
        web = self.source.startswith("WS ")
        scene = ("手势 + 体感" if stats["hand_frames"] and stats["motion_frames"]
                 else "手势" if stats["hand_frames"] else "体感" if stats["motion_frames"] else None)
        return dict(saved_at=time.strftime("%Y-%m-%d %H:%M:%S"),
                    scene=scene,
                    label=label.strip()[:64] or self.label, web=web if self.started is not None else None,
                    duration_s=round(self.last-self.started,1) if self.started is not None else 0,
                    coverage=len(self.hits) if stats["hand_frames"] else None,
                    hits=dict(self.hits), stats=stats,
                    settings=dict(self.settings,sensitivity=gestures.sensitivity,
                                  cooldown=gestures.cooldown,enabled=sorted(gestures.enabled),
                                  trigger_mode=gestures.trigger_mode,
                                  engine=self.settings.get("engine")))


def append_snapshot(path, snapshot):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(snapshot,ensure_ascii=False,separators=(",",":"))+"\n")


class Events:
    def __init__(self):
        self.gestures = deque(maxlen=64)
        self.buttons = deque(maxlen=16)
        self.active_drag = None
        self.drag = [0.,0.]
        self.latest = {}

    def record(self, entry, session):
        name, origin = entry["name"], entry["origin"]
        vision = origin == "vision"
        builtin = name in ALL
        drag = name == "pinch_drag" and vision and builtin
        if vision and builtin and (not drag or self.active_drag is None):
            session.hits[name] += 1
            session.hit = entry
        elif vision and not builtin:
            session.hit = entry
        if builtin or vision:
            self.latest[name] = [entry["id"],entry["ms"],origin]
        if drag:
            if self.active_drag is None:
                self.active_drag = dict(entry,frames=0,dx=0.,dy=0.)
            current = self.active_drag
            current["frames"] += 1
            for i,key in enumerate(("dx","dy")):
                current[key] += entry[key]
                self.drag[i] = max(-1,min(1,self.drag[i]+entry[key]))
        elif origin == "button":
            previous = self.buttons[0] if self.buttons else None
            same = ("name","source","result")
            count = 1
            if previous and all(previous[k]==entry[k] for k in same):
                count += self.buttons.popleft()["count"]
            self.buttons.appendleft(dict(entry,count=count))
        else:
            self.gestures.appendleft(entry)
