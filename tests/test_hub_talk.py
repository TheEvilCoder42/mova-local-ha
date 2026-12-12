"""Phase 2 H1: the hub's POST /talk and POST /talk_live (VIDEO §5.6, EXTRAS §6.4, PHASE2 §C5).

No TLS here, so these run on any Python: the hub HTTP handler is served alone with a stand-in broker.
"""
import asyncio
import base64
import ipaddress
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import flv_tags
import pytest

from mova_local import httpd
from mova_local.hub import HubConfig, stun
from mova_local.hub import talk as talkmod
from mova_local.hub.flv import Flv

PK, DN = "PK0placeholder", "DN0placeholder"
INFO = "XP2P" + base64.b64encode(b"placeholder-session").decode() + "%2.4.72"


def run(coro):
    return asyncio.run(asyncio.wait_for(coro, 20))


def fake_flv(n_audio=3):
    tags = b""
    for i in range(n_audio):
        data = bytes([0xAF, 1]) + bytes([i]) * 20
        tag = bytes([8]) + len(data).to_bytes(3, "big") + (i * 20).to_bytes(3, "big") + b"\0\0\0\0" + data
        tags += tag + len(tag).to_bytes(4, "big")
    return b"FLV\x01\x04\0\0\0\x09\0\0\0\0" + tags


def fake_talker(tmp_path, monkeypatch, body):
    """Stands in for `python -m mova_local.hub.xnet talk` (same argv): logs argv, the source's bytes and its
    mode, then runs body."""
    script = tmp_path / "talker"
    log = tmp_path / "talk.log"
    script.write_text(
        f"#!{sys.executable}\nimport json, os, signal, sys, time\n"
        f"log = {str(log)!r}\n"
        "def note(**kw):\n    open(log, 'a').write(json.dumps(kw) + '\\n')\n"
        "def bye(*_):\n    note(term=True); sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, bye)\n"
        "src = sys.argv[3]\n"
        "if src == '-':\n    data = sys.stdin.buffer.read()\n"
        "else:\n    data = open(src, 'rb').read(); note(mode=oct(os.stat(src).st_mode & 0o777))\n"
        "note(argv=sys.argv[1:], data=data.hex())\n" + body)
    script.chmod(0o755)
    real = talkmod.talker
    monkeypatch.setattr(talkmod, "talker", lambda cfg, info, port, src: [str(script), *real(cfg, info, port, src)[4:]])
    return log


def entries(log):
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def cfg(**kw):
    return HubConfig(**{**dict(product_key=PK, device_name=DN, device_secret_file="", stun_ips=["127.0.0.1"],
                                stun_port=20002), **kw})


async def serve(info=INFO, agent_port=None, **kw):
    broker = SimpleNamespace(xp2p_info=info, age=lambda: 1.0)
    c = cfg(**kw)
    port = agent_port or c.stun_port
    srv = await httpd.serve("127.0.0.1", 0, Flv(c, broker, port, talkmod.Talk(c, broker, port)).handle)
    return srv, srv.sockets[0].getsockname()[1]


async def post(port, path, body=b"", headers=None):
    r, w = await asyncio.open_connection("127.0.0.1", port)
    head = {"Host": "hub", "Connection": "close", "Content-Type": "video/x-flv", "Content-Length": str(len(body)),
            **(headers or {})}
    w.write(f"POST {path} HTTP/1.1\r\n".encode() + "".join(f"{k}: {v}\r\n" for k, v in head.items()).encode()
            + b"\r\n" + body)
    raw = await asyncio.wait_for(r.read(), 15)
    w.close()
    status = int(raw.split(b" ")[1])
    text = raw.split(b"\r\n\r\n", 1)[1]
    try:
        return status, json.loads(text)
    except ValueError:
        return status, text


def test_talk_plays_the_whole_flv_and_answers_the_result(tmp_path, monkeypatch):
    log = fake_talker(tmp_path, monkeypatch, "print('send service status=200', file=sys.stderr)\n"
                                             "print('sent=3 fails=0', file=sys.stderr)\n")
    flv = fake_flv()

    async def go():
        srv, port = await serve(agent_port=4242)
        try:
            assert await post(port, "/talk", flv) == (200, {"ok": True, "result": "sent=3 fails=0"})
        finally:
            await httpd.stop(srv)
    run(go())
    mode, call = entries(log)
    assert call["argv"][0] == INFO and call["argv"][1] == "127.0.0.1:4242" and call["argv"][3:] == [PK, DN]
    assert bytes.fromhex(call["data"]) == flv and mode["mode"] == "0o600"
    assert not os.path.exists(call["argv"][2])  # the audio file is gone once played


