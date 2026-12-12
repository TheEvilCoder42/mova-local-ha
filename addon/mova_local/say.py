"""POST /api/say (EXTRAS §6.4): Home Assistant TTS played through the robot's intercom via the hub's /talk, and
POST /api/assistant (§6.5): push-to-talk from the robot's microphone through HA STT and a conversation agent.

web.py gates the request (EXTRAS §2.1) and maps robot-call errors; this module gets the JSON object. HA core is
reached through the Supervisor with SUPERVISOR_TOKEN (§2.6), read at call time and sent nowhere else. The text
to speak, the heard and reply texts, the token and HA's bodies are never logged (§2.5); log lines carry lengths,
statuses and timings. Audio stays in memory (§6.5 privacy).
"""
import array
import asyncio
import base64
import binascii
import io
import json
import logging
import math
import os
import re
import sys
import time
import wave
from urllib.parse import urlsplit

from . import camera
from .camera import Busy, ClipFailed

log = logging.getLogger(__name__)

HA = "http://supervisor/core"  # EXTRAS §2.6, §8: fixed; tests point it at a local fake
DEFAULT_ENGINE = "tts.piper"
ENGINE = re.compile(r"tts\.[a-z0-9_]{1,64}")  # §2.7
LANGUAGE = re.compile(r"[A-Za-z]{2,3}([-_][A-Za-z0-9]{2,8})?")  # §6.4
# §2.7; the lookahead also refuses the dot segments "." and "..", which a server may resolve out of tts_proxy
TTS_PATH = re.compile(r"/api/tts_proxy/(?!\.\.?$)[A-Za-z0-9_.-]{1,200}")
TOKEN = re.compile(r"[\x21-\x7e]+")  # a header value: no space, CR or LF
HA_WS = "ws://supervisor/core/websocket"  # ENTITIES E13: HA core's WebSocket API through the Supervisor
LOOPBACK_HA = re.compile(r"http://(?:127\.0\.0\.1|\[::1\]):([0-9]{1,5})")  # literal: musl may ask DNS for localhost
_direct_token = None


def use_home_assistant(url, token):
    """Without the Supervisor (DOCKER.md, issue #11): HA core at url with a long-lived token. Loopback only, because
    fetch speaks plain HTTP and the token must not cross the network. Returns an error text, or None once set."""
    global HA, HA_WS, _direct_token
    match = LOOPBACK_HA.fullmatch(url)
    if not match or not 1 <= int(match[1]) <= 65535:
        return "ha_url must be http://127.0.0.1:<port> or http://[::1]:<port>, port 1-65535"
    if not TOKEN.fullmatch(token):
        return "ha_token is empty or not a valid token"
    HA, HA_WS, _direct_token = url, "ws" + url[4:] + "/api/websocket", token
    return None


def ha_token():
    """The token for HA core: the one use_home_assistant set, else the Supervisor's; None without either."""
    if _direct_token is not None:
        return _direct_token
    token = os.environ.get("SUPERVISOR_TOKEN", "")
    return token if TOKEN.fullmatch(token) else None
