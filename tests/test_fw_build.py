"""Compiling someone's own firmware folder: a Makefile, CMake, PlatformIO, an Arduino sketch, and what is said when it goes wrong.

Each builds with the real tools and, where a simulator has the chip, the ELF runs in it. The expected sizes are the toolchain's own
`size`, the expected errors are planted on known lines.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
import fw_boards as B
from kicad_mcp.sim import fw_build, fw_tools, fwsim
from kicad_mcp.sim.firmware import run_firmware
from kicad_mcp.sim.fw_create import create_firmware

HERE = Path(__file__).resolve().parent
AVR_BLINK = '''#include <avr/io.h>
#include <util/delay.h>
#include "note.h"
int main(void)
{
    DDRD |= _BV(PD7);
    UCSR0A = _BV(U2X0);
    UBRR0 = 34;             /* 57600 at 16 MHz */
    UCSR0B = _BV(TXEN0);
    for (const char *c = NOTE; *c; c++) {
        while (!(UCSR0A & _BV(UDRE0))) {}
        UDR0 = *c;
    }
    for (;;) {
        PIND = _BV(PD7);
        _delay_ms(100);
    }
}
'''
MAKEFILE = '''CC = avr-gcc
NOTE ?= made
all: out/blink.elf
out/blink.elf: main.c note.h
\t@mkdir -p out
\t$(CC) -mmcu=atmega328p -DF_CPU=16000000UL -Os -Wall $(EXTRA) main.c -o $@
second: all
\tcp out/blink.elf out/second.elf
'''


@pytest.fixture(scope="module", autouse=True)
def _tidy():
    yield
    B.clean()


def need(*programs):
    if gone := [p for p in programs if not fw_tools.find(p)]:
        raise unittest.SkipTest(f"not on this computer: {', '.join(gone)}")


def folder(files: dict, name: str = "fw") -> Path:
    d = Path(tempfile.mkdtemp(dir=B.DIR)) / name
    for n, text in files.items():
        (d / n).parent.mkdir(parents=True, exist_ok=True)
        (d / n).write_text(text, encoding="utf-8", newline="\n")
    return d


def uno() -> str:
    return B.once("uno", lambda: B.board("MCU_Microchip_ATmega:ATmega328P-A", "ATmega328P-AU", {"LED_R": "PD7", "MCU_TX": "PD1", "MCU_RX": "PD0"},
                                         {"Y1": ("Device:Crystal", "16MHz")}, {"X1": "U1.PB6 Y1.1", "X2": "U1.PB7 Y1.2"}))


def blinks_and_says(out: dict, said: str):
    assert out["build"]["ok"] and out["errors"] == [] and out["uart"] == {"usart0": said}, out
    t = [e["t"] for e in out["leds"] if e["led"] == "D1"]
    assert len(t) >= 3 and all(abs(b - a - 0.1) < 0.002 for a, b in zip(t, t[1:])), t


def test_a_makefile_folder_runs_on_the_board():
    """With an argument, an edited source and a target. Catches: a stale ELF run, the target or arguments dropped, sizes unlike avr-size's."""
    need("make", "avr-gcc")
    fwsim.find_package("avr8js")
    d = folder({"main.c": AVR_BLINK, "note.h": '#define NOTE "one\\n"\n', "Makefile": MAKEFILE})
    out = run_firmware(uno(), str(d), seconds=0.45)
    blinks_and_says(out, "one\n")
    assert out["build"]["kind"] == "make" and out["pins"]["passed"] is None and "no pin file" in out["pins"]["why"]
    text = subprocess.run([shutil.which("avr-size", path=str(Path(fw_tools.find("avr-gcc")).parent)) or "avr-size", out["build"]["elf"]], capture_output=True, text=True, check=True).stdout
    code, data, bss = map(int, text.splitlines()[1].split()[:3])
    assert out["build"]["flash"] == {"used": code + data, "of": 32768, "percent": round(100 * (code + data) / 32768, 1)} and out["build"]["ram"]["used"] == data + bss
    out = run_firmware(uno(), str(d), seconds=0.45, build={"files": {"note.h": '#define NOTE "two\\n"\n'}, "args": ["EXTRA=-DUNUSED"]})
    blinks_and_says(out, "two\n")
    assert "-DUNUSED" in Path(out["build"]["log"]).read_text(encoding="utf-8")
    several = run_firmware(elf=str(d), build={"only": True, "target": "second", "args": ["-B"]})["build"]
    assert several["ok"] and len(several["elf"]) == 2
    with pytest.raises(ValueError, match="several programs"):
        run_firmware(uno(), str(d), build={"target": "second", "args": ["-B"]})


