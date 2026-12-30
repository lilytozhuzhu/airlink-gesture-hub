import ipaddress
import socket
import sys
from collections import deque
from math import ceil


def ethernet_ips():
    """Read the IPv4 Ethernet adapter list via Windows IP Helper."""
    import ctypes as c

    class Adapter(c.Structure):
        pass

    Adapter._fields_ = [
        ("next",c.POINTER(Adapter)), ("combo",c.c_uint), ("name",c.c_char*260),
        ("description",c.c_char*132), ("mac_length",c.c_uint), ("mac",c.c_byte*8),
        ("index",c.c_uint), ("kind",c.c_uint), ("dhcp",c.c_uint),
        ("current",c.c_void_p), ("ip_next",c.c_void_p), ("ip",c.c_char*16)]
    size = c.c_ulong()
    query = c.windll.iphlpapi.GetAdaptersInfo
    if query(None,c.byref(size)) != 111:  # ERROR_BUFFER_OVERFLOW
        return []
    buf = c.create_string_buffer(size.value)
    if query(buf,c.byref(size)):
        return []
    item = c.cast(buf,c.POINTER(Adapter))
    result = []
    while item:
        adapter = item.contents
        if adapter.kind == 6 and adapter.mac_length:
            result.append(adapter.ip.decode("ascii"))
        item = adapter.next
    return result


def lan_ip():
    addresses = ethernet_ips() if sys.platform == "win32" else []
    if not addresses:
        addresses = socket.gethostbyname_ex(socket.gethostname())[2]
    for prefix in ("192.168.31.", "192.168.", "10.", "172."):
        for addr in addresses:
            if addr.startswith(prefix) and ipaddress.ip_address(addr).is_private:
                return addr
    return "127.0.0.1"


def p95(values, digits=2):
    return round(sorted(values)[ceil(.95*len(values))-1], digits) if values else None


class Rate:
    """One-second live rate and interval-weighted rate over active segments."""
    def __init__(self):
        self.times = deque(maxlen=512)
        self.gaps = deque(maxlen=600)
        self.last = None
        self.maximum = self.elapsed = 0.
        self.intervals = self.interruptions = self.total = 0

    def add(self, now):
        if self.last is not None:
            gap = now-self.last
            if gap > .23:
                self.interruptions += 1
            # Without an explicit stop (e.g. UDP), count a long break once,
            # but don't time idle minutes as one frame.
            if 0 < gap <= 2:
                self.gaps.append(1000*gap)
                self.maximum = max(self.maximum,1000*gap)
                self.elapsed += gap
                self.intervals += 1
        self.last = now
        self.times.append(now)
        self.total += 1

    def pause(self):
        self.last = None
        self.times.clear()

    def hz(self, now, summary):
        if summary:
            return round(self.intervals/self.elapsed,2) if self.elapsed else None
        while self.times and now-self.times[0] >= 1:
            self.times.popleft()
        return len(self.times)


class Stats:
    """One sender within one round. Hand and motion sequences are independent."""
    def __init__(self):
        self.hand, self.valid, self.motion = Rate(), Rate(), Rate()
        self.rtt = deque(maxlen=600)
        self.geometry = deque(maxlen=600)
        self.infer = deque(maxlen=600)
        self.fps_sum = self.fps_count = self.fps = 0
        self.previous = {}
        self.sequences = {}
        self.bad = self.timeouts = self.replies = self.dropped = 0
        self.source = ""

    def packet(self, now, source, seq=None, kind="hand"):
        if seq is not None:
            key = (source,kind)
            before, timestamp = self.previous.get(key,(None,0))
            gap = 1 if before is None else (seq-before) & 0xffffffff
            if gap == 0 or gap > 0x7fffffff:
                if now-timestamp <= 2:
                    return False
                gap = 1
            counts = self.sequences.setdefault(kind,[0,0])
            counts[0] += 1
            counts[1] += gap-1
            self.previous[key] = (seq,now)
        self.source = source
        if kind == "hand":
            self.hand.add(now)
        return True

    def pause(self, kind):
        if kind == "hand":
            self.hand.pause()
            self.valid.pause()
            self.fps = 0
        else:
            self.motion.pause()
        self.previous.pop((self.source,kind),None)

    def sample_hand(self, frame, now, valid, ms):
        if valid:
            self.valid.add(now)
            self.geometry.append(ms)
        elif self.valid.last is not None and now-self.valid.last > 2:
            self.valid.pause()
        if "infer_fps" in frame:
            self.fps = frame["infer_fps"]
            self.fps_sum += self.fps
            self.fps_count += 1
        if "infer_ms" in frame:
            self.infer.append(frame["infer_ms"])

    def read(self, now, summary=False):
        def loss(kind):
            counts = self.sequences.get(kind)
            return round(100*counts[1]/sum(counts),2) if counts else None

        hand = self.hand.hz(now,summary)
        valid = self.valid.hz(now,summary)
        motion = self.motion.hz(now,summary)
        timing = self.valid if self.hand.total else self.motion
        maximum = round(timing.maximum,1) if timing.intervals else None
        fps = None
        if self.fps_count:
            fps = round(self.fps_sum/self.fps_count,2) if summary else (self.fps if hand else 0)
        probes = self.replies+self.timeouts
        return dict(hand_hz=hand, valid_hand_hz=valid, motion_hz=motion, infer_fps=fps,
                    hand_frames=self.hand.total, valid_frames=self.valid.total,
                    motion_frames=self.motion.total, source=self.source, errors=self.bad,
                    hz=(hand or 0)+(motion or 0), gap=maximum, max_frame_gap_ms=maximum,
                    frame_gap_p95_ms=p95(timing.gaps,1),
                    motion_gap_p95_ms=p95(self.motion.gaps,1),
                    motion_interruptions=self.motion.interruptions if self.motion.total else None,
                    interruptions=timing.interruptions if timing.total else None,
                    geometry_p95_ms=p95(self.geometry,3), infer_p95_ms=p95(self.infer),
                    loss=loss("hand" if self.hand.total else "motion"),
                    hand_loss=loss("hand"), motion_loss=loss("motion"),
                    rtt=round(sum(self.rtt)/len(self.rtt),2) if self.rtt else None,
                    p95=p95(self.rtt), rtt_p95_ms=p95(self.rtt), timeouts=self.timeouts,
                    timeout_pct=round(100*self.timeouts/probes,2) if probes else None,
                    send_dropped=self.dropped)
