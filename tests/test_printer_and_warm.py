"""The Bambu printer's status, the model kept loaded, and quick commands that don't wait their turn."""
import threading

import pytest
import requests

import bambu
import config
import skills
from brain import llm, offline, providers, warm

NOTIFY = (b"NOTIFY * HTTP/1.1\r\nHost: 239.255.255.250:1990\r\nLocation: 10.0.0.5\r\n"
          b"NT: urn:bambulab-com:device:3dprinter:1\r\nUSN: 20P5TEST0001\r\nDevModel.bambu.com: N6\r\n\r\n")


@pytest.fixture
def printer(monkeypatch):
    monkeypatch.setattr(config, "BAMBU_ACCESS_CODE", "test")
    monkeypatch.setattr(bambu, "_print", {})
    monkeypatch.setattr(bambu, "_connected", True)
    monkeypatch.setattr(bambu, "_problem", "")


def test_reads_the_printers_announcement():
    assert bambu.parse_announcement(NOTIFY) == ("10.0.0.5", "20P5TEST0001")
    assert bambu.parse_announcement(b"NOTIFY * HTTP/1.1\r\nLocation: 10.0.0.9\r\nUSN: tv\r\n") is None


def test_status_keeps_what_a_partial_report_leaves_out(printer):
    bambu.update({"print": {"gcode_state": "RUNNING", "mc_percent": 40, "mc_remaining_time": 95,
                            "subtask_name": "wrist_watch.gcode.3mf"}})
    bambu.update({"print": {"mc_percent": 41}})
    assert bambu.status() == "The printer is 41 percent through wrist watch, with 1 hour and 35 minutes left, sir."


@pytest.mark.parametrize("state, words", [("FINISH", "is done"), ("FAILED", "stopped before"), ("PAUSE", "has paused")])
def test_says_when_a_print_ends_but_only_once(printer, state, words):
    assert bambu.update({"print": {"gcode_state": "RUNNING"}}) is None
    assert words in bambu.update({"print": {"gcode_state": state}})
    assert bambu.update({"print": {"gcode_state": state}}) is None


def test_an_old_finished_print_is_not_news_at_startup(printer):
    assert bambu.update({"print": {"gcode_state": "FINISH"}}) is None
    assert bambu.update({"system": {}}) is None


def test_says_why_there_is_no_status(printer, monkeypatch):
    monkeypatch.setattr(bambu, "_connected", False)
    assert "can't reach" in bambu.status()
    monkeypatch.setattr(config, "BAMBU_ACCESS_CODE", "")
    assert "isn't linked" in bambu.status()


@pytest.mark.parametrize("said", ["How's the print going?", "how long left on the print", "is my print done yet?",
                                  "how much time is left on the print?", "what's the printer doing", "printer status",
                                  "check on the print", "how long until the print is done?"])
def test_printer_questions_need_no_model(said):
    assert offline._command(offline._clean(said)) == ("printer_status", {})


@pytest.mark.parametrize("said", ["print my essay", "make a phone stand I can 3d print", "open the printer settings",
                                  "how do I print a pdf"])
def test_other_print_requests_are_left_alone(said):
    assert not bambu.asks_status(offline._clean(said))


def test_the_model_can_see_the_printer_tool():
    assert "printer_status" in skills.pick_tools("will my print be finished before dinner")


def test_warm_loads_the_model_without_a_prompt(monkeypatch):
    sent = []

    class Ok:
        status_code = 200
    monkeypatch.setattr(config, "OLLAMA_URL", "http://localhost:11434/v1/chat/completions")
    monkeypatch.setattr(requests, "post", lambda url, json, timeout: sent.append((url, json)) or Ok())
    assert warm.renew()
    assert sent == [("http://localhost:11434/api/generate", {"model": config.OLLAMA_MODELS[0], "keep_alive": "10m"})]


def test_warm_is_quiet_when_ollama_is_off():
    assert warm.renew() is False   # conftest blocks the network


def test_a_timed_out_model_is_loaded_again(monkeypatch):
    monkeypatch.setattr(providers, "_resting", {})
    warm._poke.clear()
    providers.rest("ollama:x", RuntimeError("Read timed out. (read timeout=60)"))
    assert warm._poke.is_set()
    warm._poke.clear()
    providers.rest("ollama:x", RuntimeError("connection refused"))
    assert not warm._poke.is_set()


def _ask_while_busy(text, **kw):
    """The reply given within 2 s while another turn holds the brain, or None if it waits."""
    got = []
    with llm._turn_lock:
        t = threading.Thread(target=lambda: got.append(next(llm.think_stream(text, **kw), None)), daemon=True)
        t.start()
        t.join(2)
        return got[0] if got else None


def test_the_date_does_not_wait_behind_another_turn(monkeypatch):
    monkeypatch.setattr(config, "QUICK_COMMANDS", True)
    assert _ask_while_busy("What's the date?").startswith("It's ")


def test_everything_else_still_waits_its_turn(monkeypatch):
    monkeypatch.setattr(config, "QUICK_COMMANDS", True)
    monkeypatch.setattr(llm, "_think_stream", lambda *a, **k: iter(["later"]))
    assert _ask_while_busy("tell me about Rome") is None
    assert _ask_while_busy("What's the date?", followup=True) is None


def test_ollama_is_reached_by_address_not_by_name():
    """ "localhost" cost 2 s on every request on Windows (it tries IPv6 first)."""
    from brain import local_llm
    from skills import my_files
    assert "//127.0.0.1:" in local_llm.URL and "//127.0.0.1:" in my_files._ollama_base()
