import argparse
import asyncio
import contextlib
import faulthandler
import socket
import sys
import threading

from .certs import CERTS, GUIDE, generate, ensure
from .network_diag import lan_ip


def _bind_tcp(addr, port, scheme):
    sock = socket.socket()
    try:
        sock.bind((addr, port))
    except OSError as exc:
        sock.close()
        raise OSError(f"TCP {scheme.upper()} 绑定 {addr}:{port} 失败（{exc}）") from exc
    return sock


async def serve(ip, ports, stop=None, ready=None, certs=CERTS):
    import uvicorn
    from .server import Hub, make_app

    class Listener(uvicorn.Server):
        # asyncio.run owns Ctrl+C for both listeners.
        capture_signals = contextlib.nullcontext

    hub = Hub(ip,ports)
    app = make_app(hub)
    async with hub.listening(), contextlib.AsyncExitStack() as stack:
        servers = []
        tasks = []
        for scheme in ("http","https"):
            if ports.get(scheme) is None:
                continue
            tls = {}
            if scheme == "https":
                tls = dict(ssl_certfile=str(certs/"server.pem"),ssl_keyfile=str(certs/"server.key"))
            config = uvicorn.Config(app,ws="websockets-sansio",lifespan="off",
                                    access_log=False,log_level="warning",**tls)
            server = Listener(config)
            sockets = []
            for addr in dict.fromkeys((ip,"127.0.0.1")):
                sock = stack.enter_context(_bind_tcp(addr,ports[scheme],scheme))
                ports[scheme] = sock.getsockname()[1]
                sockets.append(sock)
            servers.append((server,sockets))
        for server,sockets in servers:
            tasks.append(asyncio.create_task(server.serve(sockets=sockets)))
        failed = False
        try:
            while not all(s.started for s,_ in servers):
                for task in tasks:
                    if task.done():
                        task.result()
                        raise RuntimeError("服务未能启动")
                await asyncio.sleep(.01)
            print(f"观察模式 | 电脑 http://127.0.0.1:{ports['http']}/  局域网 http://{ip}:{ports['http']}/",flush=True)
            print(f"手机/平板 {hub.mobile_url}   Ctrl+C 停止",flush=True)
            print(f"目标 {ip} | TrackOSC / ZIG SIM OSC → UDP {ports['osc']} | "
                  f"ZIG SIM JSON → UDP {ports['json']} | DSU 本地 UDP {ports['dsu']}",flush=True)
            if ready:
                ready.set_result(hub)
            if stop is None:
                await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
            else:
                await stop.wait()
        except BaseException:
            failed = True
            raise
        finally:
            hub.actions.configure(execute=False)
            hub.watchdog()
            for server,_ in servers:
                server.should_exit = True
            results = await asyncio.gather(*tasks,return_exceptions=True)
            if not failed:
                for result in results:
                    if isinstance(result,BaseException) and not isinstance(result,asyncio.CancelledError):
                        raise result


def _start_watchdog(timeout=8.0):
    def dump():
        print(f"\n[Phone Hub] 启动超过 {int(timeout)} 秒仍未就绪，打印当前阻塞堆栈：",file=sys.stderr,flush=True)
        faulthandler.dump_traceback(file=sys.stderr,all_threads=False)
        sys.stderr.flush()
    timer = threading.Timer(timeout,dump)
    timer.daemon = True
    timer.start()
    return timer


def main():
    parser = argparse.ArgumentParser(description="Phone Hub · 局域网控制台")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--https",action="store_true")
    mode.add_argument("--no-https",action="store_true")
    parser.add_argument("--gen-cert",action="store_true",help="生成证书后退出")
    parser.add_argument("--ip",default=None)
    for name,port in dict(http=8080,https=8443,osc=9000,json=9001,dsu=26760).items():
        parser.add_argument("--"+name+"-port",type=int,default=port)
    args = parser.parse_args()
    ip = args.ip or lan_ip()
    tls = not args.no_https and (args.https or CERTS.is_dir())
    if args.gen_cert:
        print(f"[Phone Hub] 正在为 {ip} 生成本地证书...",flush=True)
        generate(ip)
        print(GUIDE,flush=True)
        return
    print(f"[Phone Hub] 正在启动，目标局域网 IP: {ip} ...",flush=True)
    if tls:
        print("[Phone Hub] 正在检查 HTTPS 证书...",flush=True)
        ensure(ip)
        print(GUIDE,flush=True)
    if ip == "127.0.0.1":
        print("未选择局域网地址，仅限本机。可用 --ip 指定有线 IPv4。",flush=True)
    print(f"[Phone Hub] 正在启动监听端口（HTTP {args.http_port}"
          f"{f' / HTTPS {args.https_port}' if tls else ''}）...",flush=True)
    watchdog = _start_watchdog(8.0)

    async def _run():
        ready = asyncio.get_running_loop().create_future()
        ready.add_done_callback(lambda _: watchdog.cancel())
        await serve(ip,dict(http=args.http_port,https=args.https_port if tls else None,
                    osc=args.osc_port,json=args.json_port,dsu=args.dsu_port),ready=ready)

    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        print("\n[Phone Hub] 已停止。",flush=True)
    except OSError as exc:
        print(f"[Phone Hub] 启动失败：{exc}",file=sys.stderr,flush=True)
        parser.error(str(exc))
    finally:
        watchdog.cancel()
