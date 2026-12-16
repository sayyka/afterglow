"""Synthetic music, a stand-in microphone and a stand-in Shazam."""

import asyncio
import threading
import time

import numpy as np

from afterglow.audio import BLOCK, AudioInput
from afterglow.songs import Lyrics, Song

RATE = 44100


def music(seconds=12, bpm=128, minor=False, drums=1.0, volume=0.3, seed=1):
    """Chords in one key, with an optional kick and hi-hat."""
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * RATE)) / RATE
    out = np.zeros_like(t)
    beat = 60 / bpm
    third = 3 if minor else 4
    i, iv, v = (0, third, 7), (5, 5 + third, 12), (7, 7 + third, 14)
    for n in range(int(seconds / (beat * 4)) + 1):
        a, b = int(n * 4 * beat * RATE), int((n + 1) * 4 * beat * RATE)
        seg = t[a:b] - n * 4 * beat
        if not len(seg):
            break
        env = np.minimum(seg / 0.4, 1) * np.minimum((seg[-1] - seg) / 0.4, 1)
        for note in (i, iv, v, i)[n % 4]:
            f = 220 * 2 ** (note / 12)
            out[a:b] += 0.15 * env * sum(np.sin(2 * np.pi * f * k * seg) / k**1.5 for k in (1, 2, 3))
    for n in range(int(seconds / beat * 2)):
        a = int(n * beat / 2 * RATE)
        k = np.arange(min(int(0.15 * RATE), len(t) - a)) / RATE
        if n % 2 == 0:
            out[a:a + len(k)] += drums * 0.9 * np.exp(-k * 25) * np.sin(2 * np.pi * (55 * k + 4 * (1 - np.exp(-k * 40))))
        out[a:a + len(k)] += drums * 0.25 * np.exp(-k * 70) * rng.normal(size=len(k))
    out += 0.001 * rng.normal(size=len(t))
    return (out / np.abs(out).max() * volume).astype(np.float32)


class FakeMic(AudioInput):
    """Plays a clip into the app in real time, in place of the microphone."""

    def __init__(self, clip):
        super().__init__()
        self.clip, self._on = clip, False

    def open(self, device=None):
        self.close()
        self.prepare(RATE)
        for a in range(0, len(self.clip) - BLOCK, BLOCK):
            self.feed(self.clip[a:a + BLOCK])  # start with a full buffer
        self._on = True
        self._thread = threading.Thread(target=self._play, daemon=True)
        self._thread.start()

    def _play(self):
        at = 0
        while self._on:
            at = 0 if at + BLOCK > len(self.clip) else at
            self.feed(self.clip[at:at + BLOCK])
            at += BLOCK
            time.sleep(BLOCK / RATE)

    def close(self):
        if self._on:
            self._on = False
            self._thread.join()


class FakeShazam:
    picture = None

    def __init__(self, song=None, words=None):
        self.song, self.calls = song, 0
        self.words = Lyrics(words, []) if isinstance(words, str) else words

    async def identify(self, wav):
        assert wav[:4] == b"RIFF"
        self.calls += 1
        await asyncio.sleep(0)
        if isinstance(self.song, Exception):
            raise self.song
        return self.song

    async def lyrics(self, song):
        return self.words

    async def cover(self, song):
        return self.picture


SAD_WORDS = """The house is cold since you went away
I sit alone and watch the rain
Every night I cry for yesterday
And nothing here can ease the pain
I lost the only one I knew
My broken heart is empty too"""
HAPPY_WORDS = """The sun is shining on our street
We laugh and dance with happy feet
Good friends are smiling all around
What a wonderful lovely sound
Come celebrate this perfect day
The best of joy is here to stay"""
SAD_POP = Song("Empty House", "Test Band", "Pop")
