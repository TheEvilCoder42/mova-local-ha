"""Share one puller between all viewers of /live.flv (the robot serves one pull at a time). Each viewer starts with
the FLV header, the codec configuration and the current group of pictures."""
import asyncio
import logging

from .. import httpd

log = logging.getLogger(__name__)
MAX_TAG = 1024 * 1024
MAX_GOP = 2 * 1024 * 1024
MAX_READERS = 8
QUEUE_TAGS = 96  # about 3 s at 15 fps plus AAC
JOIN_TIMEOUT = 18.5  # between flv.FIRST_CHUNK and the add-on's 20 s read timeout


class Feed:
    def __init__(self, open_stream):
        self.open_stream = open_stream
        self.readers = set()
        self.listeners = set()
        self.changed = asyncio.Event()
        self.status = None
        self.header = b""
        self.metadata = self.video_config = self.audio_config = b""
        self.gop = bytearray()
        self.task = None

    def _notify(self):
        self.changed.set()
        self.changed = asyncio.Event()

    async def join(self):
        if len(self.readers) >= MAX_READERS:
            return 503, {"error": "too many live FLV readers"}, {}
        queue = asyncio.Queue(QUEUE_TAGS)
        self.readers.add(queue)
        if self.task is None:
            self.task = asyncio.create_task(self._run())
        joined = False

        async def close():
            self.listeners.discard(queue)
            self.readers.discard(queue)
            if not self.readers and not self.task.done():
                self.task.cancel()
                await asyncio.wait({self.task})

        try:
            async with asyncio.timeout(JOIN_TIMEOUT):
                while not self.gop and self.status is None:
                    await self.changed.wait()
            if self.status is not None:
                return self.status
            # There is no await between copying the starting tags and subscribing to new ones.
            first = (self.header + self.metadata + self.video_config + self.audio_config + bytes(self.gop))
            self.listeners.add(queue)
            joined = True
            return 200, httpd.Stream(queue.get, close, first), {
                "Content-Type": "video/x-flv", "Cache-Control": "no-cache",
            }
        except TimeoutError:
            log.warning("live video: no keyframe within %.1f s", JOIN_TIMEOUT)
            return 502, {"error": "no decodable video from the robot"}, {}
        finally:
            if not joined:
                await close()

    async def _run(self):
        try:
            status, body, headers = await self.open_stream()
            if status != 200:
                self.status = (status, body, headers)
                return
            try:
                await self._relay(body)
            finally:
                await body.aclose()
        except ValueError:
            log.warning("live video: the puller's stream is not valid FLV")
        finally:
            if self.status is None:
                self.status = (502, {"error": "the live video source closed"}, {})
            self._notify()
            for queue in self.listeners:
                self._end_reader(queue)

    @staticmethod
    def _end_reader(queue):
        if queue.full():
            while not queue.empty():
                queue.get_nowait()
        queue.put_nowait(b"")

    async def _relay(self, body):
        buffer = bytearray()
        async for part in body:
            buffer.extend(part)
            if not self.header:
                if len(buffer) < 9:
                    continue
                offset = int.from_bytes(buffer[5:9], "big")
                if buffer[:3] != b"FLV" or not 9 <= offset <= 1024:
                    raise ValueError("invalid FLV header")
                if len(buffer) < offset + 4:
                    continue
                self.header = bytes(buffer[:offset + 4])
                del buffer[:offset + 4]
            while len(buffer) >= 11:
                size = int.from_bytes(buffer[1:4], "big")
                if size > MAX_TAG:
                    raise ValueError("oversized FLV tag")
                end = 15 + size
                if len(buffer) < end:
                    break
                tag = bytes(buffer[:end])
                del buffer[:end]
                self._publish(tag)

    def _publish(self, tag):
        kind, payload = tag[0], tag[11:13]
        key = len(payload) == 2 and payload[0] >> 4 == 1  # a keyframe of any codec
        if kind == 18:
            self.metadata = tag
        elif kind == 8 and len(payload) == 2 and payload[0] >> 4 == 10 and payload[1] == 0:
            self.audio_config = tag
        elif kind == 9 and key and payload[1] == 0:
            if self.video_config != tag:
                self.gop.clear()
            self.video_config = tag
        elif kind == 9 and key and payload[1] == 1 and self.video_config:
            self.gop = bytearray(tag)
            self._notify()
        elif self.gop:
            if len(self.gop) + len(tag) <= MAX_GOP:
                self.gop.extend(tag)
            else:
                self.gop.clear()

        for queue in tuple(self.listeners):
            if queue.full():
                log.warning("live video: dropped a viewer that reads too slowly")
                self.listeners.discard(queue)
                self._end_reader(queue)
            else:
                queue.put_nowait(tag)
