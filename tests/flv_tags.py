"""Synthetic FLV pieces for the hub tests: not decodable, but every tag is well-formed."""


def tag(kind, data, ms=0):
    body = bytes([kind]) + len(data).to_bytes(3, "big") + (ms & 0xFFFFFF).to_bytes(3, "big") + b"\0\0\0\0" + data
    return body + len(body).to_bytes(4, "big")


HEADER = b"FLV\x01\x05\0\0\0\x09\0\0\0\0"
META = tag(18, b"meta")
VIDEO_CONFIG = tag(9, b"\x17\x00\0\0\0config")
AUDIO_CONFIG = tag(8, b"\xaf\x00\x14\x08")
START = HEADER + META + VIDEO_CONFIG + AUDIO_CONFIG


def key(n):
    return tag(9, b"\x17\x01\0\0\0" + b"key%05d" % n, n * 66)


def inter(n, pad=0):
    return tag(9, b"\x27\x01\0\0\0" + b"int%05d" % n + bytes(pad), n * 66)
