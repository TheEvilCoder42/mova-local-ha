"""A fake robot for the xnet tests and the interop harness: answers the handshake through an agent and serves
`ipc.flv` (a given FLV, then `endless` again and again) and `voice` (collects the audio) over our own xntp.
Synthetic data only."""
import asyncio
import random

from mova_local.hub.xnet import info, wire
from mova_local.hub.xnet.xntp import Receiver, Sender

OK_HEAD = b"HTTP/1.1 200 OK\r\nServer: fake\r\nTransfer-Encoding: chunked\r\n\r\n"


class Device(asyncio.DatagramProtocol):
    def __init__(self, agent, pk, dn, flv=b"", piece=4096, drop=0.0, seed=1, endless=False):
        self.agent, self.pk, self.dn, self.flv, self.piece, self.endless = agent, pk, dn, flv, piece, endless
        self.drop, self.rand = drop, random.Random(seed)  # drop: share of our data datagrams lost on the way out
        self.client = None  # the client's outer address once it punched through
        self.rx = self.tx = None
        self.frames, self.voice, self.requests = wire.Frames(), bytearray(), []
        self.voice_sid, self.dechunk = None, wire.Dechunk()
        self.heads, self.closes = [], []  # (stream id, request line) of every request; streams the client closed
        self.closed = asyncio.get_running_loop().create_future()
        self.dropped = 0

    @classmethod
    async def start(cls, agent, pk, dn, host="127.0.0.1", **kw):
        loop = asyncio.get_running_loop()
        d = cls(agent, pk, dn, **kw)
        await loop.create_datagram_endpoint(lambda: d, local_addr=(host, 0))
        d.outer = d.transport.get_extra_info("sockname")[:2]
        d.peer = info.peer_name(agent, d.outer)
        d.info = info.encrypt_info(d.peer, pk, dn)
        d.transport.sendto(wire.stun_request(), agent)  # registers our route at the agent
        d.ticker = loop.create_task(d._tick())
        return d

    def connection_made(self, transport):
        self.transport = transport

    def _send(self, data, addr=None):
        if data[:2] == b"\x05\x01" and self.rand.random() < self.drop:
            self.dropped += 1
            return
        if not self.transport.is_closing():
            self.transport.sendto(data, addr or self.client)

    def datagram_received(self, data, addr):
        addr = addr[:2]
        if data[:2] == wire.FWD:
            self._handshake(data)
        elif addr != self.client:
            return
        elif data[:2] == b"\x05\x01":
            first = self.rx.last_fb == 0
            self.rx.receive(data)
            if first and self.rx.last_fb == 0:  # the robot acks the first packet at once (captured); ours waits
                self._send(self.rx._feedback(asyncio.get_running_loop().time()))
        elif data[:2] == b"\x05\x02":
            self.tx.on_ack(data)
        elif data[:2] == b"\x05\x04" and not self.closed.done():
            self.closed.set_result(True)

    def _handshake(self, data):
        h = wire.parse_handshake(data)
        if h is None:
            return
        kind, items, src_agent, src_outer = h
        if kind in (0x0431, 0x04FF) and 0x0451 in items:
            sid = items[0x0451]
            for k, aim in ((0x0432, src_agent), (0x0404, src_outer)):
                msg = wire.answer(k, sid, self.agent, self.outer)
                self.transport.sendto(wire.via_agent(src_outer, aim, self.agent, self.outer, msg), self.agent)
        elif kind == 0x0401:
            if self.client is None:
                loop = asyncio.get_running_loop()
                self.client = src_outer
                self.rx = Receiver(self._send, self._deliver, loop.time)
                self.tx = Sender(self._send, loop.time)
            for k in (0x0405, 0x0402):
                self._send(wire.direct(self.client, self.agent, self.outer, wire.message(k)), self.client)

    def _deliver(self, data):
        for sid, kind, payload in self.frames.feed(data):
            if kind == wire.HEAD:
                line = payload.split(b"\r\n")[0].decode("latin1")
                self.requests.append(payload.decode("latin1"))
                self.heads.append((sid, line.split("?")[0]))
                self.tx.write(wire.frame(sid, wire.HEAD, OK_HEAD))
                if line.startswith("GET /ipc.p2p.com/ipc.flv"):
                    asyncio.get_running_loop().create_task(self._stream(sid))
                elif line.startswith("POST /ipc.p2p.com/voice"):
                    self.voice_sid, self.dechunk = sid, wire.Dechunk()
            elif kind == wire.BODY and sid == self.voice_sid:
                self.voice += self.dechunk.feed(payload)
            elif kind == wire.STREAM_CLOSE:
                self.closes.append(sid)

    async def _stream(self, sid):
        for i in range(0, len(self.flv), self.piece):
            part = self.flv[i:i + self.piece]
            self.tx.write(wire.frame(sid, wire.BODY, b"%x\r\n" % len(part) + part + b"\r\n"))
            await asyncio.sleep(0.002)
        while self.endless and not self.closed.done():  # a live stream: only the client ends it
            part = self.endless if isinstance(self.endless, bytes) else bytes(self.piece)
            self.tx.write(wire.frame(sid, wire.BODY, b"%x\r\n" % len(part) + part + b"\r\n"))
            await asyncio.sleep(0.02)
        for _ in range(500):  # the end chunk goes alone, once everything before it is acknowledged
            if self.tx.idle():
                break
            await asyncio.sleep(0.01)
        self.tx.write(wire.frame(sid, wire.BODY, b"0\r\n\r\n"))

    async def _tick(self):
        loop = asyncio.get_running_loop()
        while not self.transport.is_closing():
            if self.rx:
                if self.rx.deadline is not None and loop.time() >= self.rx.deadline:
                    self.rx.timer()
                self.tx.timer()
            await asyncio.sleep(0.005)

    def close(self):
        self.ticker.cancel()
        self.transport.close()
