"""Opus and PCM, 20 ms at a time.

Opus because of what the path can carry, not for the sound: at 5 % loss and
380 ms round trip a TCP stream sustains about 170 kbit/s, and 16 kHz PCM needs
256. Opus at 24 kbit/s fits ten times over (docs/TALK.md).
"""
from __future__ import annotations

import numpy as np


class OpusEncoder:
    def __init__(self, rate: int, kbps: int = 28):
        import av
        self._av = av
        c = av.CodecContext.create("libopus", "w")
        c.sample_rate, c.format, c.layout, c.bit_rate = rate, "s16", "mono", kbps * 1000
        c.options = {"application": "voip", "frame_duration": "20"}
        c.open()
        self.ctx, self.rate, self.n, self.pts = c, rate, rate // 50, 0

    def encode(self, pcm: np.ndarray) -> list[bytes]:
        """`pcm`: int16, exactly one 20 ms frame."""
        f = self._av.AudioFrame.from_ndarray(pcm.reshape(1, -1), format="s16", layout="mono")
        f.sample_rate, f.pts = self.rate, self.pts
        self.pts += self.n
        return [bytes(p) for p in self.ctx.encode(f)]


class OpusDecoder:
    """Packets in, int16 at `rate` out. libopus decodes to 48 kHz; the source
    was band-limited to `rate` / 2 before it was encoded, so taking every nth
    sample loses nothing."""

    def __init__(self, rate: int):
        import av
        self._av = av
        c = av.CodecContext.create("libopus", "r")
        c.sample_rate, c.layout = 48000, "mono"
        c.open()
        self.ctx, self.step = c, 48000 // rate

    def decode(self, packet: bytes) -> np.ndarray:
        out = [f.to_ndarray().reshape(-1) for f in self.ctx.decode(self._av.Packet(packet))]
        if not out:
            return np.zeros(0, np.int16)
        return np.concatenate(out)[:: self.step].astype(np.int16, copy=False)


class PcmCodec:
    """The fallback both ends always have: little-endian int16."""

    def encode(self, pcm: np.ndarray) -> list[bytes]:
        return [pcm.astype("<i2", copy=False).tobytes()]

    def decode(self, packet: bytes) -> np.ndarray:
        return np.frombuffer(packet[: len(packet) & ~1], dtype="<i2")


def encoder(codec: str, rate: int):
    return OpusEncoder(rate) if codec == "opus" else PcmCodec()


def decoder(codec: str, rate: int):
    return OpusDecoder(rate) if codec == "opus" else PcmCodec()
