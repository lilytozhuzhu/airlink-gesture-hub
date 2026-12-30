# AirLink Gesture Hub

**AI-Assisted Cross-Device Custom Gesture Recognition & PC–Mobile Interconnect Hub**

Turn an everyday **iPhone** or **Android Tablet (e.g., Xiaomi Pad 7 Pro)** into a zero-install, low-latency wireless 3D hand-gesture controller, IMU motion controller, and AI-assisted desktop–mobile bridge for a Windows PC — **with zero vision models running on the PC**.

> **Status**: Phase 1 & Phase 2 Core Engine implemented and verified (`66/66` Python unit & end-to-end socket tests + Node web smoke tests passing). Next phase targets automated UI evolution, tablet cockpit layout refinement, and cross-device E2E testing with **Google Stitch Loop**.

---

## Why This Project Exists

Traditional PC gesture control either requires heavy GPU vision pipelines on the desktop or suffers from severe *Midas Touch* false triggers (accidental multi-fire bursts, 2D perspective distortion when tilting a hand, and rigid hardcoded gestures).

**AirLink Gesture Hub** solves this with a split-compute, local-first LAN architecture:

1. **Edge AI Vision on Mobile/Tablet**: Runs Google MediaPipe `GestureRecognizer` (`float16`, WebGL/GPU) directly inside iOS Safari or Android Chrome to extract 21-point 2D landmarks, metric **3D `worldLandmarks`**, and neural canned gesture classifications at ~30 FPS.
2. **Ultra-Lightweight PC Hub (Zero PC Vision Models)**: Receives compact landmark/IMU packets over LAN WebSocket/WSS or UDP (`TrackOSC` / `ZIG SIM` / `DSU`), keeping PC resident memory minimal (~30–40 MB) while leaving desktop CPU/GPU free for daily work or games.
3. **Cockpit-Grade Anti-Burst State Machine**: Combines **One Euro Filter** adaptive smoothing, **3D skeletal joint-angle geometry**, **multi-frame majority voting**, and a **global refractory lockout + return-to-neutral FSM** (with both `direct` and `hover_clutch` cockpit modes).
4. **3-Second Zero-Training Custom Gestures**: Record personalized static hand poses (e.g., distinguishing spread *Victory* vs. closed *Sword Fingers*) or calibrate built-in gestures in 2.5 seconds using scale- and translation-invariant 3D/2D skeletal fingerprints — active immediately without restarting.
5. **Dual-Device Interconnect (Phone + Tablet)**:
   - **iPhone (Portrait Handheld)**: Wireless air-gesture remote + 6-axis IMU steering + quick action pad in a single unified web page (plus optional native UDP fallback via free `TrackOSC` / `ZIG SIM` / `DSUController`).
   - **Android Tablet (3:2 Landscape Split-Screen / 1.45× Large-Font Ready)**: Dedicated desktop side-console with live camera preview, FSM readiness halo, large shortcut buttons, session benchmarking, and planned **bidirectional AI assistant bridge** for tablet–PC workflows.

---

## System Architecture

```mermaid
flowchart LR
    subgraph Mobile["Mobile / Tablet Edge (iPhone Safari · Android Pad Chrome)"]
        CAM["Camera + MediaPipe GestureRecognizer (GPU)<br/>21x 2D + 3D worldLandmarks + Neural Class"]
        IMU["6-Axis Gravity / IMU<br/>Auto iOS/Android Axis Alignment"]
        UI["Unified Mobile & Tablet Console<br/>Portrait / 3:2 Landscape Split-Screen"]
        NATIVE["Optional Native UDP Apps<br/>TrackOSC · ZIG SIM · DSU"]
    end

    subgraph Hub["Windows PC Hub (Python · Starlette · Zero Vision Models)"]
        PROTO["LAN Server & Protocol Parsers<br/>HTTP/HTTPS · WS/WSS · UDP OSC/JSON/DSU"]
        FILT["One Euro Filter<br/>Adaptive De-Jitter"]
        CUST["3s Custom Gesture Store<br/>Skeletal Fingerprint Matcher"]
        FSM["25+1 Gesture Engine & FSM<br/>Direct / Hover-Clutch + 0.85s Refractory"]
        MOT["IMU Steering & 200ms Disconnect Failsafe"]
        ACT["Action Dispatcher (config/actions.toml)<br/>Observe / Execute Safety Switch"]
        DASH["PC Live Dashboard<br/>25+1 Light Wall · Virtual Wheel · Telemetry"]
    end

    CAM --> UI
    IMU --> UI
    UI -->|LAN WSS / WS| PROTO
    NATIVE -->|LAN UDP| PROTO
    PROTO --> FILT --> CUST --> FSM --> ACT
    PROTO --> MOT --> ACT
    FSM --> DASH
    MOT --> DASH
```

---

## Core Capabilities (Implemented & Verified)