MESSAGE_MAX = 1000
BODY_MAX = 10 * 1024 * 1024  # §2.7: ffmpeg input cap; also caps every response this client reads
HA_TIMEOUT = 120.0  # §6.4, each HA request
HUB_TIMEOUT = 200.0  # §6.4
CONNECT_TIMEOUT = 5.0  # §6.4 hub; inferred: the same for the Supervisor
FFMPEG_TIMEOUT = 60.0  # §2.7
PCM_MAX_SECONDS = 30  # to_pcm reads at most this much of the recording (SECONDS_MAX is 15)
TOTAL = 190.0  # §6.6: the consumer gives up at 200 s
# §6.5
STT = re.compile(r"stt\.[a-z0-9_]{1,64}")  # §2.7
AGENT = re.compile(r"conversation\.[a-z0-9_]{1,64}")  # §2.7
SECONDS_MIN, SECONDS_MAX, SECONDS_DEFAULT = 3, 15, 6
MIC_DELAY = 0.8  # the microphone opens a moment after intercom start
RECORD_MAX = 8_000_000  # bytes of hub FLV
RECORD_READ_TIMEOUT = 10.0
RECORD_SLACK = 15.0  # the hub GET gets seconds + this in total
WAV_MIN = 1000
CONVERSATION_TTL = 300.0
ASSISTANT_TOTAL = 170.0  # §6.6: the consumer gives up at 180 s
# §6.8: talk and listen inside the live viewer's session
TALK_FORMATS = {"audio/mp4": "mp4", "audio/webm": "webm", "audio/ogg": "ogg"}  # MediaRecorder containers -> ffmpeg -f
TALK_B64_MAX = 1_000_000  # characters; the whole JSON body stays under httpd.JSON_BODY_MAX
TALK_SECONDS = 15  # ffmpeg reads at most this much of the recording
TALK_FLV_MAX = 200_000  # bytes; 15 s of 48 kb/s AAC is about 95 kB. -t cuts by timestamps, which a crafted file can squeeze
TALK_FLV_MIN = 1000  # bytes; less is a header with no sound (ffmpeg exits 0 on an MP4 whose index is at the end)
TALK_TOTAL = 50.0  # the consumer's rest_command gives up at 60 s
LISTEN_MAX = 600.0  # the microphone closes by itself after this long
LISTEN_POLL = 2.0
LISTEN_GRACE = 10.0  # alone this long before the microphone closes: HA's stream may drop and pull again
ERRORS = (OSError, ValueError, IndexError, EOFError, asyncio.LimitOverrunError)  # TimeoutError is an OSError


class Failed(Exception):
    """One step failed; args are the (status, body) answer. path: the HA path when HA failed (§6.5 reports it)."""
    path = None


async def fetch(method, url, body=b"", headers=None):
    """One HTTP/1.1 request, no redirects and no proxies. Returns (status, body); bodies over BODY_MAX raise."""
    u = urlsplit(url)
    reader, writer = await asyncio.wait_for(asyncio.open_connection(u.hostname, u.port or 80), CONNECT_TIMEOUT)
    try:
        head = [f"{method} {u.path or '/'} HTTP/1.1", f"Host: {u.netloc}", "Connection: close",
                f"Content-Length: {len(body)}"] + [f"{k}: {v}" for k, v in (headers or {}).items()]
        writer.write(("\r\n".join(head) + "\r\n\r\n").encode("latin-1") + body)
        await writer.drain()
        lines = (await reader.readuntil(b"\r\n\r\n")).decode("latin-1").split("\r\n")
        status = int(lines[0].split(" ", 2)[1])
        hdrs = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:] if ln)}
        out = bytearray()
        if "chunked" in hdrs.get("transfer-encoding", "").lower():
            while size := int((await reader.readuntil(b"\r\n")).split(b";", 1)[0].strip(), 16):
                if len(out) + size > BODY_MAX:
                    raise ValueError("response too large")
                out += await reader.readexactly(size)
                await reader.readexactly(2)
        elif "content-length" in hdrs:
            n = int(hdrs["content-length"])
            if not 0 <= n <= BODY_MAX:
                raise ValueError("response too large")
            out += await reader.readexactly(n)
        else:  # close-delimited
            while piece := await reader.read(65536):
                out += piece
                if len(out) > BODY_MAX:
                    raise ValueError("response too large")
        return status, bytes(out)
    finally:
        writer.close()


async def transcode(audio):
    """TTS audio to FLV holding mono 16 kHz AAC at 48 kb/s (§6.4 step 3). Raises ClipFailed."""
    return await _ffmpeg(audio, "-c:a", "aac", "-b:a", "48k", "-f", "flv")


