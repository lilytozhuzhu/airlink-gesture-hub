"""Single-hand geometry, 3D angle fusion, One Euro smoothing, and refractory FSM."""
from collections import deque
from dataclasses import dataclass
from math import atan2, dist, isfinite, pi, remainder, sqrt

from .filters import LandmarkFilter

STATIC = """fist point_up victory three_fingers four_fingers open_palm thumbs_up
thumbs_down ok_sign pinch call_me""".split()
DYNAMIC = """push_forward pull_back grab_close release_open palm_flip swipe_left
swipe_right swipe_up swipe_down wave finger_hook hand_beckon circle_cw circle_ccw""".split()
ALL = STATIC + DYNAMIC + ["pinch_drag"]
PRESETS = {
    "core_12": (
        "fist open_palm victory thumbs_up thumbs_down ok_sign call_me "
        "swipe_left swipe_right push_forward pull_back grab_close"
    ).split(),
    "all_stress": list(ALL),
    "cockpit_core": """push_forward pull_back grab_close release_open palm_flip swipe_left
        swipe_right circle_cw circle_ccw finger_hook hand_beckon call_me pinch_drag""".split(),
    "low_false_positive": "call_me ok_sign palm_flip grab_close release_open wave finger_hook".split(),
}
CANNED_MAP = {
    "Closed_Fist": "fist",
    "Open_Palm": "open_palm",
    "Pointing_Up": "point_up",
    "Victory": "victory",
    "Thumb_Up": "thumbs_up",
    "Thumb_Down": "thumbs_down",
}
SINGLE = (1, 0, 0, 0)
_VALID_MODES = ("direct", "hover_clutch")


@dataclass(slots=True)
class Frame:
    t: float
    center: tuple
    scale: float
    span: float
    tip: tuple
    pinch: tuple
    pose: str
    fingers: tuple
    inside: bool
    world: list | None = None
    canned: dict | None = None
    handedness: str | None = None
    custom_pose: str | None = None
    raw_scale: float | None = None
    raw_span: float | None = None
    raw_inside: bool | None = None


def _cos3(a, b, c) -> float:
    dot = 0.0
    na = 0.0
    nb = 0.0
    for k in range(3):
        va = a[k] - b[k]
        vb = c[k] - b[k]
        dot += va * vb
        na += va * va
        nb += vb * vb
    denom = sqrt(na * nb)
    if denom <= 1e-12:
        return 0.0
    val = dot / denom
    return -1.0 if val < -1.0 else (1.0 if val > 1.0 else val)


def _valid_world(world):
    if not world or len(world) != 21:
        return None
    out = []
    for p in world:
        if len(p) < 3:
            return None
        x, y, z = float(p[0]), float(p[1]), float(p[2])
        if not (isfinite(x) and isfinite(y) and isfinite(z)):
            return None
        out.append((x, y, z))
    w_size = sum(dist(out[0], out[i]) for i in (5, 9, 17)) / 3.0
    if not isfinite(w_size) or w_size < 0.005:
        return None
    return out, w_size


