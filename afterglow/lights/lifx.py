"""LIFX. Its LAN protocol is open and needs no setup."""

from __future__ import annotations

import struct

from .base import TARGET, Found, Light, LightError, Udp

PORT = 56700
SOURCE = 0x41474C57
GET_SERVICE, STATE_SERVICE, GET_VERSION, STATE_VERSION = 2, 3, 32, 33
LIGHT_GET, SET_COLOR, LIGHT_STATE, SET_POWER = 101, 102, 107, 117
# White-only and switch products, from LIFX's public product list.
NO_COLOUR = {10, 11, 18, 19, 39, 50, 51, 60, 61, 66, 70, 71, 80, 81, 82, 85, 87, 88, 89, 96, 100,
             101, 113, 114, 115, 116, 125, 126, 127, 128}


def packet(kind: int, payload: bytes = b"", target: bytes = bytes(8), reply: bool = False) -> bytes:
    everyone = target == bytes(8)
    frame = struct.pack("<HHI", 36 + len(payload), 1024 | 1 << 12 | everyone << 13, SOURCE)
    return frame + struct.pack("<8s6xBBQH2x", target, int(reply), 0, 0, kind) + payload


def read(data: bytes, kind: int) -> tuple[bytes, bytes] | None:
    if len(data) < 36 or struct.unpack_from("<H", data, 32)[0] != kind:
        return None
    return data[8:16], data[36:]


def parse_state(data: bytes):
    if not (got := read(data, LIGHT_STATE)):
        return None
    hue, sat, bright, kelvin, power, label = struct.unpack_from("<HHHH2xH32s", got[1])
    name = label.split(b"\0")[0].decode(errors="replace")
    return got[0], (hue, sat, bright, kelvin), power, name


async def find(secrets) -> list[Found]:
    udp = await Udp.open()
    found: dict[bytes, Found] = {}
    try:
        hosts = {}
        for _ in range(2):
            udp.send(packet(GET_SERVICE), TARGET or "255.255.255.255", PORT)
            async for data, addr in udp.replies(1.2):
                if got := read(data, STATE_SERVICE):
                    hosts[got[0]] = addr[0]
        for target, host in hosts.items():
            try:
                product = await udp.ask(
                    packet(GET_VERSION, target=target, reply=True), host, PORT,
                    lambda d: (g := read(d, STATE_VERSION)) and struct.unpack_from("<II", g[1])[1],
                )
                if product in NO_COLOUR:
                    continue
                state = await udp.ask(packet(LIGHT_GET, target=target, reply=True), host, PORT, parse_state)
                found[target] = Found("lifx", host, target.hex(), state[3] or "LIFX light")
            except LightError:
                continue
    finally:
        udp.close()
    return list(found.values())


class LifxLight(Light):
    brand = "lifx"
    tick = 0.1

    @classmethod
    async def connect(cls, lamp: dict, secrets) -> LifxLight:
        udp = await Udp.open()
        try:
            state = await udp.ask(
                packet(LIGHT_GET, target=bytes.fromhex(lamp["id"]) if lamp["id"] else bytes(8)),
                lamp["host"], PORT, parse_state,
            )
        except BaseException:
            udp.close()
            raise
        light = cls(lamp["host"], state[0].hex(), state[3] or lamp["name"])
        light._udp, light._target, light._sent = udp, state[0], 0
        light.before = state[1:3]
        if not state[2]:
            light._power(True)
        return light

    def _power(self, on: bool) -> None:
        self._udp.send(packet(SET_POWER, struct.pack("<HI", 65535 * on, 200), self._target), self.host, PORT)

    def _colour(self, hsbk, fade_ms: int) -> bytes:
        return packet(SET_COLOR, struct.pack("<xHHHHI", *hsbk, fade_ms), self._target)

    async def show(self, hue, sat, bright, fade_ms) -> None:
        self._udp.drain()
        self._udp.send(
            self._colour((hue * 65535 // 360, sat * 65535 // 100, bright * 65535 // 100, 3500), fade_ms),
            self.host, PORT,
        )
        self._sent += 1
        if self._sent % 25 == 0:  # packets can vanish silently, so check it's still there
            await self._udp.ask(packet(LIGHT_GET, target=self._target), self.host, PORT, parse_state, 2)

    async def restore(self) -> None:
        colour, power = self.before
        self._udp.send(self._colour(colour, 300), self.host, PORT)
        if not power:
            self._power(False)
        await self._udp.ask(packet(LIGHT_GET, target=self._target), self.host, PORT, parse_state)

    async def close(self) -> None:
        self._udp.close()
