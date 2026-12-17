"""The window, and the small set of functions it can call."""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

import certifi

# A packaged app can't rely on the system's certificate files.
os.environ.setdefault("SSL_CERT_FILE", certifi.where())

from .audio import AudioInput  # noqa: E402
from .engine import Engine  # noqa: E402
from .lights.aidot_countries import COUNTRIES  # noqa: E402
from .settings import folder  # noqa: E402

UI = Path(__file__).parent / "ui" / "index.html"


class Api:
    """Everything here is callable from JavaScript as pywebview.api.<name>()."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine  # underscore keeps pywebview from exposing it

    def state(self):
        return self._engine.snapshot()

    def start(self):
        self._engine.call(self._engine.start())

    def stop(self):
        self._engine.call(self._engine.stop())

    def scan(self):
        self._engine.call(self._engine.scan())

    def choose(self, index):
        self._engine.call(self._engine.choose(self._engine.lamps[index]))

    def add(self, brand, host):
        self._engine.call(self._engine.add(brand or None, str(host or "").strip()))

    def aidot(self, email, password, country):
        self._engine.call(self._engine.aidot(email, password, country))

    def countries(self):
        return sorted(([code, name] for code, (name, _) in COUNTRIES.items()), key=lambda c: c[1])

    def home_assistant(self, url, token):
        self._engine.call(self._engine.home_assistant(url, token))

    def lyrics(self, on):
        self._engine.set_lyrics(on)

    def lines(self):
        return self._engine.lyric_lines()

    def login(self, username, password):
        self._engine.call(self._engine.login(username, password))

    def change(self, key, value):
        self._engine.change(key, value)

    def correct(self, mood):
        self._engine.correct(mood)

    def cover(self):
        return self._engine.cover[1]

    def microphones(self):
        try:
            return AudioInput.devices()
        except Exception:
            return []


def blend_title_bar(window) -> None:
    """Let the room run up behind the window's title bar. Purely cosmetic."""
    if sys.platform != "darwin":
        return
    try:
        from PyObjCTools import AppHelper

        def apply():
            try:
                native = window.native
                native.setStyleMask_(native.styleMask() | (1 << 15))  # full-size content
                native.setTitlebarAppearsTransparent_(True)
                native.setTitleVisibility_(1)  # hidden
            except Exception:
                logging.getLogger("afterglow").exception("Title bar")

        AppHelper.callAfter(apply)
    except Exception:
        logging.getLogger("afterglow").exception("Title bar")


def selftest() -> None:
    """Run by the build to prove the packaged app contains everything it needs."""
    import asyncio

    import keyring  # noqa: F401
    import zeroconf.asyncio  # noqa: F401
    import numpy as np
    import sounddevice as sd
    from shazamio import Shazam

    from . import mood
    from .audio import to_wav

    assert UI.exists(), "window file missing"
    if sys.platform == "darwin":
        import webview.platforms.cocoa  # noqa: F401
    t = np.arange(44100 * 9) / 44100
    clip = (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    mood.judge(mood.analyse(clip, 44100), "Pop", "I am so lonely and I cry\n" * 3)
    assert mood.read_lyrics("the rain is cold and I am lonely tonight\nmy heart is broken\n"
                            "you said goodbye and now I am crying alone in an empty room") < 0

    async def fingerprint():
        await Shazam().core_recognizer.recognize_bytes(value=to_wav(clip, 44100), options=None)

    asyncio.run(fingerprint())
    sd.query_devices()
    print("Self-test passed")


def main() -> None:
    if "--selftest" in sys.argv:
        selftest()
        return
    folder().mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=folder() / "afterglow.log", filemode="w", level=logging.WARNING,
        format="%(asctime)s %(message)s",
    )
    logging.getLogger("afterglow").setLevel(logging.INFO)

    import webview

    engine = Engine()
    window = webview.create_window(
        "Afterglow", str(UI), js_api=Api(engine),
        width=440, height=760, resizable=False, background_color="#1B1715",
    )
    window.events.closing += engine.shutdown  # hands the lamp back before quitting
    window.events.shown += lambda: blend_title_bar(window)
    webview.start()
    engine.shutdown()


if __name__ == "__main__":
    main()