def test_a_source_edited_right_after_a_build_is_newer_in_whole_seconds():
    """make on Windows compares no finer. Catches: the program of before the edit run again, with its build called ok."""
    for ahead in (0, 0, 0.02):          # Python's clock on Windows steps by 16 ms, a file's time doesn't: it can be later than now
        d = folder({"main.c": "", "build/fw.elf": ""})
        elf = d / "build" / "fw.elf"
        os.utime(elf, (time.time() + ahead,) * 2)
        fw_build.write_files(d, {"note.h": ""})
        assert int((d / "note.h").stat().st_mtime) > int(elf.stat().st_mtime)


def test_errors_and_warnings_have_their_file_and_line():
    """A compile error, a warning, an undefined function, a full flash and a broken Makefile. Catches: an error with no place, the
    linker's error lost behind 'collect2', a failure told as success."""
    need("make", "avr-gcc")
    broken = AVR_BLINK.replace("UDR0 = *c;", "UDR0 = *d;").replace("    DDRD", "    int left;\n    DDRD")
    d = folder({"main.c": broken, "note.h": '#define NOTE ""\n', "Makefile": MAKEFILE})
    b = run_firmware(elf=str(d), build={"only": True})["build"]
    assert not b["ok"] and b["elf"] is None and "flash" not in b, b
    assert [(e["file"], e["line"]) for e in b["errors"]] == [("main.c", 13)] and "'d' undeclared" in b["errors"][0]["text"], b
    assert [(w["file"], w["line"], w["flag"]) for w in b["warnings"]] == [("main.c", 6, "-Wunused-variable")], b
    b = run_firmware(elf=str(d), build={"only": True, "files": {"main.c": AVR_BLINK.replace("_delay_ms(100)", "missing_one()")}})["build"]
    assert any("undefined reference to 'missing_one'" in e["text"] and e.get("file", "main.c") == "main.c" for e in b["errors"]), b
    b = run_firmware(elf=str(d), build={"only": True, "files": {"main.c": AVR_BLINK + "const __flash char big[40000] = {1};\nconst __flash char *use(void) { return big; }\n"},
                                        "args": ["EXTRA=-Wl,--defsym=__TEXT_REGION_LENGTH__=32K -u use"]})["build"]
    assert not b["ok"] and any("overflowed by" in e["text"] or "will not fit" in e["text"] or "too large" in e["text"] for e in b["errors"]), b
    (d / "Makefile").write_text("all:\n        cc\n", encoding="utf-8")
    b = run_firmware(elf=str(d), build={"only": True})["build"]
    assert b["errors"] == [{"file": "Makefile", "line": 2, "text": "missing separator."}] or "missing separator" in b["errors"][0]["text"], b


def test_a_failure_in_words_of_its_own_is_shown():
    """A script of the project fails and make adds its closing line. Catches: 'Error 1' given as the whole reason."""
    need("make")
    d = folder({"Makefile": "all:\n\t@echo the board file is out of date\n\t@exit 3\n"})
    b = run_firmware(elf=str(d), build={"only": True})["build"]
    assert not b["ok"] and any("the board file is out of date" in ln for ln in b["output"]), b


