"""Yeelight. Needs "LAN Control" on for the light in the Yeelight app."""

from __future__ import annotations

import asyncio
import json
import re

from .base import TARGET, Found, Light, LightError, Udp, rgb

GROUP, SEARCH_PORT, PORT = "239.255.255.250", 1982, 55443
SEARCH = b'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1982\r\nMAN: "ssdp:discover"\r\nST: wifi_bulb\r\n\r\n'


async def find(secrets) -> list[Found]:
    udp = await Udp.open()
    found = {}
    try:
        for _ in range(2):
            udp.send(SEARCH, TARGET or GROUP, SEARCH_PORT)
            async for data, addr in udp.replies(1.2):
                head = dict(re.findall(r"^([\w-]+):[ ]*(.*?)\r?$", data.decode(errors="replace"), re.M))
                head = {k.lower(): v for k, v in head.items()}
                if "set_hsv" in head.get("support", "") and "id" in head:
                    found[head["id"]] = Found(
                        "yeelight", addr[0], head["id"], head.get("name") or f"Yeelight {head.get('model', '')}".strip()
                    )
    finally:
        udp.close()
    return list(found.values())


class YeelightLight(Light):
    """Yeelight allows about one command a second, except in "music mode",
    where the bulb calls us back on a connection that has no limit."""

    brand = "yeelight"

    @classmethod
    async def connect(cls, lamp: dict, secrets) -> YeelightLight:
        light = cls(lamp["host"], lamp["id"], lamp["name"])
        light._music, light._server = None, None
        try:
            light._reader, light._writer = await asyncio.wait_for(
                asyncio.open_connection(lamp["host"], PORT), 4
            )
        except (OSError, asyncio.TimeoutError) as error:
            raise LightError(f"No answer from {lamp['host']}.") from error
        try:
            keys = ["power", "bright", "color_mode", "ct", "rgb", "hue", "sat"]
            light.before = dict(zip(keys, await light._ask("get_prop", *keys)))
            await light._start_music()
        except BaseException:
            await light.close()
            raise
        return light

    async def _ask(self, method: str, *params) -> list:
        self._writer.write(json.dumps({"id": 1, "method": method, "params": params}).encode() + b"\r\n")
        while True:
            line = await asyncio.wait_for(self._reader.readline(), 4)
            if not line:
                raise LightError("The Yeelight closed the connection.")
            answer = json.loads(line)
            if answer.get("id") == 1:
                if "error" in answer:
                    raise LightError(f"The Yeelight said: {answer['error'].get('message')}")
                return answer["result"]

    async def _start_music(self) -> None:
        arrived = asyncio.get_running_loop().create_future()

        def accept(reader, writer):
            if arrived.done():
                writer.close()
            else:
                arrived.set_result(writer)

        self._server = await asyncio.start_server(accept, "0.0.0.0", 0)
        mine = self._writer.get_extra_info("sockname")[0]
        await self._ask("set_music", 1, mine, self._server.sockets[0].getsockname()[1])
        try:
            self._music = await asyncio.wait_for(arrived, 5)
        except asyncio.TimeoutError as error:
            raise LightError(
                "The Yeelight couldn't connect back to this Mac. If the Mac's firewall is on, "
                "allow incoming connections for Afterglow."
            ) from error

    async def _tell(self, method: str, *params) -> None:
        if self._music.is_closing():
            raise LightError("The Yeelight disconnected.")
        self._music.write(json.dumps({"id": 2, "method": method, "params": params}).encode() + b"\r\n")
        await self._music.drain()

    async def show(self, hue, sat, bright, fade_ms) -> None:
        # A one-step "flow" fades colour and brightness together and turns the light on.
        r, g, b = rgb(hue, sat)
        step = f"{max(50, fade_ms)},1,{r << 16 | g << 8 | b},{bright}"
        await self._tell("set_scene", "cf", 1, 1, step)

    async def restore(self) -> None:
        was = self.before
        bright = int(was["bright"] or 100)
        if was["color_mode"] == "2":
            await self._tell("set_scene", "ct", int(was["ct"] or 4000), bright)
        elif was["color_mode"] == "3":
            await self._tell("set_scene", "hsv", int(was["hue"] or 0), int(was["sat"] or 0), bright)
        else:
            await self._tell("set_scene", "color", int(was["rgb"] or 0xFFFFFF), bright)
        if was["power"] == "off":
            await self._tell("set_power", "off", "smooth", 300)

    async def close(self) -> None:
        for writer in (self._music, self._writer):
            if writer:
                writer.close()
        if self._server:
            self._server.close()
