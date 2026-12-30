"""A program that a call needs and that isn't here: the user is asked once, install.py installs it, the call goes on (kicad_mcp/on_demand.py).

Each test has a computer of its own: a copy of install.py beside a made-up list, an empty tools folder, and a tool of the server that needs
the program `qqcc`. The server is asked over the real protocol, by a client that can put a question to its user and by one that can't.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
from mcp import types
from mcp.shared.memory import create_connected_server_and_client_session as connected

import kicad_mcp  # noqa: F401
from kicad_mcp import installed, on_demand
from kicad_mcp.app import mcp

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = os.name == "nt"


class Computer:
    def __init__(self, work: Path, monkeypatch):
        self.work, self.tools, self.asked, self.items = work, work / "tools", [], {}
        script = work / "boardman" / "install.py"
        script.parent.mkdir()
        shutil.copy(ROOT / "install.py", script)
        self.list = script.with_name("dependencies.json")
        for k, v in (("BOARDMAN_TOOLS", str(self.tools)), ("PATH", os.environ["PATH"])):
            monkeypatch.setenv(k, v)
        monkeypatch.setattr(installed, "AT_START", dict(os.environ))
        monkeypatch.setattr(installed, "INSTALL_PY", script)
        monkeypatch.setattr(on_demand, "SAYS_EVERY_S", 0.05)
        installed.REFUSED.clear()
        on_demand._script.cache_clear()

    def has(self, name: str = "qqcc", says: str = "compiled", sound: bool = True, **more):
        """An item on the list, whose archive holds a program that prints a word."""
        at = self.work / f"{name}.tar.gz"
        text = (f"@echo {says}\n" if WINDOWS else f"#!/bin/sh\necho {says}\n").encode()
        with tarfile.open(at, "w:gz") as t:
            info = tarfile.TarInfo(f"{name}/{name}{'.bat' if WINDOWS else ''}")
            info.size, info.mode = len(text), 0o755
            t.addfile(info, io.BytesIO(text))
        self.items[name] = {"title": f"The {name}", "group": "g", "for": "work", "down": 26, "mb": 1300, "program": name, "in": [f"{{tools}}/{name}"],
                            "get": [{"download": at.as_uri(), "hash": "sha256:" + (hashlib.sha256(at.read_bytes()).hexdigest() if sound else "0" * 64), "to": f"{{tools}}/{name}"}], **more}
        self.list.write_text(json.dumps({"folders": {"tools": {"any": ["$BOARDMAN_TOOLS"]}}, "next": [], "groups": {"g": {"for": "all"}}, "items": self.items}), encoding="utf-8")

    def talk(self, *calls, says="accept", together=False) -> list:
        """The calls (name, arguments), and [(is it an error, its text)]. says: what the user answers, None for a client that can't ask."""
        async def answer(context, params):
            self.asked.append(params.message)
            return types.ElicitResult(action=says, content={} if says == "accept" else None)

        async def go():
            async with connected(mcp._mcp_server, **({"elicitation_callback": answer} if says else {})) as s:
                jobs = [s.call_tool(n, a) for n, a in calls]
                got = await asyncio.gather(*jobs) if together else [await j for j in jobs]
                return [(r.isError, "".join(c.text for c in r.content)) for r in got]
        return asyncio.run(go())


