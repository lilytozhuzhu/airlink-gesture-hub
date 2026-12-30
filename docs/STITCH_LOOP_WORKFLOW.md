# Planned Google Stitch Loop Automated Dev & Test Workflow

This repository is prepared to serve as an active **Google Stitch Loop** engineering workspace for iterative UI design, frontend/backend integration, and automated verification.

---

## Target Iteration Loops

### Loop 1: PC Dashboard & Gesture Light-Wall Evolution (`web/dashboard.html`)
- **Goal**: Upgrade the 25+1 gesture telemetry wall, virtual steering wheel, FSM state indicator (`IDLE` / `READY` / `COOLDOWN`), and side-by-side benchmark comparison view into a cleaner, high-contrast operator cockpit.
- **Automated Gate**:
  - `python -m unittest discover -s tests -v` (verifies HTTP/HTTPS/WS/WSS contract, state payload schema, and action safety)
  - `node tests/web_smoke.cjs` (verifies DOM wiring, state hydration, and preset/mode toggles)

### Loop 2: Dual-Device Responsive Console (`web/mobile.html`)
- **Goal**: Refine iPhone portrait one-handed ergonomics and 11.2" 3:2 Android tablet landscape split-screen layout under 1.45× accessibility font scaling, ensuring zero overflow or obscured camera previews.
- **Automated Gate**:
  - Responsive viewport checks + `tests/web_smoke.cjs` axis alignment & tablet mode assertions.

### Loop 3: 3-Second Custom Gesture Calibration Studio
- **Goal**: Add visual per-finger alignment feedback, real-time similarity score bars, conflict warnings against existing built-in gestures, and streamlined action-binding flows on top of `src/phone_hub/custom_gestures.py`.
- **Automated Gate**:
  - `tests/test_plan_a.py` (recording, persistence, spread-vs-closed finger discrimination, calibration override, deletion, and action dispatch).

### Loop 4: Bidirectional PC–Tablet AI Workflow Cards
- **Goal**: Introduce structured PC → Tablet result cards over the existing WebSocket bus so custom air-gestures can kick off local AI-assisted tasks on the PC and display concise interactive feedback on the tablet console.
- **Automated Gate**:
  - End-to-end local WebSocket round-trip tests (`tests/test_server_e2e.py`) without requiring external cloud credentials during CI.

---

## Guardrails for Automated Agents & Stitch Loop

1. Keep the PC hub free of heavy computer-vision model dependencies.
2. Preserve **Observe Mode** as the safe default on startup.
3. Never commit self-signed certificates (`certs/`), runtime session logs (`results/`), MediaPipe binary blobs, or personal calibration templates (`config/custom_gestures.json`).
4. Every UI or protocol change must pass both `python -m unittest discover -s tests -v` and `node tests/web_smoke.cjs` before merge.