def test_a_cmake_folder_with_presets_as_cubemx_writes_them():
    """Bare CMake for an STM32F072 with its toolchain in a file, two presets, and a second program for tools. Catches: the host's
    compiler taken, the wrong preset built, a library or the SDK's own program given as the firmware."""
    need("cmake", "ninja", "arm-none-eabi-gcc")
    d = folder({
        "CMakeLists.txt": 'cmake_minimum_required(VERSION 3.20)\nproject(hello C)\nadd_library(part STATIC part.c)\nadd_executable(hello.elf fw.c)\n'
                          'target_link_libraries(hello.elf part)\n',
        "arm.cmake": "set(CMAKE_SYSTEM_NAME Generic)\nset(CMAKE_SYSTEM_PROCESSOR arm)\nset(CMAKE_C_COMPILER arm-none-eabi-gcc)\nset(CMAKE_TRY_COMPILE_TARGET_TYPE STATIC_LIBRARY)\n"
                     'set(CMAKE_C_FLAGS_INIT "-mcpu=cortex-m0 -mthumb -Os -Wall -ffreestanding")\n'
                     'set(CMAKE_EXE_LINKER_FLAGS_INIT "-nostdlib -T ${CMAKE_CURRENT_LIST_DIR}/link.ld")\n',
        "CMakePresets.json": json.dumps({"version": 3, "configurePresets": [
            {"name": "base", "hidden": True, "generator": "Ninja", "toolchainFile": "${sourceDir}/arm.cmake", "binaryDir": "${sourceDir}/build/${presetName}"},
            {"name": "Debug", "inherits": "base", "cacheVariables": {"CMAKE_C_FLAGS": "-mcpu=cortex-m0 -mthumb -Os -DNOTE=68"}},
            {"name": "Release", "inherits": "base", "cacheVariables": {"CMAKE_C_FLAGS": "-mcpu=cortex-m0 -mthumb -Os -DNOTE=82"}}]}),
        "link.ld": "SECTIONS { . = 0x08000000; .text : { KEEP(*(.vectors)) *(.text*) *(.rodata*) } . = 0x20000000; .bss : { *(.bss*) *(COMMON) } }\n",
        "part.c": "volatile unsigned *const usart = (unsigned *)0x40013800;\nvoid say(char c) { usart[10] = c; }\n",
        "fw.c": "void say(char c);\nstatic void reset(void)\n{\n    *(volatile unsigned *)0x40021014 |= 1 << 17; *(volatile unsigned *)0x40021018 |= 1 << 14;\n"
                "    *(volatile unsigned *)0x40013800 = 13;\n    say(NOTE);\n    for (;;) {}\n}\n"
                '__attribute__((section(".vectors"), used)) static void *const vectors[] = {(void *)0x20001000, reset};\n'})
    sch = B.once("f072", lambda: B.board("MCU_ST_STM32F0:STM32F072CBTx", "STM32F072CBT6", {"MCU_TX": "PA9", "LED_R": "PA5"}))
    out = run_firmware(sch, str(d), seconds=0.01)
    assert out["build"]["kind"] == "CMake" and out["uart"] == {"usart1": "D"} and out["build"]["elf"].endswith("hello.elf"), out
    out = run_firmware(sch, str(d), seconds=0.01, build={"target": "Release"})
    assert out["uart"] == {"usart1": "R"} and "Release" in out["build"]["elf"], out
    b = run_firmware(elf=str(d), build={"only": True, "target": "Relaese"})["build"]
    assert not b["ok"] and "Relaese" in b["errors"][0]["text"], b
    b = run_firmware(elf=str(d), build={"only": True, "files": {"part.c": "void say(char c) { usart[10] = c; }\n"}})["build"]
    assert not b["ok"] and [(e["file"], e["line"]) for e in b["errors"]] == [("part.c", 1)], b
    (d / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.20)\nproject(hello C)\nadd_executable(x nothere.c)\n", encoding="utf-8")
    b = run_firmware(elf=str(d), build={"only": True})["build"]
    assert not b["ok"] and b["errors"][0]["file"] == "CMakeLists.txt" and b["errors"][0]["line"] == 3 and "nothere.c" in b["errors"][0]["text"], b


def test_a_program_for_this_computer_is_not_taken_for_firmware():
    """CMake without a toolchain file. Catches: the host's program run as the board's, or its size held against the chip's."""
    need("cmake", "ninja", "gcc")
    if os.name == "nt":
        raise unittest.SkipTest("this computer's programs are not ELF files")
    d = folder({"CMakeLists.txt": "cmake_minimum_required(VERSION 3.20)\nproject(hello C)\nadd_executable(hello main.c)\n", "main.c": "int main(void) { return 0; }\n"})
    b = run_firmware(elf=str(d), build={"only": True})["build"]
    assert not b["ok"] and b["elf"] is None and "for this computer, not for a chip" in b["why"], b


def test_any_other_build_is_a_command():
    """A folder that no entry knows, built by the project's own script, as Zephyr's west or ESP-IDF's idf.py would be. Catches: a build
    system that needs a change here, a failing command told as success, `command` mixed with what it replaces."""
    need("make", "avr-gcc")
    fwsim.find_package("avr8js")
    d = folder({"main.c": AVR_BLINK, "note.h": '#define NOTE "own\\n"\n', "rules.mk": MAKEFILE})
    with pytest.raises(ValueError, match="holds nothing that says how to build it"):
        run_firmware(uno(), str(d), seconds=0.45)
    out = run_firmware(uno(), str(d), seconds=0.45, build={"command": ["make", "-f", "rules.mk"]})
    blinks_and_says(out, "own\n")
    assert out["build"]["kind"] == "command"
    b = run_firmware(elf=str(d), build={"only": True, "command": ["make", "-f", "nothere.mk"]})["build"]
    assert not b["ok"] and b["errors"], b
    for bad, kind in (({"command": ["no-such-program"]}, FileNotFoundError), ({"command": ["make"], "target": "x"}, ValueError), ({"command": []}, ValueError)):
        with pytest.raises(kind, match="command"):
            run_firmware(elf=str(d), build={"only": True, **bad})