def _classify_3d(w, w_size: float, sensitivity: float):
    def ext3(i: int) -> bool:
        pip_cos = _cos3(w[i], w[i + 1], w[i + 2])
        dip_cos = _cos3(w[i + 1], w[i + 2], w[i + 3])
        length = sum(dist(w[j], w[j + 1]) for j in range(i, i + 3)) + 1e-9
        ratio = dist(w[i], w[i + 3]) / length
        return (pip_cos < -0.58 and dip_cos < -0.45 and ratio > 0.80) or (
            ratio > 0.86 and dist(w[0], w[i + 3]) > dist(w[0], w[i + 1]) + 0.08 * w_size
        )

    fingers = tuple(ext3(i) for i in (5, 9, 13, 17))
    t_straight = _cos3(w[1], w[2], w[3]) < -0.55 and _cos3(w[2], w[3], w[4]) < -0.45
    thumb = (
        t_straight
        and dist(w[4], w[5]) > 0.36 * w_size
        and (dist(w[4], w[9]) > 0.56 * w_size or dist(w[4], w[17]) > 0.72 * w_size)
    )
    thumb_y = (w[4][1] - w[2][1]) / w_size
    d_ti = dist(w[4], w[8])
    pose = ""
    if d_ti < w_size * (0.24 + 0.12 * sensitivity) and all(fingers[1:]):
        pose = "ok_sign"
    elif d_ti < w_size * (0.18 + 0.10 * sensitivity) and (dist(w[4], w[0]) > 0.86 * w_size or fingers[0]):
        pose = "pinch"
    elif not any(fingers):
        if (abs(thumb_y) > 0.25 and dist(w[4], w[2]) > 0.35 * w_size
                and dist(w[4], w[5]) > 0.30 * w_size and dist(w[4], w[9]) > 0.48 * w_size):
            pose = "thumbs_up" if thumb_y < 0 else "thumbs_down"
        else:
            pose = "fist"
    elif fingers == (False, False, False, True) and thumb:
        pose = "call_me"
    elif all(fingers):
        pose = "open_palm" if thumb else "four_fingers"
    elif fingers == (True, False, False, False) and w[8][1] < w[5][1]:
        pose = "point_up"
    elif fingers == (True, True, False, False):
        pose = "victory"
    elif fingers == (True, True, True, False):
        pose = "three_fingers"
    return fingers, pose


def _classify_2d(p, size: float, sensitivity: float):
    def extended(i: int) -> bool:
        length = sum(dist(p[j], p[j + 1]) for j in range(i, i + 3))
        return (
            dist(p[i], p[i + 3]) > 0.78 * length
            and dist(p[0], p[i + 3]) > dist(p[0], p[i + 1]) + 0.09 * size
        )

    fingers = tuple(extended(i) for i in (5, 9, 13, 17))
    thumb = (
        dist(p[4], p[9]) > 0.72 * size
        and dist(p[4], p[2]) > 0.28 * size
        and dist(p[4], p[5]) > 0.39 * size
    )
    thumb_y = (p[4][1] - p[2][1]) / size
    contact = dist(p[4], p[8]) < size * (0.14 + 0.08 * sensitivity)
    pose = ""
    if contact and all(fingers[1:]):
        pose = "ok_sign"
    elif contact and (dist(p[4], p[0]) > 0.92 * size or fingers[0]):
        pose = "pinch"
    elif not any(fingers):
        if (
            abs(thumb_y) > 0.27
            and dist(p[4], p[2]) > 0.41 * size
            and dist(p[4], p[5]) > 0.34 * size
            and dist(p[4], p[9]) > 0.53 * size
        ):
            pose = "thumbs_up" if thumb_y < 0 else "thumbs_down"
        else:
            pose = "fist"
    elif fingers == (False, False, False, True) and thumb:
        pose = "call_me"
    elif all(fingers):
        pose = "open_palm" if thumb else "four_fingers"
    elif fingers == (True, False, False, False) and p[8][1] < p[5][1]:
        pose = "point_up"
    elif fingers == (True, True, False, False):
        pose = "victory"
    elif fingers == (True, True, True, False):
        pose = "three_fingers"
    return fingers, pose


