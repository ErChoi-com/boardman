"""The renode tool, called as a client calls it, with Renode running real firmware: tests/firmware/debug_echo.c, built here
with -g for an STM32F407. The expected places are its functions and variables, the expected values what its C says."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.sim import renode_session as R
from kicad_mcp.sim import renode_trace as T
from kicad_mcp.app import mcp
from kicad_mcp.sim.elf_info import read_elf
from plain_answer import plain

HERE = Path(__file__).resolve().parent
GAMEPAD = HERE / "testdata" / "gamepad"


def ask(**kind) -> dict:
    return plain(json.loads("".join(b.text for b in asyncio.run(mcp.call_tool("renode", kind)))))


def refused(**kind) -> str:
    with pytest.raises(Exception) as e:
        ask(**kind)
    return str(e.value)


def build(work) -> str:
    elf = Path(work) / "debug_echo.elf"
    fw = HERE / "firmware"
    subprocess.run(["arm-none-eabi-gcc", "-mcpu=cortex-m4", "-mthumb", "-g", "-Og", "-ffreestanding", "-nostdlib",
                    "-T", str(fw / "debug_echo.ld"), str(fw / "debug_echo.c"), "-o", str(elf)], check=True)
    return str(elf)


@pytest.fixture
def ready(tmp_path):
    """The firmware past its first line of output, waiting for a character; closed whatever the test does."""
    i = ask(open={"elf": build(tmp_path), "platform": "stm32f4"})["id"]
    try:
        assert "ready" in ask(run={"id": i, "until": ["uart:ready"], "seconds": 0.01})["uart"]["usart1"]
        yield i
    finally:
        if i in R.sessions():
            ask(close={"id": i})


def words(i: str, at: str) -> list:
    return ask(memory={"id": i, "at": at, "format": "words"})["as_int"]


def test_a_breakpoint_stops_where_it_says_and_the_firmware_goes_on(ready):
    """Catches: a stop some instructions late (Renode's plain pause ends at the next time slice), a breakpoint that
    fires again on the spot instead of going on, one that stays after its removal."""
    assert ask(breakpoints={"id": ready, "add": ["SysTick_Handler"]})["breakpoints"][0]["hits"] == 0
    a = ask(run={"id": ready, "seconds": 0.01})
    b = ask(run={"id": ready, "seconds": 0.01})
    assert a["cpu"]["at"].startswith("SysTick_Handler (debug_echo.c:") and b["cpu"]["at"] == a["cpu"]["at"]
    assert a["stopped"] == "breakpoint 1: SysTick_Handler"
    assert abs(b["t"] - a["t"] - 0.001) < 2e-5              # the firmware asks for one each millisecond
    assert words(ready, "ticks") == [1]                     # before the handler's own second count
    assert ask(breakpoints={"id": ready, "remove": [1]}) == {"breakpoints": []}
    assert ask(run={"id": ready, "seconds": 0.0045})["stopped"] == "time"
    assert words(ready, "ticks") == [6]


def test_a_watched_variable_stops_before_the_write_and_keeps_it(ready):
    """Catches: a stop that throws the write away (Renode's pause at once does: the variable kept its old value for good)."""
    ask(input={"id": ready, "uart": {"usart1": "N"}})
    ask(breakpoints={"id": ready, "add": ["write:answer"]})
    r = ask(run={"id": ready, "seconds": 0.01})
    assert r["stopped"] == "breakpoint 1: write:answer" and int(r["value"], 16) == 120
    assert r["cpu"]["next"].startswith("str") and words(ready, "answer") == [0]
    ask(step={"id": ready})
    assert words(ready, "answer") == [120]
    r = ask(run={"id": ready, "seconds": 0.0005})
    assert r["stopped"] == "time" and r["uart"]["usart1"].endswith("got n\n")


def test_steps_by_line_over_calls_and_out(ready):
    """fact(5) calls itself: over and out have to come back to their own call and not to a deeper one."""
    ask(input={"id": ready, "uart": {"usart1": "N"}})
    assert ask(run={"id": ready, "until": ["fact"]})["stopped"] == "until fact"
    assert ask(registers={"id": ready, "names": ["R0"]})["registers"] == {"R0": "0x00000005"}
    for _ in range(12):
        r = ask(step={"id": ready, "by": "over"})
        if not r["cpu"]["at"].startswith("fact"):
            break
    assert r["cpu"]["at"].startswith("handle+") and ask(registers={"id": ready, "names": ["R0"]})["registers"] == {"R0": f"{120:#010x}"}
    line = r["cpu"]["at"].split("(")[1]
    assert ask(step={"id": ready, "by": "line"})["cpu"]["at"].split("(")[1] != line
    out = ask(step={"id": ready, "by": "out"})
    assert out["cpu"]["at"].startswith("main+"), out
    assert ask(run={"id": ready, "seconds": 0.002})["stopped"] == "time"        # and running works after single steps


def test_the_stack_shows_the_calls_the_values_and_goes_through_an_interrupt(ready):
    """Catches: gdb's stub giving the wrong registers after an exception (the frames end at 'signal handler called')."""
    ask(input={"id": ready, "uart": {"usart1": "N"}})
    ask(breakpoints={"id": ready, "add": ["fact"]})
    for _ in range(3):
        ask(run={"id": ready, "seconds": 0.01})
    s = ask(stack={"id": ready, "show": ["st.count", "last"]})
    assert [f["call"] for f in s["frames"]] == ["fact (n=3)", "fact (n=4)", "fact (n=5)", "handle (c=78 'N')", "main ()"]
    assert s["values"]["st.count"] == "1" and '"none' in s["values"]["last"]
    ask(breakpoints={"id": ready, "remove": [1], "add": ["irq:SysTick"]})
    ask(run={"id": ready, "seconds": 0.01})
    calls = [f["call"] for f in ask(stack={"id": ready})["frames"]]
    assert calls[0].startswith("SysTick_Handler") and calls[-1] == "main ()", calls


def test_a_fault_says_its_cause_without_being_asked(ready):
    ask(input={"id": ready, "uart": {"usart1": "F"}})
    r = ask(run={"id": ready, "seconds": 0.001})
    assert r["cpu"]["at"].startswith("HardFault_Handler") and r["fault"]["chip"]["why"] == ["undefined instruction"]


def test_memory_registers_and_peripherals_read_and_write(ready):
    i = ready
    assert ask(memory={"id": i, "at": "last", "format": "text"})["text"] == "none"
    assert ask(memory={"id": i, "at": "last", "write": "6f 6b 00", "format": "text"})["text"] == "ok"
    code = ask(memory={"id": i, "at": "SysTick_Handler", "format": "code", "size": 8})["code"]
    assert code[0]["code"].startswith("push")
    assert "a peripheral" in refused(memory={"id": i, "at": "0x40011000", "size": 4})
    assert ask(registers={"id": i, "names": ["r4"], "set": {"R4": 0x1234}})["registers"] == {"R4": "0x00001234"}
    assert "no register R99" in refused(registers={"id": i, "names": ["R99"]})
    usart = ask(peripheral={"id": i, "name": "usart1"})
    assert int(usart["registers"]["Control1"], 16) == 0x200C        # what main() wrote
    assert "Data" in usart["not_read"], usart                       # reading it takes a character away
    assert ask(peripheral={"id": i, "name": "usart1", "register": "Control1"})["bits_set"] == [2, 3, 13]
    assert "no peripheral 'usart99'" in refused(peripheral={"id": i, "name": "usart99"})
    names = {p["name"] for p in ask(peripheral={"id": i})["peripherals"]}
    assert {"usart1", "nvic", "sram"} <= names


def test_symbols_need_no_renode(tmp_path, monkeypatch):
    elf = build(tmp_path)
    monkeypatch.setenv("RENODE", str(tmp_path / "nothing"))
    hits = ask(symbols={"elf": elf, "find": "^fact$|ticks"})["symbols"]
    assert {(h["name"], h["kind"]) for h in hits} == {("fact", "function"), ("ticks", "data")}
    at = next(h["address"] for h in hits if h["name"] == "fact")
    assert ask(symbols={"elf": elf, "find": at})["is"] == "fact"
    all_of_it = ask(symbols={"elf": elf})
    text, data, bss = map(int, subprocess.run(["arm-none-eabi-size", elf], capture_output=True, text=True, check=True).stdout.splitlines()[1].split()[:3])
    assert (all_of_it["flash"], all_of_it["ram"]) == (text + data, data + bss)
    assert all_of_it["largest"]["functions"][0]["name"] == "handle"


def test_traces_are_summaries_with_the_whole_in_a_file(ready):
    i = ready
    ask(input={"id": i, "uart": {"usart1": "N"}})
    calls = ask(trace={"id": i, "what": "calls", "seconds": 0.002})
    by = {f["function"]: f for f in calls["functions"]}
    assert by["fact"]["calls"] == 5 and by["SysTick_Handler"]["calls"] == 2
    assert by["fact"]["longest_us"] < 10
    p = ask(trace={"id": i, "what": "profile", "seconds": 0.002})
    assert p["functions"][0]["function"] == "main" and p["functions"][0]["own_pct"] > 95       # it polls
    ask(input={"id": i, "uart": {"usart1": "A"}})
    p = ask(trace={"id": i, "what": "peripherals", "only": ["usart1"], "seconds": 0.0005})
    rows = {r["register"]: r for r in p["registers"]}
    assert rows["Data"]["reads"] == 1 and rows["Data"]["writes"] == len("got a\r\n")
    assert rows["Data"]["last"] == "wrote 0xA" and set(rows["Data"]["from"]) == {"put", "main"}
    assert Path(p["file"]).is_file()
    n = ask(trace={"id": i, "what": "instructions", "seconds": 0.0002})
    assert n["functions"][0]["function"] == "main" and n["hottest"][0]["line"].startswith("debug_echo.c:")
    assert "can't load" in refused(snapshot={"id": i, "save": "late"})
    assert "at most 0.005" in refused(trace={"id": i, "what": "instructions", "seconds": 1})
    ask(close={"id": i})
    assert not Path(p["file"]).exists()


def test_a_profile_agrees_with_the_instructions_counted(ready):
    """The same stretch from a snapshot, profiled and then counted instruction by instruction, on both sides of an interrupt that
    takes a tenth of the time. Catches: the time after the last change of the stack left out (the file has no line for it)."""
    i = ready
    ask(memory={"id": i, "at": "load", "write": "80 0c 00 00"})
    ask(run={"id": i, "seconds": 0.0005})
    ask(snapshot={"id": i, "save": "here"})
    for start, seconds in ((0, 0.001), (0.0004, 0.0003), (0, 0.0002)):
        shares = {}
        for what in ("profile", "instructions"):
            ask(snapshot={"id": i, "load": "here"})
            if start:
                ask(run={"id": i, "seconds": start})
            r = ask(trace={"id": i, "what": what, "seconds": seconds})
            shares[what] = {f["function"]: f.get("own_pct", 100 * f.get("count", 0) / r["instructions"]) for f in r["functions"]}
            shares[what, "all"] = r["instructions"]
        assert shares["profile", "all"] == pytest.approx(shares["instructions", "all"], rel=0.02), shares
        assert next(f["with_calls_pct"] for f in r["functions"] if f["function"] == "main") == 100 if what == "profile" else True
        for f in ("main", "spin"):
            assert shares["profile"].get(f, 0) == pytest.approx(shares["instructions"].get(f, 0), abs=1.5), (start, seconds, f, shares)
    assert shares["profile"].get("spin", 0) == 0
    # begun inside the handler, ended in it: what ran under both is main, which the file has no name for
    ask(breakpoints={"id": i, "add": ["SysTick_Handler"]})
    ask(snapshot={"id": i, "load": "here"})
    ask(run={"id": i, "seconds": 0.01})
    p = ask(trace={"id": i, "what": "profile", "seconds": 0.005})
    rows = {f["function"]: f for f in p["functions"]}
    assert p["instructions"] == pytest.approx(100_000, rel=0.01) and rows["main"]["with_calls_pct"] == 100, p
    assert rows["main"]["own_pct"] == pytest.approx(100 - rows["spin"]["own_pct"] - rows["SysTick_Handler"]["own_pct"], abs=0.2)
    assert 80 < rows["main"]["own_pct"] < 95


def test_names_that_two_files_share_are_told_apart(tmp_path):
    """Catches: one of two static functions called init taken without a word, and the other one's address named nothing."""
    for f, n in (("a", 1), ("b", 2)):
        (tmp_path / f"{f}.c").write_text(f"static volatile int count = {n}; static __attribute__((noinline)) void init(void) {{ count++; }}\n"
                                         f"void run_{f}(void) {{ init(); }}\n")
    (tmp_path / "m.c").write_text("void run_a(void); void run_b(void); int main(void) { run_a(); run_b(); for (;;) { } }\n")
    elf = str(tmp_path / "two.elf")
    subprocess.run(["arm-none-eabi-gcc", "-mcpu=cortex-m4", "-mthumb", "-g", "-Og", "-nostdlib", "-Wl,-emain", "-o", elf, "a.c", "b.c", "m.c"], check=True, cwd=tmp_path)
    got = {s["name"]: s["address"] for s in ask(symbols={"elf": elf, "find": "init|count"})["symbols"]}
    assert set(got) == {"init@a.c", "init@b.c", "count@a.c", "count@b.c"} and len(set(got.values())) == 4
    assert ask(symbols={"elf": elf, "find": got["init@b.c"]})["is"] == "init@b.c"
    e = read_elf(elf)
    assert e.address("init@b.c+2") == int(got["init@b.c"], 16) + 2
    with pytest.raises(KeyError, match="say which, init@a.c or init@b.c"):
        e.address("init")
    # a global one keeps the plain name, and a file's name with a space in it can be typed
    (tmp_path / "my file.c").write_text("static volatile int count = 3; __attribute__((noinline)) void init(void) { count++; }\n")
    subprocess.run(["arm-none-eabi-gcc", "-mcpu=cortex-m4", "-mthumb", "-Og", "-nostdlib", "-Wl,-emain", "-o", elf, "a.c", "b.c", "m.c", "my file.c"],
                   check=True, cwd=tmp_path)
    e = read_elf(elf)
    assert {"init", "init@a.c", "init@b.c", "count@my_file.c"} <= set(e.symbols) and e.address("count@my_file.c+4") and e.name(e.address("init")) == "init"


def test_a_value_to_show_is_only_a_value():
    from kicad_mcp.sim.gdb_stub import _as_gdb_says as says

    class elf:
        symbols = dict.fromkeys(("count@a.c", "count@b.c", "st"))
    assert [says(v, elf) for v in ("st.count", "*p", "count@a.c", "&count@b.c", "count@a.c[2]")] == [
        "st.count", "*p", "'a.c'::count", "&'b.c'::count", "'a.c'::count[2]"]
    for bad in ("system(1)", "$_shell(\"ls\")", "count@a.c; shell ls", "a\nshell ls", "count@c.c", "x=1"):
        with pytest.raises(ValueError):
            says(bad, elf)


def test_a_snapshot_taken_on_a_breakpoint_goes_on_from_it(ready):
    i = ready
    ask(breakpoints={"id": i, "add": ["SysTick_Handler", "write:ticks"]})
    ask(run={"id": i, "seconds": 0.01})
    for act in ({"save": "s"}, {"load": "s"}):
        ask(snapshot={"id": i, **act})
        r = ask(run={"id": i, "seconds": 0.01})
        assert r["stopped"] == "breakpoint 2: write:ticks", (act, r)
        ask(snapshot={"id": i, "save": "w"})
        r = ask(run={"id": i, "seconds": 0.01})
        assert r["stopped"] == "breakpoint 1: SysTick_Handler" and r["t"] > 0.0009, (act, r)


def test_any_text_can_be_waited_for_and_any_of_several(ready):
    """The firmware's own words, made to say a check mark. Catches: a wait that only reads ASCII, the last wait of a port taking the
    place of the others."""
    s = R.session(ready)
    i = ready
    at = next(a for a in range(0x08000000, 0x08000400) if s.read("chip", a, 3) == b"ot ")
    ask(memory={"id": i, "at": hex(at), "write": "e2 9c 93"})
    ask(input={"id": i, "uart": {"usart1": "A"}})
    r = ask(run={"id": i, "until": ["uart:\u2713", "uart:never"], "seconds": 0.001})
    assert r["stopped"] == "chip.usart1 printed '\u2713'" and r["uart"]["usart1"].endswith("g\u2713"), r


def test_a_snapshot_goes_back_in_time_with_the_breakpoints(ready):
    i = ready
    ask(breakpoints={"id": i, "add": ["fact"]})
    ask(run={"id": i, "seconds": 0.002})
    before = ask(state={"id": i})
    ask(snapshot={"id": i, "save": "waiting"})
    assert words(i, "ticks") == [2]
    ask(run={"id": i, "seconds": 0.003})
    assert words(i, "ticks") == [5]
    back = ask(snapshot={"id": i, "load": "waiting"})
    assert (back["t"], back["cpu"]["pc"]) == (before["t"], before["cpu"]["pc"]) and words(i, "ticks") == [2]
    ask(input={"id": i, "uart": {"usart1": "N"}})
    r = ask(run={"id": i, "seconds": 0.002})
    assert r["stopped"] == "breakpoint 1: fact" and r["uart"] is not None
    assert "no snapshot 'x'" in refused(snapshot={"id": i, "load": "x"})


def test_two_chips_talk_over_a_link_that_can_be_cut(tmp_path):
    chip = {"elf": build(tmp_path), "platform": "stm32f4"}
    i = ask(open={"machines": {"a": chip, "b": chip}, "links": [{"type": "uart", "ends": ["a.usart1", "b.usart1"]}]})["id"]
    try:
        ask(run={"id": i, "seconds": 0.001})
        assert "which" in refused(input={"id": i, "uart": {"usart1": "Z"}})
        # a answers 'got z'; its letters are small, so b hears them and says nothing
        ask(input={"id": i, "uart": {"usart1": "Z"}, "machine": "a"})
        r = ask(run={"id": i, "seconds": 0.001})
        assert r["uart"] == {"a.usart1": "got z\n"}
        # b told to say something with a capital: a hears it only while the link is up
        for link, heard in ((True, "got g\n"), (False, None)):
            ask(input={"id": i, "link": {"uart1": link}})
            ask(memory={"id": i, "machine": "b", "at": "said", "write": "47"})
            ask(input={"id": i, "uart": {"usart1": "B"}, "machine": "b"})
            r = ask(run={"id": i, "seconds": 0.001})
            assert r["uart"]["b.usart1"].startswith("G") and r["uart"].get("a.usart1") == heard, (link, r["uart"])
    finally:
        ask(close={"id": i})


def test_the_log_counts_what_the_models_said(ready):
    """A write to an address with nothing at it is a warning of the bus; many of them are one line with a count."""
    i = ready
    ask(input={"id": i, "uart": {"usart1": "WWW"}})
    ask(run={"id": i, "seconds": 0.002})
    log = ask(log={"id": i, "find": "existing"})
    kind = log["kinds"][0]
    assert kind["level"] == "warning" and kind["count"] == log["messages"] == 3 * 40 and len(log["kinds"]) == 1, log
    assert "0xA100" in log["last"][-1]
    assert ask(log={"id": i, "find": "no such words"})["messages"] == 0
    assert "level must be one of" in refused(log={"id": i, "level": "loud"})


def test_a_board_of_a_bench_can_be_looked_into(tmp_path):
    """The bench owns its simulation: looking works there, moving its time is the bench's."""
    from kicad_mcp.sim import bench_tools as B
    pad = tmp_path / "gamepad"          # KiCad writes beside the board it opens
    shutil.copytree(GAMEPAD, pad)
    key = B.bench_open(str(pad / "board"), str(pad / "firmware" / "gamepad.elf"), run=False, open_browser=False)["id"]
    try:
        B.bench(key, run_s=0.01)
        assert words(key, "ms_ticks")[0] in (9, 10)
        assert ask(stack={"id": key})["frames"][-1]["call"].startswith(("main", "Reset"))
        assert "bench" in refused(run={"id": key})
        assert "bench" in refused(memory={"id": key, "at": "ms_ticks", "write": "00"})
    finally:
        B.bench_close(key)


def test_wrong_names_say_what_there_is(tmp_path, ready):
    assert "stm32f4" in refused(open={"elf": build(tmp_path), "platform": "stm32f407vg"})
    assert "no symbol" in refused(breakpoints={"id": ready, "add": ["nowhere"]})
    assert "did you mean" in refused(run={"id": ready, "second": 1}).lower()
    assert "no open simulation" in refused(run={"id": "r999"})
    assert "stm32f4" in json.loads("".join(b.text for b in asyncio.run(mcp.call_tool("list", {"renode_platforms": {"match": "f4"}}))))["cpus"]


def test_without_renode_the_answer_says_how_to_get_it(tmp_path, monkeypatch):
    elf = build(tmp_path)
    monkeypatch.setenv("RENODE", str(tmp_path / "gone"))
    monkeypatch.setenv("PATH", "")
    assert "renode" in refused(open={"elf": elf, "platform": "stm32f4"}).lower()
    assert not R.sessions()


SERVER = f"""
import sys
sys.path.insert(0, {str(HERE.parent)!r})        # KiCad's Windows python ignores PYTHONPATH
""" + """
import asyncio, json, time
from kicad_mcp.app import mcp
import kicad_mcp
print("".join(b.text for b in asyncio.run(mcp.call_tool("renode", {"open": {"elf": sys.argv[1], "platform": "stm32f4"}}))), flush=True)
from kicad_mcp.sim import renode_session as R
s = next(iter(R.sessions().values()))
print(s.renode.p.pid, flush=True)
if sys.argv[2] == "wait":
    time.sleep(60)
"""


def _alive(pid: int) -> bool:
    if os.name == "nt":
        return str(pid) in subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True).stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    return not stat.is_file() or stat.read_text().rsplit(")", 1)[1].split()[0] != "Z"


@pytest.mark.parametrize("how", ["ends", "is killed"])
def test_no_simulation_outlives_the_server(tmp_path, how):
    """Catches: a Renode of some hundred MB left behind when the client drops the server, also without a chance to clean up."""
    # stderr is named: on Windows the test run's own handle can be gone by now, closed by a library that an earlier test loaded
    with open(tmp_path / "said.txt", "w", encoding="utf-8") as said:
        p = subprocess.Popen([sys.executable, "-c", SERVER, build(tmp_path), "wait" if how == "is killed" else "end"], stdout=subprocess.PIPE,
                             stderr=said, text=True)
    with p, contextlib.closing(p.stdout):
        try:
            assert json.loads(p.stdout.readline() or "{}").get("id"), (tmp_path / "said.txt").read_text(encoding="utf-8", errors="replace")
            pid = int(p.stdout.readline())
            if how == "is killed":
                assert _alive(pid)
                p.send_signal(signal.SIGTERM if os.name == "nt" else signal.SIGKILL)
            p.wait(30)
            end = time.monotonic() + 15
            while _alive(pid) and time.monotonic() < end:
                time.sleep(0.2)
            assert not _alive(pid)
        finally:
            p.kill()


# ----------------------------------------------------------------------------- the summaries, without Renode
def test_summaries_of_a_calls_file(tmp_path):
    ev = [("B", "main", 0), ("B", "f (entry)", 100), ("E", "", 110), ("B", "f (entry)", 120), ("E", "", 125), ("E", "", 130)]
    text = json.dumps([{"ph": p, "name": n, "ts": t, "tid": 1} for p, n, t in ev])
    r = T.summarise_calls(text, 90)
    assert r["functions"] == [{"function": "main", "calls": 0, "total_us": 40.0, "longest_us": 40.0},
                              {"function": "f", "calls": 2, "total_us": 15.0, "longest_us": 10.0}]
    cut = T.summarise_calls(text[:text.rfind("{") + 9], 90)         # the size limit cuts in the middle of an event
    assert [f["function"] for f in cut["functions"]] == ["f"] and cut["not_returned"] == ["main"]


def test_a_call_inside_itself_is_counted_once():
    ev = [("B", "f (entry)", 0), ("B", "f (entry)", 2), ("E", "", 5), ("E", "", 10)]
    r = T.summarise_calls(json.dumps([{"ph": p, "name": n, "ts": t, "tid": 1} for p, n, t in ev]))
    assert r["functions"] == [{"function": "f", "calls": 2, "total_us": 10.0, "longest_us": 10.0}]


def test_summary_of_a_profile():
    """f runs when it starts, called by main: what Renode's file says without a name is f, and after its return main."""
    text = " 1000030\nf;g (entry) 60\n 5\n 1\nmain;h (entry) 2\n"
    r = T.summarise_profile(text, 1000000, ("f", "main"), 100, ("k", "main"))
    assert r["instructions"] == 100
    rows = {f["function"]: (f["own_pct"], f["with_calls_pct"]) for f in r["functions"]}
    assert rows == {"g": (60, 60), "f": (35, 95), "main": (1, 100), "h": (2, 2), "k": (2, 2)}


def test_an_elf_without_debug_lines_still_has_names(tmp_path):
    e = read_elf(build(tmp_path))
    assert e.name(e.symbols["fact"].address + 2) == "fact+0x2" and e.debug
    with pytest.raises(ValueError):
        read_elf(__file__)


def test_a_gdb_that_cannot_start_is_passed_over(tmp_path, monkeypatch):
    """Catches the gdb of Arm's own toolchain, which lacks a library on newer Linux systems, taken before one that works."""
    elf = read_elf(Path(__file__).parents[1] / "examples/gamepad-two-stick/firmware/gamepad.elf")
    for name, code in (("arm-none-eabi-gdb", 127), ("gdb-multiarch", 0)):
        at = tmp_path / (name + (".bat" if os.name == "nt" else ""))
        at.write_text(f"@exit /b {code}\n" if os.name == "nt" else f"#!/bin/sh\nexit {code}\n", encoding="utf-8")
        at.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))
    assert Path(elf.tool("gdb")).stem == "gdb-multiarch"
    (tmp_path / Path(elf.tool("gdb")).name).unlink()
    assert elf.tool("gdb") is None
