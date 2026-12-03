"""Govee Wi-Fi lights (bulbs and LED strips): on/off, brightness and colour, for all of them or
some by name. The work is in govee.py (shared with the room hub). Plain commands ("lights off",
"strips purple") skip the model: brain/offline.py."""
import govee


def _run(a):
    return govee.control(a.get("action", ""), a.get("value"), target=a.get("target") or None)


SKILLS = [{
    "name": "light",
    "description": ("Control his Govee room lights (LED strips and bulbs). action: on, off, brightness (value "
                    "1-100), colour (value: a colour name like red, blue, warm white) or kelvin (value 2000-9000). "
                    "target: which lights, e.g. 'strips', 'ceiling', a light's name, or leave it out for all of them."),
    "parameters": {"type": "object", "properties": {
        "action": {"type": "string", "enum": ["on", "off", "brightness", "colour", "kelvin"]},
        "value": {"type": ["string", "integer"], "description": "brightness 1-100, colour name, or kelvin"},
        "target": {"type": "string", "description": "which lights: 'strips', 'ceiling', a name; empty = all"}},
        "required": ["action"]},
    "run": _run,
}]
