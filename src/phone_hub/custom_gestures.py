"""3-second custom/calibrated static gesture signatures and JSON store (pure stdlib)."""
from datetime import datetime, timezone
import json
from math import dist, isfinite, sqrt
import os
from pathlib import Path
import re
import tempfile
import time

DEFAULT_STORE_PATH = Path(__file__).resolve().parents[2] / "config" / "custom_gestures.json"

# 15 joint flexion cosine angles across 5 fingers.
_JOINT_TRIPLETS = (
    (0, 1, 2), (1, 2, 3), (2, 3, 4),        # Thumb: CMC, MCP, IP
    (0, 5, 6), (5, 6, 7), (6, 7, 8),        # Index: MCP, PIP, DIP
    (0, 9, 10), (9, 10, 11), (10, 11, 12),  # Middle: MCP, PIP, DIP
    (0, 13, 14), (13, 14, 15), (14, 15, 16),  # Ring: MCP, PIP, DIP
    (0, 17, 18), (17, 18, 19), (18, 19, 20),  # Pinky: MCP, PIP, DIP
)
_TIPS = (4, 8, 12, 16, 20)
_ADJ_GAPS = ((4, 8), (8, 12), (12, 16), (16, 20))
_CROSS_GAPS = ((4, 9), (4, 13))

# Indices 0..14 angles, 15..19 tip-to-center, 20..23 adjacent gaps,
# 24..25 cross gaps, 26..28 palm-relative thumb/index direction.
GAP_START = 20
INDEX_MIDDLE_GAP = 21
_FEATURE_WEIGHTS = (
    (0.65,) * 15
    + (1.0,) * 5
    + (1.6, 3.0, 1.6, 1.5)
    + (1.0, 1.0)
    + (1.1, 1.3, 1.1)
)
_WEIGHT_SUM = sum(_FEATURE_WEIGHTS)
_SIG_LEN = len(_FEATURE_WEIGHTS)  # 29
_MIN_SAMPLES = 5
_MAX_SAMPLES = 60


def _cos_angle(a, b, c) -> float:
    dot = 0.0
    na = 0.0
    nb = 0.0
    for ai, bi, ci in zip(a, b, c):
        va = ai - bi
        vb = ci - bi
        dot += va * vb
        na += va * va
        nb += vb * vb
    denom = sqrt(na * nb)
    if denom <= 1e-12:
        return 0.0
    val = dot / denom
    return -1.0 if val < -1.0 else (1.0 if val > 1.0 else val)


def _compute_sig(coords, min_size: float):
    dims = len(coords[0])
    roots = (coords[0], coords[5], coords[9], coords[17])
    center = tuple(sum(r[k] for r in roots) * 0.25 for k in range(dims))
    size = sum(dist(coords[0], r) for r in roots[1:]) / 3.0
    if not isfinite(size) or size < min_size:
        return None
    inv = 1.0 / size
    feats = [_cos_angle(coords[a], coords[b], coords[c]) for a, b, c in _JOINT_TRIPLETS]
    feats.extend(dist(coords[t], center) * inv for t in _TIPS)
    feats.extend(dist(coords[a], coords[b]) * inv for a, b in _ADJ_GAPS)
    feats.extend(dist(coords[a], coords[b]) * inv for a, b in _CROSS_GAPS)
    feats.append((coords[4][0] - coords[2][0]) * inv)
    feats.append((coords[4][1] - coords[2][1]) * inv)
    feats.append((coords[8][1] - coords[5][1]) * inv)
    if any(not isfinite(v) for v in feats):
        return None
    return tuple(feats)


def _clean_2d(points, frame_w: float, frame_h: float):
    if not points or len(points) != 21:
        return None
    w = float(frame_w) if frame_w and frame_w > 0 else 1.0
    h = float(frame_h) if frame_h and frame_h > 0 else 1.0
    unit = min(w, h)
    sx, sy = w / unit, h / unit
    out = []
    for p in points:
        if len(p) >= 3 and p[2] <= 0:
            return None
        x, y = float(p[0]), float(p[1])
        if not (isfinite(x) and isfinite(y)):
            return None
        out.append((x * sx, y * sy))
    return out


