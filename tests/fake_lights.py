"""Pretend lights for every brand, speaking each real protocol on 127.0.0.1."""

import asyncio
import colorsys
import json
import struct

from aiohttp import web

HOST = "127.0.0.1"


class UdpServer:
    port = 0

    async def start(self):
        owner = self

        class Protocol(asyncio.DatagramProtocol):
            def connection_made(self, transport):
                owner.transport = transport

            def datagram_received(self, data, addr):
                owner.got(data, addr)

        self.history = []
        loop = asyncio.get_running_loop()
        self.transport, _ = await loop.create_datagram_endpoint(Protocol, local_addr=(HOST, self.port))

    async def stop(self):
        self.transport.close()


class Lifx(UdpServer):
    port, id = 56700, "d073d5aabbcc0000"

    def __init__(self):
        self.colour, self.power = (100, 0, 30000, 2700), 65535
        self.product = 27

    def got(self, data, addr):
        size, flags, source, target = struct.unpack_from("<HHI8s", data)
        assert size == len(data) and flags & 0xFFF == 1024 and flags & 1 << 12
        kind = struct.unpack_from("<H", data, 32)[0]
        body = data[36:]
        if kind == 2:
            self.reply(addr, source, 3, struct.pack("<BI", 1, 56700))
        elif kind == 32:
            self.reply(addr, source, 33, struct.pack("<III", 1, self.product, 0))
        elif kind == 101:
            self.reply(addr, source, 107, struct.pack("<HHHH2xH32s8x", *self.colour, self.power, b"Desk"))
        elif kind == 102:
            *self.colour, fade = struct.unpack_from("<xHHHHI", body)
            self.history.append(self.look())
        elif kind == 117:
            self.power = struct.unpack_from("<H", body)[0]

    def reply(self, addr, source, kind, body):
        head = struct.pack("<HHI8s6xBBQH2x", 36 + len(body), 1024 | 1 << 12, source,
                           bytes.fromhex(self.id), 0, 0, 0, kind)
        self.transport.sendto(head + body, addr)

    def look(self):
        return self.colour[0] * 360 / 65535, self.colour[1] * 100 / 65535, self.colour[2] * 100 / 65535

    def original(self):
        return tuple(self.colour) == (100, 0, 30000, 2700) and self.power == 65535


class Wiz(UdpServer):
    port, id = 38899, "a8bb50112233"

    def __init__(self):
        self.pilot = {"mac": self.id, "state": True, "sceneId": 0, "temp": 2700, "dimming": 50}
        self.signed = False

    def got(self, data, addr):
        ask = json.loads(data)
        reply = {"method": ask["method"], "env": "pro"}
        if ask["method"] == "getPilot":
            reply["result"] = self.pilot
        elif ask["method"] == "getSystemConfig":
            reply["result"] = {"mac": self.id, "moduleName": "ESP01_SHRGB1C_31"}
        elif self.signed:
            reply["error"] = {"code": -32600, "message": "Invalid Request"}
        else:
            p = ask["params"]
            if "r" in p:
                self.pilot.pop("temp", None)
            if "temp" in p:
                [self.pilot.pop(k, None) for k in "rgb"]
            self.pilot.update(p)
            if "r" in p:
                h, s, _ = colorsys.rgb_to_hsv(p["r"] / 255, p["g"] / 255, p["b"] / 255)
                self.history.append((h * 360, s * 100, p["dimming"]))
            reply["result"] = {"success": True}
        self.transport.sendto(json.dumps(reply).encode(), addr)

    def original(self):
        return self.pilot.get("temp") == 2700 and self.pilot["dimming"] == 50 and self.pilot["state"]