async def to_pcm(flv):
    """The recorded FLV to mono 16 kHz signed 16-bit little-endian PCM, video dropped (§6.5 step 5)."""
    return await _ffmpeg(flv, "-f", "s16le", before=("-f", "flv", "-t", str(PCM_MAX_SECONDS)))


def to_wav(pcm):
    """PCM from to_pcm in a WAV header. Written here, not by ffmpeg: a WAV on a pipe has no sizes filled in."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(pcm)
    return buf.getvalue()


def levels(pcm):
    """(seconds, peak, rms) of to_pcm output (§6.5 step 6)."""
    samples = array.array("h", pcm[:len(pcm) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    if not samples:
        return 0.0, 0, 0.0
    return len(samples) / 16000, max(map(abs, samples)), math.sqrt(math.sumprod(samples, samples) / len(samples))


async def _ffmpeg(data, *output, before=()):
    """ffmpeg from stdin to stdout, mono 16 kHz, no video (§2.7: argument list, timeout, killed on expiry).
    before: input options. The child gets PATH only, never SUPERVISOR_TOKEN."""
    proc = await asyncio.create_subprocess_exec(
        camera.FFMPEG, "-hide_banner", "-loglevel", "error", *before, "-i", "pipe:0", "-vn", "-ac", "1", "-ar",
        "16000", *output, "pipe:1",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        env=camera.child_env())
    try:
        out, _ = await asyncio.wait_for(proc.communicate(data), FFMPEG_TIMEOUT)
    finally:
        if proc.returncode is None:  # timed out or cancelled: never leave ffmpeg running
            proc.kill()
            await proc.wait()
    if proc.returncode != 0 or not out:
        raise ClipFailed(f"ffmpeg exit {proc.returncode}, {len(out)} bytes")
    return out


def _fail(code, error, **extra):
    return Failed(code, {"ok": False, "error": error, **extra})


def clamp_seconds(value):
    """§6.5: a JSON number clamped to SECONDS_MIN..SECONDS_MAX; None for NaN, infinity, booleans and non-numbers."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):  # not for ints: a huge int overflows a float
        return None
    return float(min(max(value, SECONDS_MIN), SECONDS_MAX))


def hub_url(rt_url):
    """<HUB>/talk: rt_url without its last path segment and query (§6.2)."""
    u = urlsplit(rt_url)
    return f"http://{u.netloc}{u.path.rsplit('/', 1)[0]}/talk"


