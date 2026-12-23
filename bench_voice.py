"""Measure warm Ollama speech-model candidates on the PC that runs Klaus."""
import argparse
import json
import statistics
import time
from urllib.request import Request, urlopen

URL = "http://127.0.0.1:11434/api/chat"
PROMPTS = (
    "How do I measure the period of a waveform with an oscilloscope?",
    "Explain why an inductor resists a change in current.",
    "How would I measure the time constant of a simple RC circuit?",
)


def measure(model, prompt, context):
    body = {"model": model, "messages": [{"role": "user", "content": prompt}],
            "think": False, "stream": True, "options": {"temperature": 0, "num_ctx": context, "num_predict": 128}}
    request = Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
    start = time.perf_counter()
    first = None
    parts = []
    with urlopen(request, timeout=120) as response:
        for line in response:
            event = json.loads(line)
            if event.get("error"):
                raise ValueError(event["error"])
            piece = event.get("message", {}).get("content", "")
            if piece:
                if first is None:
                    first = time.perf_counter() - start
                parts.append(piece)
            if event.get("done") and first is not None and event.get("eval_duration") and event.get("eval_count"):
                return first, event["eval_count"] * 1e9 / event["eval_duration"], "".join(parts)
    raise ValueError("Ollama returned no timed answer")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", nargs="+", help="installed local Ollama tags to compare")
    parser.add_argument("--context", type=int, default=8192)
    args = parser.parse_args()
    failed = False
    for model in args.models:
        if "cloud" in model.lower():
            parser.error("Use installed local models for this benchmark.")
        try:
            measure(model, "Say ready.", args.context)
            samples = []
            for prompt in PROMPTS:
                first, rate, answer = measure(model, prompt, args.context)
                print(f"{model}: {rate:.1f} output tokens/s, first text {first:.2f}s\n{answer}")
                samples.append(rate)
            print(f"{model}: median {statistics.median(samples):.1f} output tokens/s (3 warm turns)")
        except (OSError, ValueError) as exc:
            print(f"{model}: benchmark failed ({exc}). Check ollama list and the local server.")
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
