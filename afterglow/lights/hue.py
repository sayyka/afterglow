"""Philips Hue, through its bridge. Pair once by pressing the bridge's round button."""

from __future__ import annotations

from .base import Found, Light, LightError, NeedsPairing, Web, browse, log

PRESS = "Press the round button on your Hue Bridge."


def _answer(reply) -> None:
    for item in reply if isinstance(reply, list) else []:
        if error := item.get("error"):
            if error.get("type") == 101:
                raise NeedsPairing(PRESS, "button")
            if error.get("type") == 1:
                raise NeedsPairing("Pair with the Hue Bridge again.", "button")
            raise LightError(f"Hue said: {error.get('description')}")


async def _call(web: Web, method: str, host: str, path: str, body=None):
    try:
        _, reply = await web.call(method, f"https://{host}/api{path}", body)
    except (OSError, TimeoutError):
        _, reply = await web.call(method, f"http://{host}/api{path}", body)  # first-generation bridge
    _answer(reply)
    return reply


async def lights_on(host: str, bridge: str, user: str) -> list[Found]:
    web = Web()
    try:
        lights = await _call(web, "GET", host, f"/{user}/lights")
    finally:
        await web.close()
    return [
        Found("hue", host, f"{bridge}/{number}", light["name"])
        for number, light in lights.items()
        if "hue" in light.get("state", {})
    ]


async def find(secrets) -> list[Found]:
    found = []
    for host, _, name, props in await browse("_hue._tcp.local."):
        bridge = props.get("bridgeid", host).lower()
        saved = secrets(f"hue:{bridge}")
        try:
            if saved:
                found += await lights_on(host, bridge, saved["user"])
                continue
        except NeedsPairing:
            pass
        except Exception:
            log.warning("Hue bridge at %s", host, exc_info=True)
            continue
        found.append(Found("hue", host, bridge, "Philips Hue Bridge", locked=True))
    return found


async def pair(lamp: dict, save) -> None:
    web = Web()
    try:
        reply = await _call(web, "POST", lamp["host"], "", {"devicetype": "afterglow#mac"})
        save(f"hue:{lamp['id']}", {"user": reply[0]["success"]["username"]})
    finally:
        await web.close()


class HueLight(Light):
    brand = "hue"

    @classmethod
    async def connect(cls, lamp: dict, secrets) -> HueLight:
        bridge, _, number = lamp["id"].partition("/")
        saved = secrets(f"hue:{bridge}")
        if not saved or not number:
            raise NeedsPairing(PRESS, "button")
        light = cls(lamp["host"], lamp["id"], lamp["name"])
        light._web, light._path = Web(), f"/{saved['user']}/lights/{number}"
        try:
            info = await _call(light._web, "GET", lamp["host"], light._path)
        except (OSError, TimeoutError) as error:
            await light.close()
            raise LightError(f"No answer from the Hue Bridge at {lamp['host']}.") from error
        except BaseException:
            await light.close()
            raise
        light.name, light.before = info["name"], info["state"]
        if not info["state"].get("reachable", True):
            await light.close()
            raise LightError(f"The Hue Bridge can't reach {info['name']}. Check the lamp's power.")
        return light

    async def _set(self, **state) -> None:
        await _call(self._web, "PUT", self.host, self._path + "/state", state)

    async def show(self, hue, sat, bright, fade_ms) -> None:
        await self._set(on=True, hue=hue * 65535 // 360, sat=sat * 254 // 100,
                        bri=max(1, bright * 254 // 100), transitiontime=max(1, round(fade_ms / 100)))

    async def restore(self) -> None:
        was = self.before
        look = {"bri": was.get("bri", 254)}
        if was.get("colormode") == "ct":
            look["ct"] = was["ct"]
        elif was.get("colormode") == "xy":
            look["xy"] = was["xy"]
        else:
            look.update(hue=was.get("hue", 0), sat=was.get("sat", 0))
        await self._set(on=True, **look)
        if not was.get("on", True):
            await self._set(on=False)

    async def close(self) -> None:
        await self._web.close()


async def probe(host: str) -> Found | None:
    """A bridge tells anyone its ID, which is how we recognise a typed-in address."""
    web = Web()
    try:
        config = await _call(web, "GET", host, "/config")
        if config.get("bridgeid"):
            return Found("hue", host, config["bridgeid"].lower(), "Philips Hue Bridge", locked=True)
    finally:
        await web.close()
    return None
