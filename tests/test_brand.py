"""Hue as a brand: a bridge's resources as aiohue gives them, through the real manager."""
import json
import threading
import time
from types import SimpleNamespace as NS

import pytest
from ovos_bus_client.message import Message

from ovos_home_plugin_hue import HueBrand, hs_to_xy, light_state, xy_to_hs
from ovos_phal_plugin_home import BrandStorage, HomePlugin


def rid(i, t="device"):
    return NS(rid=i, rtype=t)


def items(*xs):
    return NS(items=list(xs))


LOFT = NS(id="l1", type="light", owner=rid("d1"), metadata=NS(name="Loft"), on=NS(on=True), dimming=NS(brightness=60.0),
          color_temperature=NS(mirek=370, mirek_valid=True, mirek_schema=NS(mirek_minimum=153, mirek_maximum=454)), color=None)
STRIP = NS(id="l2", type="light", owner=rid("d2"), metadata=NS(name="Strip"), on=NS(on=False), dimming=NS(brightness=40.0),
           color_temperature=NS(mirek=None, mirek_valid=False, mirek_schema=NS(mirek_minimum=153, mirek_maximum=500)),
           color=NS(xy=NS(x=0.1691, y=0.0441)))


class FakeLights:
    def __init__(self, *lights):
        self.items = list(lights)
        self.calls = []

    async def set_state(self, id, **kw):
        self.calls.append((id, kw))


class FakeScenes:
    def __init__(self):
        self.items = [NS(id="sc1", metadata=NS(name="Afslapning"), group=rid("r1", "room"))]
        self.recalled = []

    async def recall(self, id):
        self.recalled.append(id)


class FakeBridge:
    def __init__(self, host, key):
        assert (host, key) == ("192.168.1.60", "key")
        self.lights = FakeLights(LOFT, STRIP)
        self.groups = NS(room=items(NS(id="r1", metadata=NS(name="Stue"), children=[rid("d1"), rid("d2"), rid("d3")])))
        self.devices = items(NS(id="d1", metadata=NS(name="Loftlampe")), NS(id="d2", metadata=NS(name="Lyskæde")),
                             NS(id="d3", metadata=NS(name="Bevægelse")), NS(id="d4", metadata=NS(name="Dimmer")))
        self.sensors = NS(
            motion=items(NS(id="m1", owner=rid("d3"), motion=NS(motion=False))),
            temperature=items(NS(id="t1", owner=rid("d3"), temperature=NS(temperature=20.8))),
            light_level=items(NS(id="ll1", owner=rid("d3"), light=NS(light_level=20001))),
            contact=items(),
            button=items(NS(id="b1", owner=rid("d4"), metadata=NS(control_id=1), button=None)),
            device_power=items(NS(id="p1", owner=rid("d3"), power_state=NS(battery_level=88)),
                               NS(id="p2", owner=rid("d4"), power_state=NS(battery_level=50))))
        self.scenes = NS(scene=FakeScenes())
        self.callback = None

    async def initialize(self):
        pass

    def subscribe(self, cb):
        self.callback = cb
        return lambda: None

    async def close(self):
        pass


class Bus:
    def __init__(self):
        self.handlers, self.emitted, self.lock = {}, [], threading.Lock()

    def on(self, t, h):
        self.handlers.setdefault(t, []).append(h)

    def once(self, t, h):
        self.on(t, h)

    def remove(self, t, h):
        pass

    def emit(self, m):
        json.dumps(m.data)
        with self.lock:
            self.emitted.append(m)
        for h in list(self.handlers.get(m.msg_type, [])):
            h(m)

    def last(self, t):
        with self.lock:
            return next((m for m in reversed(self.emitted) if m.msg_type == t), None)


def ask(bus, t, data=None):
    bus.emit(Message(t, data or {}))
    return bus.last(t + ".response").data


@pytest.fixture
def home(tmp_path):
    bus = Bus()
    storage = BrandStorage(tmp_path, "hue")
    storage.set("host", "192.168.1.60")
    storage.set("app_key", "key")
    brand = HueBrand({}, storage, bridge_factory=FakeBridge)
    p = HomePlugin(bus=bus, config={"data_dir": str(tmp_path)}, brands={"hue": brand})
    end = time.time() + 3
    while p.status.get("hue") != "ok" and time.time() < end:
        time.sleep(0.02)
    yield bus, brand
    p.shutdown()


def test_colour_both_ways():
    x, y = hs_to_xy(240, 100)
    assert abs(x - 0.1505) < 0.01 and abs(y - 0.06) < 0.01
    back = xy_to_hs(x, y)
    assert abs(back["h"] - 240) <= 2 and back["s"] >= 98
    assert xy_to_hs(*hs_to_xy(0, 100))["h"] in (0, 360, 359, 1)


def test_light_states():
    assert light_state(LOFT) == {"on": True, "brightness": 60, "color_temp": 2703}
    st = light_state(STRIP)
    assert st["on"] is False and "color_temp" not in st and 225 <= st["color"]["h"] <= 270


def test_the_home_from_the_bridge(home):
    bus, brand = home
    got = ask(bus, "ovos.home.get")
    d = {x["name"]: x for x in got["devices"]}
    assert set(d) == {"Loftlampe", "Lyskæde", "Bevægelse", "Dimmer"}
    assert d["Loftlampe"]["capabilities"]["color_temp"] == {"min": 2203, "max": 6536}
    assert set(d["Bevægelse"]["capabilities"]) == {"motion", "temperature", "illuminance", "battery"}
    assert d["Bevægelse"]["state"]["illuminance"] == 100 and d["Bevægelse"]["room"] == "home:stue"
    assert d["Dimmer"]["kind"] == "button" and d["Dimmer"]["state"]["battery"] == 50
    assert [s["name"] for s in got["scenes"]] == ["Afslapning"]


def test_set_and_scene(home):
    bus, brand = home
    r = ask(bus, "ovos.home.set", {"target": {"devices": ["hue:l2"]}, "set": {"color": {"h": 240, "s": 100}},
                                   "transition_ms": 300})
    assert r["ok"]
    lid, kw = brand.bridge.lights.calls[-1]
    assert lid == "l2" and kw["on"] is True and kw["transition_time"] == 300 and abs(kw["color_xy"][0] - 0.15) < 0.01
    ask(bus, "ovos.home.set", {"target": {"devices": ["hue:l1"]}, "set": {"color_temp": 2700}})
    assert brand.bridge.lights.calls[-1][1]["color_temp"] == 370
    assert ask(bus, "ovos.home.scene.activate", {"id": "hue:sc1"})["ok"]
    assert brand.bridge.scenes.scene.recalled == ["sc1"]


def test_events(home):
    bus, brand = home
    cb = brand.bridge.callback
    cb(NS(value="update"), NS(id="m1", type=NS(value="motion"), motion=NS(motion=True)))
    ev = bus.last("ovos.home.event").data
    assert (ev["type"], ev["device"], ev["room"]) == ("motion.detected", "hue:device:d3", "home:stue")
    cb(NS(value="update"), NS(id="b1", type=NS(value="button"), metadata=NS(control_id=2),
                              button=NS(button_report=NS(event=NS(value="long_press")))))
    assert bus.last("ovos.home.event").data["data"] == {"button": "2", "action": "long"}
    cb(NS(value="update"), NS(id="l1", type=NS(value="light"), on=NS(on=False), dimming=None, color_temperature=None, color=None))
    assert ask(bus, "ovos.home.device.get", {"id": "hue:l1"})["device"]["state"]["on"] is False
