"""WLED, the open firmware for addressable LED strips. No setup needed."""

from __future__ import annotations

from .base import Found, Light, LightError, Web, browse, rgb


async def _call(web: Web, method: str, host: str, path: str, body=None):
    try:
        _, reply = await web.call(method, f"http://{host}/json/{path}", body)
        return reply
    except (OSError, TimeoutError) as error:
        raise LightError(f"No answer from the WLED light at {host}.") from error


async def find(secrets) -> list[Found]:
    return [
        Found("wled", host, props.get("mac", host), name)
        for host, _, name, props in await browse("_wled._tcp.local.")
    ]


class WledLight(Light):
    brand = "wled"

    @classmethod
    async def connect(cls, lamp: dict, secrets) -> WledLight:
        web = Web()
        try:
            info = await _call(web, "GET", lamp["host"], "info")
            state = await _call(web, "GET", lamp["host"], "state")
        except BaseException:
            await web.close()
            raise
        light = cls(lamp["host"], info.get("mac", lamp["id"]), info.get("name") or lamp["name"])
        light._web, light.before = web, state
        light._segments = [s["id"] for s in state.get("seg", [])] or [0]
        return light

    async def show(self, hue, sat, bright, fade_ms) -> None:
        colour = list(rgb(hue, sat))
        await _call(self._web, "POST", self.host, "state", {
            "on": True, "bri": max(1, bright * 255 // 100), "transition": max(0, round(fade_ms / 100)),
            "seg": [{"id": i, "fx": 0, "col": [colour]} for i in self._segments],
        })

    async def restore(self) -> None:
        was = self.before
        keep = ("id", "on", "bri", "col", "fx", "sx", "ix", "pal")
        await _call(self._web, "POST", self.host, "state", {
            "on": was["on"], "bri": was["bri"], "transition": was.get("transition", 7),
            "seg": [{k: s[k] for k in keep if k in s} for s in was.get("seg", [])],
        })

    async def close(self) -> None:
        await self._web.close()
