"""In-process transport for environments that deny even loopback connect().
Keep the actual Uvicorn listeners open and exercise their protocol handlers.
"""
import asyncio
import contextlib
import socket
import ssl

import uvicorn
from uvicorn.protocols.http.h11_impl import H11Protocol
from uvicorn.server import ServerState
from websockets.client import ClientProtocol
from websockets.uri import parse_uri
try:
    from websockets.frames import OP_TEXT
except ImportError:
    from websockets.frames import Opcode
    OP_TEXT = Opcode.TEXT
from websockets.http11 import Response

from phone_hub.server import make_app


def loopback_denied():
    with socket.socket() as listener, socket.socket() as client:
        listener.bind(("127.0.0.1",0))
        listener.listen()
        client.settimeout(.5)
        code = client.connect_ex(listener.getsockname())
        if code == 10013:
            print("Windows denies loopback. Testing bound listeners with in-process transports.")
            return True
        return False


class LocalLoop(asyncio.SelectorEventLoop):
    # No network socketpair here. Poll briefly for FileResponse thread completions.
    def _make_self_pipe(self):
        self._ssock = socket.socket(type=socket.SOCK_DGRAM)
        self._ssock.bind(("127.0.0.1",0))
        self._ssock.setblocking(False)
        self._add_reader(self._ssock.fileno(),self._read_from_self)
        self.call_soon(self.pulse)

    def pulse(self):
        self.call_later(.005,self.pulse)

    def _close_self_pipe(self):
        self._remove_reader(self._ssock.fileno())
        self._ssock.close()

    def _write_to_self(self):
        pass


class Transport(asyncio.Transport):
    def __init__(self,hub):
        self.closed = False
        self.received = asyncio.Queue()
        config = uvicorn.Config(make_app(hub),ws="websockets-sansio",access_log=False,
                                log_level="warning",lifespan="off")
        config.load()
        self.protocol = H11Protocol(config,ServerState(),{})
        self.protocol.connection_made(self)

    def set_protocol(self,protocol):
        self.protocol = protocol

    def get_extra_info(self,name,default=None):
        if name in ("peername","sockname"):
            return ("127.0.0.1",12345)
        return default

    def write(self,data):
        self.received.put_nowait(data)

    def is_closing(self):
        return self.closed

    def close(self):
        if not self.closed:
            self.closed = True
            self.protocol.connection_lost(None)
            self.received.put_nowait(None)

    def pause_reading(self):
        pass

    def resume_reading(self):
        pass


async def http(hub,path):
    transport = Transport(hub)
    transport.protocol.data_received(
        f"GET {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n".encode())
    data = bytearray()
    async with asyncio.timeout(3):
        while (part:=await transport.received.get()) is not None:
            data.extend(part)
        # FileResponse closes its worker after the final response bytes arrive.
        await asyncio.gather(*tuple(transport.protocol.tasks))
    return bytes(data)


class Peer:
    def __init__(self,hub,url):
        self.transport = Transport(hub)
        self.client = ClientProtocol(parse_uri(url))
        self.events = asyncio.Queue()

    def flush(self):
        for data in self.client.data_to_send():
            if data:
                self.transport.protocol.data_received(data)

    async def event(self):
        while self.events.empty():
            data = await self.transport.received.get()
            if data is None:
                raise EOFError()
            if not data:
                continue
            self.client.receive_data(data)
            for event in self.client.events_received():
                self.events.put_nowait(event)
        return await self.events.get()

    async def send(self,text):
        self.client.send_text(text.encode())
        self.flush()

    async def recv(self):
        frame = await self.event()
        assert frame.opcode == OP_TEXT
        return frame.data.decode()


@contextlib.asynccontextmanager
async def connect_local(hub,url):
    peer = Peer(hub,url)
    peer.client.send_request(peer.client.connect())
    peer.flush()
    response = await asyncio.wait_for(peer.event(),2)
    assert isinstance(response,Response) and response.status_code == 101
    try:
        yield peer
    finally:
        peer.transport.close()
        await asyncio.sleep(0)


def handshake(tls,certs,ip):
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(certs/"server.pem",certs/"server.key")
    incoming,outgoing = ssl.MemoryBIO(),ssl.MemoryBIO()
    client = tls.wrap_bio(incoming,outgoing,server_hostname=ip)
    peer = server.wrap_bio(outgoing,incoming,server_side=True)
    for _ in range(8):
        for end in (client,peer):
            try:
                end.do_handshake()
            except ssl.SSLWantReadError:
                pass
        if client.version() and peer.version():
            client.write(b"test")
            assert peer.read(4) == b"test"
            return
    raise RuntimeError("TLS negotiation failed")
