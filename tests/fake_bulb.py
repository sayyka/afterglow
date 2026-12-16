"""A pretend Kasa KL135 that speaks the real local protocol on 127.0.0.1."""

import asyncio
import json
import struct


def encrypt(text: str) -> bytes:
    key, out = 171, bytearray()
    for byte in text.encode():
        key ^= byte
        out.append(key)
    return bytes(out)


def decrypt(data: bytes) -> str:
    key, out = 171, bytearray()
    for byte in data:
        out.append(key ^ byte)
        key = byte
    return out.decode()


class FakeBulb:
    def __init__(self):
        self.light = {"on_off": 1, "mode": "normal", "hue": 0, "saturation": 0,
                      "color_temp": 2700, "brightness": 40}
        self.history = []
        self.drop = 0  # ignore this many light commands
        self._server = self._udp = None
        self._writers = set()

    def reply(self, request: dict) -> dict:
        out = {}
        for target, commands in request.items():
            out[target] = {}
            for name, args in commands.items():
                if name == "get_sysinfo":
                    body = {
                        "sw_ver": "1.0.6", "hw_ver": "1.0", "model": "KL135(US)",
                        "deviceId": "FAKE01", "oemId": "X", "hwId": "X", "rssi": -50,
                        "alias": "Lamp", "mic_type": "IOT.SMARTBULB", "mic_mac": "AABBCCDDEEFF",
                        "is_dimmable": 1, "is_color": 1, "is_variable_color_temp": 1,
                        "light_state": dict(self.light), "preferred_state": [], "err_code": 0,
                    }
                elif name == "transition_light_state":
                    if self.drop:
                        self.drop -= 1
                        raise ConnectionError
                    self.light.update({k: v for k, v in args.items() if k in self.light})
                    self.history.append(dict(args))
                    body = {**self.light, "err_code": 0}
                elif name == "get_timezone":
                    body = {"index": 13, "err_code": 0}
                elif name == "get_time":
                    body = {"year": 2026, "month": 1, "mday": 1, "hour": 12, "min": 0, "sec": 0, "err_code": 0}
                else:
                    body = {"err_code": -1, "err_msg": "module not support"}
                out[target][name] = body
        return out

    async def _client(self, reader, writer):
        self._writers.add(writer)
        try:
            while True:
                size = struct.unpack(">I", await reader.readexactly(4))[0]
                request = json.loads(decrypt(await reader.readexactly(size)))
                data = encrypt(json.dumps(self.reply(request)))
                writer.write(struct.pack(">I", len(data)) + data)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            self._writers.discard(writer)
            writer.close()

    async def start(self):
        bulb = self

        class Udp(asyncio.DatagramProtocol):
            def connection_made(self, transport):
                self.transport = transport

            def datagram_received(self, data, addr):
                try:
                    request = json.loads(decrypt(data))
                except ValueError:
                    return
                self.transport.sendto(encrypt(json.dumps(bulb.reply(request))), addr)

        loop = asyncio.get_running_loop()
        self._server = await asyncio.start_server(self._client, "127.0.0.1", 9999)
        self._udp, _ = await loop.create_datagram_endpoint(Udp, local_addr=("127.0.0.1", 9999))

    async def stop(self):
        self._server.close()
        self._udp.close()
        for writer in list(self._writers):
            writer.close()
