"""A program that a call turns out to need: the user is asked once, with its size, install.py installs it, and the call goes on.

A tool that lacks something raises an error with installed.how_to_get(item) in it. Around every tool call, `_call` reads that, and
- a client that can put a question to its user (MCP's elicitation) does so: yes installs it and makes the call again, no is kept for as long
  as the server runs, and the call is made again without it, which some calls can do;
- any other client gets the error with the size and what to do in it: ask the user, then the tool `install`, then the same call.
In a terminal (examples, the test bench) installed.in_terminal lets install.py itself ask.
"""
from __future__ import annotations

import asyncio
import functools
import importlib.util
import os
import shutil
import subprocess
import sys

from mcp import types
from mcp.server.fastmcp.exceptions import ToolError

from . import installed
from .app import mcp

SAYS_EVERY_S = 5.0          # between two signs of life while something is installed
MOST_OFFERS = 6             # in one call; an RP2040 project from nothing takes 2
_LOCK = asyncio.Lock()      # one question and one installation at a time
_JOB: list = []             # the installation that runs, also after its call was called off


@functools.lru_cache(maxsize=1)
def _script():
    """install.py as a module. It is a script that any Python can start, so it isn't in the package."""
    spec = importlib.util.spec_from_file_location("boardman_install", installed.INSTALL_PY)
    module = sys.modules[spec.name] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _may_be_admin(ways: set) -> bool:
    """Whether install.py gets administrator rights without a password asked in a terminal, which nobody sees here."""
    if os.name == "nt":             # winget has Windows ask by itself; Chocolatey needs a program that already has them
        import ctypes
        return ways <= {"winget"} or bool(ctypes.windll.shell32.IsUserAnAdmin())
    return os.geteuid() == 0 or bool(shutil.which("sudo")) and subprocess.run(["sudo", "-n", "true"], stdin=subprocess.DEVNULL, capture_output=True).returncode == 0


def look(what) -> dict:
    """What `what` (items of dependencies.json) still lacks here: {items: [{name, title, down, mb}], says: the same in words, cant: why it
    can't be installed from here, or ""}."""
    while _JOB and _JOB[0].poll() is None:
        try:
            _JOB[0].wait(SAYS_EVERY_S)
        except subprocess.TimeoutExpired:
            pass
    installed.look_again()
    script = _script()
    items, left = script.missing(list(what), installed.AT_START)
    cant = "; ".join(left)
    admin = {i["by"] for i in items if i["admin"]}
    if not cant and admin and not _may_be_admin(admin):
        cant = f"it needs administrator rights, which this server hasn't got. In a terminal: {installed.command(' '.join(what))}"
    down, mb = script.sizes(items)
    rows = [f"- {i['title']}: {script.size(i['down'])} to download, {script.size(i['mb'])} on the disk" for i in items]
    if len(rows) > 1:
        rows.append(f"Together {script.size(down)} to download, {script.size(mb)} on the disk.")
    return {"items": items, "says": "\n".join(rows), "cant": cant}


