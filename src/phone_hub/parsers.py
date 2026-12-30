"""Wire adapters. All hand samples use screen coordinates (positive y down)."""
import json
import math
import re
import struct
import zlib


def vector(value, size):
    if isinstance(value, dict):
        value = [value[k] for k in "xyzw"[:size]]
    if not isinstance(value, (list, tuple)) or len(value) != size:
        raise ValueError("vector length")
    result = tuple(map(float, value))
    if any(not math.isfinite(x) or abs(x) > 1e7 for x in result):
        raise ValueError("invalid component")
    return result


def hand(points, width=1, height=1, y_up=False, mirror=False):
    if not points:
        return []
    if len(points) != 21 or width <= 0 or height <= 0:
        raise ValueError("hand dimensions")
    result = []
    for p in points:
        if isinstance(p, dict):
            p = (p["x"], p["y"], p.get("confidence", p.get("score", 1)))
        if len(p) == 2:
            p = (*p, 1)
        x, y, confidence = vector(p, 3)
        x, y = x / width, y / height
        result.append((1-x if mirror else x, 1-y if y_up else y, confidence))
    return result


def world_hand(points, mirror=False):
    if not points:
        return []
    if not isinstance(points, (list, tuple)) or len(points) != 21:
        raise ValueError("world dimensions")
    result = []
    for p in points:
        wx, wy, wz = vector(p, 3)
        result.append((-wx if mirror else wx, wy, wz))
    return result


def _canned(value):
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("invalid canned")
    name = value.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 64:
        raise ValueError("invalid canned name")
    score = float(value.get("score", 0.0))
    if not math.isfinite(score) or score < 0.0 or score > 1.0:
        raise ValueError("invalid canned score")
    return {"name": name.strip(), "score": score}


SENSORS = {"gravity": "gravity", "gyro": "gyro", "gyroscope": "gyro",
           "quaternion": "quaternion", "quat": "quaternion",
           "accel": "accel", "acceleration": "accel", "acc": "accel"}


