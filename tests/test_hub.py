"""Slice 13 and phase 2 H1, hub side: TLS-PSK broker and responder, PSK self-test, the 8883 router, STUN agent,
FLV server, hub options and the embedded start/stop (VIDEO §5.4-§5.6, PHASE2 §C)."""
import asyncio
import base64
import ipaddress
import json
import socket
import ssl
import struct
import sys
from pathlib import Path

import flv_tags
import pytest

from mova_local import mqtt_codec as m
import mova_local.hub as hubpkg
from mova_local.hub import HubConfig, HubConfigError, decode_secret, load, read_secret, start_embedded, stun
from mova_local.hub import flv as flvmod
from mova_local.hub.mqtt import find_xp2p, psk_context, psk_selftest

pytestmark = pytest.mark.skipif(not hasattr(ssl.SSLContext, "set_psk_server_callback"),
                                reason="TLS-PSK needs Python 3.13+")

PK, DN = "PK0placeholder", "DN0placeholder"
KEY = b"not-a-real-secret-0123"  # built here, never a real value (R6)
INFO = "XP2P" + base64.b64encode(b"placeholder-session").decode() + "%2.4.72"


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 10))


def psk_client(identity=PK + DN, key=KEY, hints=None):
    c = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    c.check_hostname, c.verify_mode = False, ssl.CERT_NONE  # PSK: no certificate (test client only)
    c.maximum_version = ssl.TLSVersion.TLSv1_2
    c.set_ciphers("PSK-AES128-CBC-SHA")  # the cipher the robot's SDK needs

    def cb(hint):
        if hints is not None:
            hints.append(hint)
        return identity, key
    c.set_psk_client_callback(cb)
    return c


@pytest.fixture
def hub_files(tmp_path):
    secret = tmp_path / "tx-secret"
    secret.write_text(base64.b64encode(KEY).decode() + "\n")
    return secret


def fake_puller(tmp_path, monkeypatch, body):
    """Stands in for our xnet client (same argv): logs argv, runs body, notes SIGTERM."""
    script = tmp_path / "puller"
    script.write_text(
        f"#!{sys.executable}\nimport json, os, signal, sys, time\n"
        f"log = {str(tmp_path / 'puller.log')!r}\n"
        "open(log, 'a').write(json.dumps({'argv': sys.argv[1:]}) + '\\n')\n"
        "def bye(*_):\n    open(log, 'a').write('TERM\\n'); sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, bye)\n" + body)
    script.chmod(0o755)
    real = flvmod.puller
    monkeypatch.setattr(flvmod, "puller", lambda cfg, info, port: [str(script), *real(cfg, info, port)[4:]])
    return script


def live_puller(tmp_path, monkeypatch, first, then=b"", every=0.05):
    """A fake puller that writes `first`, then `then` again and again."""
    data = tmp_path / "live.flv"
    data.write_bytes(first)
    fake_puller(tmp_path, monkeypatch, f"out = sys.stdout.buffer\nout.write(open({str(data)!r}, 'rb').read()); out.flush()\n"
                                       f"while True:\n    time.sleep({every}); out.write({then!r}); out.flush()\n")


def make_cfg(tmp_path, hub_files, **kw):
    base = dict(product_key=PK, device_name=DN, device_secret_file=str(hub_files), stun_ips=["127.0.0.1"],
                mqtt_port=0, stun_port=0, flv_port=0)
    return HubConfig(**{**base, **kw})


class Hub:
    def __init__(self, hub):
        assert hub.status.state == "running", hub.status
        self.hub = hub
        self.mqtt_port = hub.mqtt.sockets[0].getsockname()[1]
        self.flv_port = hub.flv.sockets[0].getsockname()[1]


async def started(cfg):
    return Hub(await start_embedded(cfg, read_secret(cfg.device_secret_file), mqtt_host="127.0.0.1"))


async def sdk(port, **kw):
    """Connect like the robot's SDK: TLS-PSK, CONNECT, subscribe to the reply topics."""
    r, w = await asyncio.open_connection("127.0.0.1", port, ssl=psk_client(**kw))
    w.write(m.build_connect(PK + DN, PK + DN, None, 60))
    w.write(m.build_subscribe(1, [(f"$thing/down/property/{PK}/{DN}", 1), (f"$sys/operation/result/{PK}/{DN}", 0)]))
    return r, w


async def packets(r, n, timeout=2.0):
    buf, out = b"", []
    while len(out) < n:
        data = await asyncio.wait_for(r.read(65536), timeout)
        assert data, "connection closed"
        got, buf = m.parse(buf + data)
        out += got
    return out


async def flv_get(port, path):
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(f"GET {path} HTTP/1.1\r\nHost: hub\r\nConnection: close\r\n\r\n".encode())
    head = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 5)
    return int(head.split(b" ")[1]), head.decode(), r, w


