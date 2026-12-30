import ctypes
import unittest
import threading
from unittest.mock import Mock, patch
from phone_hub.actions import Actions, Input, ROOT
from phone_hub.gestures import ALL


class ActionTests(unittest.TestCase):
    def setUp(self):
        self.key = Mock()
        self.a = Actions(key=self.key)

    def test_default_observe(self):
        self.assertEqual(set(self.a.mapping),set(ALL+["shake",*self.a.labels]))
        self.assertEqual(len(self.a.labels),6)
        self.a.arrows = True
        self.a.steer(1)
        for name in self.a.mapping:
            self.assertEqual(self.a.trigger(name),"观察")
        self.key.assert_not_called()

    def test_execute_and_release(self):
        self.a.execute = self.a.arrows = True
        self.a.trigger("palm_flip")
        self.a.steer(-1)
        self.a.steer(-1)
        self.a.steer(1)
        self.a.execute = False
        self.a.steer(1)
        self.assertEqual([c.args for c in self.key.call_args_list],
          [("alt",True),("tab",True),("tab",False),("alt",False),
           ("left",True),("left",False),("right",True),("right",False)])

    @patch("phone_hub.actions.os.startfile",create=True)
    @patch("phone_hub.actions.subprocess.Popen")
    def test_dispatch(self,spawn,start):
        self.a.execute = True
        self.a.mapping.update(a={"exe":"editor.exe"},b={"python":"a.py","args":["1"]},
                              c={"open":"a.lnk"})
        for name in "abc":
            self.a.trigger(name)
        self.assertEqual(spawn.call_args_list[0].args[0],["editor.exe"])
        self.assertEqual(spawn.call_args.args[0][1:],[str(ROOT/"a.py"),"1"])
        start.assert_called_once_with(str(ROOT/"a.lnk"))

    def test_native_layout(self):
        self.assertEqual(Input.vk.offset,ctypes.sizeof(ctypes.c_void_p))
        self.assertEqual(ctypes.sizeof(Input),40 if Input.vk.offset==8 else 28)

    def test_combo_release_retry_even_in_observe(self):
        self.a.configure(execute=True)
        self.key.side_effect = [None,None,OSError("Tab up"),None,None]
        with self.assertRaisesRegex(OSError,"Tab up"):
            self.a.trigger("palm_flip")
        self.assertEqual(self.key.call_args.args,("alt",False))
        self.assertEqual(self.a.pending,{"tab"})
        self.a.configure(execute=False)
        self.a.steer(0)
        self.assertEqual(self.key.call_args.args,("tab",False))
        self.assertFalse(self.a.pending)

    def test_failed_keydown_and_multiple_releases(self):
        self.a.configure(execute=True)
        self.a.mapping["combo"] = "ctrl+alt+tab"
        self.key.side_effect = [None,None,OSError("down"),OSError("up"),OSError("up"),None,None]
        with self.assertRaisesRegex(OSError,"down"):
            self.a.trigger("combo")
        self.assertEqual(self.a.pending,{"ctrl","alt"})
        self.a.steer(0)
        self.assertFalse(self.a.pending)

    def test_watchdog_not_blocked_by_program(self):
        self.a.configure(execute=True,arrows=True)
        self.a.mapping["program"] = {"exe":"test"}
        self.a.steer(1)
        ready, finish = threading.Event(),threading.Event()
        def block(*args,**kw):
            ready.set()
            finish.wait(2)
        with patch("phone_hub.actions.subprocess.Popen",side_effect=block):
            worker = threading.Thread(target=self.a.trigger,args=("program",))
            worker.start()
            try:
                self.assertTrue(ready.wait(1))
                self.a.steer(0)
                self.assertTrue(worker.is_alive())
                self.assertEqual(self.key.call_args.args,("right",False))
            finally:
                finish.set()
                worker.join()
