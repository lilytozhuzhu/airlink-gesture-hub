"""Comprehensive Plan A Full Edition regression and contract tests."""
import json
import math
from pathlib import Path
import subprocess
import tempfile
import unittest

from phone_hub.actions import ROOT
from phone_hub.custom_gestures import CustomGestureStore
from phone_hub.filters import LandmarkFilter, OneEuroScalar
from phone_hub.gestures import ALL, PRESETS, Gestures, measure
from phone_hub.motion import Motion
from phone_hub.server import Hub
from test_gestures import skeleton


def all_gestures():
    g = Gestures()
    g.enabled = set(ALL)
    return g


def rotate_3d(pts, yaw=0.0, pitch=0.0):
    """Rotate 3D points around Y (yaw) then X (pitch) to simulate tilted palm."""
    cy, sy = math.cos(yaw), math.sin(yaw)
    cx, sx = math.cos(pitch), math.sin(pitch)
    out = []
    for x, y, z in pts:
        x1 = cy * x + sy * z
        z1 = -sy * x + cy * z
        y2 = cx * y - sx * z1
        z2 = sx * y + cx * z1
        out.append((x1, y2, z2))
    return out


def skeleton_3d(pose="open_palm", yaw=0.0, pitch=0.0, scale=0.06, gap=None,
                x=0.5, y=0.52, pscale=0.16, flip=1):
    """Return consistent (points_2d, world_3d) for realistic tilted/foreshortened poses."""
    # Base local coordinates in palm units (y down in MediaPipe image/world coords).
    p = [(0.0, 0.88, 0.0), (-0.32, 0.65, -0.02), (-0.55, 0.43, -0.04)]
    count = dict(point_up=1, victory=2, sword=2, three_fingers=3,
                 four_fingers=4, open_palm=4).get(pose, 0)
    # Default MCP X positions: index=-0.46, middle=-0.14, ring=0.16, pinky=0.45.
    # For sword ("双指并拢"), shift index & middle straight fingers close together.
    if pose == "sword":
        idx_gap = 0.14 if gap is None else gap
        xs_straight = (-0.30 - idx_gap * 0.5, -0.30 + idx_gap * 0.5, 0.16, 0.45)
        xs_base = (-0.30 - idx_gap * 0.5, -0.30 + idx_gap * 0.5, 0.16, 0.45)
    elif pose == "victory" and gap is not None:
        xs_straight = (-0.30 - gap * 0.5, -0.30 + gap * 0.5, 0.16, 0.45)
        xs_base = (-0.46, -0.14, 0.16, 0.45)
    elif pose == "victory":
        xs_straight = (-0.58, -0.02, 0.16, 0.45)
        xs_base = (-0.46, -0.14, 0.16, 0.45)
    else:
        xs_straight = (-0.46, -0.14, 0.16, 0.45)
        xs_base = (-0.46, -0.14, 0.16, 0.45)

    # Default tucked thumb across palm.
    p.extend([(-0.35, 0.38, -0.05), (-0.16, 0.36, -0.06)])
    for i, (ub, us) in enumerate(zip(xs_base, xs_straight)):
        straight = i < count or (pose == "call_me" and i == 3) or (pose == "ok_sign" and i > 0)
        if straight:
            p.extend([
                (ub, 0.0, 0.0),
                (ub + (us - ub) * 0.45, -0.45, 0.0),
                (ub + (us - ub) * 0.75, -0.75, 0.0),
                (us, -1.04, 0.0),
            ])
        else:
            # Real 3D curled finger bends forward in Z (not merely 2D overlap).
            p.extend([
                (ub, 0.0, 0.0),
                (ub, -0.22, -0.18),
                (ub, -0.05, -0.30),
                (ub, 0.22, -0.22),
            ])
    if pose in ("call_me", "open_palm"):
        p[3:5] = [(-0.78, 0.26, -0.04), (-1.10, 0.15, -0.04)]
    if pose in ("thumbs_up", "thumbs_down"):
        sign = 1.0 if pose == "thumbs_down" else -1.0
        p[3:5] = [(-0.80, 0.43 + 0.40 * sign, -0.02), (-0.97, 0.43 + 0.80 * sign, -0.02)]
    if pose in ("ok_sign", "pinch"):
        p[4] = p[8] = (-0.59, -0.38, -0.08)

    rot = rotate_3d([(flip * a, b, c) for a, b, c in p], yaw=yaw, pitch=pitch)
    world = [(a * scale, b * scale, c * scale) for a, b, c in rot]
    pts2d = [(x + pscale * a, y + pscale * b, 1.0) for a, b, _ in rot]
    return pts2d, world


