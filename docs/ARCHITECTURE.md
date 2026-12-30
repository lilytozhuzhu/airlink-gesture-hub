# Unified Architecture: Cross-Device AI Gesture & PC–Mobile Interconnect

This document summarizes the converged technical architecture uniting our **Phone Controller Workspace** (iPhone + unified cross-platform web gesture hub) and **Android Tablet Companion Workspace** (Xiaomi Pad 7 Pro 11.2" desktop console & AI-assisted workflow node).

---

## 1. Three-Device Role Allocation

| Device Tier | Hardware / Platform Profile | Role in System | Hard Constraints |
|---|---|---|---|
| **Windows PC Host** | Desktop CPU, LAN Ethernet, Python 3.11+ | Central hub, lightweight geometry/FSM engine, action dispatcher, live dashboard | **Zero vision models on PC**; low resident memory footprint; LAN-only socket binding; automatic 200 ms disconnect key-release failsafe |
| **Smartphone (iPhone / iOS 18+)** | Handheld mobile camera + 6-axis IMU, Safari WebGL | Portable wireless air-gesture remote + handheld IMU controller | iOS suspends camera/IMU in background — unified single-page foreground web app prevents app-switching kills; optional single-app native UDP fallback (`TrackOSC`, `ZIG SIM`, `DSU`) |
| **Android Tablet (e.g., Xiaomi Pad 7 Pro)** | 11.2" 3:2 120 Hz screen, Snapdragon 8s Gen 3, Android 16 / HyperOS, 1.45× large font | Fixed desktop side-console, split-screen telemetry & custom-gesture studio, and next-phase AI assistant companion | No root required; must respect 1.45× font scaling without clipping; avoid always-on heavy background capture to protect tablet RAM headroom |

---

## 2. Implemented Signal Pipeline (Phone Hub Core)

### 2.1 Edge Acquisition (`web/mobile.html` + `web/assets/link.js`)
- Uses MediaPipe Tasks Vision (`GestureRecognizer`) in `VIDEO` mode on mobile GPU.
- Streams compact JSON packets over LAN WebSocket/WSS:
  - `points`: 21 normalized 2D screen landmarks `[x, y, visibility]`
  - `world`: 21 metric 3D `worldLandmarks` `[wx, wy, wz]`
  - `canned`: built-in neural classification `{name, score}`
  - `handedness`: `Left` / `Right`
- Gracefully falls back to `HandLandmarker` if `gesture_recognizer.task` is absent, and auto-aligns Android vs. iOS gravity-vector axes for IMU steering.

### 2.2 Filtering & 3D Geometry (`src/phone_hub/filters.py`, `src/phone_hub/gestures.py`)
- **One Euro Filter**: Independently smooths 2D and 3D landmarks (strong jitter suppression when stationary, minimal lag during fast swipes; auto-resets on frame drops or hand re-entry).
- **Hybrid Static Classification**:
  1. Custom recorded templates (`CustomGestureStore`) are evaluated first using scale- and translation-invariant 3D/2D skeletal feature vectors.
  2. High-confidence Google `canned` neural outputs map directly to core hand poses (`fist`, `open_palm`, `point_up`, `victory`, `thumbs_up`, `thumbs_down`).
  3. 3D joint-angle cosine geometry resolves extended poses (`ok_sign`, `pinch`, `three_fingers`, `four_fingers`, `call_me`) without 2D perspective collapse.
  4. Sliding-window majority voting suppresses single-frame glitches.

### 2.3 Cockpit Anti-Burst FSM (`src/phone_hub/gestures.py`)
- Solves the classic *Midas Touch* burst bug observed in early 2D heuristics (where a single swipe/circle triggered 4+ rapid events or a post-push retraction triggered `pull_back`):
  - **Global Refractory Lockout**: Default `0.85 s` (configurable `0.4 s – 1.5 s`) locks *all* discrete triggers immediately after any firing and flushes motion history.
  - **Return-to-Neutral Unlock**: Requires hand velocity to settle before arming the next gesture.
  - **Circle vs. Swipe Mutual Exclusion**: Suppresses 4-way swipe hijacking while an index-finger pointing posture is tracing `circle_cw` / `circle_ccw`.
  - **Dual Trigger Modes**:
    - `direct` (default): Immediate action with global refractory + return-to-neutral protection.
    - `hover_clutch`: Inspired by automotive cockpit air-gestures — ignores casual hand movement until an open palm hovers steady for ~`0.35 s` (`READY` window `2.5 s`), executes one clean action, then enters refractory cooldown.

### 2.4 Zero-Training 3-Second Custom Gesture Engine (`src/phone_hub/custom_gestures.py`)
- Extracts a compact skeletal fingerprint per frame:
  - Per-finger joint flexion cosines (MCP/PIP/DIP)
  - Normalized fingertip-to-palm distances
  - Adjacent fingertip distances (enabling reliable separation between spread *Victory* and closed *Sword Fingers*)
  - Relative thumb orientation
- Records ~20–40 valid frames over 2.5 seconds, computes mean vector + adaptive similarity threshold, persists to local `config/custom_gestures.json`, and activates immediately without restarting the hub.

---

## 3. Tablet Companion & Bidirectional AI Workflow Roadmap

Building on our Android tablet workspace research (non-root Android 16 / HyperOS architecture):

1. **Unified Split-Screen Tablet Console (Current Web Foundation)**:
   - Landscape 3:2 two-column layout (`@media (min-width: 760px) and (orientation: landscape)`) tailored for 1.45× font scale: left column keeps camera preview + FSM readiness ring visible; right column exposes 6 macro buttons, trigger-mode toggles, session benchmarks, and 3-second custom gesture recording.
2. **Bidirectional PC–Mobile Action Bridge (Next Phase)**:
   - Extend the local LAN WebSocket schema beyond one-way *mobile → PC* commands to support *PC → tablet* status cards, guided visual overlays, and user-confirmed AI workflow triggers (e.g., triggering a desktop script or AI summary via custom air-gesture and surfacing the structured result card on the tablet screen).
3. **Bounded Native Android Companion (Future Phase)**:
   - Optional lightweight Kotlin client for tablet overlay cards, voice-assisted queries, and bounded accessibility helpers when web foreground constraints need extension — sharing the same JSON/WebSocket protocol and local privacy boundaries.
