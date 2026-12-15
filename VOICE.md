# Voice trials on Windows

Stop Klaus first. Run these commands in the checkout of this branch with the
existing virtual environment and a local Ollama server. The launcher downloads
a missing model with Ollama and skips the Klaus startup updater for that session.
The default remains stock Qwen 3.5 9B.

## Compare before switching

```powershell
.\venv\Scripts\python.exe voice_trial.py stock --bench
.\venv\Scripts\python.exe voice_trial.py abliterated --bench
.\venv\Scripts\python.exe voice_trial.py fast --bench
```

Each trial warms up once, prints three answers and reports median time to first
text. The benchmark talks directly to localhost without Klaus tools, personal
history or cloud fallback. Check the answers as well as the times. This small
sample cannot establish refusal rates, tool reliability or end-to-end latency.
Run `ollama ps` with Whisper loaded to check GPU residency.

| Profile | Ollama tag | Intended comparison |
| --- | --- | --- |
| stock | qwen3.5:9b | Existing baseline |
| fast | qwen3.5:4b | Smaller candidate for speed |
| abliterated | huihui_ai/qwen3.5-abliterated:9b | Community weights modified to reduce refusals |

## Try one session

```powershell
.\venv\Scripts\python.exe voice_trial.py abliterated
```

This launches the regular GUI with real tools and your existing cloud fallback
settings. A modified model may choose the wrong tool or agree to unintended
actions. Start with read-only questions and keep normal confirmations enabled.
Close the GUI and use the stock profile to switch back. To persist a choice,
set KLAUS_OLLAMA_MODEL in .env to the exact installed tag. Saved style and
length settings override the new short default. Select Short in Settings if needed.

## Measure the voice loop

Compare the same commands with music off and on, including “lights off”,
“what time is it”, a question with a mid-sentence pause, and a follow-up.
Check jarvis.log for [time] and [stt entries. The first output clock starts
at the last microphone chunk classified as speech and ends at software playback
submission, including any progress phrase. It excludes speaker hardware latency.
The model clock measures the first text or tool delta on each OpenAI-compatible
round. The direct route clock covers parsing, not device execution.
If short phrases end too early, raise SMART_TURN_SHORT_PAUSE in config.py.
The 80 ms mic frames already rounded the old 0.30 s first check down to 0.24 s.

## Optional ESP32 and Bambu status

This listens to an existing MQTT bridge. It does not query the printer directly,
publish commands, or install firmware. Leave KLAUS_MQTT_HOST unset to disable.
Install the client with `python -m pip install "paho-mqtt>=2,<3"` in the Klaus
environment. Configure the exact topics and broker in .env using .env.example.
Use a read-only broker account. Use TLS with a trusted certificate and the
corresponding port for credentials. Defaults assume these JSON messages.

| Topic | Sample live message | Voice query |
| --- | --- | --- |
| klaus/room/status | `{"temperature":22.5,"humidity":48}` | What's the room temperature? |
| klaus/printer/status | `{"print":{"gcode_state":"RUNNING","mc_percent":64}}` | Printer status |

Publish full readings at least once per minute. Retained messages need a
top-level timestamp in Unix seconds. Readings expire after 120 seconds.
Temperature is Celsius. The app reports when a fresh value is unavailable.