class Govee(UdpServer):
    port, id = 4001, "AA:BB:CC:DD:EE:FF:00:11"

    def __init__(self):
        self.state = {"onOff": 0, "brightness": 70, "color": {"r": 0, "g": 0, "b": 0}, "colorTemInKelvin": 4000}

    async def start(self):
        await super().start()
        owner = self

        class Commands(asyncio.DatagramProtocol):
            def datagram_received(self, data, addr):
                owner.command(json.loads(data)["msg"])

        self.commands, _ = await asyncio.get_running_loop().create_datagram_endpoint(
            Commands, local_addr=(HOST, 4003))

    async def stop(self):
        self.commands.close()
        await super().stop()

    def got(self, data, addr):
        assert json.loads(data)["msg"]["cmd"] == "scan"
        self.send("scan", {"ip": HOST, "device": self.id, "sku": "H6159"})

    def send(self, cmd, data):  # real ones always answer to port 4002
        self.transport.sendto(json.dumps({"msg": {"cmd": cmd, "data": data}}).encode(), (HOST, 4002))

    def command(self, msg):
        cmd, data = msg["cmd"], msg["data"]
        if cmd == "devStatus":
            self.send("devStatus", self.state)
        elif cmd == "turn":
            self.state["onOff"] = data["value"]
        elif cmd == "brightness":
            self.state["brightness"] = data["value"]
        elif cmd == "colorwc":
            self.state.update(data)
            c = data["color"]
            h, s, _ = colorsys.rgb_to_hsv(c["r"] / 255, c["g"] / 255, c["b"] / 255)
            self.history.append((h * 360, s * 100, None))

    def original(self):
        return self.state == {"onOff": 0, "brightness": 70, "color": {"r": 0, "g": 0, "b": 0},
                              "colorTemInKelvin": 4000}


class Yeelight(UdpServer):
    port, id = 1982, "0x0000000000abcdef"

    def __init__(self):
        self.props = {"power": "on", "bright": "60", "color_mode": "2", "ct": "3500", "rgb": "0", "hue": "0", "sat": "0"}
        self.limited = 0

    async def start(self):
        await super().start()
        self.server = await asyncio.start_server(self.client, HOST, 55443)

    async def stop(self):
        self.server.close()
        await super().stop()

    def got(self, data, addr):
        assert data.startswith(b"M-SEARCH") and b"ST: wifi_bulb" in data
        self.transport.sendto((
            "HTTP/1.1 200 OK\r\nCache-Control: max-age=3600\r\nLocation: yeelight://127.0.0.1:55443\r\n"
            f"id: {self.id}\r\nmodel: color\r\nsupport: get_prop set_hsv set_scene set_music\r\nname: \r\n"
        ).encode(), addr)

    async def client(self, reader, writer):
        while line := await reader.readline():
            ask = json.loads(line)
            if ask["method"] == "get_prop":
                result = [self.props[k] for k in ask["params"]]
            elif ask["method"] == "set_music":
                _, host, port = ask["params"]
                asyncio.ensure_future(self.music(host, port))
                result = ["ok"]
            else:
                self.limited += 1
                result = ["ok"]
            writer.write(json.dumps({"id": ask["id"], "result": result}).encode() + b"\r\n")
        writer.close()

    async def music(self, host, port):
        reader, writer = await asyncio.open_connection(host, port)
        while line := await reader.readline():
            ask = json.loads(line)
            p = ask["params"]
            if ask["method"] == "set_scene" and p[0] == "cf":
                ms, mode, value, bright = map(int, p[3].split(","))
                assert ms >= 50 and mode == 1
                h, s, _ = colorsys.rgb_to_hsv((value >> 16) / 255, (value >> 8 & 255) / 255, (value & 255) / 255)
                self.history.append((h * 360, s * 100, bright))
                self.props["color_mode"] = "1"
            elif ask["method"] == "set_scene" and p[0] == "ct":
                self.props.update(color_mode="2", ct=str(p[1]), bright=str(p[2]))
        writer.close()

    def original(self):
        return self.props["color_mode"] == "2" and self.props["ct"] == "3500" and self.props["bright"] == "60"


