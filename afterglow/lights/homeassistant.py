"""Home Assistant. Anything it can control, Afterglow can too."""

from __future__ import annotations

from .base import Found, Light, LightError, NeedsPairing, Web

COLOUR = {"hs", "rgb", "rgbw", "rgbww", "xy"}
TOKEN = "Home Assistant needs its address and a long-lived access token."


async def _call(web: Web, saved: dict, method: str, path: str, body=None):
    headers = {"Authorization": f"Bearer {saved['token']}"}
    try:
        status, reply = await web.call(method, f"{saved['url']}/api/{path}", body, headers)
    except (OSError, TimeoutError, ValueError) as error:
        raise LightError(f"No answer from Home Assistant at {saved['url']}.") from error
    if status in (401, 403):
        raise NeedsPairing("Home Assistant didn't accept that token.", "token")
    if status >= 400:
        raise LightError(f"Home Assistant refused that ({status}).")
    return reply


async def lights(saved: dict) -> list[Found]:
    web = Web()
    try:
        states = await _call(web, saved, "GET", "states")
    finally:
        await web.close()
    return [
        Found("homeassistant", saved["url"], s["entity_id"], s["attributes"].get("friendly_name", s["entity_id"]))
        for s in states
        if s["entity_id"].startswith("light.")
        and COLOUR & set(s["attributes"].get("supported_color_modes") or [])
    ]


async def find(secrets) -> list[Found]:
    saved = secrets("homeassistant")
    return await lights(saved) if saved else []


class HomeAssistantLight(Light):
    brand = "homeassistant"
    tick = 0.25  # each colour passes through Home Assistant on its way to the light

    @classmethod
    async def connect(cls, lamp: dict, secrets) -> HomeAssistantLight:
        saved = secrets("homeassistant")
        if not saved:
            raise NeedsPairing(TOKEN, "token")
        light = cls(lamp["host"], lamp["id"], lamp["name"])
        light._web, light._saved = Web(), saved
        try:
            light.before = await _call(light._web, saved, "GET", f"states/{lamp['id']}")
        except BaseException:
            await light.close()
            raise
        if light.before["state"] == "unavailable":
            await light.close()
            raise LightError(f"Home Assistant can't reach {lamp['name']}.")
        return light

    async def _service(self, name: str, **data) -> None:
        await _call(self._web, self._saved, "POST", f"services/light/{name}", {"entity_id": self.id, **data})

    async def show(self, hue, sat, bright, fade_ms) -> None:
        await self._service("turn_on", hs_color=[hue, sat], brightness_pct=bright, transition=fade_ms / 1000)

    async def restore(self) -> None:
        if self.before["state"] != "on":
            await self._service("turn_off")
            return
        was = self.before["attributes"]
        look = {"brightness": was.get("brightness") or 255}
        if was.get("color_mode") == "color_temp" and was.get("color_temp_kelvin"):
            look["color_temp_kelvin"] = was["color_temp_kelvin"]
        elif was.get("hs_color"):
            look["hs_color"] = was["hs_color"]
        await self._service("turn_on", **look)

    async def close(self) -> None:
        await self._web.close()
