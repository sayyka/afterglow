"""Preferences, saved as JSON. Logins and pairing keys go in the Mac's Keychain."""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

log = logging.getLogger("afterglow")

DEFAULTS = {
    "lamp": None,  # {"brand", "host", "id", "name"}
    "mode": "beat",  # beat | song
    "palette": "warm",
    "sensitivity": 0.5,
    "brightness": 100,
    "pulse": True,
    "microphone": None,
    "hues": {"happy": 42, "energetic": 340, "chill": 275, "sad": 225},
    "corrections": {},  # song key -> mood
}


def folder() -> Path:
    if custom := os.environ.get("AFTERGLOW_HOME"):
        return Path(custom)
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/Afterglow"
    return Path.home() / ".afterglow"


class Settings(dict):
    def __init__(self) -> None:
        super().__init__(json.loads(json.dumps(DEFAULTS)))
        self._secrets: dict[str, dict | None] = {}
        self.path = folder() / "settings.json"
        try:
            saved = json.loads(self.path.read_text())
            self.update({k: v for k, v in saved.items() if k in DEFAULTS})
        except (OSError, ValueError, AttributeError):
            pass
        if self["lamp"]:
            self["lamp"].setdefault("brand", "kasa")  # saved before other brands existed

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(self, indent=2))
        temp.replace(self.path)

    def secret(self, name: str) -> dict | None:
        """A saved login or pairing key, read from the Mac's Keychain once."""
        if name not in self._secrets:
            value = None
            try:
                import keyring

                if saved := keyring.get_password("Afterglow", name):
                    value = json.loads(saved)
            except Exception:
                log.exception("Keychain unavailable")
            self._secrets[name] = value
        return self._secrets[name]

    def set_secret(self, name: str, value: dict) -> None:
        import keyring

        keyring.set_password("Afterglow", name, json.dumps(value))
        self._secrets[name] = value