class HttpServer:
    port = 0

    async def start(self):
        self.history = []
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", self.handle)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        await web.TCPSite(self.runner, HOST, self.port).start()

    async def stop(self):
        await self.runner.cleanup()

    async def handle(self, request):
        body = await request.json() if request.can_read_body else None
        return self.answer(request, request.method, request.path.strip("/").split("/"), body)


class Hue(HttpServer):
    port, id = 8091, "001788fffe112233"

    def __init__(self):
        self.pressed = False
        self.state = {"on": True, "bri": 120, "hue": 8000, "sat": 140, "ct": 366, "xy": [0.4, 0.4],
                      "colormode": "ct", "reachable": True}

    def answer(self, request, method, path, body):
        ok = lambda x: web.json_response(x)  # noqa: E731
        if method == "POST" and path == ["api"]:
            if not self.pressed:
                return ok([{"error": {"type": 101, "address": "", "description": "link button not pressed"}}])
            return ok([{"success": {"username": "key123"}}])
        if path == ["api", "config"]:
            return ok({"name": "Hue Bridge", "bridgeid": self.id.upper()})
        if path[1] != "key123":
            return ok([{"error": {"type": 1, "address": "/", "description": "unauthorized user"}}])
        if path[2:] == ["lights"]:
            return ok({"3": {"name": "Shelf", "state": self.state}, "4": {"name": "White", "state": {"on": True, "bri": 1}}})
        if path[2:] == ["lights", "3"]:
            return ok({"name": "Shelf", "state": self.state})
        if path[2:] == ["lights", "3", "state"]:
            self.state.update(body)
            self.state["colormode"] = "ct" if "ct" in body else "hs" if "hue" in body else self.state["colormode"]
            if "hue" in body:
                self.history.append((body["hue"] * 360 / 65535, body["sat"] * 100 / 254, body["bri"] * 100 / 254))
            return ok([{"success": {}}])
        return web.Response(status=404)

    def original(self):
        return self.state["colormode"] == "ct" and self.state["ct"] == 366 and self.state["bri"] == 120


class Nanoleaf(HttpServer):
    port, id = 16021, "nano1"

    def __init__(self):
        self.held = False
        self.effect = "Aurora"
        self.state = {"on": {"value": True}, "brightness": {"value": 33}, "hue": {"value": 0}, "sat": {"value": 0},
                      "ct": {"value": 4000}, "colorMode": "effect"}

    def answer(self, request, method, path, body):
        assert path[:2] == ["api", "v1"]
        if path[2] == "new":
            return web.json_response({"auth_token": "tok"}) if self.held else web.Response(status=403)
        if path[2] != "tok":
            return web.Response(status=401)
        if method == "GET":
            return web.json_response({"name": "Shapes", "state": self.state, "effects": {"select": self.effect}})
        if path[3] == "effects":
            self.effect = body["select"]
        else:
            self.state.update(body)
            if "hue" in body:
                self.effect = "*Solid*"
                self.history.append((body["hue"]["value"], body["sat"]["value"], body["brightness"]["value"]))
        return web.Response(status=204)

    def original(self):
        return self.effect == "Aurora" and self.state["brightness"]["value"] == 33


class Wled(HttpServer):
    port, id = 8092, "aabbccddeeff"

    def __init__(self):
        self.state = {"on": True, "bri": 90, "transition": 7, "seg": [
            {"id": 0, "start": 0, "stop": 30, "fx": 9, "col": [[255, 160, 0], [0, 0, 0], [0, 0, 0]]},
            {"id": 1, "start": 30, "stop": 60, "fx": 2, "col": [[1, 2, 3], [0, 0, 0], [0, 0, 0]]}]}

    def answer(self, request, method, path, body):
        if path == ["json", "info"]:
            return web.json_response({"name": "Strip", "mac": self.id})
        if path != ["json", "state"]:
            return web.Response(status=404)
        if method == "POST":
            self.state.update({k: v for k, v in body.items() if k != "seg"})
            for seg in body["seg"]:
                mine = self.state["seg"][seg["id"]]
                mine["fx"] = seg["fx"]
                mine["col"] = seg["col"] + mine["col"][len(seg["col"]):]
            c = self.state["seg"][1]["col"][0]
            h, s, _ = colorsys.rgb_to_hsv(*(x / 255 for x in c))
            self.history.append((h * 360, s * 100, self.state["bri"] / 2.55))
        return web.json_response(self.state)

    def original(self):
        return self.state["bri"] == 90 and [s["fx"] for s in self.state["seg"]] == [9, 2]