def test_sdk_handshake_reports_and_replies(tmp_path, hub_files):
    async def go():
        h = await started(make_cfg(tmp_path, hub_files))
        try:
            status, _, r, w = await flv_get(h.flv_port, "/status")
            assert status == 200 and json.loads(await r.read()) == {"xp2p_info": False, "age_s": None}
            r, w = await sdk(h.mqtt_port)
            assert [type(p) for p in await packets(r, 2)] == [m.Connack, m.Suback]

            report = {"method": "report", "clientToken": "tok-1", "params": {"_sys_xp2p_info": INFO}}
            w.write(m.build_publish(f"$thing/up/property/{PK}/{DN}", json.dumps(report).encode(), 1, 5))
            ack, reply = await packets(r, 2)
            assert ack == m.Ack(m.PUBACK, 5)
            assert reply.topic == f"$thing/down/property/{PK}/{DN}"
            assert json.loads(reply.payload) == {"method": "report_reply", "clientToken": "tok-1", "code": 0,
                                                 "status": "success"}
            assert h.hub.broker.xp2p_info == INFO

            w.write(m.build_publish(f"$thing/up/property/{PK}/{DN}",
                                    json.dumps({"method": "get_status", "clientToken": 7}).encode()))
            (reply,) = await packets(r, 1)
            assert json.loads(reply.payload) == {"method": "get_status_reply", "clientToken": 7, "code": 0,
                                                 "status": "success", "data": {"reported": {}, "control": {}}}

            w.write(m.build_publish(f"$sys/operation/{PK}/{DN}", b'{"type":"get"}'))
            (reply,) = await packets(r, 1)
            body = json.loads(reply.payload)
            assert reply.topic == f"$sys/operation/result/{PK}/{DN}" and body["type"] == "get"
            assert body["ntptime1"] == body["ntptime2"] and abs(body["ntptime1"] / 1000 - body["time"]) < 1

            # another product's topic, bad JSON and a malformed xp2p value get no answer and change nothing
            w.write(m.build_publish(f"$thing/up/property/OTHER/{DN}", json.dumps(report).encode()))
            w.write(m.build_publish(f"$thing/up/property/{PK}/{DN}", b"not json"))
            w.write(m.build_publish(f"$thing/up/property/{PK}/{DN}",
                                    json.dumps({"params": {"_sys_xp2p_info": "-rf; x"}}).encode()))
            with pytest.raises(TimeoutError):
                await packets(r, 1, timeout=0.3)
            assert h.hub.broker.xp2p_info == INFO

            # acceptance: /status shows xp2p_info true with an age under 60 s
            status, _, r2, w2 = await flv_get(h.flv_port, "/status")
            body = json.loads(await r2.read())
            assert status == 200 and body["xp2p_info"] is True and 0 <= body["age_s"] < 60
            w.close()
        finally:
            await h.hub.stop()
    run(go())


@pytest.mark.parametrize("identity, key", [(PK + DN, KEY), ("OTHER" + DN, KEY), (PK + DN, b"x" * 22)])
def test_only_the_licence_psk_completes_the_handshake(tmp_path, hub_files, identity, key):
    async def go():
        h = await started(make_cfg(tmp_path, hub_files))
        try:
            if (identity, key) == (PK + DN, KEY):  # positive control
                r, w = await sdk(h.mqtt_port)
                assert isinstance((await packets(r, 1))[0], m.Connack)
                w.close()
            else:
                with pytest.raises((ssl.SSLError, ConnectionError)):
                    r, w = await sdk(h.mqtt_port, identity=identity, key=key)
                    await packets(r, 1)
        finally:
            await h.hub.stop()
    run(go())


def test_find_xp2p_nested_and_bounded():
    assert find_xp2p({"a": [{"b": {"_sys_xp2p_info": "v"}}]}) == "v"
    deep = {"_sys_xp2p_info": "v"}
    for _ in range(20):
        deep = {"x": deep}
    assert find_xp2p(deep) is None and find_xp2p("x") is None


def test_stun_reply_is_56_bytes_and_forward_rewrites():
    req = struct.pack(">HH", 1, 0) + bytes.fromhex("12213443") + bytes(range(12))
    out = stun.reply(req, ("198.51.100.7", 40000), ("192.0.2.5", 20002))
    assert len(out) == 56 and out[:4] == b"\x01\x01\x00\x24" and out[4:20] == req[4:20]
    assert out[20:32] == struct.pack(">HHBBH", 1, 8, 0, 1, 40000) + socket.inet_aton("198.51.100.7")
    assert out[32:44] == struct.pack(">HHBBH", 4, 8, 0, 1, 20002) + socket.inet_aton("192.0.2.5")
    assert out[44:56] == struct.pack(">HHBBH", 5, 8, 0, 1, 20002) + socket.inet_aton("192.0.2.5")
    assert stun.reply(b"\x01\x01" + bytes(18), ("198.51.100.7", 1), ("192.0.2.5", 2)) is None
    assert stun.reply(req[:19], ("198.51.100.7", 1), ("192.0.2.5", 2)) is None

    pkt = b"\x06\xfc" + struct.pack(">H", 5555) + socket.inet_aton("198.51.100.9") + b"payload-0123456789xyz"
    assert stun.forward(pkt) == (("198.51.100.9", 5555), b"\x06\xfc" + b"payload-0123456789xyz")
    assert stun.forward(pkt[:27]) is None and stun.forward(b"\x06\xfd" + pkt[2:]) is None