class TestOneEuroFilter(unittest.TestCase):
    def test_jitter_reduction_and_fast_ramp_low_lag(self):
        flt = OneEuroScalar(min_cutoff=1.2, beta=0.8, d_cutoff=1.0)
        raw_rest = [0.5 + (0.02 if i % 2 == 0 else -0.02) for i in range(40)]
        smooth_rest = [flt.filter(v, i * 0.033) for i, v in enumerate(raw_rest)]
        raw_std = math.sqrt(sum((v - 0.5) ** 2 for v in raw_rest[10:]) / 30)
        smooth_std = math.sqrt(sum((v - 0.5) ** 2 for v in smooth_rest[10:]) / 30)
        self.assertLess(smooth_std, raw_std * 0.45)

        fast = OneEuroScalar(min_cutoff=1.8, beta=4.0, d_cutoff=1.0)
        out = [fast.filter(i * 0.04, i * 0.033) for i in range(15)]
        self.assertLess(abs(out[-1] - 14 * 0.04), 0.05)

    def test_dt_zero_gap_reset_backward_and_nan(self):
        flt = OneEuroScalar()
        self.assertEqual(flt.filter(1.0, 0.0), 1.0)
        self.assertEqual(flt.filter(9.0, 0.0), 1.0)  # dt == 0 keeps previous estimate
        self.assertEqual(flt.filter(5.0, 0.5), 5.0)  # dt > 0.25 resets cleanly
        self.assertEqual(flt.filter(2.0, 0.4), 2.0)  # backward clock resets cleanly
        nan_out = flt.filter(float("nan"), 0.44)
        self.assertTrue(math.isnan(nan_out))
        self.assertEqual(flt.filter(3.0, 0.48), 3.0)  # clean recovery after NaN

    def test_landmark_zero_confidence_resets_joint(self):
        lf = LandmarkFilter(count=21, dims=2)
        base = [(0.5, 0.5, 1.0)] * 21
        lf.filter(base, 0.0)
        moved = list(base)
        moved[8] = (0.7, 0.7, 1.0)
        mid = lf.filter(moved, 0.04)
        self.assertLess(mid[8][0], 0.7)  # smoothed between 0.5 and 0.7
        occluded = list(base)
        occluded[8] = (0.0, 1.0, 0.0)
        out = lf.filter(occluded, 0.08)
        self.assertEqual(out[8], (0.0, 1.0, 0.0))  # passed verbatim
        reappear = list(base)
        reappear[8] = (0.2, 0.3, 1.0)
        rec = lf.filter(reappear, 0.12)
        self.assertAlmostEqual(rec[8][0], 0.2)  # joint filter was reset, no stale lag


class TestRound6BurstAndRecoil(unittest.TestCase):
    def test_round6_burst_at_most_one_event_per_refractory(self):
        g = all_gestures()
        self.assertEqual(g.cooldown, 0.85)
        seq = (
            [skeleton(x=0.5 + 0.14 * math.sin(i / 10 * math.tau * 1.6)) for i in range(11)]
            + [skeleton("point_up", x=0.5 + 0.12 * math.cos(i * math.tau / 10),
                        y=0.52 + 0.12 * math.sin(i * math.tau / 10)) for i in range(11)]
            + [skeleton(x=0.30 + 0.04 * i) for i in range(10)]
            + [skeleton(scale=0.115 + 0.01 * i) for i in range(10)]
            + [skeleton(scale=0.205 - 0.01 * i) for i in range(10)]
        )
        events = []
        for i, p in enumerate(seq):
            t = i * 0.04
            ev = g.feed(p, t)
            if ev:
                events.append((t, ev["name"]))
        self.assertTrue(len(events) >= 1)
        for (t1, _), (t2, _) in zip(events, events[1:]):
            self.assertGreaterEqual(t2 - t1, 0.85 - 1e-9)
        for t0, _ in events:
            in_window = [e for t, e in events if t0 <= t < t0 + 0.85]
            self.assertEqual(len(in_window), 1)

    def test_push_then_immediate_recoil_never_fires_pull_back(self):
        g = all_gestures()
        push = [skeleton(scale=0.115 + 0.08 * (i / 12)) for i in range(13)]
        recoil = push[::-1]
        events = []
        for i, p in enumerate(push + recoil):
            ev = g.feed(p, i * 0.04)
            if ev:
                events.append(ev["name"])
        self.assertEqual(events, ["push_forward"])

    def test_neutral_return_required_after_cooldown(self):
        g = all_gestures()
        g.cooldown = 0.4
        hit = []
        t = 0.0
        for _ in range(10):
            ev = g.feed(skeleton("open_palm"), t)
            if ev:
                hit.append((t, ev["name"]))
            t += 0.04
        self.assertEqual([e for _, e in hit], ["open_palm"])
        # Keep moving fast well past the 0.4s cooldown; neutral lock must stay engaged.
        for i in range(16):
            x = 0.35 + 0.03 * (i % 6)
            ev = g.feed(skeleton("open_palm", x=x), t)
            self.assertIsNone(ev)
            t += 0.04
        self.assertEqual(g.fsm_status(t)["state"], "COOLDOWN")
        self.assertTrue(g.fsm_status(t)["neutral_required"])
        # Hold still until One Euro settles -> unlocks cleanly back to IDLE.
        for _ in range(8):
            g.feed(skeleton("open_palm", x=0.5), t)
            t += 0.04
        self.assertEqual(g.fsm_status(t)["state"], "IDLE")
        self.assertFalse(g.fsm_status(t)["neutral_required"])