def test_talk_failure_is_502_with_the_result_line(tmp_path, monkeypatch):
    fake_talker(tmp_path, monkeypatch, "print('sent=2 fails=1', file=sys.stderr); sys.exit(1)\n")

    async def go():
        srv, port = await serve()
        try:
            assert await post(port, "/talk", fake_flv()) == (502, {"ok": False, "result": "sent=2 fails=1"})
        finally:
            await httpd.stop(srv)
    run(go())


def test_talk_not_ready_line_and_last_line_fallback(tmp_path, monkeypatch):
    fake_talker(tmp_path, monkeypatch, "print('x', file=sys.stderr); print('not ready (timeout)', file=sys.stderr)\n"
                                       "print('sent=0 fails=0', file=sys.stderr); sys.exit(1)\n")

    async def go():
        srv, port = await serve()
        try:
            assert await post(port, "/talk", fake_flv()) == (502, {"ok": False, "result": "not ready (timeout)"})
        finally:
            await httpd.stop(srv)
    run(go())


def test_talk_size_and_flv_checks(tmp_path, monkeypatch):
    log = fake_talker(tmp_path, monkeypatch, "")

    async def go():
        srv, port = await serve()
        try:
            assert (await post(port, "/talk", b""))[0] == 411
            assert (await post(port, "/talk", b"FLV" + bytes(10)))[0] == 413  # 13 bytes: a header, no tag
            # declared over 4 MiB: refused from the header, before any body byte is read
            assert (await post(port, "/talk", b"", {"Content-Length": str(4 * 1024 * 1024 + 1)}))[0] == 413
            assert (await post(port, "/talk", b"MP3" + bytes(30)))[0] == 400
            assert (await post(port, "/talk", b"x", {"Transfer-Encoding": "chunked", "Content-Length": "0"}))[0] \
                == 411
            assert not log.exists()  # no talker started
            assert (await post(port, "/talk", b"FLV" + bytes(11)))[0] == 200  # positive control: 14 bytes pass
            assert log.exists()
        finally:
            await httpd.stop(srv)
    run(go())


def test_talk_4_mib_body_passes(tmp_path, monkeypatch):
    log = fake_talker(tmp_path, monkeypatch, "")
    flv = fake_flv() + bytes(4 * 1024 * 1024 - len(fake_flv()))

    async def go():
        srv, port = await serve()
        try:
            assert (await post(port, "/talk", flv))[0] == 200
        finally:
            await httpd.stop(srv)
    run(go())
    assert len(bytes.fromhex(entries(log)[-1]["data"])) == 4 * 1024 * 1024


def test_talk_needs_xp2p_info(tmp_path, monkeypatch):
    log = fake_talker(tmp_path, monkeypatch, "")

    async def go():
        srv, port = await serve(info=None)
        try:
            assert (await post(port, "/talk", fake_flv()))[0] == 503
            assert (await post(port, "/talk_live", b"", {"Transfer-Encoding": "chunked"}))[0] == 503
        finally:
            await httpd.stop(srv)
    run(go())
    assert not log.exists()


def test_one_speaker_at_a_time(tmp_path, monkeypatch):
    gate = tmp_path / "gate"
    fake_talker(tmp_path, monkeypatch, f"while not os.path.exists({str(gate)!r}):\n    time.sleep(0.02)\n"
                                       "print('sent=3 fails=0', file=sys.stderr)\n")
    monkeypatch.setattr(talkmod, "TALK_WAIT", 0.2)
    monkeypatch.setattr(talkmod, "LIVE_WAIT", 0.2)

    async def go():
        srv, port = await serve()
        try:
            first = asyncio.ensure_future(post(port, "/talk", fake_flv()))
            await asyncio.sleep(0.5)
            assert (await post(port, "/talk", fake_flv()))[0] == 409
            assert (await post(port, "/talk_live", b"", {"Transfer-Encoding": "chunked"}))[0] == 409
            gate.write_text("")
            assert (await first)[0] == 200
            assert (await post(port, "/talk", fake_flv()))[0] == 200  # free again
        finally:
            await httpd.stop(srv)
    run(go())


def test_talk_timeout_kills_the_talker_and_frees_the_speaker(tmp_path, monkeypatch):
    log = fake_talker(tmp_path, monkeypatch, "time.sleep(60)\n")
    monkeypatch.setattr(talkmod, "TALK_TIMEOUT", 0.5)

    async def go():
        srv, port = await serve()
        try:
            assert (await post(port, "/talk", fake_flv()))[0] == 504
            assert (await post(port, "/talk", fake_flv()))[0] == 504  # the lock was released
        finally:
            await httpd.stop(srv)
    run(go())
    assert sum(1 for e in entries(log) if e.get("term")) == 2


