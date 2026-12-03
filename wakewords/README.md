# Wake word: "Hey Klaus"

Calling just the name ("Klaus", "Hey Klaus") already works with no setup:
a short word said on its own is checked by Whisper (`WAKE_ON_NAME`).

For an always-on, faster wake word, train an openWakeWord model (free, about
an hour on Google Colab, no recordings needed):

1. Open the "automatic model training" Colab notebook linked from
   https://github.com/dscripka/openWakeWord#training-new-models
2. Set the target phrase to `hey klaus`, run all cells, download the `.onnx` file.
3. Save it here as `hey_klaus.onnx`, then restart.

"Hey Jarvis" keeps working too until you remove `WAKE_WORD_MODEL` from config.py.