class TestCircleVsSwipeProtection(unittest.TestCase):
    def test_circle_cw_and_ccw_no_swipe_hijack(self):
        for preset_name in ("all_stress", "cockpit_core"):
            for fps in (30, 15, 10):
                for name, sign in (("circle_cw", 1), ("circle_ccw", -1)):
                    n = round(0.8 * fps)
                    path = [
                        skeleton("point_up", x=0.5 + 0.115 * math.cos(i * math.tau / n),
                                 y=0.52 + sign * 0.115 * math.sin(i * math.tau / n))
                        for i in range(n + 1)
                    ]
                    g = Gestures()
                    g.enabled = set(PRESETS[preset_name])
                    hits = [e["name"] for i, p in enumerate(path) if (e := g.feed(p, i / fps))]
                    with self.subTest(preset=preset_name, fps=fps, name=name):
                        self.assertEqual(hits, [name])

    def test_single_index_linear_motion_not_hijacked_as_swipe(self):
        g = all_gestures()
        path = [skeleton("point_up", x=0.30 + i * 0.03) for i in range(13)]
        hits = [e["name"] for i, p in enumerate(path) if (e := g.feed(p, i * 0.04))]
        self.assertFalse(set(hits) & {"swipe_left", "swipe_right", "swipe_up", "swipe_down", "wave"})


class TestWorld3DAndCannedFusion(unittest.TestCase):
    def test_tilted_palm_3d_poses_and_no_four_fingers_misread(self):
        for yaw, pitch in ((0.0, 0.0), (0.45, 0.55), (-0.4, 0.65)):
            pts, world = skeleton_3d("open_palm", yaw=yaw, pitch=pitch)
            frame = measure(pts, 0.0, 1.0, world=world)
            self.assertEqual(frame.pose, "open_palm")
            for pose in ("thumbs_down", "ok_sign", "three_fingers", "call_me"):
                p2, w3 = skeleton_3d(pose, yaw=yaw, pitch=pitch)
                g = all_gestures()
                hits = [
                    e["name"]
                    for i in range(12)
                    if (e := g.feed(p2, i * 0.04, world=w3))
                ]
                with self.subTest(yaw=yaw, pitch=pitch, pose=pose):
                    self.assertEqual(hits, [pose])

    def test_canned_fusion_high_vs_low_confidence(self):
        pts, world = skeleton_3d("four_fingers")
        hi = measure(pts, 0.0, 1.0, world=world, canned={"name": "Open_Palm", "score": 0.85})
        self.assertEqual(hi.pose, "open_palm")
        lo = measure(pts, 0.0, 1.0, world=world, canned={"name": "Open_Palm", "score": 0.35})
        self.assertEqual(lo.pose, "four_fingers")
        for canned_name, expected in (
            ("Closed_Fist", "fist"),
            ("Open_Palm", "open_palm"),
            ("Pointing_Up", "point_up"),
            ("Victory", "victory"),
            ("Thumb_Up", "thumbs_up"),
            ("Thumb_Down", "thumbs_down"),
        ):
            f = measure(pts, 0.0, 1.0, canned={"name": canned_name, "score": 0.90})
            self.assertEqual(f.pose, expected)


