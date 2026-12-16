"""Nanoleaf panels, Lines and Shapes. Pair once by holding the power button."""

from __future__ import annotations

from .base import Found, Light, LightError, NeedsPairing, Web, browse

PORT = 16021
HOLD = "Hold the Nanoleaf's power button for 5 to 7 seconds, until its lights flash."


async def _call(web: Web, method: str, host: str, path: str, body=None):
    try:
        status, reply = await web.call(method, f"http://{host}:{PORT}/api/v1/{path}", body)
    except (OSError, TimeoutError) as error:
        raise LightError(f"No answer from the Nanoleaf at {host}.") from error
    if status in (401, 403):
        raise NeedsPairing(HOLD, "button")
    if status >= 400:
        raise LightError(f"The Nanoleaf refused that ({status}).")
    return reply


async def find(secrets) -> list[Found]:
    return [
        Found("nanoleaf", host, props.get("id", host), name,
              locked=not secrets(f"nanoleaf:{props.get('id', host)}"))
        for host, _, name, props in await browse("_nanoleafapi._tcp.local.")
    ]


async def pair(lamp: dict, save) -> None:
    web = Web()
    try:
        reply = await _call(web, "POST", lamp["host"], "new")
        save(f"nanoleaf:{lamp['id']}", {"token": reply["auth_token"]})
    finally:
        await web.close()


class NanoleafLight(Light):
    brand = "nanoleaf"

    @classmethod
    async def connect(cls, lamp: dict, secrets) -> NanoleafLight:
        saved = secrets(f"nanoleaf:{lamp['id']}")
        if not saved:
            raise NeedsPairing(HOLD, "button")
        light = cls(lamp["host"], lamp["id"], lamp["name"])
        light._web, light._token = Web(), saved["token"]
        try:
            light.before = await _call(light._web, "GET", light.host, light._token + "/")
        except BaseException:
            await light.close()
            raise
        return light

    async def _set(self, **state) -> None:
        await _call(self._web, "PUT", self.host, f"{self._token}/state", state)

    async def show(self, hue, sat, bright, fade_ms) -> None:
        await self._set(on={"value": True}, hue={"value": min(hue, 359)}, sat={"value": sat},
                        brightness={"value": bright, "duration": 0})

    async def restore(self) -> None:
        state, effect = self.before["state"], self.before.get("effects", {}).get("select", "")
        if effect and not effect.startswith("*"):
            await _call(self._web, "PUT", self.host, f"{self._token}/effects", {"select": effect})
            await self._set(brightness={"value": state["brightness"]["value"]})
        elif state.get("colorMode") == "ct":
            await self._set(ct={"value": state["ct"]["value"]}, brightness={"value": state["brightness"]["value"]})
        else:
            await self._set(**{k: {"value": state[k]["value"]} for k in ("hue", "sat", "brightness")})
        if not state["on"]["value"]:
            await self._set(on={"value": False})

    async def close(self) -> None:
        await self._web.close()


async def probe(host: str) -> Found | None:
    web = Web()
    try:
        await _call(web, "GET", host, "check/")
    except NeedsPairing:
        return Found("nanoleaf", host, host, "Nanoleaf", locked=True)
    finally:
        await web.close()
    return None