def measure(points, now, sensitivity, frame_w=1, frame_h=1,
            world=None, canned=None, handedness=None, custom_pose=None):
    if len(points) != 21 or any(c <= 0 for x, y, c in points):
        return None
    screen = [q[:2] for q in points]
    unit = min(frame_w, frame_h)
    p = [(x * frame_w / unit, y * frame_h / unit) for x, y in screen]
    roots = [p[i] for i in (0, 5, 9, 17)]
    center = tuple(sum(axis) / 4 for axis in zip(*roots))
    # Use wrist-to-knuckle lengths, not the projected palm width alone.
    size = sum(dist(p[0], r) for r in roots[1:]) / 3
    if size < 0.025:
        return None
    # Signed palm area stays invariant under in-plane rotation.
    a, b = (p[5][i] - p[0][i] for i in range(2))
    c, d = (p[17][i] - p[0][i] for i in range(2))
    span = (a * d - b * c) / size**2
    inside = all(0.025 < v < 0.975 for i in (0, 5, 9, 17) for v in screen[i])
    world_info = _valid_world(world)
    if world_info is not None:
        w_pts, w_size = world_info
        fingers, pose = _classify_3d(w_pts, w_size, sensitivity)
    else:
        w_pts = None
        fingers, pose = _classify_2d(p, size, sensitivity)
    if custom_pose:
        pose = custom_pose
    elif isinstance(canned, dict) and canned.get("name") in CANNED_MAP:
        canned_thresh = max(0.50, min(0.85, 0.65 - (sensitivity - 1.0) * 0.12))
        if float(canned.get("score", 0.0)) >= canned_thresh:
            pose = CANNED_MAP[canned["name"]]
    pinch = tuple((x + y) / 2 for x, y in zip(p[4], p[8]))
    return Frame(now, center, size, span, p[8], pinch, pose, fingers, inside,
                 world=w_pts, canned=canned, handedness=handedness, custom_pose=custom_pose)


def circle(track, threshold):
    if len(track) < 6 or track[-1].fingers != SINGLE:
        return
    track = [f for f in track if f.fingers == SINGLE]
    if len(track) < 6:
        return
    dt = (track[-1].t - track[0].t) / (len(track) - 1)
    if len(track) < (6 if dt >= 0.075 else 8):
        return
    xs, ys = zip(*(f.tip for f in track))
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    if min(w, h) < threshold or min(w, h) < 0.48 * max(w, h):
        return
    cx, cy = min(xs) + w / 2, min(ys) + h / 2
    angles = [atan2(y - cy, x - cx) for x, y in zip(xs, ys)]
    turns = [remainder(b - a, 2 * pi) for a, b in zip(angles, angles[1:])]
    if abs(sum(turns)) > 5.35 and max(map(abs, turns)) < 2.3:
        return "circle_cw" if sum(turns) > 0 else "circle_ccw"


def reversals(xs, step):
    anchor = extreme = xs[0]
    direction = changes = 0
    for x in xs[1:]:
        if not direction:
            if abs(x - anchor) >= step:
                direction = 1 if x > anchor else -1
                extreme = x
        elif direction * (x - extreme) >= 0:
            extreme = x
        elif direction * (extreme - x) >= step:
            direction *= -1
            changes += 1
            extreme = x
    return changes


def _raw_palm(points, frame_w=1, frame_h=1):
    screen = [q[:2] for q in points]
    unit = min(frame_w, frame_h)
    p = [(x * frame_w / unit, y * frame_h / unit) for x, y in screen]
    roots = [p[i] for i in (0, 5, 9, 17)]
    size = sum(dist(p[0], r) for r in roots[1:]) / 3
    if size < 0.025:
        return None, None, False
    a, b = (p[5][i] - p[0][i] for i in range(2))
    c, d = (p[17][i] - p[0][i] for i in range(2))
    span = (a * d - b * c) / size**2
    inside = all(0.025 < v < 0.975 for i in (0, 5, 9, 17) for v in screen[i])
    return size, span, inside


