"""The loop that listens, decides on a colour, and sends it to the lamp."""

from __future__ import annotations

import asyncio
import logging
import math
import threading
import time

from . import lights
from . import mood as moods
from .audio import AudioInput, to_wav
from .lights import Light, LightError, NeedsPairing
from .settings import Settings
from .songs import Lyrics, Song, SongFinder

log = logging.getLogger("afterglow")

LISTEN = 9  # seconds of audio sent for identification
CHECK_EVERY = 15  # seconds between song checks
REFINE_FOR = 4  # checks spent refining the mood before it settles
GRADIENT = {"happy": (28, 8), "energetic": (28, 22), "chill": (34, 26), "sad": (26, 24)}  # degrees each way
GLIDE = 1.8  # seconds; a change of mood takes about three times this to settle
FLOW_TICK, FLOW_FADE = 0.25, 600  # seconds between colours and milliseconds to reach each, in Song mode
NEUTRAL = (28, 90, 70)  # before the first song is known

# palette: (first hue, how far to travel, saturation)
PALETTES = {"warm": (0, 44, 100), "dusk": (285, 105, 92), "cool": (170, 95, 95), "full": None}
MOOD_LOOK = {"happy": (92, 95), "energetic": (100, 100), "chill": (70, 60), "sad": (85, 45)}

NO_LAMP = (
    "No lights found. Check yours has power and is on the same Wi-Fi as this Mac, and that "
    "Afterglow is on in System Settings, Privacy & Security, Local Network. Some brands need one "
    "more step, so you can also choose yours and connect it yourself."
)