def _clean_3d(world):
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
    return out


def extract_signature(points, world=None, frame_w: float = 1, frame_h: float = 1):
    """Return (sig_3d_or_none, sig_2d_or_none), both scale/translation invariant."""
    sig_3d = None
    c3 = _clean_3d(world)
    if c3 is not None:
        sig_3d = _compute_sig(c3, min_size=0.005)
    sig_2d = None
    c2 = _clean_2d(points, frame_w, frame_h)
    if c2 is not None:
        sig_2d = _compute_sig(c2, min_size=0.02)
    return sig_3d, sig_2d


def signature_distance(sig_a, sig_b) -> float:
    """Weighted RMS distance with extra gap-mismatch penalty (especially 8-12)."""
    if not sig_a or not sig_b or len(sig_a) != _SIG_LEN or len(sig_b) != _SIG_LEN:
        return float("inf")
    acc = 0.0
    for w, a, b in zip(_FEATURE_WEIGHTS, sig_a, sig_b):
        d = a - b
        acc += w * d * d
    rms = sqrt(acc / _WEIGHT_SUM)
    gap_diffs = [abs(sig_a[i] - sig_b[i]) for i in range(GAP_START, GAP_START + 4)]
    idx_mid_diff = gap_diffs[1]
    max_gap_diff = max(gap_diffs)
    penalty = 0.0
    if idx_mid_diff > 0.13:
        penalty = 1.15 * (idx_mid_diff - 0.08)
    if max_gap_diff > 0.24:
        penalty = max(penalty, 0.65 * (max_gap_diff - 0.16))
    return rms + penalty


def _safe_id(name: str, base_gesture: str | None = None) -> str:
    if base_gesture:
        cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", str(base_gesture).strip().lower())
        if not cleaned:
            raise ValueError("invalid base_gesture")
        return cleaned[:48]
    raw = str(name or "").strip()
    slug = re.sub(r"[^\w-]+", "_", raw, flags=re.UNICODE).strip("_")
    if not slug:
        slug = "gesture"
    if not slug.startswith("custom_"):
        slug = f"custom_{slug}"
    return slug[:48]


def _mean_vector(samples):
    n = len(samples)
    return [round(sum(s[i] for s in samples) / n, 5) for i in range(_SIG_LEN)]


def _spread_from_samples(samples, mean_vec) -> float:
    if len(samples) < 2:
        return 0.04
    dists = sorted(signature_distance(s, mean_vec) for s in samples)
    return dists[int(0.85 * (len(dists) - 1))]