| Area | Capabilities | Key Modules |
|---|---|---|
| **3D Gesture & Anti-Burst Engine** | 25+1 cockpit gestures (11 static + 14 dynamic + `pinch_drag`), Google `canned` neural fusion, 3D joint-angle geometry, One Euro Filter, majority voting, `direct` / `hover_clutch` FSM, `0.85s` refractory lockout, single-finger circle vs. swipe anti-hijack | `src/phone_hub/gestures.py`, `src/phone_hub/filters.py`, `src/phone_hub/parsers.py` |
| **3-Second Custom Gestures & Calibration** | Zero-training 2.5s capture (~20–40 frames), scale/translation-invariant skeletal feature vectors (including adjacent fingertip spacing), personal calibration overrides, live CRUD & action binding persisted locally | `src/phone_hub/custom_gestures.py` |
| **IMU Motion & Failsafe** | 60–100 Hz gravity/attitude steering, iOS/Android axis auto-alignment, deadzone & full-lock tuning, 100 ms soft-recenter & 200 ms hard-release watchdog preventing stuck inputs on lock/disconnect | `src/phone_hub/motion.py` |
| **Dual-Device Web Consoles** | PC real-time telemetry & 25+1 light wall (`web/dashboard.html`), iPhone portrait + Android tablet 3:2 landscape split-screen / 1.45× large-font console (`web/mobile.html`), auto-reconnect link layer (`web/assets/link.js`), side-by-side session snapshots | `web/dashboard.html`, `web/mobile.html`, `web/assets/link.js`, `src/phone_hub/sessions.py` |
| **Action Dispatcher & LAN Server** | Local-only LAN adapter binding, automatic self-signed local CA/TLS cert generator for mobile camera access, human-editable `config/actions.toml` (hotkeys, app launch, URLs, Python scripts), default **Observe Mode** safety toggle | `src/phone_hub/server.py`, `src/phone_hub/main.py`, `src/phone_hub/actions.py`, `src/phone_hub/certs.py` |

---

## Quick Start

### 1. Install Dependencies

Requires **Python 3.11+** (tested on Python 3.14) and **Node.js 20+** (for frontend smoke tests).

```bash
pip install -r requirements.txt
```

### 2. Optional: Download On-Device MediaPipe Web Assets (for Browser Camera Gestures)

To keep the repository lightweight, binary MediaPipe web assets (~35 MB total) are excluded via `.gitignore`. To enable in-browser camera recognition on Safari/Chrome, place the official MediaPipe Tasks Vision web files under `web/assets/`:

- `web/assets/vision_bundle.mjs` & `web/assets/wasm/*` (from `@mediapipe/tasks-vision`)
- `web/assets/gesture_recognizer.task` (Google official float16 `GestureRecognizer` model; optional fallback `hand_landmarker.task`)

> Note: Native UDP channels (`TrackOSC`, `ZIG SIM`, `DSUController`) and tablet shortcut/telemetry views work immediately without downloading browser vision binaries.

### 3. Start the Hub

Start HTTP PC Dashboard + HTTPS Mobile/Tablet Web Console + 3 UDP listeners:

```bash
python run_hub.py
```

Or start in HTTP-only mode (ideal for local testing or Android Chrome with an insecure-origin dev flag):

```bash
python run_hub.py --no-https
```

Press `Ctrl + C` in the terminal to stop cleanly and automatically release any simulated keys.

### 4. Configure Actions

Edit [`config/actions.toml`](config/actions.toml) to map any built-in gesture, custom gesture, shake event, or tablet shortcut button to keyboard shortcuts, desktop apps, URLs, or local Python automation scripts. The hub always boots in **Observe Mode** (visual feedback only) until you explicitly toggle **Execute Mode** in the dashboard.

---

## Automated Testing

Run the full Python unit + real-socket end-to-end test suite (66 tests, zero external network dependency):

```bash
python -m unittest discover -s tests -v
```

Run the Node.js frontend smoke test suite (validates `link.js`, `mobile.html`, and `dashboard.html` state sync, tablet layout/axis handling, and custom gesture controls):

```bash
node tests/web_smoke.cjs
```

---

## Planned Workflow with Google Stitch Loop

We are structuring this repository for iterative UI design, component refinement, and automated regression testing using **Google Stitch Loop**:

- **Dashboard & Tablet Cockpit Redesign**: Evolve `web/dashboard.html` and `web/mobile.html` into modular, responsive interfaces optimized for both desktop telemetry and 11-inch 3:2 Android tablets at 1.45× display scaling.
- **Custom Gesture Studio UX**: Interactive visual skeleton feedback, live similarity gauges, and guided 3-second recording & conflict diagnostics.
- **Bidirectional PC–Tablet AI Assistant Bridge**: Extend the local WebSocket protocol so custom gestures and tablet companion controls can invoke structured AI-assisted desktop & tablet workflows safely under user supervision.

See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) and [`docs/STITCH_LOOP_WORKFLOW.md`](docs/STITCH_LOOP_WORKFLOW.md) for the full technical design and Stitch Loop roadmap.

---

## Privacy & Security Principles

- **100% Local LAN Processing**: Camera frames never leave the mobile/tablet browser; only 21 skeletal coordinates and lightweight control events travel over the local LAN.
- **No Secrets in Git**: Self-signed TLS certs (`certs/`), runtime session logs (`results/`), and personal calibration templates (`config/custom_gestures.json`) are strictly excluded via `.gitignore`.
- **Fail-Safe by Default**: Starts in Observe Mode and auto-centers/releases controls within `200 ms` if a mobile device locks or disconnects.

---

## License

MIT License — see [`LICENSE`](LICENSE).
