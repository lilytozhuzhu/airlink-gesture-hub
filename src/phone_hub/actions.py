import ctypes
import os
from pathlib import Path
import subprocess
import sys
import threading
import tomllib

ROOT = Path(__file__).resolve().parents[2]
VK = dict(ctrl=17, shift=16, alt=18, win=91, tab=9, enter=13, space=32,
          esc=27, backspace=8, delete=46, left=37, right=39, up=38, down=40,
          pageup=33, pagedown=34, home=36, end=35, play=179, next=176,
          prev=177, mute=173, volume_up=175, volume_down=174)
VK.update({c:ord(c.upper()) for c in "abcdefghijklmnopqrstuvwxyz0123456789"})
VK.update({f"f{i}":111+i for i in range(1,25)})


class Input(ctypes.Structure):
    # INPUT union occupies 32 bytes on Win64, 24 on Win32 (MOUSEINPUT).
    # kind includes the four alignment bytes preceding the union on Win64.
    _fields_ = [("kind", ctypes.c_size_t), ("vk",ctypes.c_uint16),
                ("scan",ctypes.c_uint16), ("flags",ctypes.c_uint32),
                ("time",ctypes.c_uint32), ("extra",ctypes.c_size_t),
                ("padding",ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p)==8
                 else ctypes.c_uint32*2)]


def send(key, down):
    vk = VK[key]
    extended = 33 <= vk <= 46 or vk >= 173 or vk == 91
    event = Input(kind=1,vk=vk,flags=int(extended) | (0 if down else 2))
    if ctypes.windll.user32.SendInput(1,ctypes.byref(event),ctypes.sizeof(event)) != 1:
        raise OSError("SendInput 失败，请检查前台窗口权限")


def validate_spec(spec):
    if isinstance(spec, str):
        text = spec.strip()
        if not text:
            return ""
        keys = [k.strip().lower() for k in text.split("+")]
        if any(not k or k not in VK for k in keys):
            raise ValueError("未知按键 " + text)
        return "+".join(keys)
    if isinstance(spec, dict):
        kinds = [k for k in ("open", "exe", "python") if k in spec]
        if len(kinds) != 1:
            raise ValueError("动作字典必须包含且仅包含 open、exe 或 python 之一")
        kind = kinds[0]
        target = spec[kind]
        if not isinstance(target, str) or not target.strip():
            raise ValueError(f"{kind} 目标不能为空")
        out = {kind: target.strip()}
        if "args" in spec:
            args = spec["args"]
            if not isinstance(args, list) or any(not isinstance(a, str) for a in args):
                raise ValueError("args 必须是字符串列表")
            out["args"] = list(args)
        return out
    raise ValueError("动作格式必须是快捷键字符串或包含 open/exe/python 的字典")


class Actions:
    def __init__(self, path=ROOT/"config/actions.toml", key=send):
        with path.open("rb") as f:
            config = tomllib.load(f)
        self.mapping = dict(config["actions"])
        self.base_mapping = dict(self.mapping)
        self.labels = dict(config["buttons"])
        self.key = key
        self.execute = self.arrows = False
        self.held = None
        self.pending = set()
        self.lock = threading.Lock()

    def set_action(self, name, spec):
        if not isinstance(name, str) or not name.strip():
            raise ValueError("动作名称不能为空")
        normalized = validate_spec(spec)
        with self.lock:
            self.mapping[name] = normalized
        return normalized

    def restore_action(self, name):
        with self.lock:
            if name in self.base_mapping:
                self.mapping[name] = self.base_mapping[name]
            else:
                self.mapping.pop(name, None)

    def configure(self, **modes):
        with self.lock:
            for key in ("execute", "arrows"):
                if key in modes:
                    setattr(self,key,modes[key] is True)

    def _release(self, keys):
        error = None
        for key in keys:
            try:
                self.key(key,False)
                self.pending.discard(key)
            except OSError as exc:
                self.pending.add(key)
                error = exc
        return error

    def steer(self, value):
        with self.lock:
            target = None
            if self.execute and self.arrows and abs(value) >= .12:
                target = "right" if value > 0 else "left"
            if self.held and target != self.held:
                self.pending.add(self.held)
                self.held = None
            error = self._release(tuple(self.pending))
            if error:
                raise error
            if target and not self.held:
                self.key(target,True)
                self.held = target

    def trigger(self, name):
        with self.lock:
            spec = self.mapping.get(name)
            if not self.execute:
                return "观察"
            if not spec:
                return "未绑定"
            if isinstance(spec,str):
                keys = [k.strip().lower() for k in spec.split("+")]
                if any(not k or k not in VK for k in keys):
                    raise ValueError("未知按键 " + spec)
                pressed = []
                try:
                    for key in keys:
                        if key != self.held:
                            self.key(key,True)
                            pressed.append(key)
                finally:
                    error = self._release(reversed(pressed))
                if error:
                    raise error
                return "已执行"
            spec = dict(spec)
        if "open" in spec:
            target = str(spec["open"])
            os.startfile(target if "://" in target else str(ROOT/target))
        else:
            args = spec.get("args",[])
            command = ([sys.executable, str(ROOT/spec["python"])] if "python" in spec
                       else [spec["exe"]])
            subprocess.Popen(command+args, cwd=ROOT)
        return "已执行"
