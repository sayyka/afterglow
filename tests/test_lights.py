import asyncio
import os

os.environ["AFTERGLOW_DISCOVERY_TARGET"] = "127.0.0.1"

import fake_lights as fakes
import pytest
from fake_bulb import FakeBulb

from afterglow import lights
from afterglow.lights import NeedsPairing
from afterglow.lights.base import Found

CASES = {
    "lifx": (fakes.Lifx, "127.0.0.1", {}),
    "wiz": (fakes.Wiz, "127.0.0.1", {}),
    "govee": (fakes.Govee, "127.0.0.1", {}),
    "yeelight": (fakes.Yeelight, "127.0.0.1", {}),
    "hue": (fakes.Hue, "127.0.0.1:8091", {"hue:001788fffe112233": {"user": "key123"}}),
    "nanoleaf": (fakes.Nanoleaf, "127.0.0.1", {"nanoleaf:nano1": {"token": "tok"}}),
    "wled": (fakes.Wled, "127.0.0.1:8092", {}),
    "homeassistant": (fakes.HomeAssistant, "http://127.0.0.1:8093",
                      {"homeassistant": {"url": "http://127.0.0.1:8093", "token": "good"}}),
    "aidot": (fakes.Aidot, "127.0.0.1", {"aidot": fakes.Aidot().saved()}),
}


def run(coroutine):
    return asyncio.run(asyncio.wait_for(coroutine, 40))


@pytest.mark.parametrize("brand", CASES)
def test_shows_colours_then_restores(brand):
    make, host, keys = CASES[brand]

    async def go():
        fake = make()
        await fake.start()
        id = fake.id + "/3" if brand == "hue" else fake.id
        light = await lights.connect({"brand": brand, "host": host, "id": id, "name": "x"}, keys.get)
        try:
            for hue, sat, bright in ((0, 100, 100), (225, 85, 45), (42, 92, 20)):
                await light.show(hue, sat, bright, 120)
                await asyncio.sleep(0.15)
                h, s, b = fake.history[-1]
                assert min(abs(h - hue), 360 - abs(h - hue)) < 2 and abs(s - sat) < 2, (h, s)
                assert b is None or abs(b - bright) < 2
            await light.restore()
            await asyncio.sleep(0.15)
            assert fake.original()
        finally:
            await light.close()
            await fake.stop()
        return fake

    fake = run(go())
    if brand == "yeelight":
        assert fake.limited == 0, "colours must use the connection without a rate limit"


@pytest.mark.parametrize("brand", ["lifx", "wiz", "govee", "yeelight", "homeassistant", "aidot"])
def test_is_found(brand):
    make, host, keys = CASES[brand]

    async def go():
        fake = make()
        await fake.start()
        try:
            return await lights.find(keys.get, brand), fake.id
        finally:
            await fake.stop()

    found, id = run(go())
    assert [(f.brand, f.id, f.locked) for f in found] == [(brand, id, False)]


def test_finds_several_brands_at_once():
    async def go():
        all = [fakes.Lifx(), fakes.Wiz(), fakes.Govee(), fakes.Yeelight(), FakeBulb()]
        for fake in all:
            await fake.start()
        try:
            return await lights.find({}.get)
        finally:
            for fake in all:
                await fake.stop()

    assert {f.brand for f in run(go())} == {"lifx", "wiz", "govee", "yeelight", "kasa"}


def test_white_only_lifx_is_left_out():
    async def go():
        fake = fakes.Lifx()
        fake.product = 10
        await fake.start()
        try:
            return await lights.find({}.get, "lifx")
        finally:
            await fake.stop()

    assert run(go()) == []


@pytest.mark.parametrize("brand,flag", [("hue", "pressed"), ("nanoleaf", "held")])
def test_pairing(brand, flag):
    make, host, _ = CASES[brand]

    async def go():
        fake, saved = make(), {}
        await fake.start()
        lamp = Found(brand, host, fake.id, "x", True).dict()
        try:
            with pytest.raises(NeedsPairing):
                await lights.pair(lamp, saved.__setitem__)
            setattr(fake, flag, True)
            await lights.pair(lamp, saved.__setitem__)
            id = fake.id + "/3" if brand == "hue" else fake.id
            light = await lights.connect({**lamp, "id": id}, saved.get)
            await light.close()
        finally:
            await fake.stop()

    run(go())


def test_hue_lists_only_colour_lights():
    async def go():
        fake = fakes.Hue()
        await fake.start()
        try:
            return await lights.hue.lights_on("127.0.0.1:8091", fake.id, "key123")
        finally:
            await fake.stop()

    assert [f.name for f in run(go())] == ["Shelf"]