def _scale_trending(track) -> bool:
    if len(track) < 4:
        return False
    scales = [f.raw_scale if f.raw_scale is not None else f.scale for f in track]
    s0, s1 = scales[0], scales[-1]
    if min(s0, s1) <= 1e-6 or abs(s1 / s0 - 1.0) < 0.10:
        return False
    direction = 1 if s1 > s0 else -1
    steps = [direction * (b - a) / s0 for a, b in zip(scales, scales[1:])]
    good_steps = sum(1 for d in steps if d > 0.004)
    bad_steps = sum(1 for d in steps if d < -0.025)
    return good_steps >= max(2, (len(steps) + 1) // 2) and bad_steps <= 1


def palm_motion(track, threshold):
    def _in(f):
        return f.inside if f.raw_inside is None else f.raw_inside
    def _sp(f):
        return f.span if f.raw_span is None else f.raw_span
    def _sc(f):
        return f.scale if f.raw_scale is None else f.raw_scale
    good = [f for f in track if _in(f) and abs(_sp(f)) > 0.36 and all(f.fingers)]
    if len(good) < max(4, len(track) - 1) or abs(_sp(good[0]) - _sp(good[-1])) > 0.28:
        return
    scales = [_sc(f) for f in good]
    n = 3 if len(scales) >= 6 else 2

    def median(values):
        a = sorted(values)
        return (a[0] + a[1]) / 2 if n == 2 else a[1]

    start, end = median(scales[:n]), median(scales[-n:])
    span = (good[-1].t - good[0].t) / (track[-1].t - track[0].t)
    required = 0.245 * threshold * span * (len(scales) - n) / (len(scales) - 1)
    if max(end / start, start / end) < 1 + required:
        return
    direction = 1 if end > start else -1
    steps = [direction * (b - a) / start for a, b in zip(scales, scales[1:])]
    if sum(d > 0.004 for d in steps) < 2 or sum(d < -0.025 for d in steps) > 1:
        return
    middle = median(scales[(len(scales) - n) // 2 :][:n])
    if min(start, end) * 0.97 <= middle <= max(start, end) * 1.03:
        return "push_forward" if direction > 0 else "pull_back"


def transitions(track):
    last = track[-1]
    if last.pose in ("open_palm", "four_fingers"):
        opened = next(i for i, f in enumerate(track) if all(f.fingers))
        if any(not any(f.fingers) for f in track[opened + 1 : -1]):
            yield "hand_beckon"
        if last.pose == "open_palm" and any(f.pose == "fist" for f in track):
            yield "release_open"
    if any(last.fingers):
        return
    j = len(track) - 1
    while j and not any(track[j - 1].fingers):
        j -= 1
    if not j:
        return
    i = j
    while i and track[i - 1].fingers == SINGLE:
        i -= 1
    if j - i >= 2 and track[j].t - track[i].t >= 0.09 and len(track) - j >= 2:
        yield "finger_hook"
    if last.pose == "fist" and last.t - track[j].t >= 0.095:
        for k in range(j - 1, 0, -1):
            if track[k].pose == track[k - 1].pose == "open_palm":
                if track[j].t - track[k].t <= 0.51:
                    yield "grab_close"
                return


def dynamic(track, sensitivity, enabled):
    first, last = track[0], track[-1]
    duration = last.t - first.t
    if duration < 0.235 or len(track) < 3 or last.pose == "pinch":
        return
    threshold = 1 / sensitivity
    if "palm_flip" in enabled and any(
        f.span * last.span < 0 and min(abs(f.span), abs(last.span)) > 0.4 for f in track
    ):
        return "palm_flip"
    for name in transitions(track):
        if name in enabled:
            return name
    if duration > 0.55:
        track = [f for f in track if last.t - f.t <= 0.55]
        duration = last.t - track[0].t
        if duration < 0.235 or len(track) < 3:
            return
    if "push_forward" in enabled or "pull_back" in enabled:
        name = palm_motion(track, threshold)
        if name in enabled:
            return name
    # Circle vs swipe mutual exclusion: single-index postures suppress swipes and wave.
    single_count = sum(1 for q in track if q.fingers == SINGLE or q.pose == "point_up")
    if last.fingers == SINGLE or last.pose == "point_up" or single_count * 2 >= len(track):
        return
    xs, ys = zip(*(f.center for f in track))
    dx, dy = xs[-1] - xs[0], ys[-1] - ys[0]
    turns = reversals(xs, 0.075 * threshold)
    if "wave" in enabled and turns >= 2 and max(ys) - min(ys) < 0.13:
        return "wave"
    prev = track[-2]
    stopped = dist(prev.center, last.center) <= 0.19 * (last.t - prev.t)
    travel = max(abs(dx), abs(dy))
    if travel <= 0.18 * threshold:
        return
    major = xs if abs(dx) > abs(dy) else ys
    steps = [abs(b - a) for a, b in zip(major, major[1:])]
    if max(steps) > 0.72 * travel:
        return
    if duration < 0.435 and not stopped and sum(steps) > 1.12 * travel:
        return
    if abs(dx) > max(0.18 * threshold, 1.5 * abs(dy)) and not turns:
        name = "swipe_right" if dx > 0 else "swipe_left"
        if name in enabled:
            return name
    if abs(dy) > max(0.18 * threshold, 1.5 * abs(dx)):
        name = "swipe_down" if dy > 0 else "swipe_up"
        if name in enabled:
            return name


class Gestures:
    def __init__(self, custom_store=None):
        self.custom_store = custom_store
        self.enabled = set(PRESETS["core_12"])
        self.sensitivity = 1.0
        self.cooldown = 0.85
        self.trigger_mode = "direct"
        self._filter_2d = LandmarkFilter(count=21, dims=2, min_cutoff=1.8, beta=5.0, d_cutoff=3.0)
        self._filter_3d = LandmarkFilter(count=21, dims=3, min_cutoff=1.6, beta=20.0, d_cutoff=3.0)
        self.reset()

    def reset(self):
        self.frames = deque(maxlen=128)
        self.ring = deque(maxlen=160)
        self.held = self.drag = None
        self.step = (0.0, 0.0)
        self.valid = self.dragging = False
        self.until = {}
        self.debounce = 0.0
        self.fsm_state = "IDLE"
        self.cooldown_until = 0.0
        self.neutral_required = False
        self.neutral_streak = 0
        self.ready_until = 0.0
        self.hover_since = None
        self.ready_suppress_palm = False
        self.last_triggered_pose = None
        self._last_motion_frame = None
        self._last_valid_t = None
        self._lost_streak = 0
        self._filter_2d.reset()
        self._filter_3d.reset()

    def set_trigger_mode(self, mode: str) -> None:
        if mode not in _VALID_MODES:
            raise ValueError("trigger_mode must be 'direct' or 'hover_clutch'")
        self.trigger_mode = mode
        self.hover_since = None
        self.ready_until = 0.0
        self.ready_suppress_palm = False
        if self.fsm_state == "READY":
            self.fsm_state = "IDLE"

    def fsm_status(self, now: float | None = None) -> dict:
        t = self._last_valid_t if now is None else float(now)
        if t is None:
            t = 0.0
        if t < self.cooldown_until or self.neutral_required:
            state = "COOLDOWN"
        elif self.trigger_mode == "hover_clutch" and t < self.ready_until:
            state = "READY"
        else:
            state = "IDLE"
        cooldown_left = max(0.0, self.cooldown_until - t)
        ready_left = max(0.0, self.ready_until - t) if state == "READY" else 0.0
        if state == "READY":
            hover_progress = 1.0
        elif state == "IDLE" and self.trigger_mode == "hover_clutch" and self.hover_since is not None:
            hover_progress = min(1.0, max(0.0, (t - self.hover_since) / 0.35))
        else:
            hover_progress = 0.0
        return {
            "state": state,
            "trigger_mode": self.trigger_mode,
            "cooldown_left": round(cooldown_left, 3),
            "ready_left": round(ready_left, 3),
            "hover_progress": round(hover_progress, 3),
            "neutral_required": self.neutral_required,
        }

    def _is_enabled(self, gesture_id: str) -> bool:
        store = self.custom_store
        if store is not None and store.has(gesture_id):
            tpl = store.templates.get(gesture_id) or {}
            base = tpl.get("base_gesture")
            return (base in self.enabled) if base else True
        return gesture_id in self.enabled

    def _handle_loss(self, now: float) -> None:
        self.valid = False
        self._lost_streak += 1
        self._filter_2d.reset()
        self._filter_3d.reset()
        self.hover_since = None
        if self.dragging:
            self.frames.clear()
            self.ring.clear()
            self.dragging = False
            self.drag = self.held = None
        elif self._lost_streak >= 2:
            self.frames.clear()
            self.ring.clear()
            self.drag = None
        if self.neutral_required and self._last_valid_t is not None and (now - self._last_valid_t) > 0.15:
            self.neutral_required = False
            self.neutral_streak = 0
        if now >= self.cooldown_until and not self.neutral_required:
            if self.trigger_mode != "hover_clutch" or now >= self.ready_until:
                self.fsm_state = "IDLE"

    def _pinch(self, f):
        if self.drag is None:
            self.drag = f.pinch
            self.step = (0.0, 0.0)
            return
        dx, dy = (a - b for a, b in zip(f.pinch, self.drag))
        if not self.dragging:
            px, py = self.step
            sx, sy = self.step = tuple(a - b for a, b in zip(f.pinch, self.frames[-2].pinch))
            if (
                dist(self.drag, f.pinch) < 0.14 * f.scale / self.sensitivity
                or px * sx + py * sy <= 0
                or sx * dx + sy * dy <= 0
            ):
                return
            self.dragging = True
            self.held = "pinch"
        elif dist(self.drag, f.pinch) < 0.006 * f.scale:
            return
        self.drag = f.pinch
        return dict(name="pinch_drag", dx=dx, dy=dy)

    def _trigger(self, event: str, pose: str, now: float) -> dict:
        self.held = pose
        self.last_triggered_pose = pose
        self.cooldown_until = now + self.cooldown
        self.until[event] = self.cooldown_until
        self.debounce = self.cooldown_until
        self.neutral_required = True
        self.neutral_streak = 0
        self.ready_until = 0.0
        self.hover_since = None
        self.ready_suppress_palm = False
        self.fsm_state = "COOLDOWN"
        self.frames.clear()
        self.ring.clear()
        return dict(name=event)

    def feed(self, points, now, frame_w=1, frame_h=1, camera_off=False,
             world=None, canned=None, handedness=None):
        if camera_off:
            self.reset()
            return None
        history = self.frames
        if self._last_valid_t is not None and (now - self._last_valid_t) > 0.23:
            history.clear()
            self.ring.clear()
            self.held = self.drag = None
            self.dragging = False
            self.hover_since = None
            self._last_motion_frame = None
            self._filter_2d.reset()
            self._filter_3d.reset()
            if self.neutral_required:
                self.neutral_required = False
                self.neutral_streak = 0
            if now >= self.cooldown_until and (
                self.trigger_mode != "hover_clutch" or now >= self.ready_until
            ):
                self.fsm_state = "IDLE"
        if not points or len(points) != 21 or any(c <= 0 for x, y, c in points):
            self._handle_loss(now)
            return None
        raw_scale, raw_span, raw_inside = _raw_palm(points, frame_w, frame_h)
        if raw_scale is None:
            self._handle_loss(now)
            return None
        s_points = self._filter_2d.filter(points, now)
        s_world = self._filter_3d.filter(world, now) if (world and len(world) == 21) else None
        custom_pose = None
        store = self.custom_store
        if store is not None and store.templates:
            matched_id, _ = store.match(s_points, world=s_world, frame_w=frame_w,
                                        frame_h=frame_h, sensitivity=self.sensitivity)
            if matched_id:
                custom_pose = matched_id
        f = measure(s_points, now, self.sensitivity, frame_w, frame_h,
                    world=s_world, canned=canned, handedness=handedness, custom_pose=custom_pose)
        if f is None:
            self._handle_loss(now)
            return None
        f.raw_scale = raw_scale
        f.raw_span = raw_span
        f.raw_inside = raw_inside
        self.valid = True
        self._lost_streak = 0
        prev_valid_t = self._last_valid_t
        self._last_valid_t = now
        if now < self.cooldown_until:
            self.fsm_state = "COOLDOWN"
            history.clear()
            self.ring.clear()
            self.hover_since = None
            self.dragging = False
            self.drag = None
            self._last_motion_frame = f
            return None
        if self.neutral_required:
            self.fsm_state = "COOLDOWN"
            history.clear()
            self.ring.clear()
            self.hover_since = None
            if prev_valid_t is not None and (now - prev_valid_t) > 0.15:
                self.neutral_required = False
                self.neutral_streak = 0
                self.fsm_state = "IDLE"
                self._last_motion_frame = f
                return None
            prev_m = self._last_motion_frame
            self._last_motion_frame = f
            if prev_m is not None:
                dt = now - prev_m.t
                if dt > 0.001:
                    c_vel = dist(f.center, prev_m.center) / dt
                    s_vel = abs(f.scale / max(prev_m.scale, 1e-6) - 1.0) / dt
                    if c_vel < 0.22 and s_vel < 0.45:
                        self.neutral_streak += 1
                    else:
                        self.neutral_streak = 0
            if self.neutral_streak >= 2:
                self.neutral_required = False
                self.neutral_streak = 0
                self.fsm_state = "IDLE"
            return None
        self._last_motion_frame = f
        if self.dragging and f.pose != "pinch":
            history.clear()
            self.ring.clear()
            self.dragging = False
            self.drag = self.held = None
        while history and now - history[0].t > 0.72:
            history.popleft()
        while self.ring and now - self.ring[0].t > 1.05:
            self.ring.popleft()
        if not history or history[-1].pose != f.pose:
            self.drag = None
        history.append(f)
        if self.held is not None:
            tail = list(history)[-3:]
            if sum(1 for q in tail if q.pose != self.held) >= 2:
                self.held = None
        if f.fingers != SINGLE and self.ring and self.ring[-1].fingers != SINGLE:
            self.ring.clear()
        self.ring.append(f)
        if self.trigger_mode == "hover_clutch":
            if self.fsm_state == "READY" and now >= self.ready_until:
                self.fsm_state = "IDLE"
                self.ready_until = 0.0
                self.hover_since = None
                self.ready_suppress_palm = False
            if self.fsm_state != "READY":
                self.fsm_state = "IDLE"
                prev = history[-2] if len(history) >= 2 else None
                dt = (now - prev.t) if prev is not None else 0.0
                speed = (dist(f.center, prev.center) / dt) if (prev is not None and dt > 0.001) else 0.0
                if f.pose == "open_palm" and abs(f.span) > 0.30 and speed < 0.25:
                    if self.hover_since is None:
                        self.hover_since = now
                    elif (now - self.hover_since) >= 0.35:
                        self.fsm_state = "READY"
                        self.ready_until = now + 2.5
                        self.hover_since = None
                        self.ready_suppress_palm = True
                        self.held = "open_palm"
                        history.clear()
                        history.append(f)
                        self.ring.clear()
                else:
                    self.hover_since = None
                return None
            if self.ready_suppress_palm and f.pose != "open_palm":
                self.ready_suppress_palm = False
        else:
            self.fsm_state = "IDLE"
        if f.pose == "pinch" and "pinch_drag" in self.enabled:
            delta = self._pinch(f)
            if delta or self.dragging:
                return delta
        track = list(history)
        event = circle(self.ring, 0.11 / self.sensitivity)
        if event not in self.enabled:
            event = dynamic(track, self.sensitivity, self.enabled)
        if event:
            return self._trigger(event, f.pose, now)
        if (f.pose and self._is_enabled(f.pose) and self.held != f.pose
                and not (self.trigger_mode == "hover_clutch" and self.ready_suppress_palm and f.pose == "open_palm")
                and not (f.pose in ("open_palm", "four_fingers") and _scale_trending(track))
                and (now - track[0].t) >= 0.29):
            start = max(i for i, q in enumerate(track) if now - q.t >= 0.29)
            window = track[start:]
            if len(window) >= 3:
                agree = [q for q in window if q.pose == f.pose]
                f_sc = f.raw_scale if f.raw_scale is not None else f.scale
                if (len(agree) * 4 >= len(window) * 3 and dist(window[0].center, f.center) < 0.05
                        and all(dist(q.center, f.center) < 0.045 and dist(q.tip, f.tip) < 0.06
                                and abs((q.raw_scale if q.raw_scale is not None else q.scale) / f_sc - 1.0) < 0.10
                                for q in agree)):
                    return self._trigger(f.pose, f.pose, now)
        return None
