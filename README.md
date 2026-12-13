# <img src='https://raw.githubusercontent.com/emkay-voice/ovos-home-plugin-hue/main/icon.png' card_color='#0B1F44' width='50' height='50' style='vertical-align:bottom'/> ovos-home-plugin-hue

A [Philips Hue](https://www.philips-hue.com) bridge as one brand of the one home for OpenVoiceOS, [ovos-PHAL-plugin-home](https://github.com/emkay-voice/ovos-PHAL-plugin-home): Hue lights, rooms, scenes, motion and contact sensors and switches.

Made for [Emkay](https://emkay.ai), and works on any OVOS with the home plugin.

**All in the house.** The bridge's own documented local API (CLIP v2) with its event stream, through [aiohue](https://github.com/home-assistant-libs/aiohue) – Home Assistant's own Hue library. The bridge is found on the network by mDNS, not by Philips' cloud lookup.

## Pairing

In the control panel's page **Home**, under Brands: **Find and pair**, then press the button on the bridge within 90 seconds. The key the bridge gives is kept in the home's storage, readable only by the user OVOS runs as – never in `mycroft.conf`. To name the bridge yourself:

```json
"PHAL": {
  "ovos-PHAL-plugin-home": {
    "brands": {
      "hue": {"host": "192.168.1.60"}
    }
  }
}
```

## What comes along

| Hue | The home |
|---|---|
| lights | on/off, brightness, warmth (mirek ↔ Kelvin) and colour (CIE xy ↔ hue/saturation) |
| rooms | rooms, merged with other brands' rooms of the same name |
| scenes | scenes |
| motion sensors | movement, temperature, light level and battery, as one device |
| contact sensors | open/closed, with events |
| dimmer switches, Tap, buttons | pressed, double, long, released |

## Tested

Against the bridge's resources as aiohue gives them, in the tests – not yet against a bridge of our own. Reports from real bridges are very welcome in the issues.

## Questions and ideas

Ask, share an idea or show what you made in [Smart home](https://github.com/orgs/emkay-voice/discussions/categories/smart-home) in Emkay's discussions – reading needs no account. Something that doesn't work goes in this repo's [issues](https://github.com/emkay-voice/ovos-home-plugin-hue/issues).

## License

Apache-2.0. Made by [emkay-voice](https://github.com/emkay-voice), maintained by Andreas Lorensen.

The Philips Hue logo is a trademark of Signify. It is shown only to say what this plugin works with, taken from [Home Assistant's brands](https://github.com/home-assistant/brands); this plugin is not made or endorsed by them.