def test_forward_leaves_from_the_socket_the_destination_used():
    class T:
        def __init__(self):
            self.sent = []

        def sendto(self, data, addr):
            self.sent.append((data, addr))
    a, b = T(), T()
    agent = stun.Agent()
    req = struct.pack(">HH", 1, 0) + bytes(16)
    agent.datagram(b, ("192.0.2.6", 20002), req, ("192.168.50.9", 5555))  # peer used socket b for STUN
    pkt = b"\x06\xfc" + struct.pack(">H", 5555) + socket.inet_aton("192.168.50.9") + bytes(20)
    agent.datagram(a, ("192.0.2.5", 20002), pkt, ("192.168.50.1", 1))
    assert a.sent == [] and b.sent[-1] == (b"\x06\xfc" + bytes(20), ("192.168.50.9", 5555))
    pkt2 = pkt[:2] + struct.pack(">H", 6000) + pkt[4:]  # unknown destination: the receiving socket
    agent.datagram(a, ("192.0.2.5", 20002), pkt2, ("192.168.50.1", 1))
    assert a.sent == [(b"\x06\xfc" + bytes(20), ("192.168.50.9", 6000))]


def test_stun_over_udp(tmp_path, hub_files):
    async def go():
        h = await started(make_cfg(tmp_path, hub_files))
        try:
            port = h.hub.udp[0].get_extra_info("sockname")[1]
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(2)
            s.sendto(struct.pack(">HH", 1, 0) + bytes.fromhex("12213443") + bytes(12), ("127.0.0.1", port))
            data = await asyncio.to_thread(s.recv, 100)
            assert len(data) == 56 and data[26:28] == struct.pack(">H", s.getsockname()[1])
            s.close()
        finally:
            await h.hub.stop()
    run(go())


def test_live_flv_streams_the_puller_and_stops_it(tmp_path, hub_files, monkeypatch):
    flv = flv_tags.START + flv_tags.key(0) + flv_tags.inter(1, 70000)
    live_puller(tmp_path, monkeypatch, flv, flv_tags.inter(2))

    async def go():
        h = await started(make_cfg(tmp_path, hub_files))
        try:
            status, head, _, _ = await flv_get(h.flv_port, "/live.flv")
            assert status == 503  # no xp2p info yet: puller not started
            assert not (tmp_path / "puller.log").exists()

            h.hub.broker.on_publish(f"$thing/up/property/{PK}/{DN}",
                                    json.dumps({"params": {"_sys_xp2p_info": INFO}}).encode())
            status, head, r, w = await flv_get(h.flv_port, "/live.flv")
            assert status == 200 and "Content-Type: video/x-flv" in head and "Cache-Control: no-cache" in head
            assert "Content-Length" not in head
            data = b""
            while len(data) < len(flv):
                data += await asyncio.wait_for(r.read(65536), 5)
            assert data.startswith(flv)
            w.close()  # the viewer leaves
            log = tmp_path / "puller.log"
            for _ in range(200):
                if "TERM" in log.read_text():
                    break
                await asyncio.sleep(0.02)
            first, term = log.read_text().splitlines()[:2]
            assert term == "TERM"
            argv = json.loads(first)["argv"]
            assert argv[0] == INFO and argv[1].startswith("127.0.0.1:") and argv[2:] == [PK, DN]
        finally:
            await h.hub.stop()
    run(go())


async def ready_hub(tmp_path, hub_files):
    h = await started(make_cfg(tmp_path, hub_files))
    h.hub.broker.on_publish(f"$thing/up/property/{PK}/{DN}", json.dumps({"params": {"_sys_xp2p_info": INFO}}).encode())
    return h


async def until(check):
    for _ in range(300):
        if check():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition not met")


def puller_log(tmp_path):
    """(pullers started, pullers stopped)"""
    log = tmp_path / "puller.log"
    lines = log.read_text().splitlines() if log.exists() else []
    return sum(line != "TERM" for line in lines), lines.count("TERM")


def test_viewers_share_one_puller(tmp_path, hub_files, monkeypatch):
    """Two at once and a late one get one puller; it stops with the last of them, and a new viewer starts a new one."""
    t = flv_tags
    stale, gop = t.key(0) + t.inter(1), t.key(2) + t.inter(3)
    live_puller(tmp_path, monkeypatch, t.START + stale + gop, t.inter(4))

    async def go():
        h = await ready_hub(tmp_path, hub_files)
        try:
            both = await asyncio.gather(*(flv_get(h.flv_port, "/live.flv") for _ in range(2)))
            assert [v[0] for v in both] == [200, 200]
            for _, _, r, _ in both:
                await asyncio.wait_for(r.readuntil(t.inter(4)), 5)
            status, _, r, w = await flv_get(h.flv_port, "/live.flv")
            want = t.START + gop + t.inter(4)  # from the newest keyframe, not from the start of the stream
            assert status == 200 and await asyncio.wait_for(r.readexactly(len(want)), 5) == want
            assert puller_log(tmp_path) == (1, 0)

            both[0][3].close()
            w.close()
            await asyncio.sleep(0.3)
            await asyncio.wait_for(both[1][2].readuntil(t.inter(4)), 5)
            assert puller_log(tmp_path) == (1, 0)  # one viewer is left: it keeps the puller
            both[1][3].close()
            await until(lambda: puller_log(tmp_path) == (1, 1))

            status, _, _, w = await flv_get(h.flv_port, "/live.flv")
            assert status == 200 and puller_log(tmp_path) == (2, 1)
            w.close()
        finally:
            await h.hub.stop()
    run(go())