class Say:
    def __init__(self, cam):
        self.camera = cam
        self._busy = False  # §6.6: one audio operation at a time, across say and the assistant
        self._conversation = None  # (conversation_id, monotonic time of the answer that carried it)
        self._task = None  # the task running the current say or assistant, for stop()
        self._closing = None  # the last intercom end + viewer close, for stop()
        self._live = asyncio.Lock()  # §6.8: one talk or listen change at a time
        self._mic = None  # §6.8: session of the intercom held open for listening; it holds one viewer count
        self._watch = None

    async def handle(self, body):
        """(status, body, headers) for POST /api/say. Robot-call errors propagate to web.robot_error."""
        if not (self.camera.rt_url and self.camera.pin):
            return 404, {"ok": False, "error": "real-time video not configured"}, {}
        if not set(body) <= {"message", "engine", "language"} or "message" not in body:
            return 400, {"ok": False, "error": "body keys: message, optional engine and language"}, {}
        message = body["message"].strip() if isinstance(body["message"], str) else ""
        engine, language = body.get("engine", DEFAULT_ENGINE), body.get("language")
        if not 1 <= len(message) <= MESSAGE_MAX:
            return 400, {"ok": False, "error": f"message: text of 1 to {MESSAGE_MAX} characters"}, {}
        if not (isinstance(engine, str) and ENGINE.fullmatch(engine)):
            return 400, {"ok": False, "error": "engine: a tts.* entity id"}, {}
        if language is not None and not (isinstance(language, str) and LANGUAGE.fullmatch(language)):
            return 400, {"ok": False, "error": "language: a language code such as en or en-US"}, {}
        busy = self._refusal()
        if busy:
            return 409, {"ok": False, "error": busy}, {}
        self._busy, self._task = True, asyncio.current_task()
        started = time.monotonic()
        try:
            async with asyncio.timeout(TOTAL):
                return await self._say(message, engine, language, started)
        except Failed as e:
            return *e.args, {}
        except TimeoutError:  # inner timeouts are mapped where they happen; only the total or a robot call is left
            return 504, {"ok": False, "error": "say took too long or the robot did not answer"}, {}
        finally:
            self._busy, self._task = False, None

    def _refusal(self):
        if self._busy:
            return "another audio operation is running"
        if self.camera.viewers:  # §6.3 step 1: no sharing with a live viewer until open question 6 is tested
            return "real-time video is open"
        if self.camera.running:
            return "near-live clips are running"
        return None

    async def _say(self, message, engine, language, started):
        token = self._token()
        audio, flv = await self._tts(token, engine, message, language)
        status, hub = await self._talk(flv)
        log.info("say: %d chars, audio %d bytes, flv %d bytes, hub %d, %.1f s", len(message), len(audio),
                 len(flv), status, time.monotonic() - started)
        return (200 if status == 200 else 502), {"ok": status == 200, "status": status, "hub": hub}, {}

    def _token(self):
        token = ha_token()
        if token is None:
            log.warning("say: no Home Assistant API token (homeassistant_api, or ha_url and ha_token)")
            raise _fail(500, "no Home Assistant API token")
        return token

    async def _tts(self, token, engine, message, language, options=None):
        """§6.4 steps 1-3: (TTS audio, FLV for the hub)."""
        auth = {"Authorization": f"Bearer {token}"}
        tts = {"engine_id": engine, "message": message, **({"language": language} if language else {}),
               **({"options": options} if options else {})}
        status, data = await self._ha("POST", "/api/tts_get_url", token, json.dumps(tts).encode(),
                                      {**auth, "Content-Type": "application/json"})
        try:
            path = json.loads(data).get("path")
        except (ValueError, AttributeError, RecursionError):
            path = None
        if not (isinstance(path, str) and TTS_PATH.fullmatch(path)):
            log.warning("say: TTS reply has no acceptable path; not fetched")
            raise _fail(502, "TTS reply path refused")
        status, audio = await self._ha("GET", path, token, headers=auth)
        if not audio:
            raise _fail(502, "TTS audio is empty")
        try:
            flv = await transcode(audio)
        except (ClipFailed, OSError) as e:
            log.warning("say: transcode failed: %s", e)
            raise _fail(500, "audio conversion failed") from None
        return audio, flv

    async def _ha(self, method, path, token, body=b"", headers=None):
        """(200, body) from HA core, or Failed with HA's status and the start of its body (token removed)."""
        try:
            status, data = await asyncio.wait_for(fetch(method, HA + path, body, headers), HA_TIMEOUT)
        except ERRORS as e:
            log.warning("say: HA %s failed: %s", path.split("/")[2], type(e).__name__)
            failed = _fail(502, "Home Assistant not reachable")
        else:
            if status == 200:
                return status, data
            log.warning("say: HA %s answered %d", path.split("/")[2], status)
            text = data.decode("utf-8", "replace").replace(token, "")[:200]
            failed = _fail(502, f"Home Assistant answered {status}", status=status, body=text)
        failed.path = path
        raise failed

    async def _talk(self, flv):
        """§6.3 around §6.4 step 5: viewer, intercom start, hub /talk, then intercom end and viewer close."""
        session = await self._viewer()
        ending = []
        try:
            return await self._intercom(session, False, ending, lambda: self._post_talk(flv))
        finally:
            await self._shielded_close(ending)

    async def _viewer(self):
        try:
            return await self.camera.open_viewer(exclusive=True)
        except Busy as e:
            raise _fail(409, str(e)) from None
        except ClipFailed:
            raise _fail(502, "camera start failed") from None

    async def _intercom(self, session, record, ending, work):
        """§6.3 steps 3-5: intercom start, await work(), intercom end. The end is also sent on error, on cancel and
        after a start timeout (the robot may have started anyway). It runs as a task kept in ending, so _close
        waits for it even after a second cancel: monitor end never overtakes intercom end."""
        try:
            result = await self.camera.intercom(session, "start", need_record_sound=record)
            if camera._code(result) != 0:  # inferred: a refused start plays or records nothing
                raise _fail(502, "intercom start refused")
            return await work()
        finally:
            ending[:] = [asyncio.ensure_future(self._intercom_end(session))]
            await asyncio.shield(ending[0])

    async def _post_talk(self, flv):
        try:
            status, data = await asyncio.wait_for(
                fetch("POST", hub_url(self.camera.rt_url), flv, {"Content-Type": "video/x-flv"}), HUB_TIMEOUT)
        except ERRORS as e:
            log.warning("say: hub /talk failed: %s", type(e).__name__)
            raise _fail(502, "hub not reachable") from None
        return status, data.decode("utf-8", "replace")[:200]

    async def _intercom_end(self, session):
        try:
            result = await self.camera.intercom(session, "end")
            if camera._code(result) != 0:
                log.warning("intercom end answered code %.16r", camera._code(result))
        except camera.CALL_ERRORS as e:
            log.warning("intercom end failed: %s", type(e).__name__)

    async def _shielded_close(self, ending):
        """_close as its own task, kept for stop(): a cancel here leaves it running to the end."""
        self._closing = asyncio.ensure_future(self._close(ending))
        await asyncio.shield(self._closing)

    async def stop(self):
        """Shutdown, before camera.stop(): cancel a running say or assistant and wait until its intercom end has
        been answered and its viewer closed, so monitor end never overtakes intercom end."""
        task = self._task
        if task is not None and task is not asyncio.current_task() and not task.done():
            task.cancel()
            await asyncio.wait([task])
        if self._closing is not None:
            await asyncio.wait([self._closing])
        async with self._live:
            await self._mic_off()  # waits for its own intercom end and viewer close

    async def _close(self, ending):
        """Viewer close (§6.3 step 6), after the last intercom end has been answered."""
        if ending:
            await ending[0]
        await self.camera.close_viewer()

    # POST /api/talk and /api/listen (§6.8): inside the monitor session a real-time viewer already holds

    async def talk(self, body):
        """(status, body, headers) for POST /api/talk: one browser recording to the robot's speaker."""
        if not (self.camera.rt_url and self.camera.pin):
            return 404, {"ok": False, "error": "real-time video not configured"}, {}
        if set(body) != {"audio", "mime"} or not all(isinstance(v, str) for v in body.values()):
            return 400, {"ok": False, "error": "body keys: audio (base64) and mime, both text"}, {}
        fmt = TALK_FORMATS.get(body["mime"].split(";")[0].strip().lower())  # the mime only picks from a fixed list
        if fmt is None:
            return 400, {"ok": False, "error": "mime: audio/mp4, audio/webm or audio/ogg"}, {}
        if not 1 <= len(body["audio"]) <= TALK_B64_MAX:
            return 400, {"ok": False, "error": f"audio: 1 to {TALK_B64_MAX} base64 characters"}, {}
        try:
            audio = base64.b64decode(body["audio"], validate=True)
        except (binascii.Error, ValueError):
            return 400, {"ok": False, "error": "audio: not base64"}, {}
        if not self.camera.viewers:  # before any work; _join decides under the camera's lock
            return 409, {"ok": False, "error": "real-time video is not open"}, {}
        started = time.monotonic()
        try:
            async with asyncio.timeout(TALK_TOTAL):
                try:  # a forced format and pipe-only input: a playlist sent as "audio" opens no file or URL
                    flv = await _ffmpeg(audio, "-c:a", "aac", "-b:a", "48k", "-f", "flv",
                                        before=("-protocol_whitelist", "pipe", "-f", fmt, "-t", str(TALK_SECONDS)))
                    if len(flv) < TALK_FLV_MIN:
                        raise ClipFailed(f"no sound in it, {len(flv)} bytes out")
                    if len(flv) > TALK_FLV_MAX:
                        raise ClipFailed(f"longer than {TALK_SECONDS} s, {len(flv)} bytes out")
                except ClipFailed as e:
                    log.info("talk: recording refused (%d bytes, %s): %s", len(audio), fmt, e)
                    return 400, {"ok": False, "error": "audio: not a playable recording"}, {}
                except OSError as e:
                    log.warning("talk: ffmpeg failed: %s", type(e).__name__)
                    return 500, {"ok": False, "error": "audio conversion failed"}, {}
                async with self._live:
                    prev, self._task = self._task, asyncio.current_task()  # a say may hold _task: Say.stop() must still find it
                    try:
                        status, hub = await self._live_talk(flv)
                    finally:
                        self._task = prev
        except Failed as e:
            return *e.args, {}
        except TimeoutError:
            return 504, {"ok": False, "error": "talk took too long or the robot did not answer"}, {}
        log.info("talk: audio %d bytes (%s), flv %d bytes, hub %d %.80r, listening %s, %.1f s", len(audio), fmt,
                 len(flv), status, hub, self._mic is not None, time.monotonic() - started)  # hub: its sent/fails counters
        return (200 if status == 200 else 502), {"ok": status == 200, "status": status, "hub": hub,
                                                 "listening": self._mic is not None}, {}

    async def _live_talk(self, flv):
        """One intercom per session, as the vendor app (§6.8): while listening, the open intercom carries the talk;
        otherwise intercom start (need_record_sound false, as say), hub /talk, intercom end."""
        if self._mic is not None:
            return await self._post_talk(flv)
        session = await self._join()
        ending = []
        try:
            return await self._intercom(session, False, ending, lambda: self._post_talk(flv))
        finally:
            await self._shielded_close(ending)

    async def listen(self, body):
        """(status, body, headers) for POST /api/listen {"on": bool}: the robot's microphone into the live stream."""
        if not (self.camera.rt_url and self.camera.pin):
            return 404, {"ok": False, "error": "real-time video not configured"}, {}
        if set(body) != {"on"} or not isinstance(body["on"], bool):
            return 400, {"ok": False, "error": "body: on, true or false"}, {}
        try:
            async with self._live:
                await (self._mic_on() if body["on"] else self._mic_off())
        except Failed as e:
            return *e.args, {}
        log.info("listen: %s", "on" if self._mic is not None else "off")
        return 200, {"ok": True, "listening": self._mic is not None}, {}

    async def _join(self):
        """One more count on the viewer that is already open: monitor end waits for our intercom end."""
        try:
            return await self.camera.open_viewer(join=True)
        except Busy as e:
            raise _fail(409, str(e)) from None

    async def _mic_on(self):
        if self._mic is not None:
            return
        session = await self._join()
        try:
            result = await self.camera.intercom(session, "start", need_record_sound=True)
            if camera._code(result) != 0:
                raise _fail(502, "intercom start refused")
        except BaseException:  # refused, timed out or cancelled: the robot may have started anyway
            await self._shielded_close([asyncio.ensure_future(self._intercom_end(session))])
            raise
        self._mic = session
        self._watch = asyncio.ensure_future(self._watchdog())

    async def _mic_off(self):
        session, self._mic = self._mic, None
        if session is None:
            return
        if self._watch is not asyncio.current_task():
            self._watch.cancel()
        self._watch = None
        await self._shielded_close([asyncio.ensure_future(self._intercom_end(session))])

    async def _watchdog(self):
        """Listening ends by itself once only its own viewer count has been left for LISTEN_GRACE, or after
        LISTEN_MAX: a closed browser tab never leaves the robot's microphone on or the camera running."""
        loop = asyncio.get_running_loop()
        deadline, alone = loop.time() + LISTEN_MAX, None
        while loop.time() < deadline:
            if self.camera.viewers > 1:
                alone = None
            elif alone is None:
                alone = loop.time()
            elif loop.time() - alone >= LISTEN_GRACE:
                break
            await asyncio.sleep(LISTEN_POLL)
        async with self._live:
            if self._watch is asyncio.current_task():
                log.info("listen: off (the video closed, or %d s passed)", LISTEN_MAX)
                await self._mic_off()

    # POST /api/assistant (§6.5)

    async def assistant(self, body):
        """(status, body, headers) for POST /api/assistant. Robot-call errors propagate to web.robot_error."""
        if not (self.camera.rt_url and self.camera.pin):
            return 404, {"ok": False, "error": "real-time video not configured"}, {}
        if not ({"stt", "agent", "tts"} <= set(body) <= {"seconds", "language", "stt", "agent", "tts", "voice"}):
            return 400, {"ok": False, "error": "body keys: stt, agent, tts, optional seconds, language and voice"}, {}
        seconds = clamp_seconds(body.get("seconds", SECONDS_DEFAULT))
        if seconds is None:
            return 400, {"ok": False, "error": "seconds: a number"}, {}
        for key, pattern, domain in (("stt", STT, "stt"), ("agent", AGENT, "conversation"), ("tts", ENGINE, "tts")):
            if not (isinstance(body[key], str) and pattern.fullmatch(body[key])):
                return 400, {"ok": False, "error": f"{key}: a {domain}.* entity id"}, {}
        language = body.get("language", "en")
        if not (isinstance(language, str) and LANGUAGE.fullmatch(language)):
            return 400, {"ok": False, "error": "language: a language code such as en or en-US"}, {}
        voice = body.get("voice")
        if voice is not None and not (isinstance(voice, str) and len(voice) <= 64 and voice.isprintable()):
            return 400, {"ok": False, "error": "voice: printable text of at most 64 characters"}, {}
        busy = self._refusal()
        if busy:
            return 409, {"ok": False, "error": busy}, {}
        self._busy, self._task = True, asyncio.current_task()
        try:
            async with asyncio.timeout(ASSISTANT_TOTAL):
                # the speech engine gets a language only when the caller named one: HA then uses the engine's own
                # (a Piper install with one voice refuses "en"; live 06/12)
                return await self._assist(seconds, language, body["stt"], body["agent"], body["tts"], voice,
                                          language if "language" in body else None)
        except Failed as e:
            status, answer = e.args
            return status, ({**answer, "path": e.path[:200]} if e.path else answer), {}  # §2.7 cap
        except TimeoutError:  # inner timeouts are mapped where they happen; only the total or a robot call is left
            return 504, {"ok": False, "error": "assistant took too long or the robot did not answer"}, {}
        finally:
            self._busy, self._task = False, None

    async def _assist(self, seconds, language, stt, agent, engine, voice, tts_language=None):
        started = time.monotonic()
        token = self._token()
        session = await self._viewer()  # one viewer from listening through speaking (§6.3 step 2)
        ending = []
        try:
            flv = await self._intercom(session, True, ending, lambda: self._record(seconds))
            try:
                pcm = await to_pcm(flv)
            except (ClipFailed, OSError) as e:
                log.warning("assistant: conversion failed: %s", e)
                raise _fail(500, "audio conversion failed") from None
            wav = to_wav(pcm)
            if len(wav) < WAV_MIN:
                raise _fail(500, "recording is empty")
            log.info("assistant: recorded %.1f s, peak %d, rms %.0f (flv %d bytes)", *levels(pcm), len(flv))
            text = await self._stt(token, stt, language, wav)
            if not text:
                log.info("assistant: nothing heard, %.1f s", time.monotonic() - started)
                return 200, {"ok": True, "heard": "", "reply": ""}, {}
            reply = await self._converse(token, agent, language, text)
            if not reply:
                log.info("assistant: heard %d chars, empty reply, %.1f s", len(text), time.monotonic() - started)
                return 200, {"ok": True, "heard": text, "reply": ""}, {}
            options = {"voice": voice} if voice else None  # inferred: "" means no voice option
            _, flv = await self._tts(token, engine, reply[:MESSAGE_MAX], tts_language, options)
            status, _ = await self._intercom(session, False, ending, lambda: self._post_talk(flv))
            log.info("assistant: heard %d chars, reply %d chars, hub %d, %.1f s", len(text), len(reply), status,
                     time.monotonic() - started)
            return (200 if status == 200 else 502), {"ok": status == 200, "heard": text, "reply": reply}, {}
        finally:
            await self._shielded_close(ending)

    async def _record(self, seconds):
        """§6.5 steps 2-4: the hub's FLV for `seconds`, at most RECORD_MAX bytes, then the stream is closed."""
        await asyncio.sleep(MIC_DELAY)
        loop = asyncio.get_running_loop()
        flv = bytearray()
        try:
            async with asyncio.timeout(seconds + RECORD_SLACK):
                status, reader, writer = await self.camera._upstream(RECORD_READ_TIMEOUT)
                try:
                    if status != 200:
                        raise _fail(502, f"hub answered {status}")
                    deadline = loop.time() + seconds
                    while len(flv) < RECORD_MAX and (left := deadline - loop.time()) > 0:
                        try:
                            piece = await asyncio.wait_for(reader.read(65536), min(left, RECORD_READ_TIMEOUT))
                        except TimeoutError:
                            if loop.time() < deadline:
                                raise  # a stall, not the end of the recording
                            break
                        if not piece:
                            break  # inferred: the hub ended early; what came is used
                        flv += piece
                finally:
                    writer.close()
        except ERRORS as e:
            log.warning("assistant: hub stream failed: %s", type(e).__name__)
            raise _fail(502, "hub stream failed") from None
        return bytes(flv[:RECORD_MAX])

    async def _stt(self, token, stt, language, wav):
        """§6.5 step 7: the heard text, or "" unless HA reports success."""
        speech = f"format=wav; codec=pcm; sample_rate=16000; bit_rate=16; channel=1; language={language}"
        _, data = await self._ha("POST", f"/api/stt/{stt}", token, wav,
                                 {"Authorization": f"Bearer {token}", "X-Speech-Content": speech})
        answer = _json(data)
        if isinstance(answer, dict) and answer.get("result") == "success" and isinstance(answer.get("text"), str):
            return answer["text"].strip()
        return ""

    async def _converse(self, token, agent, language, text):
        """§6.5 step 9: the agent's reply text, or ""; keeps the conversation id for CONVERSATION_TTL."""
        request = {"text": text, "language": language, "agent_id": agent}
        if self._conversation and time.monotonic() - self._conversation[1] < CONVERSATION_TTL:
            request["conversation_id"] = self._conversation[0]
        _, data = await self._ha("POST", "/api/conversation/process", token, json.dumps(request).encode(),
                                 {"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        answer = _json(data)
        if isinstance(answer, dict) and isinstance(answer.get("conversation_id"), str):
            self._conversation = (answer["conversation_id"], time.monotonic())
        for key in ("response", "speech", "plain", "speech"):
            answer = answer.get(key) if isinstance(answer, dict) else None
        return answer.strip() if isinstance(answer, str) else ""


def _json(data):
    try:
        return json.loads(data)
    except (ValueError, RecursionError):
        return None
