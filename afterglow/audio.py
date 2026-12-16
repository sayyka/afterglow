"""Microphone input, live bass/treble levels, and the ring buffer Shazam reads."""

from __future__ import annotations

import io
import threading
import time
import wave
from collections import deque

import numpy as np

BLOCK = 2048
BUFFER_SECONDS = 12
BASS_HZ = (30, 180)
TREBLE_HZ = (1000, 6000)


class Levels:
    """Turns raw FFT magnitudes into steady 0..1 values at any volume.

    The original script used fixed multipliers tuned to one speaker position,
    so it broke when the volume or the Mac moved. This follows the recent range
    of the music instead.
    """

    # Bass magnitudes measured with music playing were roughly 3 to 14. Below
    # this floor we treat the room as quiet rather than amplifying its noise.
    BASS_FLOOR = 1.5
    HISTORY = 220  # about ten seconds of audio blocks

    def __init__(self) -> None:
        self.sensitivity = 0.5
        self.reset()

    def reset(self) -> None:
        self.bass = 0.0  # 0..1, drives brightness
        self.tone = 0.0  # 0..1, bass-heavy to treble-heavy, drives hue
        self.raw_bass = 0.0
        self.raw_treble = 0.0
        self._peak = 0.0
        self._tones: deque[float] = deque(maxlen=self.HISTORY)

    @property
    def floor(self) -> float:
        return self.BASS_FLOOR * 4 ** (1 - 2 * self.sensitivity)

    def update(self, block: np.ndarray, rate: int) -> None:
        mag = np.abs(np.fft.rfft(block * np.hanning(len(block))))
        freqs = np.fft.rfftfreq(len(block), 1 / rate)
        band = lambda lo, hi: mag[(freqs >= lo) & (freqs <= hi)]  # noqa: E731
        bass = float(np.percentile(band(*BASS_HZ), 80))
        treble = float(np.percentile(band(*TREBLE_HZ), 95))
        self.raw_bass = 0.35 * self.raw_bass + 0.65 * bass
        self.raw_treble = 0.35 * self.raw_treble + 0.65 * treble

        self._peak = max(self.raw_bass, self._peak * 0.997)
        self.bass = min(1.0, self.raw_bass / max(self._peak, self.floor))

        if self.raw_bass + self.raw_treble * 10 < self.floor * 0.25:
            return  # too quiet to judge tone; hold the colour
        tone = float(np.log((self.raw_treble + 1e-4) / (self.raw_bass + 1e-3)))
        self._tones.append(tone)
        lo, hi = np.percentile(self._tones, (10, 90))
        middle, span = (lo + hi) / 2, max(hi - lo, 0.8)
        self.tone = float(np.clip((tone - middle) / span + 0.5, 0, 1))


class AudioInput:
    def __init__(self) -> None:
        self.levels = Levels()
        self.rate = 44100
        self._lock = threading.Lock()
        self._ring = np.zeros(self.rate * BUFFER_SECONDS, dtype=np.float32)
        self._filled = 0
        self._stream = None
        self.last_sound = 0.0  # last time any sample was non-zero
        self.opened = 0.0

    @staticmethod
    def devices() -> list[dict]:
        import sounddevice as sd

        return [
            {"name": d["name"]}
            for d in sd.query_devices()
            if d["max_input_channels"] > 0
        ]

    def open(self, device: str | None = None) -> None:
        import sounddevice as sd

        self.close()
        # PortAudio caches the device list, so re-read it to see new hardware.
        sd._terminate()
        sd._initialize()
        names = [d["name"] for d in self.devices()]
        device = device if device in names else None
        info = sd.query_devices(device, "input")
        self.prepare(int(info["default_samplerate"]))
        self._stream = sd.InputStream(
            device=device,
            channels=1,
            samplerate=self.rate,
            blocksize=BLOCK,
            dtype="float32",
            callback=lambda data, *_: self.feed(data[:, 0]),
        )
        self._stream.start()

    def prepare(self, rate: int) -> None:
        with self._lock:
            self.rate = rate
            self._ring = np.zeros(rate * BUFFER_SECONDS, dtype=np.float32)
            self._filled = 0
            self.levels.reset()
            self.opened = time.monotonic()
            self.last_sound = 0.0

    def feed(self, block: np.ndarray) -> None:
        block = np.array(block, dtype=np.float32)
        n = len(block)
        with self._lock:
            self._ring = np.roll(self._ring, -n)
            self._ring[-n:] = block
            self._filled = min(self._filled + n, len(self._ring))
        if np.any(block):
            self.last_sound = time.monotonic()
        self.levels.update(block, self.rate)

    def close(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()

    def clear(self) -> None:
        with self._lock:
            self._filled = 0

    @property
    def seconds(self) -> float:
        return self._filled / self.rate

    @property
    def muted(self) -> bool:
        """True when macOS is feeding us pure zeros, i.e. no mic permission."""
        now = time.monotonic()
        return now - max(self.last_sound, self.opened) > 3

    def recent(self, seconds: float) -> np.ndarray:
        with self._lock:
            n = min(int(seconds * self.rate), self._filled)
            return self._ring[len(self._ring) - n :].copy()


def to_wav(samples: np.ndarray, rate: int) -> bytes:
    """16-bit WAV, with quiet recordings raised so Shazam has more to work with."""
    peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
    gain = min(0.8 / peak, 20) if peak > 0 else 1.0
    pcm = (np.clip(samples * gain, -1, 1) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()