def test_a_viewer_who_comes_while_the_puller_stops_gets_a_new_one(tmp_path, hub_files, monkeypatch):
    """The old puller must be gone first: the robot serves one connection at a time."""
    live_puller(tmp_path, monkeypatch, flv_tags.START + flv_tags.key(0), flv_tags.inter(1))
    script = tmp_path / "puller"
    script.write_text(script.read_text().replace("def bye(*_):\n", "def bye(*_):\n    time.sleep(0.5)\n"))

    async def go():
        h = await ready_hub(tmp_path, hub_files)
        try:
            _, _, _, w = await flv_get(h.flv_port, "/live.flv")
            w.close()
            await asyncio.sleep(0.25)
            assert puller_log(tmp_path) == (1, 0)  # still stopping
            status, _, _, w = await flv_get(h.flv_port, "/live.flv")
            assert status == 200
            kinds = [line == "TERM" for line in (tmp_path / "puller.log").read_text().splitlines()]
            assert kinds == [False, True, False]  # started, stopped, and only then started again
            w.close()
        finally:
            await h.hub.stop()
    run(go())


def test_all_viewers_end_with_the_puller_and_can_come_back(tmp_path, hub_files, monkeypatch):
    live_puller(tmp_path, monkeypatch, flv_tags.START + flv_tags.key(0), flv_tags.inter(1))
    script = tmp_path / "puller"
    script.write_text(script.read_text().replace("while True:", "for _ in range(10):"))

    async def go():
        h = await ready_hub(tmp_path, hub_files)
        try:
            both = await asyncio.gather(*(flv_get(h.flv_port, "/live.flv") for _ in range(2)))
            for status, _, r, w in both:
                assert status == 200 and (await asyncio.wait_for(r.read(), 5)).startswith(flv_tags.START)
                w.close()
            status, _, _, w = await flv_get(h.flv_port, "/live.flv")
            assert status == 200 and puller_log(tmp_path)[0] == 2
            w.close()
        finally:
            await h.hub.stop()
    run(go())


def test_a_slow_viewer_is_dropped_and_the_others_go_on(tmp_path, hub_files, monkeypatch, caplog):
    live_puller(tmp_path, monkeypatch, flv_tags.START + flv_tags.key(0), flv_tags.inter(1, 200_000), every=0.005)

    async def go():
        h = await ready_hub(tmp_path, hub_files)
        _, _, _, slow = await flv_get(h.flv_port, "/live.flv")  # never reads
        try:
            _, _, r, w = await flv_get(h.flv_port, "/live.flv")
            while "reads too slowly" not in caplog.text:
                assert await asyncio.wait_for(r.read(1 << 20), 5)
            for _ in range(20):
                assert await asyncio.wait_for(r.read(1 << 20), 5)
            assert puller_log(tmp_path) == (1, 0)
            w.close()
        finally:
            slow.transport.abort()  # or a failing run waits for it in hub.stop()
            await h.hub.stop()
    run(go())


@pytest.mark.parametrize("data", [b"not an flv stream", flv_tags.HEADER + b"\x09" + b"\xff" * 30])
def test_live_flv_502_on_a_broken_stream(tmp_path, hub_files, monkeypatch, data):
    live_puller(tmp_path, monkeypatch, data)

    async def go():
        h = await ready_hub(tmp_path, hub_files)
        try:
            status, _, _, w = await flv_get(h.flv_port, "/live.flv")
            assert status == 502
            w.close()
            await until(lambda: puller_log(tmp_path) == (1, 1))
        finally:
            await h.hub.stop()
    run(go())


def test_live_flv_502_when_the_puller_gives_nothing(tmp_path, hub_files, monkeypatch):
    fake_puller(tmp_path, monkeypatch, "sys.exit(3)\n")

    async def go():
        h = await started(make_cfg(tmp_path, hub_files))
        try:
            h.hub.broker.on_publish(f"$thing/up/property/{PK}/{DN}",
                                    json.dumps({"params": {"_sys_xp2p_info": INFO}}).encode())
            status, _, _, w = await flv_get(h.flv_port, "/live.flv")
            assert status == 502
            w.close()
        finally:
            await h.hub.stop()
    run(go())


@pytest.mark.parametrize("allow, status", [(["127.0.0.1"], 200), (["192.0.2.1"], 403)])
def test_flv_source_allowlist(tmp_path, hub_files, allow, status):
    async def go():
        h = await started(make_cfg(tmp_path, hub_files, flv_allow=allow))
        try:
            assert (await flv_get(h.flv_port, "/status"))[0] == status
            assert (await flv_get(h.flv_port, "/live.flv"))[0] == (503 if status == 200 else 403)
        finally:
            await h.hub.stop()
    run(go())


def write_opts(tmp_path, **opts):
    p = tmp_path / "hub.json"
    p.write_text(json.dumps(opts))
    return str(p)