@pytest.mark.parametrize("brand", ["lifx", "wiz", "yeelight", "nanoleaf"])
def test_typed_address_is_recognised(brand):
    make, host, _ = CASES[brand]

    async def go():
        fake = make()
        await fake.start()
        try:
            return await lights.identify(host, {}.get)
        finally:
            await fake.stop()

    found = run(go())
    assert found.brand == brand and found.locked == (brand == "nanoleaf")


def test_signed_only_wiz_says_so():
    async def go():
        fake = fakes.Wiz()
        fake.signed = True
        await fake.start()
        light = await lights.connect({"brand": "wiz", "host": "127.0.0.1", "id": "", "name": "x"}, {}.get)
        try:
            await light.show(0, 100, 50, 100)
        finally:
            await light.close()
            await fake.stop()

    with pytest.raises(lights.LightError, match="Home Assistant"):
        run(go())


def test_bad_home_assistant_token():
    async def go():
        fake = fakes.HomeAssistant()
        await fake.start()
        try:
            await lights.homeassistant.lights({"url": "http://127.0.0.1:8093", "token": "bad"})
        finally:
            await fake.stop()

    with pytest.raises(NeedsPairing):
        run(go())


# AiDot -----------------------------------------------------------------------


@pytest.fixture
def cloud(monkeypatch):
    fake = fakes.AidotCloud()
    monkeypatch.setattr(lights.aidot, "CLOUD", "http://127.0.0.1:8094/v35")
    monkeypatch.setattr(lights.aidot, "CLOUD_KEY", fake.public())
    return fake


def sign_in(cloud, *account):
    async def go():
        await cloud.start()
        try:
            return await lights.aidot.sign_in(*account)
        finally:
            await cloud.stop()

    return run(go())


def test_aidot_sign_in_keeps_bulb_keys_but_not_the_password(cloud):
    saved = sign_in(cloud, "me@example.com", "pässword", "IN")
    assert cloud.country == "region:India"
    assert saved == {"user": "u77", "lights": [{**fakes.Aidot().saved()["lights"][0], "host": "127.0.0.1"}]}
    assert "pässword" not in str(saved) and "example.com" not in str(saved)


def test_aidot_wrong_password_is_explained(cloud):
    with pytest.raises(lights.LightError, match="email and password"):
        sign_in(cloud, "me@example.com", "nope")


def test_aidot_offline_is_explained(monkeypatch):
    monkeypatch.setattr(lights.aidot, "CLOUD", "http://127.0.0.1:1/v35")
    with pytest.raises(lights.LightError, match="internet"):
        run(lights.aidot.sign_in("me@example.com", "pässword"))


def aidot(work, secrets=None, **about):
    async def go():
        fake = fakes.Aidot()
        for key, value in about.items():
            setattr(fake, key, value)
        await fake.start()
        try:
            return await work(fake, (secrets or {"aidot": fakes.Aidot().saved()}).get)
        finally:
            await fake.stop()

    return run(go())


LAMP = {"brand": "aidot", "host": "127.0.0.1", "id": fakes.Aidot.id, "name": "x"}


def test_aidot_light_without_a_key_asks_for_sign_in():
    async def work(fake, _):
        found = await lights.find({}.get, "aidot")
        with pytest.raises(NeedsPairing) as asked:
            await lights.connect(LAMP, {}.get)
        return found, asked.value.how

    found, how = aidot(work)
    assert [(f.id, f.locked) for f in found] == [(fakes.Aidot.id, True)] and how == "login"


@pytest.mark.parametrize("changed", [{"key": "another-bulb-key"}, {"password": "changed"}])
def test_aidot_light_set_up_again_asks_for_sign_in(changed):
    async def work(fake, secrets):
        with pytest.raises(NeedsPairing, match="Sign in to AiDot again"):
            await lights.connect(LAMP, secrets)

    aidot(work, **changed)


def test_aidot_address_typed_by_hand():
    async def work(fake, secrets):
        light = await lights.connect({**LAMP, "id": ""}, secrets)
        await light.close()
        return light.id

    assert aidot(work) == fakes.Aidot.id


def test_aidot_notices_a_light_that_lost_power(monkeypatch):
    monkeypatch.setattr(lights.aidot, "PING", 0.1)
    monkeypatch.setattr(lights.aidot, "SILENT", 0.6)

    async def work(fake, secrets):
        light = await lights.connect(LAMP, secrets)
        try:
            await asyncio.sleep(1)
            await light.show(0, 100, 50, 100)  # idle, but the pings kept it alive
            assert fake.pings > 3
            fake.deaf = True
            await asyncio.sleep(1)
            with pytest.raises(lights.LightError, match="stopped answering"):
                await light.show(0, 100, 50, 100)
        finally:
            await light.close()

    aidot(work)
