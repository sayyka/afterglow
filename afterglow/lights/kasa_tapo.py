"""TP-Link Kasa and Tapo."""

from __future__ import annotations

from kasa import AuthenticationError, Credentials, Device, Discover, Module

from .base import TARGET, Found, Light, LightError, NeedsPairing, log

LOGIN = "This light needs your TP-Link login."


def _credentials(secrets) -> Credentials | None:
    saved = secrets("kasa")
    return Credentials(saved["username"], saved["password"]) if saved else None


def _has_colour(device: Device) -> bool:
    light = device.modules.get(Module.Light)
    return bool(light and light.has_feature("hsv"))


async def find(secrets) -> list[Found]:
    found = []
    devices = await Discover.discover(
        target=TARGET or "255.255.255.255", credentials=_credentials(secrets), discovery_timeout=4
    )
    for host, device in devices.items():
        try:
            await device.update()
            if _has_colour(device):
                found.append(Found("kasa", host, device.device_id, device.alias or host))
        except AuthenticationError:
            found.append(Found("kasa", host, "", f"TP-Link light at {host}", locked=True))
        except Exception:  # one misbehaving device shouldn't hide the others
            log.warning("Skipped device at %s", host, exc_info=True)
        finally:
            await device.disconnect()
    return found


class KasaLight(Light):
    brand = "kasa"

    def __init__(self, device: Device) -> None:
        super().__init__(device.host, device.device_id, device.alias or device.host)
        self._device = device
        self._light = device.modules[Module.Light]
        self.before = self._light.state

    @classmethod
    async def connect(cls, lamp: dict, secrets) -> KasaLight:
        device = None
        try:
            device = await Discover.discover_single(
                lamp["host"], credentials=_credentials(secrets), discovery_timeout=4, timeout=4
            )
            if device is None:
                raise LightError(f"No light answered at {lamp['host']}.")
            await device.update()
            if not _has_colour(device):
                raise LightError(f"{device.alias or lamp['host']} can't change color.")
            return cls(device)
        except BaseException as error:
            if device is not None:
                await device.disconnect()
            if isinstance(error, AuthenticationError):
                raise NeedsPairing(LOGIN, "login") from error
            raise

    async def show(self, hue, sat, bright, fade_ms) -> None:
        try:
            await self._light.set_hsv(hue, sat, bright, transition=fade_ms)
        except AuthenticationError as error:
            raise NeedsPairing(LOGIN, "login") from error

    async def restore(self) -> None:
        was = self.before
        if not was.light_on:
            await self._device.turn_off()
        elif was.color_temp:
            await self._light.set_color_temp(was.color_temp, brightness=was.brightness)
        elif was.hue is not None:
            await self._light.set_hsv(was.hue, was.saturation, was.brightness)

    async def close(self) -> None:
        await self._device.disconnect()