def test_hub_options(tmp_path, hub_files):
    secret = hub_files
    good = dict(product_key=PK, device_name=DN, device_secret_file=str(secret), stun_ips=["192.0.2.5"])
    cfg = load(write_opts(tmp_path, **good))
    assert (cfg.mqtt_port, cfg.stun_port, cfg.flv_port, cfg.flv_allow) == (8883, 20002, 18080, ["127.0.0.1"])
    assert (cfg.http_host, cfg.device_ip, cfg.passthrough, cfg.psk_hint) == ("127.0.0.1", "", "", "tx")
    ok = load(write_opts(tmp_path, **good, device_ip="192.0.2.7", passthrough="192.0.2.8:18883", psk_hint=""))
    assert (ok.device_ip, ok.passthrough, ok.psk_hint) == ("192.0.2.7", "192.0.2.8:18883", "")
    assert read_secret(cfg.device_secret_file) == KEY

    with pytest.raises(HubConfigError) as e:
        load(write_opts(tmp_path, product_key=PK))
    for name in ("device_name", "device_secret_file", "stun_ips"):
        assert f"{name}: required" in str(e.value)
    for bad in ({"rt_pull": "/x"}, {"xp2p_lib": "/x"}, {"stun_ips": []},
                {"stun_ips": ["2001:db8::1"]}, {"product_key": "a b"}, {"flv_allow": ["x"]}, {"mqtt_port": 0},
                {"device_secret": "inline"}, {"device_ip": "robot"}, {"passthrough": "192.0.2.8"},
                {"passthrough": "192.0.2.8:0"}, {"passthrough": ":18883"}, {"passthrough": "a b:1"},
                {"psk_hint": "x" * 129}, {"psk_hint": "tab\t"}, {"http_host": "localhost"}):
        with pytest.raises(HubConfigError) as e:
            load(write_opts(tmp_path, **{**good, **bad}))
        assert "inline" not in str(e.value) and str(tmp_path) not in str(e.value)  # never echoes values

    for content in ("not base64!", base64.b64encode(b"short").decode()):
        secret.write_text(content)
        with pytest.raises(HubConfigError):
            read_secret(str(secret))
        with pytest.raises(HubConfigError) as e:
            decode_secret(content)  # the add-on's inline option, same rule
        assert content not in str(e.value)
    assert decode_secret(base64.b64encode(KEY).decode() + "\n") == KEY


def test_live_flv_with_our_own_client(tmp_path, hub_files, monkeypatch):
    """The hub runs python -m mova_local.hub.xnet pull against a fake device behind its own agent."""
    sys.path.insert(0, str(Path(__file__).parent))
    from xnet_device import Device
    monkeypatch.setattr(stun, "LAN", stun.LAN + (ipaddress.ip_network("127.0.0.0/8"),))
    flv = flv_tags.START + flv_tags.key(0) + b"".join(flv_tags.inter(n, 3000) for n in range(1, 30))

    async def go():
        h = await started(make_cfg(tmp_path, hub_files))
        agent = h.hub.udp[0].get_extra_info("sockname")[:2]
        d = await Device.start(agent, PK, DN, flv=flv, endless=flv_tags.inter(99))
        try:
            h.hub.broker.on_publish(f"$thing/up/property/{PK}/{DN}",
                                    json.dumps({"params": {"_sys_xp2p_info": d.info}}).encode())
            status, head, r, w = await flv_get(h.flv_port, "/live.flv")
            assert status == 200 and "Content-Type: video/x-flv" in head
            data = b""
            while len(data) < len(flv):
                data += await asyncio.wait_for(r.read(65536), 5)
            assert data.startswith(flv)
            w.close()
            assert any(q.startswith("GET /ipc.p2p.com/ipc.flv?") for q in d.requests)
        finally:
            d.close()
            await h.hub.stop()
    run(go())


def test_live_flv_only_on_get(tmp_path, hub_files, monkeypatch):
    fake_puller(tmp_path, monkeypatch, "")

    async def go():
        h = await started(make_cfg(tmp_path, hub_files))
        try:
            h.hub.broker.on_publish(f"$thing/up/property/{PK}/{DN}",
                                    json.dumps({"params": {"_sys_xp2p_info": INFO}}).encode())
            for method in ("POST", "HEAD", "PUT"):
                r, w = await asyncio.open_connection("127.0.0.1", h.flv_port)
                w.write(f"{method} /live.flv HTTP/1.1\r\nHost: hub\r\nConnection: close\r\n\r\n".encode())
                assert (await r.read()).startswith(b"HTTP/1.1 405")
                w.close()
            assert not (tmp_path / "puller.log").exists()  # no puller started
            status, _, _, w = await flv_get(h.flv_port, "/live.flv")  # positive control: GET runs it
            assert status == 502 and (tmp_path / "puller.log").exists()  # the empty fake gives no data
            w.close()
        finally:
            await h.hub.stop()
    run(go())


class _Sock:
    def __init__(self):
        self.sent = []

    def sendto(self, data, addr):
        self.sent.append((data, addr))


def _fwd(ip):
    return b"\x06\xfc" + struct.pack(">H", 7000) + socket.inet_aton(ip) + bytes(20)