def test_another_compiler_is_named_by_the_caller():
    """The same created project with the avr-gcc that Arduino or PlatformIO brought, beside the one on PATH. Catches: the usual compiler
    used in silence in place of the one named, by a created project or by a folder that names its own."""
    need("avr-gcc")
    others = [w for d in fw_tools._places("avr-gcc") if (w := shutil.which("avr-gcc", path=str(d))) and w != shutil.which("avr-gcc")]
    if not others:
        raise unittest.SkipTest("only one avr-gcc on this computer")
    made = create_firmware(uno())
    for compiler in (None, others[0]):
        out = run_firmware(uno(), made["dir"], seconds=0.1, build={"compiler": compiler} if compiler else None)
        assert out["build"]["ok"] and "ready" in out["uart"]["usart0"], out
        first = Path(out["build"]["log"]).read_text(encoding="utf-8").splitlines()[0]
        assert (others[0] in first) == bool(compiler), first
    with pytest.raises(FileNotFoundError, match="no program nothere-gcc"):
        run_firmware(elf=made["dir"], build={"only": True, "compiler": "nothere-gcc"})
    with pytest.raises(ValueError, match="isn't supported for a make folder"):
        run_firmware(elf=str(folder({"Makefile": "all:\n"})), build={"only": True, "compiler": others[0]})


SKETCH = '''const int led = 7;
void setup() { pinMode(led, OUTPUT); Serial.begin(57600); Serial.print(greeting()); }
void loop() { digitalWrite(led, !digitalRead(led)); delay(100); }
const char *greeting() { return "sketch"; }
'''


def test_an_arduino_sketch_runs_on_the_board():
    """Compiled by arduino-cli for an Uno: `greeting` is used before it is written, which only Arduino's own build allows.
    Catches: a sketch compiled as plain C++, its board not asked for."""
    need("arduino-cli")
    installed = subprocess.run([fw_tools.find("arduino-cli"), "core", "list"], capture_output=True, text=True, check=False).stdout
    if "arduino:avr" not in installed:
        raise unittest.SkipTest("arduino-cli has no arduino:avr core")
    d = folder({"hello.ino": SKETCH}, "hello")
    with pytest.raises(ValueError, match="arduino:avr:uno"):
        run_firmware(uno(), str(d))
    out = run_firmware(uno(), str(d), seconds=0.45, build={"target": "arduino:avr:uno"})
    blinks_and_says(out, "sketch")
    b = run_firmware(elf=str(d), build={"only": True, "target": "arduino:avr:uno", "files": {"hello.ino": SKETCH.replace("led, OUTPUT", "lid, OUTPUT")}})["build"]
    assert not b["ok"] and (b["errors"][0]["file"], b["errors"][0]["line"]) == ("hello.ino", 2) and "lid" in b["errors"][0]["text"], b


def test_a_platformio_folder_runs_on_the_board():
    """Two environments, the second one chosen. PlatformIO fetches its compiler the first time. Catches: the first environment's ELF run."""
    need("pio")
    d = folder({"platformio.ini": "[env]\nplatform = atmelavr@5.1.0\nboard = uno\n[env:first]\nbuild_flags = -DNOTE='\"first\"'\n[env:other]\nbuild_flags = -DNOTE='\"other\"'\n",
                "src/main.c": AVR_BLINK.replace('#include "note.h"\n', "")})
    out = run_firmware(uno(), str(d), seconds=0.45, build={"target": "other", "timeout_s": 900})
    blinks_and_says(out, "other")
    assert out["build"]["kind"] == "PlatformIO"


