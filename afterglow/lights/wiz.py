"""WiZ (Philips Smart LED and others). Needs "Allow local communication" on in the WiZ app."""

from __future__ import annotations

import json

from .base import TARGET, Found, Light, LightError, Udp, as_json, rgb

PORT = 38899


def ask(method: str, **params) -> bytes:
    return json.dumps({"method": method, "params": params}).encode()


def result(method: str):
    def want(data: bytes):
        got = as_json(data)
        if not got or got.get("method") != method:
            return None
        if "error" in got:
            raise LightError(
                "This WiZ light refused the color. Its newer firmware only takes signed "
                "commands, so connect it through Home Assistant instead."
            )
        return got.get("result")

    return want


async def find(secrets) -> list[Found]:
    udp = await Udp.open()
    found = {}
    try:
        hosts = {}
        for _ in range(2):
            udp.send(ask("getPilot"), TARGET or "255.255.255.255", PORT)
            async for data, addr in udp.replies(1.2):
                got = as_json(data)
                if got and got.get("method") == "getPilot" and "result" in got:
                    hosts[addr[0]] = got["result"].get("mac", addr[0])
        for host, mac in hosts.items():
            try:
                config = await udp.ask(ask("getSystemConfig"), host, PORT, result("getSystemConfig"))
            except LightError:
                config = {}
            # Module names spell out the kind: SHRGB is colour, SHTW and SHDW are white.
            if "RGB" in config.get("moduleName", "RGB").upper():
                found[mac] = Found("wiz", host, mac, f"WiZ light {mac[-4:]}")
    finally:
        udp.close()
    return list(found.values())


class WizLight(Light):
    brand = "wiz"

    @classmethod
    async def connect(cls, lamp: dict, secrets) -> WizLight:
        udp = await Udp.open()
        try:
            pilot = await udp.ask(ask("getPilot"), lamp["host"], PORT, result("getPilot"))
        except BaseException:
            udp.close()
            raise
        light = cls(lamp["host"], pilot.get("mac", lamp["id"]), lamp["name"])
        light._udp, light.before = udp, pilot
        return light

    async def _set(self, **params) -> None:
        self._udp.drain()
        await self._udp.ask(ask("setPilot", **params), self.host, PORT, result("setPilot"), 2)

    async def show(self, hue, sat, bright, fade_ms) -> None:
        r, g, b = rgb(hue, sat)
        await self._set(state=True, r=r, g=g, b=b, dimming=max(10, bright))

    async def restore(self) -> None:
        was = self.before
        look = {"dimming": max(10, was.get("dimming", 100))}
        if was.get("sceneId"):
            look["sceneId"] = was["sceneId"]
        elif "temp" in was:
            look["temp"] = was["temp"]
        else:
            look.update({k: was[k] for k in ("r", "g", "b", "c", "w") if k in was})
        await self._set(**look)
        if not was.get("state", True):
            await self._set(state=False)

    async def close(self) -> None:
        self._udp.close()
