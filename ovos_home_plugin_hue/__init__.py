"""ovos-home-plugin-hue: a Philips Hue bridge as a brand of the home.

Hue lights, rooms, scenes, motion and contact sensors and switches in the one
home of ovos-PHAL-plugin-home – all in the house: the bridge's own documented
local API (CLIP v2), with its event stream, through Home Assistant's own Hue
library, aiohue.

Pairing is the bridge's own: the house finds the bridge on the network, says
"press the button on the bridge", and keeps the key it gets.
"""
from __future__ import annotations

import asyncio
import colorsys
import time
from typing import Any, Callable, Optional

from ovos_phal_plugin_home import BrandError, BrandHome, Device, FoundHub, HomeBrand, Result, Room, Scene
from ovos_utils.log import LOG

PAIR_SECONDS = 90
APP_NAME = "ovos-home#house"
#: Hue button events -> the contract's actions
PRESS = {"initial_press": None, "short_release": "press", "double_short_release": "double",
         "long_press": "long", "long_release": "release", "repeat": None}


# ---- colour: Hue speaks CIE xy, the contract hue/saturation -------------------

def _lin(c: float) -> float:
    return ((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92


def _gamma(c: float) -> float:
    return 1.055 * c ** (1 / 2.4) - 0.055 if c > 0.0031308 else 12.92 * c


def hs_to_xy(h: float, s: float) -> tuple[float, float]:
    r, g, b = (_lin(c) for c in colorsys.hsv_to_rgb(h / 360, s / 100, 1))
    X = r * 0.4124 + g * 0.3576 + b * 0.1805
    Y = r * 0.2126 + g * 0.7152 + b * 0.0722
    Z = r * 0.0193 + g * 0.1192 + b * 0.9505
    total = X + Y + Z
    if total == 0:
        return 0.3127, 0.3290
    return round(X / total, 4), round(Y / total, 4)


def xy_to_hs(x: float, y: float) -> dict:
    if y == 0:
        return {"h": 0, "s": 0}
    Y = 1.0
    X, Z = Y / y * x, Y / y * (1 - x - y)
    r = X * 3.2406 - Y * 1.5372 - Z * 0.4986
    g = -X * 0.9689 + Y * 1.8758 + Z * 0.0415
    b = X * 0.0557 - Y * 0.2040 + Z * 1.0570
    m = max(r, g, b, 1e-9)
    r, g, b = (_gamma(max(0.0, c / m)) for c in (r, g, b))
    h, s, _ = colorsys.rgb_to_hsv(min(r, 1), min(g, 1), min(b, 1))
    return {"h": round(h * 360), "s": round(s * 100)}


def kelvin(mirek) -> Optional[int]:
    return int(round(1_000_000 / mirek)) if mirek else None


def mirek(k: int) -> int:
    return int(round(1_000_000 / k))


def _get(obj, *path, default=None):
    for p in path:
        if obj is None:
            return default
        obj = getattr(obj, p, None)
    return default if obj is None else obj


def light_state(light) -> dict:
    out: dict[str, Any] = {"on": bool(_get(light, "on", "on", default=False))}
    b = _get(light, "dimming", "brightness")
    if b is not None:
        out["brightness"] = max(1, int(round(b)))
    m = _get(light, "color_temperature", "mirek")
    white = bool(m) and _get(light, "color_temperature", "mirek_valid", default=True) is not False
    if white:
        out["color_temp"] = kelvin(m)
    xy = _get(light, "color", "xy")
    if xy is not None and not white:
        out["color"] = xy_to_hs(xy.x, xy.y)
    return out


def light_capabilities(light) -> dict:
    caps: dict[str, dict] = {"on_off": {}}
    if _get(light, "dimming") is not None:
        caps["brightness"] = {}
    schema = _get(light, "color_temperature", "mirek_schema")
    if _get(light, "color_temperature") is not None:
        lo, hi = _get(schema, "mirek_minimum", default=153), _get(schema, "mirek_maximum", default=500)
        caps["color_temp"] = {"min": kelvin(hi), "max": kelvin(lo)}
    if _get(light, "color") is not None:
        caps["color"] = {}
    return caps


def _value(v):
    return getattr(v, "value", v)


class HueBrand(HomeBrand):
    name = "hue"
    display_name = "Philips Hue"
    pairs = True

    def __init__(self, config: Optional[dict] = None, storage=None, bridge_factory=None):
        super().__init__(config, storage)
        self._factory = bridge_factory or self._real_bridge
        self.bridge = None
        self._unsubscribe = None
        self.owner: dict[str, str] = {}     # sensor resource id -> our device id
        self.lights: dict[str, Any] = {}

    @property
    def host(self) -> str:
        return self.config.get("host") or (self.storage.get("host") if self.storage else "") or ""

    @property
    def key(self) -> str:
        return self.config.get("app_key") or (self.storage.get("app_key") if self.storage else "") or ""

    @property
    def paired(self) -> bool:
        return bool(self.host and self.key)

    @property
    def hosts(self) -> list[str]:
        return [self.host] if self.host else []

    @staticmethod
    def _real_bridge(host, key):
        from aiohue import HueBridgeV2
        return HueBridgeV2(host, key)

    # ---- pairing ------------------------------------------------------------

    async def discover(self) -> list[FoundHub]:
        if self.config.get("host"):
            return [FoundHub(self.config["host"], "Hue Bridge", self.config["host"], self.paired)]
        return await asyncio.get_running_loop().run_in_executor(None, self._browse)

    def _browse(self) -> list[FoundHub]:
        """Hue bridges announce themselves on mDNS as _hue._tcp – no cloud lookup."""
        try:
            from zeroconf import ServiceBrowser, Zeroconf
        except ImportError:
            return []
        found: dict[str, FoundHub] = {}

        class Listener:
            def add_service(self, zc, type_, name):
                info = zc.get_service_info(type_, name, 3000)
                if info and info.parsed_addresses():
                    host = info.parsed_addresses()[0]
                    found[host] = FoundHub(host, name.split(".")[0], host)

            def update_service(self, *a):
                pass

            def remove_service(self, *a):
                pass

        zc = Zeroconf()
        try:
            ServiceBrowser(zc, "_hue._tcp.local.", Listener())
            time.sleep(4)
        finally:
            zc.close()
        for hub in found.values():
            hub.paired = hub.host == self.host and bool(self.key)
        return list(found.values())

    async def pair(self, hub_id: str, progress: Callable[[str], None]) -> None:
        from aiohue import create_app_key
        from aiohue.errors import LinkButtonNotPressed
        progress("press_button")
        end = time.monotonic() + PAIR_SECONDS
        while time.monotonic() < end:
            try:
                key = await create_app_key(hub_id, APP_NAME)
            except LinkButtonNotPressed:
                await asyncio.sleep(2)
                continue
            self.storage.set("host", hub_id)
            self.storage.set("app_key", key)
            return
        raise BrandError("timeout", "the button on the bridge wasn't pressed")

    async def unpair(self, hub_id: str) -> None:
        await self.stop()
        if self.storage:
            self.storage.delete("app_key")
            self.storage.delete("host")
        self.bridge = None

    # ---- the bridge ---------------------------------------------------------

    async def start(self) -> None:
        if not self.paired:
            return
        self.bridge = self._factory(self.host, self.key)
        await self.bridge.initialize()
        self._unsubscribe = self.bridge.subscribe(self._bridge_event)

    async def stop(self) -> None:
        if self._unsubscribe:
            try:
                self._unsubscribe()
            except Exception:  # noqa: BLE001
                pass
        if self.bridge is not None:
            try:
                await self.bridge.close()
            except Exception:  # noqa: BLE001
                pass

    async def get_home(self) -> BrandHome:
        if self.bridge is None:
            raise BrandError("unavailable", "not paired with a Hue bridge")
        b = self.bridge
        room_of: dict[str, str] = {}            # hue device id -> room id
        rooms = []
        for room in b.groups.room.items:
            rooms.append(Room(room.id, _get(room, "metadata", "name", default=room.id)))
            for child in room.children or []:
                if _value(child.rtype) == "device":
                    room_of[child.rid] = room.id
        names = {d.id: _get(d, "metadata", "name", default=d.id) for d in b.devices.items}

        devices: list[Device] = []
        self.lights = {}
        for light in b.lights.items:
            owner = _get(light, "owner", "rid")
            name = names.get(owner) or _get(light, "metadata", "name", default=light.id)
            devices.append(Device(light.id, name, "light", light_capabilities(light), light_state(light),
                                  room_of.get(owner)))
            self.lights[light.id] = light

        sensors: dict[str, Device] = {}
        self.owner = {}

        def sensor_for(res, kind="sensor") -> Device:
            owner = _get(res, "owner", "rid", default=res.id)
            did = f"device:{owner}"
            if did not in sensors:
                sensors[did] = Device(did, names.get(owner, owner), kind, {}, {}, room_of.get(owner))
            self.owner[res.id] = did
            return sensors[did]

        s = b.sensors
        for res in s.motion.items:
            d = sensor_for(res)
            d.capabilities["motion"] = {}
            d.state["motion"] = bool(_get(res, "motion", "motion", default=False))
        for res in s.temperature.items:
            d = sensor_for(res)
            d.capabilities["temperature"] = {}
            d.state["temperature"] = round(float(_get(res, "temperature", "temperature", default=0)), 1)
        for res in s.light_level.items:
            d = sensor_for(res)
            d.capabilities["illuminance"] = {}
            raw = _get(res, "light", "light_level", default=0)
            d.state["illuminance"] = round(10 ** ((raw - 1) / 10000)) if raw else 0
        for res in s.contact.items:
            d = sensor_for(res)
            d.capabilities["contact"] = {}
            d.state["open"] = _value(_get(res, "contact_report", "state")) == "no_contact"
        for res in s.button.items:
            d = sensor_for(res, "button")
            d.kind = "button" if not (set(d.capabilities) - {"button", "battery"}) else d.kind
            d.capabilities["button"] = {}
        for res in s.device_power.items:
            owner = _get(res, "owner", "rid")
            did = f"device:{owner}"
            level = _get(res, "power_state", "battery_level")
            if did in sensors and level is not None:
                sensors[did].capabilities["battery"] = {}
                sensors[did].state["battery"] = level
                self.owner[res.id] = did
        devices += list(sensors.values())

        scenes = [Scene(sc.id, _get(sc, "metadata", "name", default=sc.id), _get(sc, "group", "rid"))
                  for sc in b.scenes.scene.items]
        return BrandHome(rooms, devices, scenes)

    async def set(self, changes, transition_ms=None):
        results = []
        for did, values in changes.items():
            if did not in self.lights:
                results.append(Result(did, False, "not_supported"))
                continue
            kwargs: dict[str, Any] = {}
            if "on" in values:
                kwargs["on"] = bool(values["on"])
            if "brightness" in values:
                kwargs["brightness"] = float(values["brightness"])
            if "color_temp" in values:
                kwargs["color_temp"] = mirek(values["color_temp"])
            if "color" in values:
                kwargs["color_xy"] = hs_to_xy(values["color"]["h"], values["color"]["s"])
            if transition_ms:
                kwargs["transition_time"] = int(transition_ms)
            try:
                await self.bridge.lights.set_state(did, **kwargs)
                results.append(Result(did))
            except Exception as e:  # noqa: BLE001
                LOG.error(f"hue: {did}: {e}")
                results.append(Result(did, False, "brand_error"))
        return results

    async def activate_scene(self, scene_id: str) -> Result:
        try:
            await self.bridge.scenes.scene.recall(scene_id)
            return Result(scene_id)
        except Exception as e:  # noqa: BLE001
            LOG.error(f"hue: scene {scene_id}: {e}")
            return Result(scene_id, False, "brand_error")

    # ---- the event stream -----------------------------------------------------

    def _bridge_event(self, event_type, item) -> None:
        kind = _value(event_type)
        if kind in ("add", "delete"):
            self.home_changed()
            return
        if kind == "disconnected":
            for lid in self.lights:
                self.update(lid, available=False)
            return
        if kind == "reconnected":
            self.home_changed()
            return
        if kind != "update" or item is None:
            return
        rtype = _value(getattr(item, "type", ""))
        rid = getattr(item, "id", None)
        if rtype == "light" and rid in self.lights:
            self.update(rid, light_state(item))
        elif rid in self.owner:
            did = self.owner[rid]
            if rtype == "motion":
                motion = bool(_get(item, "motion", "motion", default=False))
                self.update(did, {"motion": motion})
                self.event("motion.detected" if motion else "motion.cleared", did)
            elif rtype == "temperature":
                self.update(did, {"temperature": round(float(_get(item, "temperature", "temperature", default=0)), 1)})
            elif rtype == "contact":
                opened = _value(_get(item, "contact_report", "state")) == "no_contact"
                self.update(did, {"open": opened})
                self.event("contact.opened" if opened else "contact.closed", did)
            elif rtype == "button":
                ev = _value(_get(item, "button", "button_report", "event") or _get(item, "button", "last_event"))
                action = PRESS.get(str(ev))
                if action:
                    num = _get(item, "metadata", "control_id", default=1)
                    self.event("button.pressed", did, {"button": str(num), "action": action})
            elif rtype == "device_power":
                level = _get(item, "power_state", "battery_level")
                if level is not None:
                    self.update(did, {"battery": level})
                    if level <= 10:
                        self.event("battery.low", did, {"battery": level})