# ----------------------------------------------------------------------------- what is refused, and what is missing
def test_only_the_named_folder_is_built():
    """Catches: a Makefile above or below the folder run without being asked for."""
    d = folder({"deep/Makefile": "all:\n\techo ran > ../../ran\n", "README": "x"})
    (d.parent / "Makefile").write_text("all:\n\techo ran > ran\n", encoding="utf-8")
    with pytest.raises(ValueError, match="nothing that says how to build it.*Such a file is in deep: name that folder"):
        run_firmware(elf=str(d), build={"only": True})
    assert not list(d.parent.rglob("ran"))


def test_files_writes_sources_in_the_project_and_nothing_else():
    """Catches: a path out of the folder, a build script written by a call that should only give sources, half of a refused call done."""
    d = folder({"Makefile": "all:\n"})
    before = sorted(p.name for p in d.parent.rglob("*"))
    for name in ("../out.c", "/tmp/out.c", "Makefile", "CMakeLists.txt", "x.ld", "sub/../../y.c", "a.py"):
        with pytest.raises(ValueError, match="files: "):
            run_firmware(elf=str(d), build={"only": True, "files": {"ok.c": "", name: "x"}})
    assert sorted(p.name for p in d.parent.rglob("*")) == before
    for bad, kind in (({"fils": {}}, ValueError), ({"args": "x"}, TypeError), ({"only": 1}, TypeError), ({"timeout_s": 0}, ValueError), ({"timeout_s": True}, TypeError)):
        with pytest.raises(kind, match="build: "):
            run_firmware(elf=str(d), build=bad)


def test_a_missing_compiler_says_how_to_install_it(monkeypatch):
    """Catches: a bare FileNotFoundError, or a server that needs a compiler to do boards (it is only looked for when asked)."""
    monkeypatch.setenv("PATH", "")
    for place in ("HOME", "USERPROFILE", "LOCALAPPDATA", "PLATFORMIO_CORE_DIR", "ProgramFiles", "ProgramFiles(x86)"):
        monkeypatch.setenv(place, str(B.DIR / "nothing"))
    monkeypatch.setattr(fw_tools, "_places", lambda name, real=fw_tools._places: [p for p in real(name) if str(B.DIR) in str(p)])
    for name in fw_tools.PROGRAMS:
        with pytest.raises(FileNotFoundError, match=f"{name} .*isn't on this computer. Windows: .*Debian or Ubuntu: "):
            fw_tools.need(name)
    d = folder({"boardman.json": '{"compiler": "arm-none-eabi-gcc"}', "src/main.c": "int main(void) { return 0; }\n"})
    with pytest.raises(FileNotFoundError, match="winget install Arm.GnuArmEmbeddedToolchain.*apt install gcc-arm-none-eabi"):
        run_firmware(elf=str(d), build={"only": True})


def test_what_a_pico_project_lacks_is_told(monkeypatch, tmp_path):
    """No Pico SDK, and then an ARM compiler without its C++ library, as Ubuntu installs it. Catches: CMake's "PICO_SDK_PATH does not name the
    Pico SDK" or "cstdlib: No such file" with nothing said of where to get them; create silent; a project with an SDK of its own refused."""
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(fw_tools, "need", lambda name: sys.executable)
    monkeypatch.delenv("PICO_SDK_PATH", raising=False)
    (tmp_path / "CMakeLists.txt").write_text("include(pico_sdk_import.cmake)\n", encoding="utf-8")
    with pytest.raises(FileNotFoundError, match="git clone .*pico-sdk.*PICO_SDK_PATH"):
        fw_build.build(str(tmp_path))
    assert not fw_build.build(str(tmp_path), {"args": ["-DPICO_SDK_PATH=elsewhere"]})["ok"]     # it is tried, and here fails
    made = create_firmware(B.board("MCU_RaspberryPi:RP2040", "RP2040", {"LED_R": "GPIO25"}), str(tmp_path / "p"))
    assert any("git clone" in m for m in made["to_install"]), made
    say = "arm-none-eabi-g++ -c a.cpp\\na.cpp:1:10: fatal error: {}: No such file or directory\\ncompilation terminated."
    for header, package in (("cstdlib", "libstdc++-arm-none-eabi-newlib"), ("stdlib.h", "libnewlib-arm-none-eabi"), ("lvgl.h", None)):
        out = fw_build.build(str(tmp_path), {"command": [sys.executable, "-c", f"print('{say.format(header)}'); raise SystemExit(1)"]})
        assert not out["ok"] and (package in out["why"] if package else "apt install" not in out["why"]), out