class Engine:
    def __init__(self, audio: AudioInput | None = None, songs: SongFinder | None = None):
        self.settings = Settings()
        self.audio = audio or AudioInput()
        self.songs = songs or SongFinder()
        self.audio.levels.sensitivity = self.settings["sensitivity"]

        self.status = "off"  # off | starting | on | reconnecting
        self.error: str | None = None
        self.setup: dict | None = None  # what the chosen light still needs from the person
        self.scanning = False
        self.lamps: list[dict] = []
        self.colour = NEUTRAL
        self.song: Song | None = None
        self.verdict: moods.Verdict | None = None
        self.song_note = ""
        self.cover: tuple[str, str | None] = ("", None)  # (song key, picture)

        self._sounds: list[moods.Sound] = []
        self.lyrics_on = False
        self._lyrics: Lyrics | None = None
        self._zero: float | None = None  # clock time when the current song began
        self._stray: float | None = None
        self._pairing: asyncio.Task | None = None
        self._spin = 0.0
        self._base: int | None = None  # the mood colour we're at or heading to
        self._since = 0.0  # when we set off for it
        self._flow: tuple | None = None  # where the colour is on the way
        self._swell = self._breathed = 0.0
        self._misses = 0
        self._sent: tuple | None = None
        self._bulb: Light | None = None
        self._run: asyncio.Task | None = None
        self._closed = False
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()

    # Called from the window ------------------------------------------------

    def call(self, coroutine, wait: float | None = None):
        future = asyncio.run_coroutine_threadsafe(coroutine, self._loop)
        return future.result(wait) if wait else future

    def snapshot(self) -> dict:
        s = self.settings
        hue, sat, bright = self.colour
        on = self.status != "off"
        return {
            "status": self.status,
            "error": self.error,
            "setup": self.setup,
            "scanning": self.scanning,
            "lamps": self.lamps,
            "lamp": s["lamp"],
            "colour": {"h": hue, "s": sat, "b": bright} if on else None,
            "level": self.audio.levels.drive if on else 0,
            "mode": s["mode"],
            "palette": s["palette"],
            "sensitivity": s["sensitivity"],
            "brightness": s["brightness"],
            "pulse": s["pulse"],
            "microphone": s["microphone"],
            "hues": s["hues"],
            "song": {
                "key": self.song.key, "title": self.song.title, "artist": self.song.artist,
                "cover": self.cover[0] == self.song.key and bool(self.cover[1]),
            } if self.song else None,
            "mood": self.mood if on else None,
            "corrected": bool(self.song and self.song.key in s["corrections"]),
            "reasons": self.verdict.reasons if self.verdict else [],
            "note": self.song_note,
            "lyrics": self._lyrics_state(),
        }

    def _lyrics_state(self) -> dict:
        if not self.lyrics_on or self.status == "off":
            return {"on": self.lyrics_on, "state": "off"}
        if not self.song:
            state = "unknown" if self.verdict else "finding"
        elif not self._lyrics:
            state = "none"
        else:
            state = "timed" if self._lyrics.timed and self._zero is not None else "plain"
        at = time.monotonic() - self._zero if state == "timed" else None
        return {"on": True, "state": state, "at": at}

    def lyric_lines(self) -> list[dict]:
        if not self._lyrics:
            return []
        if self._lyrics.timed:
            return [{"t": t, "text": words} for t, words in self._lyrics.timed]
        return [{"t": None, "text": x.strip()} for x in self._lyrics.plain.splitlines()]

    def set_lyrics(self, on: bool) -> None:
        self.lyrics_on = bool(on)

    def change(self, key: str, value) -> None:
        allowed = {
            "mode": lambda v: v in ("beat", "song"),
            "palette": lambda v: v in PALETTES,
            "sensitivity": lambda v: 0 <= v <= 1,
            "brightness": lambda v: 10 <= v <= 100,
            "pulse": lambda v: isinstance(v, bool),
            "microphone": lambda v: v is None or isinstance(v, str),
            "hues": lambda v: set(v) == set(moods.MOODS) and all(0 <= h < 360 for h in v.values()),
        }
        if key not in allowed or not allowed[key](value):
            raise ValueError(f"Bad value for {key}")
        if key == "mode" and value == "beat" and self.settings["mode"] != "beat":
            self.lyrics_on = False  # Beat mode only looks songs up once the mic is pressed
        self.settings[key] = value
        if key == "sensitivity":
            self.audio.levels.sensitivity = value
        if key == "microphone" and self.status != "off":
            self.call(self._reopen_mic())
        self.settings.save()

    def correct(self, mood: str) -> None:
        """Remember the person's own mood for this song; picking it again undoes it."""
        if not self.song or mood not in moods.MOODS:
            return
        fixes = self.settings["corrections"]
        if fixes.get(self.song.key) == mood:
            del fixes[self.song.key]
        else:
            fixes[self.song.key] = mood
        self.settings.save()

    @property
    def mood(self) -> str | None:
        if self.song and (fixed := self.settings["corrections"].get(self.song.key)):
            return fixed
        return self.verdict.mood if self.verdict else None

    # Lamp ------------------------------------------------------------------

    async def scan(self) -> None:
        if self.scanning:
            return
        self.scanning, self.error = True, None
        try:
            self.lamps = [f.dict() for f in await lights.find(self.settings.secret)]
            if not self.lamps:
                self.error = NO_LAMP
            elif len(self.lamps) == 1 and not self.settings["lamp"]:
                await self.choose(self.lamps[0])
        except Exception as error:
            log.exception("Scan failed")
            self.error = f"{NO_LAMP} ({error})"
        finally:
            self.scanning = False

    async def choose(self, lamp: dict) -> None:
        """Use this light, or start pairing if it's a locked one."""
        self._stop_pairing()
        self.error = self.setup = None
        if lamp["locked"]:
            how = "login" if lamp["brand"] in ("kasa", "aidot") else "button"
            self.setup = {"how": how, "brand": lamp["brand"], "text": self._ask_for(lamp["brand"])}
            if how == "button":
                self._pairing = asyncio.create_task(self._pair(lamp))
            else:
                self.settings["lamp"] = self._lamp(lamp)
                self.settings.save()
            return
        was_on = self.status != "off"
        await self.stop()
        self.settings["lamp"] = self._lamp(lamp)
        self.settings.save()
        if was_on:
            await self.start()

    @staticmethod
    def _lamp(lamp: dict) -> dict:
        return {k: lamp[k] for k in ("brand", "host", "id", "name")}

    @staticmethod
    def _ask_for(brand: str) -> str:
        return {
            "kasa": lights.kasa_tapo.LOGIN, "hue": lights.hue.PRESS, "nanoleaf": lights.nanoleaf.HOLD,
            "aidot": lights.aidot.LOGIN,
        }[brand]

    def _stop_pairing(self) -> None:
        if self._pairing and self._pairing is not asyncio.current_task():
            self._pairing.cancel()
        self._pairing = None

    async def _pair(self, lamp: dict) -> None:
        """Keep trying for a minute while the person reaches for the button."""
        for _ in range(40):
            try:
                await lights.pair(lamp, self.settings.set_secret)
                break
            except NeedsPairing:
                await asyncio.sleep(1.5)
            except Exception as error:
                self.setup, self.error = None, f"Pairing didn't work: {error}"
                return
        else:
            self.setup = None
            self.error = f"{self._ask_for(lamp['brand'])} Then choose it again."
            return
        self.setup = None
        self._pairing = None
        found = [f.dict() for f in await lights.find(self.settings.secret, lamp["brand"])]
        self.lamps = [x for x in self.lamps if x["brand"] != lamp["brand"]] + found
        ready = [x for x in found if not x["locked"]]
        if lamp["brand"] == "nanoleaf" and not ready:
            ready = [{**lamp, "locked": False}]
        if len(ready) == 1:
            await self.choose(ready[0])

    async def add(self, brand: str | None, host: str = "") -> None:
        """Connect a light the search missed, going by the brand or address someone gives."""
        self.error, self.scanning = None, True
        try:
            if host:
                found = [await lights.identify(host, self.settings.secret, brand)]
            else:
                found = await lights.find(self.settings.secret, brand)
            kind = lights.BRANDS[brand][2] if brand else ""
            await self._offer(found, brand, f"No {kind} light answered. Check the step above, and that "
                              "the light has power and is on the same Wi-Fi as this Mac.")
        except LightError as error:
            self.error = str(error)
        except Exception as error:
            log.exception("Couldn't add a light")
            self.error = f"That didn't work: {error}"
        finally:
            self.scanning = False

    async def _offer(self, found: list, brand: str | None, none: str) -> None:
        """List these lights, and go straight to it if there's only one."""
        found = [f.dict() for f in found]
        hosts = {x["host"] for x in found}
        self.lamps = [x for x in self.lamps if x["brand"] != brand and x["host"] not in hosts] + found
        if not found:
            self.error = none
        elif len(found) == 1:
            await self.choose(found[0])

    async def login(self, username: str, password: str) -> None:
        if await self._save("kasa", {"username": username, "password": password}):
            self.setup = None
            await self.start()

    async def aidot(self, email: str, password: str, country: str) -> None:
        """Sign in once for the bulbs' keys. The password itself is never saved."""
        self.error, self.scanning = None, True
        try:
            saved = await lights.aidot.sign_in(email, password, country)
            if not saved["lights"]:
                self.error = "You're signed in to AiDot, but that account has no color lights of its own."
                return
            if not await self._save("aidot", saved):
                return
            self.setup = None
            found = [f for f in await lights.find(self.settings.secret, "aidot") if not f.locked]
            await self._offer(found, "aidot", "You're signed in to AiDot, but your light isn't answering. "
                              "Check it has power and is on the same Wi-Fi as this Mac.")
        except LightError as error:
            self.error = str(error)
        finally:
            self.scanning = False

    async def home_assistant(self, url: str, token: str) -> None:
        url = url.strip().rstrip("/")
        if "://" not in url:
            url = "http://" + url
        saved = {"url": url, "token": token.strip()}
        self.error, self.scanning = None, True
        try:
            found = await lights.homeassistant.lights(saved)
            if await self._save("homeassistant", saved):
                self.setup = None
                await self._offer(found, "homeassistant", "Home Assistant is connected, but it has no color lights.")
        except LightError as error:
            self.error = str(error)
        finally:
            self.scanning = False

    async def _save(self, name: str, value: dict) -> bool:
        try:
            await asyncio.to_thread(self.settings.set_secret, name, value)
            return True
        except Exception as error:
            self.error = f"Couldn't save that to your Keychain: {error}"
            return False

    async def _connect(self) -> Light:
        lamp, secret = self.settings["lamp"], self.settings.secret
        try:
            light = await lights.connect(lamp, secret)
        except NeedsPairing:
            raise
        except Exception as error:
            # Routers hand out new addresses, so look for the same light elsewhere.
            log.info("Light not at %s (%s), searching", lamp["host"], error)
            found = await lights.find(secret, lamp["brand"]) if lamp["id"] else []
            match = next((f.dict() for f in found if f.id == lamp["id"] and not f.locked), None)
            if match is None:
                raise LightError(f"{lamp['name']} isn't answering. {error}") from error
            light = await lights.connect(match, secret)
        self.settings["lamp"] = {"brand": light.brand, "host": light.host, "id": light.id, "name": light.name}
        self.settings.save()
        return light

    # Running ---------------------------------------------------------------

    async def start(self) -> None:
        if self._run or self._closed:
            return
        if not self.settings["lamp"]:
            self.error = "Choose a lamp first."
            return
        self.error, self.status = None, "starting"
        self.song = self.verdict = self._lyrics = self._zero = self._stray = None
        self._sounds = []
        self.song_note, self._sent, self._misses, self._base, self._flow = "", None, 0, None, None
        self._run = asyncio.create_task(self._main())

    async def stop(self) -> None:
        task, self._run = self._run, None
        if task and task is not asyncio.current_task():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _main(self) -> None:
        song_task = None
        try:
            self._bulb = await self._connect()
            try:
                await asyncio.to_thread(self.audio.open, self.settings["microphone"])
            except Exception as error:
                raise LightError(f"Couldn't open the microphone: {error}") from error
            self.status = "on"
            song_task = asyncio.create_task(self._watch_songs())
            await self._drive()
        except asyncio.CancelledError:
            raise
        except NeedsPairing as error:
            lamp = self.settings["lamp"]
            if error.how == "button":
                log.info("Pairing again: %s", error)
                again = {**lamp, "id": lamp["id"].partition("/")[0], "locked": True}
                asyncio.get_running_loop().call_soon(lambda: asyncio.ensure_future(self.choose(again)))
            else:
                self.setup = {"how": error.how, "brand": lamp["brand"], "text": str(error)}
        except LightError as error:
            self.error = str(error)
        except Exception as error:
            log.exception("Stopped unexpectedly")
            self.error = f"Stopped unexpectedly: {error}"
        finally:
            if song_task:
                song_task.cancel()
            await asyncio.to_thread(self.audio.close)
            if self._bulb:
                bulb, self._bulb = self._bulb, None
                try:
                    await asyncio.wait_for(bulb.restore(), 2)
                except Exception as error:
                    log.info("Couldn't restore the lamp: %s", error)
                await bulb.close()
            self.status = "off"
            if self._run is asyncio.current_task():
                self._run = None

    async def _drive(self) -> None:
        failures, mic_retry = 0, time.monotonic()
        while True:
            began = time.monotonic()
            self.colour, fade = self._next_colour()
            # Only remember a colour once the lamp accepts it, so a dropped
            # command is tried again instead of being lost until the next song.
            if self.colour != self._sent:
                try:
                    await asyncio.wait_for(self._bulb.show(*self.colour, fade), 3)
                    self._sent, failures = self.colour, 0
                    self.status = "on"
                except NeedsPairing:
                    raise
                except Exception as error:
                    failures += 1
                    log.info("Lamp command failed (%d): %s", failures, error)
                    if failures >= 4:
                        await self._reconnect()
                        failures = 0

            if self.audio.muted:
                self.error = (
                    "The microphone is silent. Turn on Afterglow in System Settings, "
                    "Privacy & Security, Microphone."
                )
                if began - mic_retry > 5:  # pick up permission as soon as it's given
                    mic_retry = began
                    await self._reopen_mic()
            elif self.error and self.error.startswith("The microphone"):
                if self.audio.last_sound:
                    self.error = None
            await self._until_next(began)

    async def _until_next(self, began: float) -> None:
        """Keep the light's own pace, but cut in early when a beat lands."""
        song, tick = self.settings["mode"] == "song", self._bulb.tick
        pace, seen = max(FLOW_TICK, tick) if song else tick, self.audio.levels.hits
        await asyncio.sleep(0.02)
        while (spent := time.monotonic() - began) < pace:
            if not song and self.audio.levels.hits != seen and spent >= tick * 0.5:
                return
            await asyncio.sleep(min(0.01, pace - spent))

    async def _reopen_mic(self) -> None:
        try:
            await asyncio.to_thread(self.audio.open, self.settings["microphone"])
        except Exception as error:
            self.error = f"The microphone couldn't be opened: {error}"

    async def _reconnect(self) -> None:
        self.status = "reconnecting"
        before = self._bulb.before
        await self._bulb.close()
        wait = 1
        while True:
            try:
                bulb = await self._connect()
                bulb.before = before
                self._bulb, self._sent, self.status = bulb, None, "on"
                return
            except NeedsPairing:
                raise
            except Exception as error:
                log.info("Reconnect failed: %s", error)
                await asyncio.sleep(wait)
                wait = min(wait * 2, 20)

    def _next_colour(self) -> tuple[tuple[int, int, int], int]:
        levels, limit = self.audio.levels, self.settings["brightness"] / 100
        if self.settings["mode"] == "beat":
            self._base = self._flow = None
            drive, palette = levels.take(), PALETTES[self.settings["palette"]]
            if palette is None:
                self._spin = (self._spin + (2 + 24 * drive**2) * levels.presence) % 360
                hue, sat = self._spin, 100
            else:
                start, travel, sat = palette
                hue = start + travel * levels.tone
                if self.settings["palette"] == "warm" and levels.tone > 0.65:
                    sat = 92  # a little softer at the amber end
            bright = max(1, round((20 + 80 * drive**1.3) * limit))
            rising = bool(self._sent) and bright > self._sent[2] + 8
            return (round(hue) % 360, sat, bright), 20 if rising else 180

        mood = self.mood
        if mood:
            hue, (sat, bright) = self.settings["hues"][mood], MOOD_LOOK[mood]
        else:
            hue, sat, bright = NEUTRAL
        now = time.monotonic()
        if self._base != hue:
            self._base, self._since = hue, now
        if flowing := self.settings["pulse"] and mood:
            turn, pale, dim = self._wander(mood, now - self._since)
            hue, sat, bright = hue + turn, sat * (1 - pale), bright * (1 - dim)
        hue, sat, bright = self._glide((hue, sat, bright), now)
        if flowing:
            # The beat becomes a swell: it rises softly and sinks slowly.
            beat, gone = levels.take(), min(now - self._breathed, 1)
            self._swell += (beat - self._swell) * (1 - math.exp(-gone / (0.3 if beat > self._swell else 1.0)))
            bright *= 0.7 + 0.3 * self._swell
        self._breathed = now
        # Each fade outlasts the wait for the next one, so the light never stops moving.
        fade = FLOW_FADE if self._sent else 1500
        return (round(hue) % 360, round(sat), max(1, round(bright * limit))), fade

    def _glide(self, goal: tuple, now: float) -> tuple:
        """Flow to a new colour over a few seconds, the short way round the wheel."""
        if self._flow is None:
            self._flow = (*goal, now)
        hue, sat, bright, then = self._flow
        share, least = 1 - math.exp(-(now - then) / GLIDE), 5 * (now - then)

        def move(away: float) -> float:  # ease in, but don't creep over the last bit
            return math.copysign(min(abs(away), max(abs(away) * share, least)), away)

        self._flow = (hue + move((goal[0] - hue + 180) % 360 - 180),
                      sat + move(goal[1] - sat), bright + move(goal[2] - bright), now)
        return self._flow[:3]

    @staticmethod
    def _wander(mood: str, seconds: float) -> tuple[float, float, float]:
        """Travel along the mood's gradient, starting from its own colour.

        Returns how far to turn, how much paler and how much dimmer. Slow waves of
        different lengths overlap, the way water moves, so it never visibly repeats.
        """
        wave = lambda length: math.sin(2 * math.pi * seconds / length)  # noqa: E731
        along = 0.78 * wave(44) + 0.22 * wave(19)
        back, on = GRADIENT[mood]
        turn = along * (on if along > 0 else back)
        pale = 0.15 * (1 - math.cos(2 * math.pi * seconds / 31))
        dim = 0.06 * (1 - math.cos(2 * math.pi * seconds / 23))
        return turn, pale, dim

    # Songs -----------------------------------------------------------------

    async def _watch_songs(self) -> None:
        wait = 0.5
        while True:
            await asyncio.sleep(wait)
            wait = 0.5
            if self.settings["mode"] != "song" and not self.lyrics_on:
                continue
            if self.audio.seconds < LISTEN or self.audio.muted:
                if not self.song:
                    self.song_note = "Listening"
                continue
            wait = await self._check_song()

    async def _check_song(self) -> float:
        """Identify what's playing. Returns how long to wait before the next check."""
        clip, rate = self.audio.recent(LISTEN), self.audio.rate
        began = time.monotonic() - len(clip) / rate
        try:
            wav = await asyncio.to_thread(to_wav, clip, rate)
            song = await asyncio.wait_for(self.songs.identify(wav), 20)
        except Exception as error:
            log.info("Song lookup failed: %s", error)
            self.song_note = "Can't reach Shazam. Judging by sound alone."
            song, retry = None, 30
        else:
            retry = CHECK_EVERY if song else 6
            if song is None:
                self.song_note = "Shazam doesn't know this one. Judging by sound alone."

        if song and self.song and song.key == self.song.key:
            self._misses, self.song_note = 0, ""
            self._keep_time(song, began)
            if len(self._sounds) < REFINE_FOR:
                self.verdict = await self._hear(song, self._lyrics.plain if self._lyrics else None)
            return retry

        if song is None:
            # One miss is usually talking or a quiet bar, so keep the current song.
            self._misses += 1
            if self.song and self._misses < 3:
                self.song_note = ""
                return retry
            if self.song or len(self._sounds) >= REFINE_FOR:
                self._sounds = []  # probably a different song by now
            self.song, self._lyrics, self.verdict = None, None, await self._hear(None, None)
            return retry

        try:
            lyrics = await self.songs.lyrics(song)
        except Exception as error:
            log.info("No lyrics: %s", error)
            lyrics = None
        self._sounds = []
        verdict = await self._hear(song, lyrics.plain if lyrics else None)
        # Set together so the window never pairs one song with another's mood.
        self.song, self.verdict, self._lyrics = song, verdict, lyrics
        self._zero, self._stray = None, None
        self._keep_time(song, began)
        self._misses, self.song_note = 0, ""
        try:
            self.cover = (song.key, await self.songs.cover(song))
        except Exception as error:
            log.info("No cover: %s", error)
        return retry

    def _keep_time(self, song: Song, began: float) -> None:
        """Line the lyrics up with where Shazam says the song is.

        A repeated chorus can match in the wrong place, so a big jump only
        counts once a second check agrees with it.
        """
        if song.offset is None:
            return
        zero = began - song.offset
        if self._zero is None or abs(zero - self._zero) < 2:
            self._zero, self._stray = zero, None
        elif self._stray is not None and abs(zero - self._stray) < 2:
            self._zero, self._stray = zero, None
        else:
            self._stray = zero

    async def _hear(self, song: Song | None, words: str | None) -> moods.Verdict:
        """Listen to the last few seconds and judge the mood from all heard so far."""
        clip, rate = self.audio.recent(12), self.audio.rate
        self._sounds.append(await asyncio.to_thread(moods.analyse, clip, rate))
        sound = moods.blend(self._sounds)
        genre = song.genre if song else ""
        verdict = await asyncio.to_thread(moods.judge, sound, genre, words)
        log.info("%s: %s feeling=%.2f energy=%.2f key=%.2f tempo=%.0f genre=%s lyrics=%s",
                 song.key if song else "unknown song", verdict.mood, verdict.feeling,
                 verdict.energy, sound.key, sound.tempo, genre, "yes" if words else "no")
        return verdict

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.call(self.stop(), wait=4)
        except Exception:
            log.exception("Shutdown")
        self._loop.call_soon_threadsafe(self._loop.stop)