def test_forward_goes_only_to_lan_addresses():
    agent, t = stun.Agent(), _Sock()
    for ip in ("8.8.8.8", "198.51.100.9", "127.0.0.1", "172.32.0.1", "224.0.0.1", "255.255.255.255"):
        agent.datagram(t, ("192.0.2.5", 20002), _fwd(ip), ("192.168.1.5", 1))
    assert t.sent == []  # not an open UDP relay
    lan = ("10.1.2.3", "172.16.0.1", "172.31.255.1", "192.168.1.2", "169.254.0.9")
    for ip in lan:
        agent.datagram(t, ("192.0.2.5", 20002), _fwd(ip), ("192.168.1.5", 1))
    assert [addr for _, addr in t.sent] == [(ip, 7000) for ip in lan]


def test_routes_are_capped_oldest_first():
    agent, t = stun.Agent(), _Sock()
    req = struct.pack(">HH", 1, 0) + bytes(16)
    peers = [(f"10.0.{i // 256}.{i % 256}", 1) for i in range(stun.MAX_ROUTES + 10)]
    agent.datagram(t, ("192.0.2.5", 20002), req, peers[0])
    for i, peer in enumerate(peers[1:], 1):
        agent.datagram(t, ("192.0.2.5", 20002), req, peer)
        if i == stun.MAX_ROUTES - 2:
            agent.datagram(t, ("192.0.2.5", 20002), req, peers[0])  # a fresh STUN keeps a peer's route
    assert len(agent.routes) == stun.MAX_ROUTES
    assert peers[0] in agent.routes and peers[-1] in agent.routes and peers[1] not in agent.routes


# --- phase 2 H1: PSK self-test, identity hint, 8883 router, STUN source filter, embedded lifecycle ---

def test_selftest_passes_with_the_right_key_and_fails_with_a_wrong_one():
    async def go():
        assert await psk_selftest(psk_context(PK + DN, KEY, "tx"), PK + DN, KEY, "tx") is None
        # the hub's context holds another key than the licence: the robot could never connect
        reason = await psk_selftest(psk_context(PK + DN, b"y" * 22, "tx"), PK + DN, KEY, "tx")
        assert reason == "the right key was refused"
        reason = await psk_selftest(psk_context(PK + DN, KEY, None), PK + DN, KEY, "tx")
        assert reason == "the identity hint was not sent"
    run(go())


def test_selftest_failure_turns_video_off_and_binds_nothing(tmp_path, hub_files, monkeypatch):
    real = hubpkg.psk_context
    monkeypatch.setattr(hubpkg, "psk_context", lambda ident, key, hint=None: real(ident, b"z" * 22, hint))

    async def go():
        cfg = make_cfg(tmp_path, hub_files)
        hub = await start_embedded(cfg, read_secret(cfg.device_secret_file), mqtt_host="127.0.0.1")
        st = hub.status.as_dict()
        assert st["state"] == "failed" and st["video"] is False
        assert st["line"] == "real-time video off: TLS-PSK self-test failed (the right key was refused)"
        assert hub.mqtt is None and hub.flv is None and hub.udp == []
        assert PK not in st["line"] and DN not in st["line"]
        await hub.stop()  # harmless on a hub that never started
        assert hub.status.state == "failed"
    run(go())


def test_selftest_failure_without_psk_support(tmp_path, hub_files, monkeypatch):
    def no_psk(*a, **kw):
        raise RuntimeError("the hub needs Python 3.13 or newer (TLS-PSK support in the ssl module)")
    monkeypatch.setattr(hubpkg, "psk_context", no_psk)

    async def go():
        cfg = make_cfg(tmp_path, hub_files)
        hub = await start_embedded(cfg, KEY, mqtt_host="127.0.0.1")
        assert hub.status.state == "failed" and "Python 3.13" in hub.status.line and hub.mqtt is None
    run(go())


@pytest.mark.parametrize("hint, seen", [("tx", "tx"), ("", None)])
def test_identity_hint_reaches_the_sdk(tmp_path, hub_files, hint, seen):
    async def go():
        h = await started(make_cfg(tmp_path, hub_files, psk_hint=hint))
        try:
            hints = []
            r, w = await sdk(h.mqtt_port, hints=hints)
            assert isinstance((await packets(r, 1))[0], m.Connack) and hints == [seen]
            w.close()
        finally:
            await h.hub.stop()
    run(go())


async def upstream():
    """A fake other add-on on loopback: records what it gets and echoes it back."""
    got = bytearray()

    async def handle(r, w):
        while data := await r.read(65536):
            got.extend(data)
            w.write(data)
            await w.drain()
        w.close()
    srv = await asyncio.start_server(handle, "127.0.0.1", 0)
    return srv, srv.sockets[0].getsockname()[1], got


@pytest.mark.parametrize("device_ip", ["", "127.0.0.1"])
def test_router_gives_the_robot_peer_psk(tmp_path, hub_files, device_ip):
    async def go():
        srv, port, got = await upstream()
        h = await started(make_cfg(tmp_path, hub_files, device_ip=device_ip, passthrough=f"127.0.0.1:{port}"))
        try:
            for _ in range(20):  # the TLS upgrade after accept must not lose the first bytes
                r, w = await sdk(h.mqtt_port)
                assert [type(p) for p in await packets(r, 2)] == [m.Connack, m.Suback]
                w.close()
            assert got == b""  # nothing went to the other add-on
        finally:
            await h.hub.stop()
            srv.close()
    run(go())


