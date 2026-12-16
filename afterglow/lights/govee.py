"""Govee. Needs "LAN Control" on for the light in the Govee Home app."""

from __future__ import annotations

import json

from .base import TARGET, Found, Light, Udp, as_json, rgb

GROUP, SCAN_PORT, REPLY_PORT, COMMAND_PORT = "239.255.255.250", 4001, 4002, 4003


def message(cmd: str, **data) -> bytes:
    return json.dumps({"msg": {"cmd": cmd, "data": data}}).encode()


def reply(cmd: str):
    def want(data: bytes):
        msg = (as_json(data) or {}).get("msg", {})
        return msg.get("data") if msg.get("cmd") == cmd else None

    return want


async def find(secrets) -> list[Found]:
    udp = await Udp.open(REPLY_PORT)
    found = {}
    try:
        for _ in range(2):
            udp.send(message("scan", account_topic="reserve"), TARGET or GROUP, SCAN_PORT)
            async for data, addr in udp.replies(1.2):
                if got := reply("scan")(data):
                    host = got.get("ip") or addr[0]
                    id = got.get("device", host)
                    found[id] = Found("govee", host, id, f"Govee {got.get('sku', 'light')}")
    finally:
        udp.close()
    return list(found.values())


class GoveeLight(Light):
    brand = "govee"
    tick = 0.2

    @classmethod
    async def connect(cls, lamp: dict, secrets) -> GoveeLight:
        udp = await Udp.open(REPLY_PORT)
        light = cls(lamp["host"], lamp["id"], lamp["name"])
        light._udp, light._sent, light._bright = udp, 0, None
        try:
            light.before = await light._status()
        except BaseException:
            udp.close()
            raise
        light._send("turn", value=1)
        return light

    async def _status(self) -> dict:
        return await self._udp.ask(message("devStatus"), self.host, COMMAND_PORT, reply("devStatus"))

    def _send(self, cmd: str, **data) -> None:
        self._udp.send(message(cmd, **data), self.host, COMMAND_PORT)

    async def show(self, hue, sat, bright, fade_ms) -> None:
        self._udp.drain()
        r, g, b = rgb(hue, sat)
        self._send("colorwc", color={"r": r, "g": g, "b": b}, colorTemInKelvin=0)
        if bright != self._bright:
            self._send("brightness", value=bright)
            self._bright = bright
        self._sent += 1
        if self._sent % 20 == 0:
            await self._status()

    async def restore(self) -> None:
        was = self.before
        self._send("colorwc", color=was.get("color") or {"r": 255, "g": 255, "b": 255},
                   colorTemInKelvin=was.get("colorTemInKelvin", 0))
        self._send("brightness", value=was.get("brightness", 100))
        if not was.get("onOff", 1):
            self._send("turn", value=0)
        await self._status()

    async def close(self) -> None:
        self._udp.close()
