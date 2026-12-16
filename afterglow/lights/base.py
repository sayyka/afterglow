"""What every brand of light has in common."""

from __future__ import annotations

import asyncio
import colorsys
import json
import logging
import os
import socket
from dataclasses import asdict, dataclass

log = logging.getLogger("afterglow")

# Tests point this at pretend lights on this computer.
TARGET = os.environ.get("AFTERGLOW_DISCOVERY_TARGET")


class LightError(Exception):
    """A problem worth showing to the person, in plain words."""


class NeedsPairing(LightError):
    """The light wants a button press or a login before it will listen."""

    def __init__(self, message: str, how: str) -> None:  # how: button | login | token
        super().__init__(message)
        self.how = how


@dataclass
class Found:
    """A light on the network. `secret` names the saved key it needs, if any."""

    brand: str
    host: str
    id: str
    name: str
    locked: bool = False

    def dict(self) -> dict:
        return asdict(self)


class Light:
    brand = ""
    tick = 0.15  # seconds between colours this brand keeps up with

    def __init__(self, host: str, id: str, name: str) -> None:
        self.host, self.id, self.name = host, id, name
        self.before = None  # how the light looked when we arrived

    async def show(self, hue: int, sat: int, bright: int, fade_ms: int) -> None:
        raise NotImplementedError

    async def restore(self) -> None:
        raise NotImplementedError

    async def close(self) -> None:
        pass


def rgb(hue: int, sat: int, value: float = 1.0) -> tuple[int, int, int]:
    return tuple(round(c * 255) for c in colorsys.hsv_to_rgb(hue % 360 / 360, sat / 100, value))


class Udp:
    """A socket for the brands that talk in single packets."""

    def __init__(self, transport, inbox: asyncio.Queue) -> None:
        self._transport, self._inbox = transport, inbox

    @classmethod
    async def open(cls, port: int = 0) -> Udp:
        inbox: asyncio.Queue = asyncio.Queue()

        class Protocol(asyncio.DatagramProtocol):
            def datagram_received(self, data, addr):
                inbox.put_nowait((data, addr))

            def error_received(self, exc):
                log.debug("UDP: %s", exc)

        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        if port and hasattr(socket, "SO_REUSEPORT"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        sock.setblocking(False)
        sock.bind(("", port))
        loop = asyncio.get_running_loop()
        transport, _ = await loop.create_datagram_endpoint(Protocol, sock=sock)
        return cls(transport, inbox)

    def send(self, data: bytes, host: str, port: int) -> None:
        self._transport.sendto(data, (host, port))

    async def replies(self, seconds: float):
        """Everything that arrives in the next few seconds."""
        loop = asyncio.get_running_loop()
        end = loop.time() + seconds
        while (left := end - loop.time()) > 0:
            try:
                yield await asyncio.wait_for(self._inbox.get(), left)
            except asyncio.TimeoutError:
                return

    async def ask(self, data: bytes, host: str, port: int, want, tries: int = 3):
        """Send until a reply passes `want`, which returns the answer or None."""
        for _ in range(tries):
            self.send(data, host, port)
            async for reply, addr in self.replies(1.2):
                if addr[0] == host and (answer := want(reply)) is not None:
                    return answer
        raise LightError(f"No answer from {host}.")

    def drain(self) -> None:
        while not self._inbox.empty():
            self._inbox.get_nowait()

    def close(self) -> None:
        self._transport.close()


def as_json(data: bytes) -> dict | None:
    try:
        value = json.loads(data)
        return value if isinstance(value, dict) else None
    except ValueError:
        return None


async def browse(kind: str, seconds: float = 3) -> list[tuple[str, int, str, dict]]:
    """Bonjour search. Returns (address, port, name, properties) for each answer."""
    if TARGET:
        return []
    from zeroconf import ServiceStateChange
    from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo, AsyncZeroconf

    names: set[str] = set()

    def seen(zeroconf, service_type, name, state_change):
        if state_change is ServiceStateChange.Added:
            names.add(name)

    zc = AsyncZeroconf()
    out = []
    try:
        browser = AsyncServiceBrowser(zc.zeroconf, kind, handlers=[seen])
        await asyncio.sleep(seconds)
        await browser.async_cancel()
        for name in names:
            info = AsyncServiceInfo(kind, name)
            if await info.async_request(zc.zeroconf, 1500) and info.parsed_addresses():
                v4 = [a for a in info.parsed_addresses() if ":" not in a]
                props = {
                    k.decode(): (v or b"").decode(errors="replace")
                    for k, v in info.properties.items()
                }
                if v4:
                    out.append((v4[0], info.port, name.removesuffix("." + kind), props))
    finally:
        await zc.async_close()
    return out


class Web:
    """A kept-open connection for the brands that speak HTTP."""

    def __init__(self) -> None:
        self._session = None

    async def call(self, method: str, url: str, body=None, headers=None, timeout: float = 4):
        import aiohttp

        if self._session is None:
            self._session = aiohttp.ClientSession()
        # ssl=False: bridges on the home network use certificates they signed themselves.
        try:
            async with self._session.request(
                method, url, json=body, headers=headers, ssl=False,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as reply:
                text = await reply.text()
                status = reply.status
        except aiohttp.ClientError as error:
            raise OSError(str(error)) from error
        try:
            return status, (json.loads(text) if text.strip() else None)
        except ValueError:
            if status >= 400:
                return status, None
            raise OSError("That address answered, but not like a light.") from None

    async def close(self) -> None:
        if self._session:
            await self._session.close()