def test_router_pipes_another_peer_byte_for_byte(tmp_path, hub_files):
    payload = bytes(range(256)) * 300 + b"\xff\x00\x80"  # not text, longer than one read

    async def go():
        srv, port, got = await upstream()
        h = await started(make_cfg(tmp_path, hub_files, device_ip="192.0.2.7", passthrough=f"127.0.0.1:{port}"))
        try:
            r, w = await asyncio.open_connection("127.0.0.1", h.mqtt_port)
            w.write(payload)
            back = await asyncio.wait_for(r.readexactly(len(payload)), 5)
            assert back == payload and bytes(got) == payload
            w.close()
            # a TLS client from a non-robot address is piped too, its ClientHello untouched
            with pytest.raises((ssl.SSLError, ConnectionError, asyncio.IncompleteReadError, TimeoutError)):
                await asyncio.wait_for(asyncio.open_connection("127.0.0.1", h.mqtt_port, ssl=psk_client()), 1)
            assert got[len(payload)] == 0x16  # TLS handshake record
        finally:
            await h.hub.stop()
            srv.close()
    run(go())


@pytest.mark.parametrize("passthrough", ["", "127.0.0.1:1"])
def test_router_closes_another_peer_without_upstream(tmp_path, hub_files, passthrough):
    async def go():
        h = await started(make_cfg(tmp_path, hub_files, device_ip="192.0.2.7", passthrough=passthrough))
        try:
            r, w = await asyncio.open_connection("127.0.0.1", h.mqtt_port)
            w.write(b"\x10\x00")
            try:  # closed: an end of stream, or a reset when our bytes were still unread
                assert await asyncio.wait_for(r.read(), 6) == b""
            except ConnectionResetError:
                pass
            w.close()
            with pytest.raises((ssl.SSLError, ConnectionError)):  # and no PSK for it either
                await asyncio.wait_for(asyncio.open_connection("127.0.0.1", h.mqtt_port, ssl=psk_client()), 6)
        finally:
            await h.hub.stop()
    run(go())


def test_router_stop_closes_piped_connections(tmp_path, hub_files):
    async def go():
        srv, port, _ = await upstream()
        h = await started(make_cfg(tmp_path, hub_files, device_ip="192.0.2.7", passthrough=f"127.0.0.1:{port}"))
        r, w = await asyncio.open_connection("127.0.0.1", h.mqtt_port)
        w.write(b"x")
        assert await asyncio.wait_for(r.readexactly(1), 5) == b"x"
        await asyncio.wait_for(h.hub.stop(), 5)  # an open pipe does not hold the stop
        assert await asyncio.wait_for(r.read(), 5) == b""
        w.close()
        srv.close()
    run(go())


def stun_req():
    return struct.pack(">HH", 1, 0) + bytes.fromhex("12213443") + bytes(12)


def test_stun_drops_datagrams_from_non_lan_non_robot_sources():
    agent, t = stun.Agent(device_ip="203.0.113.9"), _Sock()
    local = ("192.0.2.5", 20002)
    for src in ("198.51.100.1", "8.8.8.8", "203.0.113.10"):
        agent.datagram(t, local, stun_req(), (src, 4000))
        agent.datagram(t, local, _fwd("192.168.1.2"), (src, 4000))
    assert t.sent == [] and agent.routes == {}
    for src in ("203.0.113.9", "192.168.1.5", "10.0.0.2", "127.0.0.1"):  # robot, LAN, the host itself
        agent.datagram(t, local, stun_req(), (src, 4000))
    assert [addr for _, addr in t.sent] == [(s, 4000) for s in ("203.0.113.9", "192.168.1.5", "10.0.0.2",
                                                                    "127.0.0.1")]
    agent.datagram(t, local, _fwd("192.168.1.2"), ("203.0.113.9", 4000))  # the robot may forward
    assert t.sent[-1][1] == ("192.168.1.2", 7000)


def test_status_and_stop(tmp_path, hub_files):
    async def go():
        h = await started(make_cfg(tmp_path, hub_files))
        assert h.hub.status.as_dict() == {"state": "running", "video": True, "line": "real-time video on"}
        await hubpkg.stop(h.hub)
        assert h.hub.status.as_dict() == {"state": "stopped", "video": False, "line": "real-time video stopped"}
        assert not h.hub.mqtt.is_serving() and not h.hub.flv.is_serving()
        assert all(t.is_closing() for t in h.hub.udp)
        await asyncio.wait_for(h.hub.wait(), 1)
    run(go())


def test_a_failed_part_stops_the_others(tmp_path, hub_files):
    async def go():
        h = await started(make_cfg(tmp_path, hub_files))
        h.hub.udp[0].close()  # the STUN socket goes away
        await asyncio.wait_for(h.hub.wait(), 2)
        st = h.hub.status
        assert (st.state, st.video, st.line) == ("failed", False, "real-time video off: the STUN agent stopped")
        assert not h.hub.mqtt.is_serving() and not h.hub.flv.is_serving()
    run(go())


