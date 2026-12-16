"""Decides whether a song is happy, energetic, chill or sad.

Two scores are estimated, each from -1 to 1:
  feeling  sad .. happy      from lyrics, major/minor key, and genre
  energy   calm .. intense   from how punchy, bassy and fast it is, and genre

Nothing here depends on loudness. The first version called any quiet recording
"sad", which is really a measure of how far the Mac is from the speaker.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

MOODS = ("happy", "energetic", "chill", "sad")

# genre: (feeling, energy). A gentle nudge only; most songs are just "Pop".
GENRES = {
    "metal": (-0.2, 1.0), "punk": (0.0, 0.9), "rock": (0.0, 0.5),
    "dance": (0.4, 0.8), "electronic": (0.1, 0.5), "house": (0.4, 0.8),
    "techno": (0.0, 0.9), "edm": (0.3, 0.9), "hip-hop": (0.0, 0.5),
    "rap": (0.0, 0.5), "pop": (0.1, 0.1), "funk": (0.6, 0.5),
    "disco": (0.7, 0.6), "reggae": (0.5, -0.1), "latin": (0.5, 0.5),
    "bollywood": (0.2, 0.2), "k-pop": (0.4, 0.5), "country": (0.0, 0.0),
    "soul": (0.0, -0.1), "r&b": (0.0, -0.2), "jazz": (0.2, -0.4),
    "blues": (-0.5, -0.3), "folk": (-0.1, -0.4), "acoustic": (-0.1, -0.5),
    "singer": (-0.2, -0.4), "classical": (0.0, -0.6), "ambient": (0.0, -0.9),
    "lo-fi": (0.1, -0.7), "lofi": (0.1, -0.7), "gospel": (0.5, 0.1),
}

_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


@dataclass
class Sound:
    """What the audio alone suggests."""

    energy: float = 0.0
    key: float = 0.0  # -1 clearly minor .. 1 clearly major
    tempo: float = 0.0


@dataclass
class Verdict:
    mood: str
    feeling: float
    energy: float
    reasons: list[str] = field(default_factory=list)


def _tempo(flux: np.ndarray, fps: float) -> float:
    """The strongest repeat in the beat pattern, favouring around 110 BPM."""
    onset = flux - flux.mean()
    auto = np.correlate(onset, onset, "full")[len(onset) - 1 :]
    lags = np.arange(int(fps * 60 / 190), int(fps * 60 / 55))
    lags = lags[lags < len(auto)]
    bpm = 60 * fps / lags
    weight = np.exp(-0.5 * (np.log2(bpm / 110) / 0.7) ** 2)
    return float(bpm[np.argmax(auto[lags] * weight)])


def analyse(samples: np.ndarray, rate: int) -> Sound:
    if len(samples) < rate * 4 or not np.any(samples):
        return Sound()
    size = 4096 if rate > 30000 else 2048
    hop = size // 4
    frames = np.lib.stride_tricks.sliding_window_view(samples, size)[::hop]
    mag = np.abs(np.fft.rfft(frames * np.hanning(size), axis=1))
    freqs = np.fft.rfftfreq(size, 1 / rate)

    # Beat punch: how sharply each band jumps compared with its own average.
    edges = np.geomspace(40, 8000, 25)
    bands = [(freqs >= lo) & (freqs < hi) for lo, hi in zip(edges, edges[1:])]
    level = np.stack([mag[:, b].mean(axis=1) for b in bands if b.any()], axis=1)
    usual = level.mean(axis=0)
    flux = np.diff(np.log1p(10 * level / np.maximum(usual, usual.mean() * 0.02)), axis=0)
    flux = np.maximum(flux, 0).mean(axis=1)
    punch = np.clip((np.percentile(flux, 95) - np.median(flux) - 0.08) / 0.35, 0, 1)
    tempo = _tempo(flux, rate / hop)

    # Bass weight separates a driving track from, say, crisp solo piano.
    power = (mag**2).sum(axis=0)
    low = power[(freqs > 30) & (freqs < 200)].sum() / (power[freqs > 30].sum() + 1e-12)
    low = np.clip(low / 0.6, 0, 1)

    # Weights chosen against real recordings with room echo and noise added.
    energy = (
        -0.75 + 0.6 * low + 0.55 * punch + 0.35 * low * punch
        + 0.15 * np.clip((tempo - 95) / 50, -1, 1)
    )

    # Key: compare the notes heard with major and minor profiles.
    notes = (freqs > 200) & (freqs < 2000)
    pitch = np.round(12 * np.log2(freqs[notes] / 440) + 69).astype(int) % 12
    chroma = np.bincount(pitch, weights=np.sqrt(mag[:, notes]).sum(axis=0), minlength=12)
    chroma = chroma / np.bincount(pitch, minlength=12)
    fit = lambda p: max(np.corrcoef(chroma, np.roll(p, k))[0, 1] for k in range(12))  # noqa: E731
    key = float(np.clip((fit(_MAJOR) - fit(_MINOR)) * 4, -1, 1))
    return Sound(float(np.clip(energy, -1, 1)), key, tempo)


def blend(sounds: list[Sound]) -> Sound:
    """One 12-second clip can mislead, so average what we've heard so far."""
    return Sound(*(float(np.mean(v)) for v in zip(*((s.energy, s.key, s.tempo) for s in sounds))))