class TestHoverClutchMode(unittest.TestCase):
    def test_idle_wave_ignored_then_hover_ready_single_hit_cooldown(self):
        g = all_gestures()
        g.set_trigger_mode("hover_clutch")
        t = 0.0
        # Idle waving/swiping/fist must emit nothing.
        for seq in (
            [skeleton(x=0.3 + 0.03 * i) for i in range(13)],
            [skeleton("fist")] * 12,
            [skeleton(x=0.5 + 0.14 * math.sin(i / 10 * math.tau * 1.5)) for i in range(13)],
        ):
            for p in seq:
                self.assertIsNone(g.feed(p, t))
                t += 0.04
        self.assertEqual(g.fsm_status(t)["state"], "IDLE")

        # Brief open_palm (<0.35s) does NOT arm READY.
        for _ in range(5):
            self.assertIsNone(g.feed(skeleton("open_palm"), t))
            t += 0.04
        self.assertEqual(g.fsm_status(t)["state"], "IDLE")
        self.assertGreater(g.fsm_status(t)["hover_progress"], 0.0)
        self.assertIsNone(g.feed(skeleton("fist"), t))
        t += 0.04
        self.assertEqual(g.fsm_status(t)["hover_progress"], 0.0)

        # Hold open_palm >= 0.35s -> READY.
        for _ in range(11):
            self.assertIsNone(g.feed(skeleton("open_palm"), t))
            t += 0.04
        st = g.fsm_status(t)
        self.assertEqual(st["state"], "READY")
        self.assertGreater(st["ready_left"], 2.0)

        # Swipe right smoothly from center in READY triggers exactly 1 hit and enters COOLDOWN.
        hits = []
        for i in range(13):
            ev = g.feed(skeleton("open_palm", x=0.50 + 0.028 * i), t)
            if ev:
                hits.append(ev["name"])
            t += 0.04
        self.assertEqual(hits, ["swipe_right"])
        self.assertEqual(g.fsm_status(t)["state"], "COOLDOWN")

    def test_ready_timeout_returns_to_idle(self):
        g = all_gestures()
        g.set_trigger_mode("hover_clutch")
        t = 0.0
        for _ in range(11):
            g.feed(skeleton("open_palm"), t)
            t += 0.04
        self.assertEqual(g.fsm_status(t)["state"], "READY")
        # Stay idle holding the suppressed open_palm past the 2.5s activation window.
        for _ in range(70):
            self.assertIsNone(g.feed(skeleton("open_palm"), t))
            t += 0.04
        self.assertEqual(g.fsm_status(t)["state"], "IDLE")


