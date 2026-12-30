"""Windows working set and private commit in a fresh interpreter, ports assigned by OS."""
import ctypes
import sys


def sample(stage):
    class Counters(ctypes.Structure):
        _fields_ = [("size", ctypes.c_uint), ("faults", ctypes.c_uint),
                    ("peak", ctypes.c_size_t), ("rss", ctypes.c_size_t),
                    ("other", ctypes.c_size_t * 6), ("private", ctypes.c_size_t)]
    data = Counters()
    if not ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(-1), ctypes.byref(data), ctypes.sizeof(data)):
        raise ctypes.WinError()
    print(f"{stage}: WS {data.rss/2**20:.2f} MiB  Private {data.private/2**20:.2f} MiB")


async def exercise(certs):
    from phone_hub.main import serve
    ready = asyncio.get_running_loop().create_future()
    stop = asyncio.Event()
    ports = dict.fromkeys(("http", "https", "osc", "json", "dsu"), 0)
    task = asyncio.create_task(serve("127.0.0.1", ports, stop, ready, certs))
    await asyncio.wait([task, ready], return_when=asyncio.FIRST_COMPLETED)
    if task.done():
        task.result()
    hub = ready.result()
    try:
        await asyncio.sleep(.25)
        sample("listening")
        from local_transport import connect_local
        async with connect_local(hub, f"ws://127.0.0.1:{ports['http']}/ws?device=iphone") as ws:
            await ws.recv()
            sample("connected")
            for i in range(2000):
                points = [(0.35 + j % 4 * .04, 0.25 + j // 4 * .07, 1) for j in range(21)]
                hub.ingest(dict(hand=points, gravity=(1,0,0), seq=i), "WS load")
                if i % 5 == 0:
                    hub.state()
                if i in (999,1999):
                    await asyncio.sleep(.15)
                    sample(f"{i+1} frames")
    finally:
        stop.set()
        await task


if __name__ == "__main__":
    if len(sys.argv) > 1:
        sample("python + ctypes")
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    sys.path[:0] = [str(root), str(root/"tests")]
    if len(sys.argv) == 1:
        import tempfile
        import subprocess
        from phone_hub.certs import generate
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            generate("127.0.0.1", Path(tmp))
            for _ in range(3):
                subprocess.run([sys.executable, __file__, tmp], check=True)
    else:
        import asyncio
        import starlette.applications
        import uvicorn
        from local_transport import LocalLoop, loopback_denied
        sample("framework")
        factory = LocalLoop if loopback_denied() else None
        asyncio.run(exercise(Path(sys.argv[1])), loop_factory=factory)