class CustomGestureStore:
    """Compact averaged gesture signature store persisted atomically as UTF-8 JSON."""

    def __init__(self, path=DEFAULT_STORE_PATH):
        self.path = Path(path)
        self.templates: dict[str, dict] = {}
        self._recording: dict | None = None
        self._last_result: dict | None = None
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self.templates = {}
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            self.templates = {}
            return
        data = raw.get("templates", raw) if isinstance(raw, dict) else {}
        loaded: dict[str, dict] = {}
        if isinstance(data, dict):
            for gid, entry in data.items():
                if not isinstance(gid, str) or not isinstance(entry, dict):
                    continue
                v3 = entry.get("vector_3d")
                v2 = entry.get("vector_2d")
                if not (
                    (isinstance(v3, list) and len(v3) == _SIG_LEN)
                    or (isinstance(v2, list) and len(v2) == _SIG_LEN)
                ):
                    continue
                loaded[gid] = dict(entry)
                loaded[gid]["id"] = gid
                loaded[gid]["has_3d"] = bool(isinstance(v3, list) and len(v3) == _SIG_LEN)
        self.templates = loaded

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {"version": 1, "templates": self.templates},
            ensure_ascii=False,
            indent=2,
        )
        fd, tmp_path = tempfile.mkstemp(
            prefix=".custom_gestures_", suffix=".tmp", dir=str(self.path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self.path)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

    def _public_entry(self, entry: dict) -> dict:
        return {
            "id": entry["id"],
            "label": entry.get("label", entry["id"]),
            "base_gesture": entry.get("base_gesture"),
            "action": entry.get("action", ""),
            "samples": int(entry.get("samples", 0)),
            "has_3d": bool(entry.get("has_3d", entry.get("vector_3d") is not None)),
            "threshold": float(entry.get("threshold", 0.18)),
            "updated_at": entry.get("updated_at", ""),
        }

    def list_public(self) -> list[dict]:
        return [self._public_entry(t) for t in self.templates.values()]

    def has(self, gesture_id: str) -> bool:
        return gesture_id in self.templates

    def get_label(self, gesture_id: str) -> str | None:
        tpl = self.templates.get(gesture_id)
        return tpl.get("label") if tpl else None

    def upsert_from_samples(
        self,
        name: str,
        samples_3d,
        samples_2d,
        label: str | None = None,
        base_gesture: str | None = None,
        action="",
    ) -> dict:
        s3 = [s for s in (samples_3d or ()) if s and len(s) == _SIG_LEN]
        s2 = [s for s in (samples_2d or ()) if s and len(s) == _SIG_LEN]
        if not s3 and not s2:
            raise ValueError("at least one valid signature sample is required")
        gid = _safe_id(name, base_gesture=base_gesture)
        mean_3d = _mean_vector(s3) if s3 else None
        mean_2d = _mean_vector(s2) if s2 else None
        if mean_3d is not None and len(s3) >= 2:
            spread = _spread_from_samples(s3, mean_3d)
        elif mean_2d is not None:
            spread = _spread_from_samples(s2, mean_2d)
        else:
            spread = 0.04
        threshold = max(0.14, min(0.26, spread * 2.0 + 0.085))
        existing = self.templates.get(gid)
        final_action = action
        if existing is not None and (action is None or action == ""):
            final_action = existing.get("action", "")
        entry = {
            "id": gid,
            "label": (label or str(name or "").strip() or gid)[:48],
            "base_gesture": _safe_id(base_gesture, base_gesture=base_gesture)
            if base_gesture
            else None,
            "action": final_action if final_action is not None else "",
            "vector_3d": mean_3d,
            "vector_2d": mean_2d,
            "threshold": round(threshold, 4),
            "spread": round(spread, 4),
            "samples": max(len(s3), len(s2)),
            "has_3d": mean_3d is not None,
            "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        self.templates[gid] = entry
        self.save()
        return dict(entry)

    def start_recording(
        self,
        name: str,
        label: str | None = None,
        base_gesture: str | None = None,
        duration: float = 2.5,
        action="",
        now: float | None = None,
    ) -> dict:
        dur = max(0.5, min(10.0, float(duration)))
        gid = _safe_id(name, base_gesture=base_gesture)
        start = time.monotonic() if now is None else float(now)
        self._recording = {
            "id": gid,
            "name": str(name or "").strip() or gid,
            "label": (label or str(name or "").strip() or gid)[:48],
            "base_gesture": _safe_id(base_gesture, base_gesture=base_gesture)
            if base_gesture
            else None,
            "action": action,
            "duration": dur,
            "target": min(_MAX_SAMPLES, max(10, int(dur * 15))),
            "start": start,
            "samples_3d": [],
            "samples_2d": [],
            "collected": 0,
        }
        return self.recording_status(start)

    def cancel_recording(self) -> None:
        self._recording = None

    def _finalize_recording(self):
        rec = self._recording
        if rec is None:
            return None
        self._recording = None
        if rec["collected"] < _MIN_SAMPLES:
            self._last_result = {
                "ok": False,
                "id": rec["id"],
                "label": rec["label"],
                "samples": rec["collected"],
                "error": f"有效样本不足（{rec['collected']} < {_MIN_SAMPLES}）",
            }
            return None
        try:
            tpl = self.upsert_from_samples(
                rec["name"],
                rec["samples_3d"],
                rec["samples_2d"],
                label=rec["label"],
                base_gesture=rec["base_gesture"],
                action=rec["action"],
            )
        except ValueError as exc:
            self._last_result = {
                "ok": False,
                "id": rec["id"],
                "label": rec["label"],
                "samples": rec["collected"],
                "error": str(exc),
            }
            return None
        self._last_result = {
            "ok": True,
            "id": tpl["id"],
            "label": tpl["label"],
            "base_gesture": tpl["base_gesture"],
            "samples": tpl["samples"],
            "has_3d": tpl["has_3d"],
            "threshold": tpl["threshold"],
        }
        return tpl

    def recording_status(self, now: float | None = None) -> dict:
        t = time.monotonic() if now is None else float(now)
        rec = self._recording
        if rec is not None and (t - rec["start"]) >= rec["duration"]:
            self._finalize_recording()
            rec = None
        if rec is None:
            return {
                "active": False,
                "id": None,
                "label": None,
                "base_gesture": None,
                "collected": 0,
                "target": 0,
                "elapsed": 0.0,
                "duration": 0.0,
                "remaining": 0.0,
                "last_result": self._last_result,
            }
        elapsed = max(0.0, t - rec["start"])
        remaining = max(0.0, rec["duration"] - elapsed)
        return {
            "active": True,
            "id": rec["id"],
            "label": rec["label"],
            "base_gesture": rec["base_gesture"],
            "collected": rec["collected"],
            "target": rec["target"],
            "elapsed": round(elapsed, 3),
            "duration": round(rec["duration"], 3),
            "remaining": round(remaining, 3),
            "last_result": self._last_result,
        }

    def feed_recording(self, points, world, frame_w, frame_h, now: float):
        rec = self._recording
        if rec is None:
            return None
        sig_3d, sig_2d = extract_signature(points, world=world, frame_w=frame_w, frame_h=frame_h)
        if sig_3d is not None or sig_2d is not None:
            if sig_3d is not None:
                rec["samples_3d"].append(sig_3d)
            if sig_2d is not None:
                rec["samples_2d"].append(sig_2d)
            rec["collected"] += 1
        if (float(now) - rec["start"]) >= rec["duration"] or rec["collected"] >= _MAX_SAMPLES:
            return self._finalize_recording()
        return None

    def match(
        self,
        points,
        world=None,
        frame_w: float = 1,
        frame_h: float = 1,
        sensitivity: float = 1.0,
    ) -> tuple[str | None, float]:
        if not self.templates:
            return None, 0.0
        sig_3d, sig_2d = extract_signature(points, world=world, frame_w=frame_w, frame_h=frame_h)
        if sig_3d is None and sig_2d is None:
            return None, 0.0
        sens = float(sensitivity)
        best_ratio = float("inf")
        best_id = None
        best_score = 0.0
        for gid, tpl in self.templates.items():
            vec_3d = tpl.get("vector_3d")
            vec_2d = tpl.get("vector_2d")
            fallback_2d = False
            if sig_3d is not None and vec_3d is not None:
                d = signature_distance(sig_3d, vec_3d)
            elif sig_2d is not None and vec_2d is not None:
                d = signature_distance(sig_2d, vec_2d)
                fallback_2d = vec_3d is not None
            else:
                continue
            base_thresh = float(tpl.get("threshold", 0.18)) + (0.025 if fallback_2d else 0.0)
            eff_thresh = max(0.11, min(0.36, base_thresh * (1.0 + (sens - 1.0) * 0.25)))
            if d <= eff_thresh:
                ratio = d / max(eff_thresh, 1e-6)
                if ratio < best_ratio:
                    best_ratio = ratio
                    best_id = gid
                    best_score = round(max(0.0, min(1.0, 1.0 - 0.5 * ratio)), 3)
        return best_id, best_score

    def set_action(self, gesture_id: str, action) -> dict:
        if gesture_id not in self.templates:
            raise KeyError(gesture_id)
        self.templates[gesture_id]["action"] = action
        self.templates[gesture_id]["updated_at"] = datetime.now(timezone.utc).isoformat(
            timespec="seconds"
        )
        self.save()
        return self._public_entry(self.templates[gesture_id])

    def delete(self, gesture_id: str) -> bool:
        if gesture_id not in self.templates:
            return False
        del self.templates[gesture_id]
        self.save()
        return True
