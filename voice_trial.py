"""Launch one Klaus session with a specific Ollama model, without editing .env."""
import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time
import urllib.request

MODELS = {"stock": "qwen3.5:9b", "fast": "qwen3.5:4b",
          "abliterated": "huihui_ai/qwen3.5-abliterated:9b"}


def benchmark(model):
    """Local text only. Never register tools or execute generated output."""
    prompts = ["What is 16 plus 16?", "What is Ohm's law?",
               "Explain in two sentences why an RC circuit has a time constant."]
    timings = []
    for prompt in [prompts[0]] + prompts:
        body = {"model": model, "messages": [{"role": "system", "content": "Answer briefly in English."},
                                             {"role": "user", "content": prompt}],
                "think": False, "stream": True, "options": {"temperature": 0, "num_predict": 120}}
        start = time.perf_counter()
        answer = ""
        with urllib.request.urlopen("http://127.0.0.1:11434/api/chat", json.dumps(body).encode(),
                                    timeout=180) as response:
            for line in response:
                event = json.loads(line)
                if event.get("error"):
                    raise RuntimeError(event["error"])
                token = event.get("message", {}).get("content", "")
                if token and not answer:
                    timings.append(round((time.perf_counter() - start)*1000))
                answer += token
        if not answer:
            raise RuntimeError("No text returned")
        print(f"{model} | {timings[-1]} ms | {prompt} {answer.strip()}")
    print(f"Median first text, excluding warmup: {statistics.median(timings[1:])} ms")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=MODELS)
    parser.add_argument("--bench", action="store_true", help="Run local text prompts only")
    args = parser.parse_args()
    model = MODELS[args.profile]
    os.chdir(Path(__file__).resolve().parent)
    os.environ.update(KLAUS_NO_UPDATE="1", KLAUS_OLLAMA_MODEL=model,
                      OLLAMA_HOST="127.0.0.1:11434", OLLAMA_URL="http://127.0.0.1:11434/v1/chat/completions")
    if subprocess.run(["ollama", "show", model], stdout=subprocess.DEVNULL).returncode:
        subprocess.run(["ollama", "pull", model], check=True)
    if args.bench:
        benchmark(model)
    else:
        print("Starting Klaus with", model, flush=True)
        return subprocess.call([sys.executable, "gui.py"])


if __name__ == "__main__":
    sys.exit(main())