class HomeAssistant(HttpServer):
    port, id = 8093, "light.tuya_lamp"

    def __init__(self):
        self.on = "off"

    def answer(self, request, method, path, body):
        if request.headers.get("Authorization") != "Bearer good":
            return web.Response(status=401)
        mine = {"entity_id": self.id, "state": self.on,
                "attributes": {"friendly_name": "Tuya Lamp", "supported_color_modes": ["color_temp", "hs"]}}
        if path == ["api", "states"]:
            return web.json_response([mine, {"entity_id": "switch.fan", "state": "on", "attributes": {}},
                                      {"entity_id": "light.plain", "state": "on",
                                       "attributes": {"supported_color_modes": ["brightness"]}}])
        if path[1] == "states":
            return web.json_response(mine)
        assert body["entity_id"] == self.id
        self.on = "on" if path[-1] == "turn_on" else "off"
        if "hs_color" in body:
            self.history.append((*body["hs_color"], body["brightness_pct"]))
        return web.json_response([])

    def original(self):
        return self.on == "off"


def aidot_box(data, key, opening):
    """AiDot's AES envelope, written apart from the app's own."""
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    if not opening:
        left = 16 - len(data) % 16
        data += bytes([left]) * left
    cipher = Cipher(algorithms.AES(key), modes.ECB())
    work = cipher.decryptor() if opening else cipher.encryptor()
    out = work.update(data) + work.finalize()
    return out[:-out[-1]] if opening else out


class Aidot(UdpServer):
    """A Linkind bulb: found by UDP, driven over a TCP connection sealed with its own key."""

    port, id, user = 6666, "a1d07b01b", "u77"
    key, password = "k3y-of-the-bulb!", "bulbpass"
    search = b"T54uednca587".ljust(32, b"\0")

    def __init__(self):
        self.state = {"OnOff": 0, "Dimming": 35, "RGBW": 0, "CCT": 3000}
        self.pings, self.deaf, self.writers = 0, False, []

    async def start(self):
        await super().start()
        self.server = await asyncio.start_server(self.client, HOST, 10000)

    async def stop(self):
        self.server.close()
        for writer in self.writers:
            writer.close()
        await super().stop()

    def got(self, data, addr):
        ask = json.loads(aidot_box(data, self.search, True))
        assert ask["method"] == "devDiscoveryReq" and ask["srcAddr"].startswith("0.")
        self.transport.sendto(aidot_box(json.dumps({
            "service": "device", "method": "devDiscoveryResp", "ack": {"code": 200},
            "payload": {"devId": self.id, "productModel": "LK.light.A001855", "ip": HOST},
        }).encode(), self.search, False), addr)

    async def client(self, reader, writer):
        self.writers.append(writer)
        key, asc = self.key.encode().ljust(16, b"\0"), 40

        def say(message):
            body = aidot_box(json.dumps(message).encode(), key, False)
            writer.write(struct.pack(">HHI", 0x1EED, 1, len(body)) + body)

        try:
            while True:
                magic, kind, size = struct.unpack(">HHI", await reader.readexactly(8))
                body = await reader.readexactly(size)
                assert magic == 0x1EED
                try:
                    ask = json.loads(aidot_box(body, key, True))
                except ValueError:
                    break  # sealed with someone else's key
                if self.deaf:
                    continue
                if kind == 2:
                    self.pings += 1
                    say({"service": "test", "method": "pingresp", "payload": {}})
                    continue
                about = ask["payload"]
                if ask["method"] == "loginReq":
                    good = about["userId"] == self.user and about["password"] == self.password
                    say({"service": "device", "method": "loginResp", "ack": {"code": 200 if good else 401},
                         "payload": {"ascNumber": asc}})
                    continue
                assert about["ascNumber"] > asc or about["ascNumber"] == asc, about
                assert about["devId"] == ask["deviceId"] == self.id and about["password"] == self.password
                if ask["method"] == "setDevAttrReq":
                    self.state.update(about["attr"])
                    if "RGBW" in about["attr"]:
                        r, g, b, white = about["attr"]["RGBW"].to_bytes(4, "big", signed=True)
                        h, s, _ = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
                        self.history.append((h * 360, s * 100, self.state["Dimming"]))
                        self.state["CCT"] = 0
                    elif "CCT" in about["attr"]:
                        self.state["RGBW"] = 0
                say({"service": "device", "method": ask["method"].replace("Req", "Resp"), "ack": {"code": 200},
                     "payload": {"devId": self.id, "ascNumber": asc, "attr": dict(self.state)}})
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()

    def original(self):
        return self.state == {"OnOff": 0, "Dimming": 35, "RGBW": 0, "CCT": 3000}

    def saved(self):
        return {"user": self.user, "lights": [{
            "id": self.id, "name": "Bedroom", "key": self.key, "password": self.password,
            "old": False, "named": True, "host": ""}]}


