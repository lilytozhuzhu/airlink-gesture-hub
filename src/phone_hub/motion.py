import math
import threading


def gravity_from_quaternion(q):
    """Rotate world down into device coordinates, quaternion order XYZW."""
    norm = math.hypot(*q)
    if norm < 1e-6:
        return (0,0,0)
    x,y,z,w = (v/norm for v in q)
    return (2*(w*y-x*z), -2*(y*z+w*x), 2*(x*x+y*y)-1)


class Motion:
    def __init__(self):
        self.lock = threading.RLock()
        self.dead, self.full = 4, 55
        self.reverse = False
        self.samples = 0
        self.reset()

    def reset(self, source=None):
        with self.lock:
            self.source = source
            self.last = self.shaken = -math.inf
            self.raw = self.offset = None
            self.angle = 0.

    def center(self):
        with self.lock:
            self.offset = self.raw
            self.angle = 0.

    def feed(self, data, now, source=None):
        with self.lock:
            if "gravity" in data or "quaternion" in data:
                if source != self.source or (self.raw is not None and now-self.last >= .2):
                    self.reset(source)
            return self._feed(data,now)

    def _feed(self, data, now):
        g = data.get("gravity")
        if g is None and "quaternion" in data:
            g = gravity_from_quaternion(data["quaternion"])
        if g is not None and math.hypot(*g[:2]) > .12:
            direction = math.degrees(math.atan2(g[1],g[0]))
            if self.raw is None:
                self.raw = direction
                self.center()
            self.raw += math.remainder(direction-self.raw,360)
            self.angle = self.raw-self.offset
            self.last = now
            self.samples += 1
        if "accel" in data and now-self.shaken > .65 and math.hypot(*data["accel"]) > 1.85:
            self.shaken = now
            return True
        return False

    def read(self, now):
        with self.lock:
            if self.raw is not None and now-self.last >= .2:
                self.reset(self.source)
            return self._read(now)

    def _read(self, now):
        age = now-self.last
        factor = max(0.,min(1.,(0.2-age)*10))
        angle = self.angle*factor*(-1 if self.reverse else 1)
        value = max(0.,min(1.,(abs(angle)-self.dead)/(self.full-self.dead)))
        return dict(angle=round(angle,2), steer=round(math.copysign(value,angle),4),
                    live=age < .2, dead=self.dead, full=self.full, reverse=self.reverse)