def test_a_compiler_that_is_not_on_path_is_found_where_its_installer_put_it(monkeypatch):
    """Arduino's folder of tools, the newest version first. Catches: version 7 taken before 14 by the letters of its name."""
    home = Path(tempfile.mkdtemp(dir=B.DIR))
    name = "avr-gcc.exe" if os.name == "nt" else "avr-gcc"
    for v in ("7.3.0-atmel3.6.1-arduino7", "14.1.0-arduino1"):
        exe = home / "Arduino15" / "packages" / "arduino" / "tools" / "avr-gcc" / v / "bin" / name
        exe.parent.mkdir(parents=True)
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o755)
    monkeypatch.setenv("LOCALAPPDATA", str(home))
    monkeypatch.setenv("PATH", str(home))
    assert "14.1.0" in fw_tools.find("avr-gcc")
    assert "14.1.0" in fw_tools.environment()["PATH"]


def test_a_build_that_never_ends_is_stopped_with_what_it_started():
    """Catches: a hung build that hangs the server, a grandchild left running."""
    need("make")
    d = folder({"Makefile": f"all:\n\t@\"{Path(sys.executable).as_posix()}\" wait.py\n",
                "wait.py": "import os, time\nopen('pid', 'w').write(str(os.getpid()))\nprint('main.c:3:1: error: seen before the end', flush=True)\ntime.sleep(600)\n"})
    t = time.monotonic()
    b = run_firmware(elf=str(d), build={"only": True, "timeout_s": 4})["build"]
    assert time.monotonic() - t < 30 and not b["ok"] and "stopped after 4 s" in b["why"] and b["errors"][0]["text"] == "seen before the end", b
    pid = int((d / "pid").read_text())
    time.sleep(0.5)
    if os.name == "nt":
        alive = str(pid) in subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True, check=False).stdout
    else:
        stat = Path(f"/proc/{pid}/stat")
        alive = stat.exists() and stat.read_text().rsplit(")", 1)[1].split()[0] != "Z"
    assert not alive


def test_the_forms_that_tools_write_errors_in():
    """One line of each, as the tools print them, on Windows too. Catches: a drive's colon taken for the line number, notes and
    consequences counted as errors."""
    text = "\n".join([
        r"C:\fw\src\main.c:12:5: error: 'x' undeclared (first use in this function)", r"C:\fw\src\main.c:12:5: note: each undeclared identifier is reported once",
        "src/a.s:4: Error: bad instruction `movz r0'", "In file included from src/main.c:3:",
        r"c:/arm/bin/ld.exe: C:\Temp\cc1.o: in function `main':", r"C:\fw\src\main.c:20:(.text.main+0x4): undefined reference to `foo'",
        "/usr/lib/gcc/arm-none-eabi/13.2.1/../../../arm-none-eabi/bin/ld: region `FLASH' overflowed by 1234 bytes",
        "/usr/bin/arm-none-eabi-ld: warning: build/firmware.elf has a LOAD segment with RWX permissions",
        "collect2.exe: error: ld returned 1 exit status", "CMake Error at CMakeLists.txt:7 (find_package):", "  Could not find", "  package X.", "",
        "make: *** [Makefile:5: all] Error 1",
        "/usr/bin/ld: NOTE: This behaviour is deprecated and will be removed", "arm-none-eabi-gcc: error: vendor/x.c: No such file or directory"])
    errors, warnings, ends = fw_build.read_messages(text, Path("C:/fw") if os.name == "nt" else Path("/fw"))
    assert [(e.get("line"), e["text"]) for e in errors] == [
        (12, "'x' undeclared (first use in this function)"), (4, "bad instruction 'movz r0'"), (20, "undefined reference to 'foo'"),
        (None, "region 'FLASH' overflowed by 1234 bytes"), (7, "Could not find package X."), (None, "vendor/x.c: No such file or directory")], errors
    assert [w["text"] for w in warnings] == ["build/firmware.elf has a LOAD segment with RWX permissions"], warnings
    for make in ("make", r"C:\Program Files (x86)\GnuWin32\bin\make.EXE", "mingw32-make[1]"):
        assert fw_build.read_messages(make + ": *** No rule to make target 'x', needed by 'all'.  Stop.", Path("."))[2] == [{"text": "No rule to make target 'x', needed by 'all'."}], make
    spaced = r"C:/Program Files (x86)/Arm/bin/ld.exe: src/a.c:7: undefined reference to `foo'"
    assert fw_build.read_messages(spaced, Path("."))[0] == [{"file": "src/a.c", "line": 7, "text": "undefined reference to 'foo'"}]