class AidotCloud(HttpServer):
    """AiDot's account server, with one color bulb, one white bulb, a plug and a shared home."""

    port = 8094

    def __init__(self):
        from cryptography.hazmat.primitives.asymmetric import rsa

        self.lock = rsa.generate_private_key(public_exponent=65537, key_size=1024)

    def public(self):
        from cryptography.hazmat.primitives import serialization as s

        return self.lock.public_key().public_bytes(s.Encoding.PEM, s.PublicFormat.SubjectPublicKeyInfo)

    def answer(self, request, method, path, body):
        import base64

        from cryptography.hazmat.primitives.asymmetric import padding

        assert request.headers["Appid"] and request.headers["Terminal"] == "app"
        if path[-1] == "loginWithFreeVerification":
            self.country = body["countryKey"]
            password = self.lock.decrypt(base64.b64decode(body["password"]), padding.PKCS1v15()).decode()
            if (body["username"], password) != ("me@example.com", "pässword"):
                return web.json_response({"code": 560080}, status=400)
            return web.json_response({"id": Aidot.user, "accessToken": "tok", "refreshToken": "r"})
        if request.headers.get("Token") != "tok":
            return web.json_response({"code": 21025}, status=401)
        if path[-1] == "houses":
            return web.json_response([{"id": "h1", "isOwner": True}, {"id": "h2", "isOwner": False}])
        if path[-1] == "devices":
            assert request.query["houseId"] == "h1"
            thing = {"type": "light", "productId": "p1", "modelId": "LK.light.A001855", "simpleVersion": "1",
                     "password": Aidot.password, "properties": {"ipAddress": HOST}}
            return web.json_response([
                {**thing, "id": Aidot.id, "name": "Bedroom", "aesKey": [Aidot.key]},
                {**thing, "id": "white", "name": "Hall", "aesKey": ["x"], "productId": "p2"},
                {**thing, "id": "keyless", "name": "Old", "aesKey": [None]},
                {**thing, "id": "plug", "name": "Fan", "aesKey": ["x"], "type": "plug"}])
        assert path[-2:] == ["products", "p1,p2"]
        return web.json_response([
            {"id": "p1", "serviceModules": [
                {"identity": "control.light.rgbw"},
                {"identity": "control.light.cct", "properties": [{"minValue": "1800", "maxValue": "6500"}]}]},
            {"id": "p2", "serviceModules": [{"identity": "control.light.cct"}]}])
