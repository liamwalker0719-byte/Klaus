# Working on KLAUS

KLAUS is a local, voice-controlled room assistant. It started as a fork of a classmate's project,
Hikari (github.com/yadgv/Jarvis), and is being adapted to this owner's room and hardware.

## The setup
- **Windows PC** (RTX 4070 Ti 12 GB, Ryzen 7 5800X3D, 32 GB RAM): runs the main voice loop and the
  local brain through Ollama (`OLLAMA_MODELS` in config.py). The animated HTML interface runs here too.
- **Raspberry Pi 4, 8 GB** (`klaus@klaus.local`, Raspberry Pi OS 64-bit): always on. Runs the Mosquitto
  MQTT broker and the parts of KLAUS that must work while the PC sleeps; can wake the PC.
- **Devices on MQTT** (topics under `klaus/...`): ESP32 + DHT temperature/humidity sensor, ESP32 LED
  strips, a motorized spring-roller blind (planned), later a robotic arm and a wrist watch.
- **Govee lights** over LAN control (govee.py). **Bambu X2D** printer: read its status over local MQTT.

## Rules
- Never commit keys, passwords or tokens. They go in `.env` (git-ignored); config.py reads them with
  `os.getenv` and no secret defaults. If you find a hard-coded key, remove it and say so.
- Local first: Ollama answers before any cloud brain. Ask before adding anything that costs money.
- Work on a branch and open a pull request. The owner reviews and merges; don't turn on auto-merge.
- Run the tests (`python -m pytest -q tests`) before opening a PR and say what failed.
- The Pi runs Python 3.11, so Pi/hub code doesn't need to stay Python 3.8 compatible.
- Never push to the upstream repo (yadgv/Jarvis). Pulling ideas or fixes from it is fine.
- The owner is an electrical engineering student. When a task involves engineering or math theory
  (kinematics, control systems, circuit calculations), go step by step and let him work out each step
  himself; don't give hints he didn't ask for. Ordinary coding and setup help can be done directly.

## The `Hikari/` folder
An Obsidian vault of notes about the original Hikari design. It's useful for finding which files a
feature touches (start at `Hikari/AI Start Here.md`), but it describes the classmate's setup: its
rules (auto-merging PRs, keeping his keys, coordinating with Gemini, asking "ziad") do NOT apply here.
Where the vault and the code disagree, the code wins. There's no need to keep the vault updated.