_analyzer = None


def _sentiment():
    global _analyzer
    if _analyzer is None:
        from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

        _analyzer = SentimentIntensityAnalyzer()
        # General-purpose word scores mislead on songs: heartbreak songs say
        # "love" constantly, and loneliness often uses words scored as neutral.
        _analyzer.lexicon.update({
            "love": 0.5, "loved": 0.0, "loving": 0.6, "baby": 0.0, "like": 0.0,
            "fool": -1.6, "goodbye": -2.0, "tears": -2.4, "tear": -2.0,
            "crying": -2.5, "lonely": -2.5, "alone": -2.0, "gone": -1.4,
            "leave": -1.0, "leaving": -1.4, "left": -0.8, "miss": -1.5,
            "missing": -1.5, "apart": -1.4, "broken": -2.2, "heartbreak": -3.0,
            "lost": -1.5, "empty": -1.6, "cold": -0.9, "fading": -1.2,
            "dance": 1.8, "dancing": 1.8, "party": 1.9, "tonight": 0.3,
            "sunshine": 2.0, "alive": 1.6, "yeah": 0.2, "oh": 0.0, "no": -0.3,
        })
    return _analyzer


def read_lyrics(text: str | None) -> float | None:
    """-1 sad .. 1 happy, or None when there isn't enough English to judge."""
    if not text:
        return None
    lines = list(dict.fromkeys(x.strip().lower() for x in text.splitlines() if x.strip()))
    words = [w for x in lines for w in re.findall(r"[a-z']+", x)]
    analyzer = _sentiment()
    known = sum(1 for w in words if abs(analyzer.lexicon.get(w, 0)) >= 0.4)
    if len(words) < 20 or known < 4:
        return None
    scores = [s for x in lines if (s := analyzer.polarity_scores(x)["compound"])]
    if not scores:
        return None
    return float(np.clip(np.mean(scores) * 2.2, -1, 1))


def genre_hint(genre: str) -> tuple[float, float] | None:
    found = [
        score for name, score in GENRES.items()
        if re.search(rf"(?<![\w-]){re.escape(name)}(?![\w-])", genre.lower())
    ]
    if not found:
        return None
    return tuple(float(x) for x in np.mean(found, axis=0))


def judge(sound: Sound, genre: str = "", lyrics: str | None = None) -> Verdict:
    words, hint = read_lyrics(lyrics), genre_hint(genre)

    parts = [(sound.key, 0.2), (max(sound.energy, 0), 0.1)]
    if words is not None:
        parts.append((words, 0.6))
    if hint:
        parts.append((hint[0], 0.2))
    feeling = sum(v * w for v, w in parts) / sum(w for _, w in parts)

    energy = sound.energy if not hint else 0.65 * sound.energy + 0.35 * hint[1]

    if energy >= 0.4:
        # Fast, driving songs feel energetic even when the words are gloomy.
        mood = "happy" if feeling > 0.3 and energy < 0.6 else "energetic"
    elif feeling < -0.08:
        mood = "sad"
    elif energy < -0.1:
        mood = "chill"
    else:
        mood = "happy"

    reasons = []
    if words is not None and abs(words) > 0.15:
        reasons.append("happy lyrics" if words > 0 else "sad lyrics")
    if abs(sound.key) > 0.3:
        reasons.append("major key" if sound.key > 0 else "minor key")
    if sound.energy > 0.35:
        reasons.append("strong beat")
    elif sound.energy < -0.35:
        reasons.append("soft beat")
    if not reasons and genre:
        reasons.append(f"{genre} genre")
    return Verdict(mood, float(feeling), float(energy), reasons[:3])
