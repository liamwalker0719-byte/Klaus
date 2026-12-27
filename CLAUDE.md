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

## What's built (Dec 2026)
- **Interface:** `ui/klaus.html` (the animated core, the day, shortcut buttons, telemetry), served and driven by
  `klaus_ui.py` on localhost:47400 with data from `ui_status.py`. Opens only on "Klaus, open up", one window at a time.
- **Brain:** Ollama `qwen3.5:9b` first (thinking off for voice, `OLLAMA_THINK`); "think hard" sends
  hard questions to Claude Code (`skills/claude_code.py`).
- **Lights:** `govee.py` controls every Govee light by name or group ("strips purple", "ceiling off");
  LAN when a light answers, else the cloud (`GOVEE_API_KEY`). The H6142 strips are cloud-only.
  Nicknames: `GOVEE_NAMES` in `.env`.
- **Wake-up alarm:** on the Pi hub (`hub/alarm_clock.py`), set by voice and saved in `~/.jarvis-hub/alarm.json`.
  Rings "Rise and shine, sir." until the catchphrase "real eyes, realize, real lies", then a briefing
  (weather, today's classes, what's due). Manual off: push button GPIO17 to ground.
- **Room hub on the Pi:** `hub/nano_hub.py`, installed by `hub/install_nano.sh` (works on Raspberry Pi OS).
  USB gooseneck mic + speakers on the 3.5 mm jack.
- **School dashboard:** `dashboard.py` reads the Google Calendar iCal link (`CALENDAR_ICS_URLS`) and the
  Canvas feed (`CANVAS_CALENDAR_FEED`); `klaus_ui.py` serves plain text at `/dashboard/today`,
  `/dashboard/due`, `/dashboard/alert` (and `/dashboard.json`). `rainmeter/Klaus/Dashboard` is a ready-made
  skin. The owner also has his own Rainmeter skins (in `Documents\Rainmeter\Skins`): to link one to
  Klaus, give it a WebParser measure on one of those URLs (see the ready-made skin for the pattern).

- **3D printer:** `bambu.py` reads the X2D's status over local MQTT (`BAMBU_ACCESS_CODE`; found on the network by
  its own announcement). Read only. "How's the print going?", and he says when one finishes, stops or pauses.
- **Speed:** `brain/warm.py` keeps the Ollama model loaded (not in game mode); quick commands don't wait
  behind a running turn (`llm._without_waiting`).

## Rules
- Never commit keys, passwords or tokens. They go in `.env` (git-ignored); config.py reads them with
  `os.getenv` and no secret defaults. If you find a hard-coded key, remove it and say so.
- Local first: Ollama answers before any cloud brain. Ask before adding anything that costs money.
- Work on a branch and open a pull request. Once the tests pass, Claude may merge its own PR itself
  (the owner allowed this on 2026-12-03) and says what it merged. Don't merge if a test fails that the
  change broke.
- Run the tests (`python -m pytest -q tests`) before opening a PR and say what failed.
- Second opinion from Codex: when the owner's PC folder (E:\Klaus) is attached to the session and the
  `codex` CLI is installed there (signed in with his ChatGPT plan), have Codex review each change before
  merging, read-only: `codex exec --sandbox read-only "Review the changes on this branch against main for
  bugs and broken behaviour. List real problems only."` (check `codex exec --help` if the flags differ).
  Fix what it finds that's real, and tell the owner what it said. Where it can't run (no attached PC, or
  Codex not installed), say so in one line and carry on.
- The Pi runs Raspberry Pi OS Trixie (Debian 13, Python 3.13), so Pi/hub code doesn't need to stay Python 3.8 compatible.
- Never push to the upstream repo (yadgv/Jarvis). Pulling ideas or fixes from it is fine.
- The owner is an electrical engineering student. When a task involves engineering or math theory
  (kinematics, control systems, circuit calculations), go step by step and let him work out each step
  himself; don't give hints he didn't ask for. Ordinary coding and setup help can be done directly.

## The `Hikari/` folder
An Obsidian vault of notes about the original Hikari design. It's useful for finding which files a
feature touches (start at `Hikari/AI Start Here.md`), but it describes the classmate's setup: its
rules (auto-merging PRs, keeping his keys, coordinating with Gemini, asking "ziad") do NOT apply here.
Where the vault and the code disagree, the code wins. There's no need to keep the vault updated.
