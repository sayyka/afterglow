import os
import tempfile
import time

os.environ["AFTERGLOW_DISCOVERY_TARGET"] = "127.0.0.1"
os.environ["AFTERGLOW_HOME"] = tempfile.mkdtemp()

import numpy as np
import pytest
from fake_bulb import FakeBulb
from helpers import HAPPY_WORDS, RATE, SAD_POP, SAD_WORDS, FakeMic, FakeShazam, music

from afterglow import mood
from afterglow.audio import BLOCK, Levels, to_wav
from afterglow.engine import Engine
from afterglow.songs import Lyrics, Song, best_lyrics, read_timings


def until(check, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def rig():
    made = []

    def build(clip=None, shazam=None, **settings):
        engine = Engine(FakeMic(music() if clip is None else clip), shazam or FakeShazam())
        engine.settings.update(lamp=None, corrections={}, mode="beat", palette="warm",
                               pulse=True, brightness=100)
        bulb = FakeBulb()
        engine.call(bulb.start(), 5)
        engine.call(engine.scan(), 15)
        for key, value in settings.items():
            engine.change(key, value)
        made.append((engine, bulb))
        return engine, bulb

    yield build
    for engine, bulb in made:
        try:
            engine.call(engine.stop(), 8)
            engine.call(bulb.stop(), 5)
        finally:
            engine.shutdown()


# Mood -----------------------------------------------------------------------

def test_sad_pop_song_is_sad_and_happy_pop_song_is_happy():
    slow = mood.analyse(music(bpm=70, minor=True, drums=0.1), RATE)
    fast = mood.analyse(music(bpm=118, drums=0.8), RATE)
    assert mood.judge(slow, "Pop", SAD_WORDS).mood == "sad"
    assert mood.judge(fast, "Pop", HAPPY_WORDS).mood in ("happy", "energetic")


def test_volume_does_not_change_the_mood():
    """The original called anything quiet 'sad'."""
    for kind in (dict(bpm=128), dict(bpm=72, drums=0.0)):
        loud = mood.judge(mood.analyse(music(volume=0.8, **kind), RATE), "Pop").mood
        quiet = mood.judge(mood.analyse(music(volume=0.02, **kind), RATE), "Pop").mood
        assert loud == quiet


def test_audio_alone():
    club = mood.analyse(music(bpm=128), RATE)
    soft = mood.analyse(music(bpm=70, drums=0.0), RATE)
    assert club.energy > 0.3 > -0.3 > soft.energy
    assert abs(club.tempo - 128) < 6
    assert (mood.analyse(music(minor=True, drums=0), RATE).key
            < mood.analyse(music(minor=False, drums=0), RATE).key)
    assert mood.judge(club, "Dance").mood in ("energetic", "happy")
    assert mood.judge(soft, "Ambient").mood == "chill"


def test_lyrics():
    assert mood.read_lyrics(SAD_WORDS) < -0.2 < 0.2 < mood.read_lyrics(HAPPY_WORDS)
    assert mood.read_lyrics("tum hi ho ab tum hi ho zindagi ab tum hi ho\n" * 5) is None
    assert mood.read_lyrics("") is None


def test_genre_matches_whole_words():
    assert mood.genre_hint("Trap") is None
    assert mood.genre_hint("Hip-Hop/Rap") == (0.0, 0.5)


def test_same_song_different_edition():
    assert Song("Hello (Remastered)", "A, B").key == Song("Hello", "A").key


# Levels ---------------------------------------------------------------------

def test_levels_use_full_range_at_different_volumes():
    for volume in (0.15, 0.9):
        levels, bass, tone = Levels(), [], []
        clip = music(volume=volume)
        for a in range(0, len(clip) - BLOCK, BLOCK):
            levels.update(clip[a:a + BLOCK], RATE)
            bass.append(levels.bass), tone.append(levels.tone)
        assert max(bass) > 0.9 and min(bass[20:]) < 0.5
        assert max(tone) - min(tone[20:]) > 0.6, "colour is stuck"


def test_quiet_room_stays_dim():
    levels = Levels()
    noise = np.random.default_rng(0).normal(0, 0.0015, RATE * 5).astype(np.float32)
    for a in range(0, len(noise) - BLOCK, BLOCK):
        levels.update(noise[a:a + BLOCK], RATE)
        assert levels.bass < 0.35


def test_wav_is_raised():
    assert len(to_wav(np.full(RATE, 0.01, np.float32), RATE)) == 44 + RATE * 2


# With the pretend lamp ------------------------------------------------------

def test_scan_finds_and_picks_the_lamp(rig):
    engine, _ = rig()
    assert engine.settings["lamp"] == {
        "brand": "kasa", "host": "127.0.0.1", "id": "aa:bb:cc:dd:ee:ff", "name": "Lamp"}


def test_beat_mode_moves_then_restores(rig):
    engine, bulb = rig()
    engine.call(engine.start(), 5)
    assert until(lambda: len(bulb.history) > 25), engine.error
    hues = {h["hue"] for h in bulb.history}
    assert max(hues) <= 44 and len(hues) > 5
    assert len({h["brightness"] for h in bulb.history}) > 5
    engine.call(engine.stop(), 8)
    assert engine.status == "off"
    assert bulb.light["color_temp"] == 2700 and bulb.light["brightness"] == 40


def test_song_mode_end_to_end(rig):
    slow = music(bpm=70, minor=True, drums=0.1)
    engine, bulb = rig(slow, FakeShazam(SAD_POP, SAD_WORDS), mode="song", pulse=False)
    engine.call(engine.start(), 5)
    assert until(lambda: engine.mood == "sad"), (engine.mood, engine.error)
    assert until(lambda: bulb.light["hue"] == 225 and bulb.light["brightness"] == 45)
    engine.correct("happy")
    assert until(lambda: bulb.light["hue"] == 42)
    engine.correct("happy")
    assert until(lambda: bulb.light["hue"] == 225)


def test_dropped_command_is_retried(rig):
    """The original recorded the song before sending, so a failure was final."""
    engine, bulb = rig(music(bpm=70, minor=True, drums=0.1),
                       FakeShazam(SAD_POP, SAD_WORDS), mode="song", pulse=False)
    engine.call(engine.start(), 5)
    assert until(lambda: bulb.light["hue"] == 225)
    bulb.drop = 2
    engine.correct("energetic")
    assert until(lambda: bulb.light["hue"] == 340)


def test_shazam_down_still_gives_a_mood(rig):
    engine, _ = rig(music(), FakeShazam(OSError("offline")), mode="song")
    engine.call(engine.start(), 5)
    assert until(lambda: engine.mood)
    assert engine.song is None and "Shazam" in engine.song_note


def test_lamp_unplugged_and_back(rig):
    engine, bulb = rig()
    engine.call(engine.start(), 5)
    assert until(lambda: len(bulb.history) > 5)
    engine.call(bulb.stop(), 5)
    assert until(lambda: engine.status == "reconnecting", 25)
    engine.call(bulb.start(), 5)
    before = len(bulb.history)
    assert until(lambda: engine.status == "on" and len(bulb.history) > before + 5, 40)
    engine.call(engine.stop(), 8)
    assert bulb.light["color_temp"] == 2700, "should still remember the original light"


def test_silent_mic_is_explained(rig):
    engine, _ = rig(np.zeros(RATE * 12, np.float32))
    engine.call(engine.start(), 5)
    assert until(lambda: engine.error and "Microphone" in engine.error, 6)


def test_bad_settings_refused(rig):
    engine, _ = rig()
    for key, value in (("mode", "x"), ("brightness", 500), ("lamp", {})):
        with pytest.raises((ValueError, TypeError)):
            engine.change(key, value)


# Lyrics ---------------------------------------------------------------------

TIMED = Lyrics(SAD_WORDS, [(float(i * 5), line) for i, line in enumerate(SAD_WORDS.splitlines())])


def test_timings_are_read():
    text = "[ar:Someone]\n[00:12.50]Second\n[00:01.00][01:02.25]Chorus\n[00:20.00]"
    assert read_timings(text) == [(1.0, "Chorus"), (12.5, "Second"), (20.0, ""), (62.25, "Chorus")]


def test_right_version_is_chosen():
    song = Song("Empty House", "Test Band")
    results = [
        {"trackName": "Empty House Blues", "artistName": "Other", "plainLyrics": "a", "syncedLyrics": "[00:01.00]a"},
        {"trackName": "Empty House", "artistName": "Test Band", "plainLyrics": "b"},
        {"trackName": "Empty House", "artistName": "Test Band", "plainLyrics": "c", "syncedLyrics": "[00:02.00]c"},
        {"trackName": "Empty House", "artistName": "Test Band", "instrumental": True},
    ]
    assert best_lyrics(song, results).timed == [(2.0, "c")]
    assert best_lyrics(song, results[3:]) is None


def test_beat_mode_looks_up_songs_only_after_the_mic(rig):
    song = Song("Empty House", "Test Band", "Pop", offset=30.0)
    shazam = FakeShazam(song, TIMED)
    engine, _ = rig(None, shazam)
    engine.call(engine.start(), 5)
    time.sleep(2.5)
    assert shazam.calls == 0 and engine.snapshot()["lyrics"]["state"] == "off"
    engine.set_lyrics(True)
    assert until(lambda: engine.snapshot()["lyrics"]["state"] == "timed")
    # Clip is 9 seconds long and began 30 seconds in, so we're now near 39.
    assert 38.5 < engine.snapshot()["lyrics"]["at"] < 42
    assert engine.lyric_lines()[1] == {"t": 5.0, "text": "I sit alone and watch the rain"}
    engine.set_lyrics(False)
    assert engine.snapshot()["lyrics"]["state"] == "off"


def test_lyrics_turn_off_when_moving_to_beat(rig):
    engine, _ = rig(None, FakeShazam(SAD_POP, SAD_WORDS), mode="song")
    engine.set_lyrics(True)
    engine.change("mode", "beat")
    assert not engine.lyrics_on


@pytest.mark.parametrize("words,state", [(SAD_WORDS, "plain"), (None, "none")])
def test_songs_without_timings(rig, words, state):
    engine, _ = rig(None, FakeShazam(Song("X", "Y", "Pop", offset=3.0), words), mode="song")
    engine.set_lyrics(True)
    engine.call(engine.start(), 5)
    assert until(lambda: engine.snapshot()["lyrics"]["state"] == state)


def test_one_wrong_chorus_match_does_not_jump_the_lyrics():
    engine = Engine(FakeMic(music(seconds=5)), FakeShazam())
    at = lambda offset: Song("X", "Y", offset=offset)  # noqa: E731
    engine._keep_time(at(30.0), 100.0)
    engine._keep_time(at(45.4), 115.0)  # drifted a little: follow it
    assert engine._zero == pytest.approx(69.6)
    engine._keep_time(at(120.0), 130.0)  # matched a later chorus
    assert engine._zero == pytest.approx(69.6)
    engine._keep_time(at(75.2), 145.0)
    assert engine._zero == pytest.approx(69.8)
    engine._keep_time(at(10.0), 160.0)  # someone skipped back: two checks agree
    engine._keep_time(at(25.1), 175.0)
    assert engine._zero == pytest.approx(149.9)
    engine.shutdown()


def test_old_saved_lamp_still_works():
    import json

    from afterglow.settings import Settings, folder
    folder().mkdir(parents=True, exist_ok=True)
    (folder() / "settings.json").write_text(json.dumps({"lamp": {"host": "1.2.3.4", "id": "a", "name": "Lamp"}, "username": None}))
    assert Settings()["lamp"]["brand"] == "kasa"
    (folder() / "settings.json").unlink()


def test_hue_pairing_through_the_app(rig, monkeypatch):
    import fake_lights

    from afterglow.lights.base import Found
    from afterglow.lights.hue import lights_on
    engine, _ = rig()
    saved = {}
    monkeypatch.setattr(engine.settings, "set_secret", saved.__setitem__)
    monkeypatch.setattr(engine.settings, "secret", saved.get)
    bridge = fake_lights.Hue()
    engine.call(bridge.start(), 5)
    real = engine.settings["lamp"]

    async def find(secrets):
        return await lights_on("127.0.0.1:8091", bridge.id, "key123")

    monkeypatch.setattr("afterglow.lights.hue.find", find)
    engine.call(engine.choose(Found("hue", "127.0.0.1:8091", bridge.id, "Philips Hue Bridge", True).dict()), 5)
    assert engine.setup["how"] == "button" and engine.settings["lamp"] == real
    bridge.pressed = True
    assert until(lambda: engine.settings["lamp"]["brand"] == "hue", 12)
    assert engine.setup is None and engine.settings["lamp"]["name"] == "Shelf"
    engine.call(engine.start(), 5)
    assert until(lambda: len(bridge.history) > 5)
    engine.call(engine.stop(), 8)
    assert bridge.original()
    engine.call(bridge.stop(), 5)