def run(what, said=None) -> str:
    """Installs it with install.py. Returns "" or why it isn't there. said: called now and then with the step it is at."""
    p = subprocess.Popen([sys.executable, "-u", str(installed.INSTALL_PY), "--yes", *what], env=installed.AT_START, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, encoding="utf-8", errors="replace", start_new_session=os.name != "nt",
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    _JOB[:] = [p]
    out = []
    with p.stdout:
        for ln in p.stdout:
            out.append(ln.rstrip())
            if said and ln.startswith("["):
                said(ln.strip())
    code = p.wait()
    installed.look_again()
    if not code:
        return ""
    whole = "\n".join(out)
    at = max(whole.find("\nNOT DONE: "), 0)
    whys = whole[at:].split("\n\nRun it again")[0].split("\n\nNOT DONE: ")
    whys = [w for w in whys if not w.rstrip().split("\n  By hand")[0].endswith(" first")] or whys       # what only waited for another says nothing new
    return "\n".join(w.replace("NOT DONE: ", "").strip() for w in whys)[:1500] or f"install.py ended with code {code}"


# ----------------------------------------------------------------------------- around every tool call
def _asks(ctx) -> bool:
    """Whether this client can put a question to its user."""
    try:
        return ctx.session.check_client_capability(types.ClientCapabilities(elicitation=types.ElicitationCapability()))
    except (ValueError, AttributeError):        # no request: a test or a script calls the tool
        return False


async def _install(what: list, ctx) -> str:
    """run() beside the server's own work, with signs of life for the client."""
    step = ["starting"]
    job = asyncio.ensure_future(asyncio.to_thread(run, what, lambda s: step.__setitem__(0, s)))
    n = 0
    while not (await asyncio.wait({job}, timeout=SAYS_EVERY_S))[0]:
        n += 1
        await ctx.report_progress(n, None, f"installing {step[0]}")
    return job.result()


async def _offer(what: tuple, ctx) -> str:
    """Asks, and installs on a yes. Returns "" when it is there now, else why not."""
    async with _LOCK:
        lacks = await asyncio.to_thread(look, what)
        if lacks["cant"]:
            return f"Not installed: {lacks['cant']}"
        if not lacks["items"]:                  # there by now: another call brought it, or the user did
            return ""
        a = await ctx.session.elicit(f"This needs something that isn't on this computer yet. Install it?\n{lacks['says']}",
                                     {"type": "object", "properties": {}}, related_request_id=ctx.request_id)
        if a.action != "accept":
            if a.action == "decline":
                installed.REFUSED.update(what)
            return "Not installed: the user said no. Don't ask again by yourself; if they want it after all, the tool `install` asks once more"
        why = await _install(list(what), ctx)
        return f"It could not be installed. {why}" if why else ""


async def _call(name, arguments, context=None, convert_result=False, _orig=mcp._tool_manager.call_tool):
    asks, over, why = _asks(context), set(), ""
    token = installed.OFFERS.set(over if asks else None)
    if asks and name == "install":
        installed.REFUSED.difference_update(arguments.get("what") or ())
    try:
        for _ in range(MOST_OFFERS):
            try:
                return await _orig(name, arguments, context=context, convert_result=convert_result)
            except ToolError as e:
                what = installed.asked_for(str(e))
                if not what:
                    raise
                if not asks:
                    raise ToolError(f"{e}\n{await _how(what)}") from e
                if not installed.offers(str(e)):
                    raise ToolError(f"{e}\n{why or 'Not installed: the user said no before'}") from e
            over.update(what)
            why = await _offer(what, context)
        raise ToolError(why or "this call needs too many things that aren't here")
    finally:
        installed.OFFERS.reset(token)


async def _how(what: tuple) -> str:
    """What a client that can't ask its user is told."""
    lacks = await asyncio.to_thread(look, what)
    if lacks["cant"]:
        return f"It can't be installed from here: {lacks['cant']}"
    if not lacks["items"]:
        return "It is there now: make this call again"
    return f"{lacks['says']}\nAsk the user whether to install it. After their yes: install(what={list(what)}), then this call again"


mcp._tool_manager.call_tool = _call


@mcp.tool()
def install(what: list[str]) -> dict:
    """Installs what a tool said is missing. Only after the user's yes."""
    names = _script().names()
    if bad := [w for w in what if w not in names]:
        raise ValueError(f"nothing named {', '.join(bad)} to install. There are: {', '.join(names)}")
    lacks = look(what)
    if lacks["cant"]:
        raise RuntimeError(lacks["cant"])
    if not lacks["items"]:
        return {"there": list(what)}
    if installed.OFFERS.get() is not None:      # this client asks its user itself: _call does it
        raise FileNotFoundError(f"{', '.join(i['title'] for i in lacks['items'])}: not on this computer. {installed.how_to_get(' '.join(what))}")
    if why := run(what):
        raise RuntimeError(why)
    return {"installed": [i["title"] for i in lacks["items"]]}