def test_a_part_that_cannot_bind_stops_the_others(tmp_path, hub_files):
    async def go():
        taken = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        port = taken.sockets[0].getsockname()[1]
        try:
            cfg = make_cfg(tmp_path, hub_files, flv_port=port)
            hub = await start_embedded(cfg, KEY, mqtt_host="127.0.0.1")
            assert hub.status.state == "failed" and hub.status.video is False
            assert hub.status.line.startswith(f"real-time video off: the hub HTTP port 127.0.0.1:{port} could not open")
            assert not hub.mqtt.is_serving() and all(t.is_closing() for t in hub.udp)
            await asyncio.wait_for(hub.wait(), 1)
        finally:
            taken.close()
    run(go())


def test_standalone_entry_exits_non_zero_when_the_hub_fails(tmp_path, hub_files, monkeypatch):
    from mova_local.hub import __main__ as hubmain
    monkeypatch.setattr(hubpkg, "psk_context", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("no PSK")))
    opts = write_opts(tmp_path, product_key=PK, device_name=DN, device_secret_file=str(hub_files),
                      stun_ips=["127.0.0.1"])  # nothing binds: the self-test fails first
    assert asyncio.run(asyncio.wait_for(hubmain.main(opts), 10)) == 1


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.mark.parametrize("bad, name", [({"passthrough": "no-port"}, "passthrough"), ({"stun_ips": []}, "stun_ips"),
                                       ({"device_ip": "robot"}, "device_ip"), ({"psk_hint": "été"}, "psk_hint"),
                                       ({"http_host": "localhost"}, "http_host"), ({"secret": b"short"}, "secret")])
def test_embedded_start_checks_a_hand_built_config(tmp_path, hub_files, bad, name):
    """The add-on builds HubConfig itself, so load()'s checks must also run here: a failed status, nothing bound."""
    async def go():
        port = free_port()
        secret = bad.pop("secret", KEY)
        cfg = make_cfg(tmp_path, hub_files, mqtt_port=port, device_secret_file="", **bad)
        hub = await start_embedded(cfg, secret, mqtt_host="127.0.0.1")
        assert (hub.status.state, hub.status.video) == ("failed", False) and hub.mqtt is None
        assert hub.status.line.startswith("real-time video off: invalid hub option") and name in hub.status.line
        assert "no-port" not in hub.status.line and "robot" not in hub.status.line  # names, never values
        s = socket.socket()
        s.bind(("127.0.0.1", port))  # 8883 was never taken
        s.close()
        good = await start_embedded(make_cfg(tmp_path, hub_files, device_secret_file=""), KEY, mqtt_host="127.0.0.1")
        assert good.status.state == "running"  # positive control: the same build with valid values runs
        await good.stop()
    run(go())


def test_talk_during_live_flv_end_to_end_on_one_connection(tmp_path, hub_files, monkeypatch):
    """The real hub, the real `xnet live` client and the fake device: POST /talk while /live.flv streams goes out
    on the video's connection (voice on stream 7), and the video goes on."""
    sys.path.insert(0, str(Path(__file__).parent))
    from xnet_device import Device
    monkeypatch.setattr(stun, "LAN", stun.LAN + (ipaddress.ip_network("127.0.0.0/8"),))
    tags = b""
    for i in range(4):
        data = bytes([0xAF, 1]) + bytes([i]) * 20
        tag = bytes([8]) + len(data).to_bytes(3, "big") + (i * 20).to_bytes(3, "big") + b"\0\0\0\0" + data
        tags += tag + len(tag).to_bytes(4, "big")
    talk = b"FLV\x01\x04\0\0\0\x09\0\0\0\0" + tags

    async def go():
        h = await started(make_cfg(tmp_path, hub_files))
        agent = h.hub.udp[0].get_extra_info("sockname")[:2]
        d = await Device.start(agent, PK, DN, flv=flv_tags.START + flv_tags.key(0),
                               endless=flv_tags.inter(1))
        try:
            h.hub.broker.on_publish(f"$thing/up/property/{PK}/{DN}",
                                    json.dumps({"params": {"_sys_xp2p_info": d.info}}).encode())
            status, _, r, w = await flv_get(h.flv_port, "/live.flv")
            assert status == 200
            seen = [0]

            async def video():
                while piece := await r.read(65536):
                    seen[0] += len(piece)
            reader = asyncio.ensure_future(video())
            pr, pw = await asyncio.open_connection("127.0.0.1", h.flv_port)
            pw.write(b"POST /talk HTTP/1.1\r\nHost: hub\r\nConnection: close\r\nContent-Type: video/x-flv\r\n"
                     + f"Content-Length: {len(talk)}\r\n\r\n".encode() + talk)
            raw = await asyncio.wait_for(pr.read(), 20)
            pw.close()
            assert raw.split(b" ")[1] == b"200"
            assert json.loads(raw.split(b"\r\n\r\n", 1)[1]) == {"ok": True, "result": "sent=4 fails=0 status=200"}
            assert [sid for sid, line in d.heads] == [3, 5, 7] and d.heads[2][1] == "POST /ipc.p2p.com/voice"
            assert bytes(d.voice) == tags and d.closes == [7]
            before = seen[0]
            await asyncio.sleep(0.3)
            assert seen[0] > before  # the video went on after the talk
            w.close()
            reader.cancel()
        finally:
            d.close()
            await h.hub.stop()
    run(go())