def parse_json(data):
    obj = json.loads(data) if isinstance(data, (bytes, str)) else data
    source = obj.get("sensordata", obj)
    out = {}
    for key, val in source.items():
        name = SENSORS.get(key.lower())
        if name:
            out[name] = vector(val, 4 if name == "quaternion" else 3)
    if "points" in obj or "hand" in obj:
        mirror = bool(obj.get("mirror"))
        out["hand"] = hand(obj.get("points", obj.get("hand")), obj.get("width", 1),
                           obj.get("height", 1), obj.get("y_up"), mirror)
        # Only width/height describe pixel inputs. MediaPipe is already normalized.
        out.update(dimensions(obj.get("frameWidth", obj.get("width",1)),
                              obj.get("frameHeight", obj.get("height",1))))
        out["mirror"] = mirror
        if "world" in obj and obj["world"] is not None:
            out["world"] = world_hand(obj["world"], mirror=mirror)
        if "canned" in obj and obj["canned"] is not None:
            out["canned"] = _canned(obj["canned"])
        if "handedness" in obj and obj["handedness"] not in (None, ""):
            hd = obj["handedness"]
            if not isinstance(hd, str) or hd not in ("Left", "Right"):
                raise ValueError("invalid handedness")
            out["handedness"] = hd
        if "engine" in obj and obj["engine"] not in (None, ""):
            eng = obj["engine"]
            if not isinstance(eng, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", eng):
                raise ValueError("invalid engine")
            out["engine"] = eng
        if obj.get("delegate") in ("CPU", "GPU"):
            out["delegate"] = obj["delegate"]
        for key in ("ts","infer_ms","infer_fps"):
            if obj.get(key) is not None:
                value = float(obj[key])
                if math.isfinite(value) and value >= 0:
                    out[key] = value
    for key in ("camera_off", "motion_off"):
        if obj.get(key):
            out[key] = True
    signal = obj.get("signal", obj.get("action"))
    if isinstance(signal, str):
        out["signal"] = signal
    if "seq" in obj:
        out["seq"] = int(obj["seq"]) & 0xffffffff
    return out


def dimensions(w, h):
    w, h = vector((w,h),2)
    if min(w,h) < 1:
        raise ValueError("invalid frame size")
    return dict(frame_w=int(w), frame_h=int(h))


def _string(data, pos):
    end = data.index(0, pos)
    nxt = (end + 4) & ~3
    if nxt > len(data) or any(data[end:nxt]):
        raise ValueError("OSC string padding")
    return data[pos:end].decode(), nxt


def osc_messages(data, depth=0):
    if depth > 8 or len(data) % 4:
        raise ValueError("invalid OSC")
    if data.startswith(b"#bundle\0"):
        pos = 16
        if len(data) < pos:
            raise ValueError("missing timetag")
        while pos < len(data):
            size, = struct.unpack_from(">I", data, pos)
            pos += 4
            if not size or pos+size > len(data):
                raise ValueError("bundle length")
            yield from osc_messages(data[pos:pos+size], depth+1)
            pos += size
        return
    path, pos = _string(data, 0)
    tags, pos = _string(data, pos)
    if not path.startswith("/") or not tags.startswith(","):
        raise ValueError("bad OSC header")
    values = []
    for tag in tags[1:]:
        if tag in "ifhdtrcm":
            fmt = ">" + {"t":"Q", "r":"I", "c":"I", "m":"I"}.get(tag, tag)
            val, = struct.unpack_from(fmt, data, pos)
            pos += struct.calcsize(fmt)
        elif tag in "sS":
            val, pos = _string(data, pos)
        elif tag == "b":
            n, = struct.unpack_from(">I", data, pos)
            pos += 4
            val = data[pos:pos+n]
            pos += (n+3) & ~3
        elif tag in "TFNI":
            val = {"T": True, "F": False, "N": None, "I": math.inf}[tag]
        elif tag in "[]":
            continue
        else:
            raise ValueError("unknown OSC tag")
        values.append(val)
    if pos != len(data):
        raise ValueError("OSC payload size")
    yield path, values


def _track(args, out):
    w = h = 1
    if len(args) >= 3 and (len(args)-3) % 64 == 0:
        w, h, count = args[:3]
        out.update(dimensions(w,h))
        if count != (len(args)-3)//64 or w <= 0 or h <= 0:
            raise ValueError("TrackOSC header")
        if not count:
            return []
        # A single control hand. Keep the sender's first slot stable.
        args = args[3:67]
    if len(args) == 64:
        if args[0] <= 0:
            return []
        args = args[1:]
    if len(args) not in (42, 63):
        raise ValueError("expected 21 joints")
    stride = len(args)//21
    return hand([args[i:i+stride] for i in range(0,len(args),stride)], w, h,
                mirror=out.get("mirror"))


def parse_osc(data, source=None, cameras=None):
    out, joints = {}, {}
    messages = list(osc_messages(data))
    # Camera info can also follow the hand in the same bundle.
    camera = cameras.get(source,{}) if cameras is not None else {}
    for path, args in messages:
        if path.lower() == "/camerainfo":
            w,h,orientation,facing = args
            camera = dict(**dimensions(w,h), orientation=int(orientation), mirror=facing==1)
            if cameras is not None:
                if source not in cameras and len(cameras) >= 32:
                    cameras.pop(next(iter(cameras)))
                cameras[source] = camera
            out.update(camera)
    for path, args in messages:
        parts = path.lower().strip("/").split("/")
        key = SENSORS.get(parts[-1])
        if key:
            out[key] = vector(args, 4 if key == "quaternion" else 3)
        elif parts[0] in ("hand","hands") and (
                parts[-1] in ("hand","hands","arr") or parts[-1].isdigit()):
            out.update(camera)
            if len(args) in (2, 3) and parts[-1].isdigit():
                joints[int(parts[-1])] = args
            else:
                out["hand"] = _track(args,out)
        elif path.lower() != "/camerainfo":
            out.setdefault("unknown_osc", []).append(path[:96])
    if joints:
        out["hand"] = hand([joints[i] for i in range(21)],mirror=out.get("mirror"))
    return out


def subscription(slot=0, client=0x50484F4E):
    packet = bytearray(struct.pack("<4sHHIIIBB6x", b"DSUC", 1001, 12, 0, client,
                                   0x100002, 1, slot))
    struct.pack_into("<I", packet, 8, zlib.crc32(packet))
    return bytes(packet)


def parse_dsu(data):
    if len(data) != 100:
        raise ValueError("DSU report size")
    magic, version, size, crc, server, kind = struct.unpack_from("<4sHHIII", data)
    if (magic, version, size, kind) != (b"DSUS", 1001, 84, 0x100002):
        raise ValueError("DSU header")
    if zlib.crc32(data[:8]+bytes(4)+data[12:]) != crc:
        raise ValueError("DSU CRC")
    slot, state, model, link, mac, battery, active, seq = struct.unpack_from("<4B6sBBI",data,20)
    timestamp, x, y, z, pitch, yaw, roll = struct.unpack_from("<Q6f", data, 68)
    return dict(server=server, slot=slot, state=state, model=model, link=link,
                mac=mac.hex(), battery=battery, active=active, seq=seq,
                buttons=int.from_bytes(data[36:40],"little"), sticks=tuple(data[40:44]),
                analog=tuple(data[44:56]), touches=[struct.unpack_from("<BBHH",data,i)
                                                    for i in (56,62)],
                timestamp=timestamp, accel=vector((x,y,z),3),
                gyro=vector((pitch,yaw,roll),3), gravity=vector((x,z,y),3))
