"""Every kind of light Afterglow can drive.

To add a brand, write a module with `find(secrets)` and a Light subclass with a
`connect` method, then list it here. `secrets(name)` returns a saved login or None.
"""

from __future__ import annotations

import asyncio

from . import aidot, govee, homeassistant, hue, kasa_tapo, lifx, nanoleaf, wiz, wled, yeelight
from .base import Found, Light, LightError, NeedsPairing, log

BRANDS = {
    "kasa": (kasa_tapo, kasa_tapo.KasaLight, "Kasa or Tapo"),
    "hue": (hue, hue.HueLight, "Philips Hue"),
    "lifx": (lifx, lifx.LifxLight, "LIFX"),
    "wiz": (wiz, wiz.WizLight, "WiZ"),
    "govee": (govee, govee.GoveeLight, "Govee"),
    "yeelight": (yeelight, yeelight.YeelightLight, "Yeelight"),
    "nanoleaf": (nanoleaf, nanoleaf.NanoleafLight, "Nanoleaf"),
    "wled": (wled, wled.WledLight, "WLED"),
    "aidot": (aidot, aidot.AidotLight, "AiDot"),
    "homeassistant": (homeassistant, homeassistant.HomeAssistantLight, "Home Assistant"),
}

__all__ = ["BRANDS", "Found", "Light", "LightError", "NeedsPairing", "connect", "find", "identify", "pair"]


async def find(secrets, only: str | None = None) -> list[Found]:
    """Search for every brand at once. A brand that fails never hides the rest."""
    names = [only] if only else list(BRANDS)
    results = await asyncio.gather(
        *(asyncio.wait_for(BRANDS[n][0].find(secrets), 14) for n in names), return_exceptions=True
    )
    found = []
    for name, result in zip(names, results):
        if isinstance(result, BaseException):
            log.info("%s search failed: %r", name, result)
        else:
            found += result
    return sorted(found, key=lambda f: (f.locked, f.name.lower()))


async def connect(lamp: dict, secrets) -> Light:
    light = await BRANDS[lamp["brand"]][1].connect(lamp, secrets)
    if lamp["id"] and light.id.lower() != lamp["id"].lower():
        await light.close()
        raise LightError("A different light is at that address now.")
    return light


async def identify(host: str, secrets, only: str | None = None) -> Found:
    """Work out what kind of light is at an address, or check it's the brand someone chose."""
    async def attempt(brand: str) -> Found:
        light = await BRANDS[brand][1].connect({"brand": brand, "host": host, "id": "", "name": host}, secrets)
        found = Found(brand, light.host, light.id, light.name)
        await light.close()
        return found

    locked = said = None
    for brand in ("kasa", "lifx", "wiz", "wled", "govee", "yeelight", "aidot"):
        if only not in (None, brand):
            continue
        try:
            return await asyncio.wait_for(attempt(brand), 9)
        except NeedsPairing:
            locked = locked or Found(brand, host, "", f"Light at {host}", locked=True)
        except Exception as error:
            log.info("%s is not %s: %s", host, brand, error)
            said = error if isinstance(error, LightError) else said
    for brand, module in (("hue", hue), ("nanoleaf", nanoleaf)):
        if only not in (None, brand):
            continue
        try:
            if found := await asyncio.wait_for(module.probe(host), 5):
                return found
        except Exception as error:
            log.info("%s is not %s: %s", host, module.__name__, error)
    if locked:
        return locked
    if only and said:
        raise said
    kind = BRANDS[only][2] if only else "supported"
    raise LightError(f"No {kind} light answered at {host}.")


async def pair(lamp: dict, save) -> None:
    await BRANDS[lamp["brand"]][0].pair(lamp, save)
