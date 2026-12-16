"""Microphone input, live bass/treble levels, and the ring buffer Shazam reads."""

from __future__ import annotations

import io
import logging
import threading
import time
import wave
from collections import deque

import numpy as np

log = logging.getLogger("afterglow")

BLOCK = 2048
BUFFER_SECONDS = 12
BASS_HZ = (30, 180)
VOICE_HZ = (260, 4000)  # singers and most instruments


class Levels:
    """Turns sound into steady 0..1 values: how hard to push the light, and which way.

    Microphones differ widely (some Macs even record at 96 kHz), so nothing here
    relies on absolute loudness. Everything is measured against the room at its
    quietest and the recent range of the music, over real seconds, not blocks.
    """

    def __init__(self) -> None:
        self.sensitivity = 0.5
        self.reset()

    def reset(self) -> None:
        self.bass = 0.0  # 0..1, the beat
        self.voice = 0.0  # 0..1, singers and melody
        self.drive = 0.0  # 0..1, both together; sets the brightness
        self.tone = 0.0  # 0..1, dark to bright sound; sets the colour
        self.hits = 0  # counts beats (or sung notes, when there is no beat)
        self.playing = False
        self.presence = 0.0  # 0..1, eases the light in and out with the music
        self.raw_bass = self.raw_voice = 0.0
        self._held = 0.0
        self._sound = np.zeros(0, dtype=np.float32)
        self._past: deque[tuple[float, float, float]] = deque()  # (seconds, bass, voice)
        self._tones: deque[tuple[float, float, float]] = deque()  # (seconds, balance, pitch)
        self._room: tuple[float, float] | None = None
        self._bass_peak = self._voice_peak = self._beating = 0.0
        self._now = self._steady = self._last_hit = 0.0
        self._low = [0.0, 0.0]

    def take(self) -> float:
        """The strongest moment since the last call, so short beats aren't missed."""
        strongest, self._held = max(self._held, self.drive), 0.0
        return strongest

    def update(self, block: np.ndarray, rate: int) -> None:
        dt = len(block) / rate
        self._now += dt
        # Look at about 45 ms of sound whatever the rate, or bass notes blur together.
        size = BLOCK * max(1, round(rate / 48000))
        self._sound = np.concatenate((self._sound, block))[-size:]
        sound = np.pad(self._sound, (size - len(self._sound), 0))
        mag = np.abs(np.fft.rfft(sound * np.hanning(size)))
        freqs = np.fft.rfftfreq(size, 1 / rate)
        low = mag[(freqs >= BASS_HZ[0]) & (freqs <= BASS_HZ[1])]
        middle = (freqs >= VOICE_HZ[0]) & (freqs <= VOICE_HZ[1])
        bass = float(np.percentile(low, 80))
        voice = float(np.sqrt(np.mean(mag[middle] ** 2)))
        pitch = float(np.log2(np.sum(mag[middle] * freqs[middle]) / (np.sum(mag[middle]) + 1e-9) + 1))

        fall = np.exp(-dt / 0.09)  # jump up with the sound, fall back smoothly
        self.raw_bass = max(bass, bass + (self.raw_bass - bass) * fall)
        self.raw_voice = max(voice, voice + (self.raw_voice - voice) * fall)

        self._past.append((self._now, bass, voice))
        while self._now - self._past[0][0] > 2.5:
            self._past.popleft()
        self._listen_for_music(dt)
        awake = self.playing and self._steady < 1.5
        self.presence += (awake - self.presence) * (1 - np.exp(-dt / (0.15 if awake else 0.5)))
        if not awake and self.presence < 0.02:
            self.presence = 0.0
        if self._room is None:
            return

        past = np.array(self._past)[:, 1:]
        quiet = np.percentile(past, 15, axis=0)
        fade = 0.5 ** (dt / 8)
        self._bass_peak = max(bass, self._bass_peak * fade)
        self._voice_peak = max(voice, self._voice_peak * fade)
        self.bass = self._share(self.raw_bass, max(self._room[0] * 1.5, quiet[0] * 0.8), self._bass_peak) * self.presence
        self.voice = self._share(self.raw_voice, max(self._room[1] * 1.2, quiet[1] * 0.9), self._voice_peak) * self.presence

        # With a beat going, the voice only adds a little. Without one, it leads.
        self._beating = max(self.bass, self._beating * np.exp(-dt / 1.2))
        lead = 0.25 + 0.6 * (1 - self._beating)
        self.drive = self.bass + (1 - self.bass) * lead * self.voice
        self._held = max(self._held, self.drive)
        self._spot_hits(dt)
        if self.playing:
            self._follow_tone(dt, float(np.log((voice + 1e-4) / (bass + 1e-4))), pitch)

    @staticmethod
    def _share(value: float, low: float, peak: float) -> float:
        return float(np.clip((value - low) / max(peak - low, low, 1e-4), 0, 1))

    def _spot_hits(self, dt: float) -> None:
        for i, (level, jump) in enumerate(((self.bass, 0.25), (self.voice, 0.35))):
            led = i == 0 or self._beating < 0.45
            if led and level - self._low[i] > jump and self._now - self._last_hit > 0.12:
                self.hits += 1
                self._last_hit, self._low[i] = self._now, level
            self._low[i] = min(level, self._low[i] + dt * 1.5)

    def _follow_tone(self, dt: float, balance: float, pitch: float) -> None:
        self._tones.append((self._now, balance, pitch))
        while self._now - self._tones[0][0] > 8:
            self._tones.popleft()
        seen = np.array(self._tones)[:, 1:]
        (lo_b, lo_p), (hi_b, hi_p) = np.percentile(seen, (10, 90), axis=0)
        spot = lambda v, lo, hi, least: (v - (lo + hi) / 2) / max(hi - lo, least) * 1.3 + 0.5  # noqa: E731
        beat = min(1.0, self._beating * 1.5)  # drums against voice, or the tune itself
        goal = 0.6 * beat * spot(balance, lo_b, hi_b, 0.8) + (1 - 0.6 * beat) * spot(pitch, lo_p, hi_p, 0.3)
        self.tone += (float(np.clip(goal, 0, 1)) - self.tone) * (1 - np.exp(-dt / 0.07))

    @staticmethod
    def _lively(levels: np.ndarray, enough: float) -> bool:
        low, high = np.percentile(levels, (10, 90))
        if high < max(low, 1e-6) * enough:
            return False
        over = levels > np.sqrt(max(low, 1e-6) * high)
        return np.count_nonzero(np.diff(over)) >= 3

    def _listen_for_music(self, dt: float) -> None:
        """Music rises and falls all the time. Fans, traffic and mic hiss stay level."""
        past = np.array(self._past)
        if past[-1, 0] - past[0, 0] < 0.9:
            return
        recent = past[past[:, 0] > self._now - 1.5]
        soft, loud = np.percentile(recent[:, 2], (10, 85))
        low = float(np.percentile(recent[:, 1], 30))
        room = self._room or (low, soft)
        self._room = room = min(room[0], low), min(room[1], soft)
        # One jump is a fan starting. Music crosses its own middle again and again,
        # in the voice or in the beat. Rumble wavers too, so a beat has to stand out more.
        level = not (self._lively(recent[:, 2], 1.45) or self._lively(recent[:, 1], 4))
        self._steady = self._steady + dt if level else 0.0
        if level and (not self.playing or self._steady > 2):  # a fan came on, say
            step = 1 - np.exp(-dt / 1.5)
            middle = np.median(recent[:, 1:], axis=0)
            self._room = room = tuple(float(r + (m - r) * step) for r, m in zip(room, middle))

        need = max(1.25, 1.8 * 1.6 ** (1 - 2 * self.sensitivity))
        hush = max(room[1], 0.004)  # some microphones send perfect silence
        if self.playing:
            loud = float(np.percentile(past[:, 2], 85))
            playing = loud > hush * max(1.2, need * 0.75) and self._steady < 3
        else:
            thump = float(np.percentile(recent[:, 1], 90)) > room[0] * 2.2
            playing = not level and loud > hush * need and (thump or loud > hush * 5)
        if playing != self.playing:
            log.info("Music %s: bass %.2f, voice %.3f, room %.2f and %.3f, sensitivity %d%%",
                     "started" if playing else "stopped", self.raw_bass, loud, *room, self.sensitivity * 100)
        self.playing = bool(playing)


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
        log.info("Listening with %s at %d Hz", info["name"], self.rate)
        self._stream = sd.InputStream(
            device=device,
            channels=1,
            samplerate=self.rate,
            blocksize=BLOCK // 2,  # small pieces, so the light can react at once
            latency="low",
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