def test_talk_routes_obey_the_allowlist_and_methods(tmp_path, monkeypatch):
    log = fake_talker(tmp_path, monkeypatch, "")

    async def go():
        srv, port = await serve(flv_allow=["192.0.2.1"])
        try:
            assert (await post(port, "/talk", fake_flv()))[0] == 403
            assert (await post(port, "/talk_live", b"", {"Transfer-Encoding": "chunked"}))[0] == 403
        finally:
            await httpd.stop(srv)
        srv, port = await serve()
        try:
            r, w = await asyncio.open_connection("127.0.0.1", port)
            w.write(b"GET /talk HTTP/1.1\r\nHost: hub\r\nConnection: close\r\n\r\n")
            assert (await r.read()).startswith(b"HTTP/1.1 405")
            w.close()
        finally:
            await httpd.stop(srv)
    run(go())
    assert not log.exists()


def chunked(pieces):
    return b"".join(b"%x\r\n" % len(p) + p + b"\r\n" for p in pieces) + b"0\r\n\r\n"


def test_talk_live_pipes_the_chunked_upload(tmp_path, monkeypatch):
    log = fake_talker(tmp_path, monkeypatch, "print('sent=3 fails=0', file=sys.stderr)\n")
    flv = fake_flv()
    pieces = [flv[:5], flv[5:40], flv[40:]]

    async def go():
        srv, port = await serve()
        try:
            assert (await post(port, "/talk_live", b"FLV"))[0] == 411  # not chunked
            got = await post(port, "/talk_live", chunked(pieces), {"Transfer-Encoding": "chunked"})
            assert got == (200, {"ok": True, "result": "sent=3 fails=0"})
        finally:
            await httpd.stop(srv)
    run(go())
    (call,) = entries(log)
    assert call["argv"][2] == "-" and bytes.fromhex(call["data"]) == flv


def test_talk_live_client_drop_frees_the_speaker_and_ends_the_talker(tmp_path, monkeypatch):
    log = fake_talker(tmp_path, monkeypatch, "print('sent=1 fails=0', file=sys.stderr)\n")
    monkeypatch.setattr(talkmod, "LIVE_WAIT", 0.2)

    async def go():
        srv, port = await serve()
        try:
            r, w = await asyncio.open_connection("127.0.0.1", port)
            w.write(b"POST /talk_live HTTP/1.1\r\nHost: hub\r\nTransfer-Encoding: chunked\r\n\r\n"
                    + b"%x\r\n" % 20 + fake_flv(1)[:20] + b"\r\n")
            await w.drain()
            await asyncio.sleep(0.5)  # the talker runs and has the first chunk
            w.close()  # the microphone side goes away mid-upload
            for _ in range(250):
                if entries(log):
                    break
                await asyncio.sleep(0.02)
            assert entries(log) and bytes.fromhex(entries(log)[0]["data"]) == fake_flv(1)[:20]
            got = await post(port, "/talk_live", chunked([fake_flv()]), {"Transfer-Encoding": "chunked"})
            assert got[0] == 200  # the speaker is free again
        finally:
            await httpd.stop(srv)
    run(go())


def test_talk_with_our_own_client(tmp_path, monkeypatch):
    """The hub runs python -m mova_local.hub.xnet talk against a fake device behind its own agent."""
    sys.path.insert(0, str(Path(__file__).parent))
    from xnet_device import Device
    from mova_local.hub.xnet.__main__ import tags
    monkeypatch.setattr(stun, "LAN", stun.LAN + (ipaddress.ip_network("127.0.0.0/8"),))
    flv = fake_flv(5)

    async def go():
        _, udp = await stun.start(["127.0.0.1"], 0)
        agent = udp[0].get_extra_info("sockname")[:2]
        d = await Device.start(agent, PK, DN)
        srv, port = await serve(info=d.info, agent_port=agent[1])
        try:
            assert await post(port, "/talk", flv) == (200, {"ok": True, "result": "sent=5 fails=0"})
            assert bytes(d.voice) == b"".join(tag for _, _, tag in tags(flv))
        finally:
            await httpd.stop(srv)
            d.close()
            udp[0].close()
    run(go())


# --- talk while /live.flv streams: through the puller's own connection ---