@pytest.fixture
def computer(work, monkeypatch):
    c = Computer(work, monkeypatch)
    ran = c.ran = []

    def qq_compile(without: bool = False) -> str:
        ran.append(1)
        exe = shutil.which("qqcc")
        lack = f"no qqcc here. {installed.how_to_get('qqcc')}"
        if exe:
            return subprocess.run([exe], capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.strip()
        if without and not installed.offers(lack):
            return f"guessed. {lack}"
        raise FileNotFoundError(lack)
    mcp._tool_manager.add_tool(qq_compile)
    yield c
    mcp._tool_manager.remove_tool("qq_compile")
    installed.REFUSED.clear()
    on_demand._script.cache_clear()


CALL = ("qq_compile", {})


def test_a_yes_installs_it_and_the_call_goes_on(computer):
    """Catches: a question without the size, a second question for the same thing, a call that has to be made again or a server started again."""
    computer.has()
    assert computer.talk(CALL, CALL) == [(False, "compiled")] * 2
    assert len(computer.asked) == 1 and all(w in computer.asked[0] for w in ("The qqcc", "26 MB", "1.3 GB")), computer.asked


def test_a_no_installs_nothing_and_is_kept(computer):
    computer.has()
    first, again = computer.talk(CALL, CALL, says="decline")
    assert first[0] and "said no" in first[1] and again[0] and "said no" in again[1] and len(computer.asked) == 1, (first, again)
    assert not computer.tools.exists()
    assert computer.talk(("qq_compile", {"without": True}))[0][1].startswith("guessed") and len(computer.asked) == 1
    said = computer.talk(("install", {"what": ["qqcc"]}), CALL)              # the user came back to it
    assert len(computer.asked) == 2 and not said[0][0] and said[1] == (False, "compiled"), said


def test_a_question_that_was_closed_is_asked_again(computer):
    computer.has()
    assert [e for e, _ in computer.talk(CALL, CALL, says="cancel")] == [True, True] and len(computer.asked) == 2


def test_a_tool_that_can_do_without_goes_on_after_a_no(computer):
    computer.has()
    assert computer.talk(("qq_compile", {"without": True}), says="decline")[0][1].startswith("guessed") and len(computer.asked) == 1


def test_a_client_that_cannot_ask_is_told_the_size_and_what_to_call(computer):
    """Catches: something installed that the user never heard of, and an error that leaves the caller stuck."""
    computer.has()
    first, = computer.talk(CALL, says=None)
    assert first[0] and all(w in first[1] for w in ("26 MB", "1.3 GB", "Ask the user", "install(what=['qqcc'])")) and not computer.tools.exists(), first
    done, then, twice = computer.talk(("install", {"what": ["qqcc"]}), CALL, ("install", {"what": ["qqcc"]}), says=None)
    assert "The qqcc" in done[1] and then == (False, "compiled") and "there" in twice[1], (done, then, twice)
    assert "nothing named" in computer.talk(("install", {"what": ["rm -rf"]}), says=None)[0][1]


def test_what_fails_says_why_and_is_offered_again(computer):
    computer.has(sound=False)
    first, = computer.talk(CALL)
    assert first[0] and "could not be installed" in first[1] and "sha256" in first[1] and len(computer.asked) == 1, first
    computer.has()
    assert computer.talk(CALL) == [(False, "compiled")] and len(computer.asked) == 2


def test_no_network(computer, monkeypatch):
    computer.has()
    computer.items["qqcc"]["get"][0]["download"] = "http://127.0.0.1:9/qqcc.tar.gz"
    computer.has("other")                       # writes the list
    script = installed.INSTALL_PY
    script.write_text(script.read_text(encoding="utf-8").replace("TRIES, WAIT_S = 3, 5", "TRIES, WAIT_S = 2, 0"), encoding="utf-8")
    first, = computer.talk(CALL)
    assert first[0] and "could not be installed" in first[1] and "127.0.0.1" in first[1], first


def test_what_needs_an_administrator_is_a_line_for_the_terminal(computer, monkeypatch):
    """Catches a server that waits for a password nobody can type, and one that asks for something it can't do."""
    computer.has(get=[{"run": [[sys.executable, "-c", ""]], "admin": True}])
    monkeypatch.setattr(on_demand, "_may_be_admin", lambda ways: False)
    first, = computer.talk(CALL)
    assert first[0] and "administrator" in first[1] and 'install.py" qqcc' in first[1] and not computer.asked, first
    assert "administrator" in computer.talk(CALL, says=None)[0][1]


def test_two_calls_at_once_ask_once(computer):
    computer.has()
    assert computer.talk(CALL, CALL, together=True) == [(False, "compiled")] * 2 and len(computer.asked) == 1


def test_one_that_was_installed_and_still_is_not_found_ends(computer):
    """Catches a call that asks and installs for ever."""
    computer.has(program="another", get=[{"run": [[sys.executable, "-c", ""]]}])
    first, = computer.talk(CALL)
    assert first[0] and len(computer.asked) == 1, (first, computer.asked)


def test_an_error_about_something_else_is_left_alone(computer):
    computer.has()
    r, = computer.talk(("board_info", {"board_path": "nowhere.kicad_pcb"}))
    assert r[0] and "install" not in r[1].lower() and not computer.asked


TERMINAL = """
import shutil, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from kicad_mcp import installed
installed.INSTALL_PY = Path(sys.argv[2])
def do():
    if not shutil.which("qqcc"):
        raise FileNotFoundError(installed.how_to_get("qqcc"))
    return "done"
print(installed.in_terminal(do))
"""


def test_in_a_terminal_install_py_asks_by_itself(computer):
    """Catches its question lost on Windows, where the terminal is a pipe, as in Git Bash. Nobody is at that terminal, so it is not installed.
    With someone there who says yes, install.py ends with 0, and do() is run again."""
    computer.has()

    def start():
        return subprocess.run([sys.executable, "-c", TERMINAL, str(ROOT), str(installed.INSTALL_PY)], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=300)
    r = start()
    assert r.returncode == 1 and "26 MB" in r.stdout and "done" not in r.stdout and not computer.tools.exists(), r.stdout + r.stderr
    assert on_demand.run(["qqcc"]) == "" and "done" in start().stdout


def test_what_a_message_names_is_read_back():
    for names in ("qqcc", "arm-libstdc++ pico-sdk", "a b c"):
        said = f"Error executing tool x: no y. {installed.how_to_get(names)}. One that is here already: set Y to it"
        assert installed.asked_for(said) == tuple(names.split()), said
    assert installed.asked_for("fatal: install it") == ()
