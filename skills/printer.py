"""His Bambu 3D printer: how the print is going (bambu.py reads it over the home network). Plain
questions ("how's the print going?") skip the model: brain/offline.py."""
import bambu

SKILLS = [{
    "name": "printer_status",
    "description": ("How his 3D printer is doing right now: what it's printing, percent done, time left, or whether "
                    "it's idle, paused or finished. Read only: it can't start or stop a print."),
    "parameters": {"type": "object", "properties": {}},
    "run": lambda a: bambu.status(),
}]
