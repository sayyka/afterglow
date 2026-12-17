"""AiDot: the app behind Linkind, OREiN, Winees and others.

Signing in once fetches each bulb's own key. After that Afterglow talks straight to the
bulb over Wi-Fi, and the account password is never kept. The protocol and app number
come from AiDot's own library, python-aidot (MIT, Aidot Development Team).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import struct
import time
import uuid
from datetime import datetime

import aiohttp
from cryptography.hazmat.primitives import padding, serialization
from cryptography.hazmat.primitives.asymmetric import padding as rsa_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from .aidot_countries import COUNTRIES
from .base import TARGET, Found, Light, LightError, NeedsPairing, Udp, log, rgb

LOGIN = "Sign in to AiDot once to connect this light."
CLOUD = "https://prod-{region}-api.arnoo.com/v35"
APP = "1383974540041977857"
CLOUD_KEY = b"""-----BEGIN PUBLIC KEY-----
MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCtQAnPCi8ksPnS1Du6z96PsKfN
p2Gp/f/bHwlrAdplbX3p7/TnGpnbJGkLq8uRxf6cw+vOthTsZjkPCF7CatRvRnTj
c9fcy7yE0oXa5TloYyXD6GkxgftBbN/movkJJGQCc7gFavuYoAdTRBOyQoXBtm0m
kXMSjXOldI/290b9BQIDAQAB
-----END PUBLIC KEY-----"""
WRONG_PASSWORD = 560080
SEARCH_PORT, PORT = 6666, 10000
SEARCH_KEY = b"T54uednca587".ljust(32, b"\0")  # the same for every AiDot device
MAGIC = 0x1EED
FIRST_GENERATION = "lk.WIFI-RGBWLight-D0006"
PING, SILENT = 4, 13  # seconds between pings, and without a word before we call it gone


def seal(message: dict, key: bytes) -> bytes:
    pad = padding.PKCS7(128).padder()
    body = pad.update(json.dumps(message).encode()) + pad.finalize()
    lock = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return lock.update(body) + lock.finalize()


def unseal(data: bytes, key: bytes) -> dict:
    lock = Cipher(algorithms.AES(key), modes.ECB()).decryptor()
    pad = padding.PKCS7(128).unpadder()
    return json.loads(pad.update(lock.update(data) + lock.finalize()) + pad.finalize())


# The account ---------------------------------------------------------------


async def sign_in(email: str, password: str, country: str = "US") -> dict:
    """Fetch the keys of every color bulb on the account. This is all we ever save."""
    name, region = COUNTRIES.get(country, COUNTRIES["US"])
    base, headers = CLOUD.format(region=region), {"Appid": APP, "Terminal": "app"}
    lock = serialization.load_pem_public_key(CLOUD_KEY)

    async def call(method: str, path: str, body=None):
        async with web.request(method, base + path, json=body, headers=headers) as reply:
            answer = await reply.json(content_type=None)
            if reply.status < 400:
                return answer
        code = answer.get("code") if isinstance(answer, dict) else None
        log.info("AiDot said no to %s: %s %s", path.partition("?")[0], reply.status, code)
        if code == WRONG_PASSWORD:
            raise LightError("AiDot didn't accept that email and password. Check the country matches your account too.")
        raise LightError(f"AiDot's sign-in didn't work ({code or reply.status}). Try again in a minute.")

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as web:
            me = await call("POST", "/users/loginWithFreeVerification", {
                "countryKey": f"region:{name}",
                "username": email,
                "password": base64.b64encode(lock.encrypt(password.encode(), rsa_padding.PKCS1v15())).decode(),
                "terminalId": hashlib.md5(f"afterglow{uuid.getnode():x}".encode()).hexdigest(),
                "webVersion": "0.5.0",
                "area": "Asia/Shanghai",
                "UTC": "UTC+8",
            })
            headers["Token"] = me["accessToken"]
            devices = []
            for house in await call("GET", "/houses") or []:
                if house.get("isOwner") is not False:  # shared homes don't hand out keys
                    devices += await call("GET", f"/devices?houseId={house['id']}") or []
            kinds = ",".join(sorted({d["productId"] for d in devices if d.get("productId")}))
            products = await call("GET", f"/products/{kinds}") if kinds else []
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as error:
        raise LightError("Can't reach AiDot. Check this Mac's internet connection.") from error
    except (KeyError, TypeError) as error:
        raise LightError("AiDot answered in a way Afterglow doesn't understand.") from error

    colourful = {
        p["id"] for p in products or []
        if any(m.get("identity") == "control.light.rgbw" for m in p.get("serviceModules") or [])
    }
    return {"user": str(me["id"]), "lights": [
        {
            "id": d["id"],
            "name": d.get("name") or "AiDot light",
            "key": d["aesKey"][0],
            "password": d.get("password"),
            "old": d.get("modelId") == FIRST_GENERATION,
            "named": d.get("simpleVersion") is not None,
            "host": (d.get("properties") or {}).get("ipAddress") or "",
        }
        for d in devices
        if d.get("type") == "light" and d.get("productId") in colourful and (d.get("aesKey") or [None])[0]
    ]}


# Finding bulbs -------------------------------------------------------------


async def _search(user: str, host: str | None = None, seconds: float = 3) -> dict[str, tuple[str, str]]:
    """Ask the network, or one address, which AiDot devices are there: {id: (address, model)}."""
    udp = await Udp.open()
    here: dict[str, tuple[str, str]] = {}
    try:
        for _ in range(2):  # single packets get lost
            now = int(time.time() * 1000)
            udp.send(seal({
                "protocolVer": "2.0.0", "service": "device", "method": "devDiscoveryReq",
                "seq": str(now + 1)[-9:], "srcAddr": f"0.{user}", "tst": now,
                "payload": {"extends": {}, "localCtrFlag": 1, "timestamp": str(now)},
            }, SEARCH_KEY), host or TARGET or "255.255.255.255", SEARCH_PORT)
            async for data, addr in udp.replies(seconds / 2):
                try:
                    about = unseal(data, SEARCH_KEY).get("payload") or {}
                except ValueError:
                    continue
                if about.get("devId"):
                    here[about["devId"]] = (addr[0], about.get("productModel") or "")
                    if host:
                        return here
    finally:
        udp.close()
    return here


async def _answers(host: str) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, PORT), 1)
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    return True


async def find(secrets) -> list[Found]:
    saved = secrets("aidot") or {"user": "0", "lights": []}
    here = await _search(saved["user"])
    mine = {x["id"]: x for x in saved["lights"]}
    for id, x in mine.items():  # some routers drop searches, so try the address AiDot knows
        if id not in here and x["host"] and await _answers(x["host"]):
            here[id] = (x["host"], "")
    found = [Found("aidot", here[id][0], id, x["name"]) for id, x in mine.items() if id in here]
    found += [  # bulbs we hold no key for yet
        Found("aidot", host, id, f"AiDot light at {host}", locked=True)
        for id, (host, model) in here.items() if id not in mine and "light" in model.lower()
    ]
    return found


# One bulb ------------------------------------------------------------------


class AidotLight(Light):
    brand = "aidot"
    tick = 0.2

    @classmethod
    async def connect(cls, lamp: dict, secrets) -> AidotLight:
        saved, host, id = secrets("aidot"), lamp["host"], lamp["id"]
        if not id:
            here = await _search(saved["user"] if saved else "0", host, 2)
            if not here:
                raise LightError(f"No AiDot light answered at {host}.")
            id = next(iter(here))
        mine = next((x for x in saved["lights"] if x["id"] == id), None) if saved else None
        if not mine:
            raise NeedsPairing(LOGIN, "login")
        light = cls(host, id, mine["name"])
        light._mine, light._user = mine, saved["user"]
        light._key = mine["key"].encode().ljust(16, b"\0")
        light._looks, light._asc, light._count = {}, 1, 0
        light._seen, light._tasks, light._writer = asyncio.Event(), [], None
        try:
            await asyncio.wait_for(light._open(), 6)
        except BaseException as error:
            await light.close()
            if isinstance(error, (asyncio.TimeoutError, OSError, ValueError)):
                raise LightError(f"{mine['name']} didn't answer at {host}.") from error
            raise
        light.before = dict(light._looks)
        return light

    async def _open(self) -> None:
        self._reader, self._writer = await asyncio.open_connection(self.host, PORT)
        await self._send({
            "service": "device", "method": "loginReq", "seq": str(int(time.time() * 1000))[-9:],
            "srcAddr": self._user, "deviceId": self.id,
            "payload": {
                "userId": self._user, "password": self._mine["password"],
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f"), "ascNumber": 1,
            },
        })
        try:
            hello = await self._read()
        except (asyncio.IncompleteReadError, ConnectionError, ValueError) as error:
            raise NeedsPairing("This light has a new key. Sign in to AiDot again.", "login") from error
        if (hello.get("ack") or {}).get("code") != 200:
            raise NeedsPairing("This light has a new key. Sign in to AiDot again.", "login")
        self._asc = ((hello.get("payload") or {}).get("ascNumber") or 0) + 1
        self._heard = time.monotonic()
        self._tasks = [asyncio.create_task(self._listen()), asyncio.create_task(self._keep_alive())]
        await self._ask_looks()
        try:
            await asyncio.wait_for(self._seen.wait(), 3)
        except asyncio.TimeoutError:
            log.info("%s didn't say how it looks now", self.name)

    # Packets: marker, kind (1 message, 2 ping), length, then the sealed message.

    async def _send(self, message: dict, kind: int = 1) -> None:
        body = seal(message, self._key)
        self._writer.write(struct.pack(">HHI", MAGIC, kind, len(body)) + body)
        await self._writer.drain()

    async def _read(self) -> dict:
        magic, _, size = struct.unpack(">HHI", await self._reader.readexactly(8))
        if magic != MAGIC or size > 1 << 20:
            raise ValueError("That isn't an AiDot light.")
        return unseal(await self._reader.readexactly(size), self._key)

    async def _listen(self) -> None:
        while True:
            message = await self._read()
            self._heard = time.monotonic()
            payload = message.get("payload") or {}
            self._asc = payload.get("ascNumber") or self._asc
            if isinstance(looks := payload.get("attr"), dict):
                self._looks.update(looks)
                if "OnOff" in looks:
                    self._seen.set()

    async def _keep_alive(self) -> None:
        while True:
            await asyncio.sleep(PING)
            if self._mine["old"]:  # the first bulbs don't know about pings
                await self._ask_looks()
            else:
                await self._send({"service": "test", "method": "pingreq", "seq": "123456",
                                  "srcAddr": "123456", "payload": {}}, kind=2)

    async def _act(self, method: str, attr) -> None:
        self._count += 1
        payload = {"devId": "", "parentId": "", "userId": "", "password": ""}
        if self._mine["named"]:
            payload = {"devId": self.id, "parentId": self.id,
                       "userId": self._user, "password": self._mine["password"]}
        await self._send({
            "method": method, "service": "device",
            "clientId": f"ha-{self._user}" if self._mine["named"] else "",
            "srcAddr": f"0.{self._user}", "seq": f"ha93{self._count % 100000:05}",
            "payload": {**payload, "attr": attr, "channel": "tcp", "ascNumber": self._asc},
            "tst": int(time.time() * 1000), "deviceId": self.id,
        })

    async def _ask_looks(self) -> None:
        await self._act("getDevAttrReq", ["OnOff", "Dimming", "RGBW", "CCT"] if self._mine["old"] else [])

    async def _set(self, **attr) -> None:
        # A bulb that loses power leaves the connection looking healthy, so go by its silence.
        if any(t.done() for t in self._tasks) or time.monotonic() - self._heard > SILENT:
            raise LightError(f"{self.name} stopped answering.")
        await self._act("setDevAttrReq", attr)

    async def show(self, hue, sat, bright, fade_ms) -> None:
        r, g, b = rgb(hue, sat)
        colour = int.from_bytes(bytes((r, g, b, 0)), "big", signed=True)
        await self._set(OnOff=1, RGBW=colour, Dimming=max(1, bright))

    async def restore(self) -> None:
        was = self.before
        if not was:
            return
        look = {"OnOff": 1, "Dimming": was.get("Dimming") or 100}
        if was.get("RGBW"):
            look["RGBW"] = was["RGBW"]
        elif was.get("CCT"):
            look["CCT"] = was["CCT"]
        await self._set(**look)
        if not was.get("OnOff", 1):
            await self._set(OnOff=0)

    async def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self._writer:
            self._writer.close()