class TestCustomGesturesAndCalibration(unittest.TestCase):
    def test_sword_fingers_vs_victory_3d_2d_reload_calibrate_and_delete(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            store_path = Path(tmp) / "custom_gestures.json"
            sword_2d, sword_3d = skeleton_3d("sword", gap=0.14)
            victory_2d, victory_3d = skeleton_3d("victory", gap=0.62)

            store = CustomGestureStore(store_path)
            store.start_recording("双指并拢", label="双指并拢", duration=0.8, now=0.0)
            finished = None
            for i in range(25):
                res = store.feed_recording(sword_2d, sword_3d, 1, 1, i * 0.04)
                if res is not None:
                    finished = res
                    break
            self.assertIsNotNone(finished)
            gid = finished["id"]
            self.assertTrue(finished["has_3d"])

            # 3D match distinguishes sword from victory cleanly.
            self.assertEqual(store.match(sword_2d, world=sword_3d)[0], gid)
            self.assertIsNone(store.match(victory_2d, world=victory_3d)[0])

            # 2D fallback (world=None) also distinguishes sword from victory!
            self.assertEqual(store.match(sword_2d, world=None)[0], gid)
            self.assertIsNone(store.match(victory_2d, world=None)[0])

            # Persistence across reload.
            reloaded = CustomGestureStore(store_path)
            self.assertTrue(reloaded.has(gid))
            self.assertEqual(reloaded.match(sword_2d, world=sword_3d)[0], gid)

            # In Gestures pipeline: sword triggers custom gesture; victory still triggers victory.
            g = Gestures(custom_store=reloaded)
            sword_hits = [e["name"] for i in range(12) if (e := g.feed(sword_2d, i * 0.04, world=sword_3d))]
            self.assertEqual(sword_hits, [gid])
            g.reset()
            vic_hits = [e["name"] for i in range(12) if (e := g.feed(victory_2d, i * 0.04, world=victory_3d))]
            self.assertEqual(vic_hits, ["victory"])

            # Calibrate built-in ok_sign using base_gesture and respect enabled switch.
            ok_2d, ok_3d = skeleton_3d("ok_sign", yaw=0.25)
            cal = reloaded.upsert_from_samples("ok_sign", [], [], label="ok_sign", base_gesture="ok_sign") if False else None
            reloaded.start_recording("ok_sign", label="我的OK", base_gesture="ok_sign", duration=0.5, now=0.0)
            for i in range(15):
                reloaded.feed_recording(ok_2d, ok_3d, 1, 1, i * 0.04)
            g.enabled.discard("ok_sign")
            self.assertEqual([e["name"] for i in range(12) if (e := g.feed(ok_2d, i * 0.04, world=ok_3d))], [])
            g.reset()
            g.enabled.add("ok_sign")
            self.assertEqual([e["name"] for i in range(12) if (e := g.feed(ok_2d, i * 0.04, world=ok_3d))], ["ok_sign"])

            # Insufficient samples fail cleanly without deleting existing templates.
            reloaded.start_recording("bad_short", duration=0.5, now=0.0)
            for i in range(3):
                reloaded.feed_recording(sword_2d, sword_3d, 1, 1, i * 0.04)
            status = reloaded.recording_status(now=0.6)
            self.assertFalse(status["active"])
            self.assertFalse(status["last_result"]["ok"])
            self.assertTrue(reloaded.has(gid))

            # Bind hotkey and trigger through Hub, then delete cleanly.
            keys = []
            h = Hub("127.0.0.1", dict.fromkeys(("http", "osc", "json", "dsu"), 0),
                    results=Path(tmp) / "sessions.jsonl", custom_path=store_path)
            h.actions.key = lambda *a: keys.append(a)
            h.configure(dict(execute=True))
            h.bind_custom(gid, "ctrl+e")
            h.event(gid, "WS iphone 127.0.0.1:0", origin="vision")
            self.assertEqual(keys, [("ctrl", True), ("e", True), ("e", False), ("ctrl", False)])
            deleted, remaining = h.delete_custom(gid)
            self.assertTrue(deleted)
            self.assertFalse(any(t["id"] == gid for t in remaining))


class TestMajorityVoting(unittest.TestCase):
    def test_single_flicker_tolerated_and_noisy_split_rejected(self):
        # 1-frame flicker inside steady hold is tolerated.
        seq = [skeleton("open_palm")] * 4 + [skeleton("four_fingers")] + [skeleton("open_palm")] * 6
        g = all_gestures()
        self.assertEqual([e["name"] for i, p in enumerate(seq) if (e := g.feed(p, i * 0.04))], ["open_palm"])

        # 50/50 split between open_palm and four_fingers must be rejected.
        split = [skeleton("open_palm" if i % 2 == 0 else "four_fingers") for i in range(20)]
        g2 = all_gestures()
        self.assertEqual([e["name"] for i, p in enumerate(split) if (e := g2.feed(p, i * 0.04))], [])


class TestPlatformGravityAlignment(unittest.TestCase):
    def test_android_vs_ios_gravity_sign_matches_motion_steering(self):
        # Execute the real platformGravitySign from web/assets/link.js.
        link_js = (ROOT / "web/assets/link.js").read_text(encoding="utf-8")
        script = (
            link_js.split("let socket")[0]
            + "\nconsole.log(JSON.stringify({"
            + "ios: platformGravitySign('iPhone'),"
            + "android: platformGravitySign('Mozilla/5.0 (Linux; Android 16; Xiaomi Pad 7 Pro)')"
            + "}));"
        )
        raw = subprocess.check_output(["node", "-e", script], text=True)
        signs = json.loads(raw)
        self.assertEqual(signs, {"ios": 1, "android": -1})

        # Landscape baseline (gravity along +X) then tilt left:
        # Android reports opposite accelerationIncludingGravity vector relative to iOS Safari.
        ios_m, and_m = Motion(), Motion()
        ios_base = (9.81, 0.0, 0.0)
        ios_tilt = (8.50, -4.90, 0.0)
        and_base = tuple(-v for v in ios_base)
        and_tilt = tuple(-v for v in ios_tilt)

        for m, sign, base, tilt in (
            (ios_m, signs["ios"], ios_base, ios_tilt),
            (and_m, signs["android"], and_base, and_tilt),
        ):
            m.feed({"gravity": [v * sign / 9.81 for v in base]}, 0.0)
            m.feed({"gravity": [v * sign / 9.81 for v in tilt]}, 0.02)

        ri, ra = ios_m.read(0.03), and_m.read(0.03)
        self.assertLess(ri["steer"], 0)
        self.assertEqual(ri["steer"], ra["steer"])
        self.assertEqual(ri["angle"], ra["angle"])