def fake_live_puller(tmp_path, monkeypatch, answer):
    """Stands in for `python -m mova_local.hub.xnet live`: FLV bytes on stdout, then one stderr line per talk job
    read from stdin (answer: Python source for what to do with each job)."""
    from mova_local.hub import flv as flvmod
    script, log = tmp_path / "live-puller", tmp_path / "live.log"
    script.write_text(
        f"#!{sys.executable}\nimport json, os, signal, sys, time\n"
        f"log = {str(log)!r}\n"
        "def note(**kw):\n    open(log, 'a').write(json.dumps(kw) + '\\n')\n"
        "signal.signal(signal.SIGTERM, lambda *_: (note(term=True), os._exit(0)))\n"
        "note(argv=sys.argv[1:])\n"
        "print('[event] ready', file=sys.stderr, flush=True)\n"
        f"sys.stdout.buffer.write({flv_tags.START + flv_tags.key(0)!r}); sys.stdout.flush()\n"
        "import threading\n"
        "def video():\n"
        f"    while True:\n        time.sleep(0.05); sys.stdout.buffer.write({flv_tags.inter(1)!r}); sys.stdout.flush()\n"
        "threading.Thread(target=video, daemon=True).start()\n"
        "while True:\n"
        "    head = sys.stdin.buffer.read(4)\n"
        "    if len(head) < 4:\n        time.sleep(30)\n"
        "    job = sys.stdin.buffer.read(int.from_bytes(head, 'big'))\n"
        "    note(job=job.hex())\n" + "".join(f"    {line}\n" for line in answer.splitlines()))
    script.chmod(0o755)
    real = flvmod.puller
    monkeypatch.setattr(flvmod, "puller", lambda cfg, info, port: [str(script), *real(cfg, info, port)[4:]])
    return log


async def live_get(port):
    r, w = await asyncio.open_connection("127.0.0.1", port)
    w.write(b"GET /live.flv HTTP/1.1\r\nHost: hub\r\nConnection: close\r\n\r\n")
    head = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 10)
    assert head.split(b" ")[1] == b"200"
    return r, w


def test_talk_rides_the_live_pullers_connection_and_falls_back_after_it(tmp_path, monkeypatch, capfdbinary):
    live = fake_live_puller(tmp_path, monkeypatch, "print('talk sent=3 fails=0 status=200', file=sys.stderr, flush=True)")
    alone = fake_talker(tmp_path, monkeypatch, "print('sent=3 fails=0', file=sys.stderr)\n")
    flv = fake_flv()

    async def go():
        srv, port = await serve()
        try:
            r, w = await live_get(port)
            assert await post(port, "/talk", flv) == (200, {"ok": True, "result": "sent=3 fails=0 status=200"})
            assert await post(port, "/talk", flv) == (200, {"ok": True, "result": "sent=3 fails=0 status=200"})
            assert (await post(port, "/talk_live", flv, {"Transfer-Encoding": "chunked"}))[0] == 409
            assert not alone.exists()  # no second connection to the robot while the video runs
            w.close()  # the viewer leaves
            for _ in range(300):
                if any("term" in e for e in entries(live)):
                    break
                await asyncio.sleep(0.02)
            assert await post(port, "/talk", flv) == (200, {"ok": True, "result": "sent=3 fails=0"})
        finally:
            await httpd.stop(srv)
    run(go())
    jobs = [bytes.fromhex(e["job"]) for e in entries(live) if "job" in e]
    assert jobs == [flv, flv] and entries(live)[0]["argv"][0] == INFO
    assert len([e for e in entries(alone) if "argv" in e]) == 1
    assert b"[event] ready" in capfdbinary.readouterr().err  # the puller's own log lines still reach the log


@pytest.mark.parametrize("answer,result", [
    ("print('talk sent=0 fails=0 status=0', file=sys.stderr, flush=True)", "sent=0 fails=0 status=0"),
    ("print('talk sent=2 fails=1 status=200', file=sys.stderr, flush=True)", "sent=2 fails=1 status=200"),
    ("os._exit(1)", "the video connection ended"),
])
def test_live_talk_failures_are_502(tmp_path, monkeypatch, answer, result):
    fake_live_puller(tmp_path, monkeypatch, answer)
    alone = fake_talker(tmp_path, monkeypatch, "print('sent=3 fails=0', file=sys.stderr)\n")

    async def go():
        srv, port = await serve()
        try:
            r, w = await live_get(port)
            assert await post(port, "/talk", fake_flv()) == (502, {"ok": False, "result": result})
            w.close()
        finally:
            await httpd.stop(srv)
    run(go())
    assert not alone.exists()
