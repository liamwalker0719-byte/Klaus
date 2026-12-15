"""Choose one subscription for a spoken question. Never race providers."""
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import config

OPENAI = r"(?:chat\s*g\s*p\s*t|g\s*p\s*t|open\s*ai|codex)"
NAMED = re.compile(r"\b(?:ask|use)\s+(" + OPENAI + r"|claude|opus|sonnet|haiku)\b", re.I)
TECH = re.compile(r"\b(?:circuits?|rlc|phasors?|impedance|electrical|engineering|voltage|resistors?|"
                  r"capacitors?|pid|esp32|arduino|python|java|code|coding|debug\w*|math\w*|"
                  r"calculat\w*|solve|equations?|physics|laplace|fourier|derive|proof|prove|"
                  r"integral\w*|algorithms?|kinematics?|transfer functions?|stability|eigen\w*)\b", re.I)
WRITING = re.compile(r"\b(?:essay|wording|tone|rewrite|draft|email|story|brainstorm|cover letter)\b", re.I)


def choose(question, difficulty):
    named = NAMED.search(question)
    if named:
        return "openai" if re.fullmatch(OPENAI, named[1], re.I) else "claude"
    if re.search(r"\b(?:opus|sonnet|haiku)\b", question, re.I):
        return "claude"
    if config.THINK_PROVIDER in ("claude", "openai"):
        return config.THINK_PROVIDER
    prefer_gpt = TECH.search(question) or (difficulty == "opus" and not WRITING.search(question))
    if not shutil.which("claude") or (prefer_gpt and shutil.which("codex")):
        return "openai"
    return "claude"


def ask(question, model, timeout):
    """Use ChatGPT login only. Keep transcript off the command line, including on Windows."""
    exe = shutil.which("codex")
    if not exe:
        return None, "Install Codex and sign in with ChatGPT first."
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]*", model):
        return None, "Check the Codex model name in settings."
    env = {k: v for k, v in os.environ.items()
           if k.upper() in {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "HOME",
                            "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "CODEX_HOME",
                            "PROGRAMFILES", "PROGRAMFILES(X86)", "LANG", "USERNAME", "USER"}}
    prompt = ("Answer the spoken question yourself. Do not delegate, use tools, read files or take actions. "
              "Give the answer first in plain English for speech. No markdown or preamble. Use one or two "
              "sentences for simple facts. For a derivation or explanation, include the essential steps "
              "and units, ideally under 130 words. State any missing information.\n\nQuestion: " + question)
    start = time.perf_counter()
    try:
        with tempfile.TemporaryDirectory(prefix="klaus-") as work:
            output = Path(work) / "answer.txt"
            cmd = [exe, "exec", "--ephemeral", "--ignore-user-config", "--skip-git-repo-check",
                   "--sandbox", "read-only", "-c", 'forced_login_method="chatgpt"',
                   "-c", 'web_search="disabled"', "-c", "features.shell_tool=false",
                   "-c", "features.apps=false", "-c", "features.multi_agent=false",
                   "--model", model, "--output-last-message", str(output), "-"]
            result = subprocess.run(cmd, input=prompt, cwd=work, env=env, text=True, encoding="utf-8",
                                    errors="replace", capture_output=True, timeout=timeout,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if result.returncode:
                error = result.stderr.lower()
                if "limit" in error or "quota" in error:
                    return None, "Codex reported a usage limit. Try asking Claude."
                if "model" in error and ("not supported" in error or "not available" in error):
                    return None, "That model isn't available. Check the Codex model settings."
                return None, "Check your Codex version and ChatGPT sign-in, or try asking Claude."
            answer = output.read_text(encoding="utf-8").strip() if output.is_file() else ""
            return answer, "" if answer else "Codex returned no answer."
    except subprocess.TimeoutExpired:
        return None, "ChatGPT took too long. Try a shorter question or ask Claude."
    except (OSError, UnicodeError):
        return None, "I couldn't run Codex or read its answer."
    finally:
        print(f"[time] Codex {model} {(time.perf_counter()-start):.2f}s")
