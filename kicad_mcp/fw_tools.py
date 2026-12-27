"""The programs that compile firmware: where they are on this computer, and how to install the ones that aren't.

PATH first, then the folders where the usual installers put them, since many are there without being on PATH: Arm's own
installer, STM32CubeCLT, the Arduino IDE, PlatformIO and the Raspberry Pi Pico extension for VS Code. Nothing is
installed or downloaded here.
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

APT = "sudo apt install "
# name on PATH: (what it is for, install on Windows, install on Debian / Ubuntu)
PROGRAMS = {
    "arm-none-eabi-gcc": ("compiles for STM32, RP2040 and other Arm chips", "winget install Arm.GnuArmEmbeddedToolchain",
                          APT + "gcc-arm-none-eabi libnewlib-arm-none-eabi libstdc++-arm-none-eabi-newlib"),
    "avr-gcc": ("compiles for ATmega and ATtiny", "winget install ZakKemble.avr-gcc (or the Arduino IDE with its AVR boards)",
                APT + "gcc-avr avr-libc"),
    "make": ("builds a folder with a Makefile", "winget install ezwinports.make", APT + "make"),
    "cmake": ("builds a folder with a CMakeLists.txt, as Pico SDK projects are", "winget install Kitware.CMake", APT + "cmake"),
    "ninja": ("does CMake's work", "winget install Ninja-build.Ninja", APT + "ninja-build"),
    "pio": ("builds a PlatformIO project", "python -m pip install platformio (or its extension for VS Code)", "pipx install platformio"),
    "arduino-cli": ("builds an Arduino sketch; then once `arduino-cli core install arduino:avr`, or your board's core",
                    "winget install ArduinoSA.CLI", "https://arduino.github.io/arduino-cli/latest/installation/"),
}
OTHER_NAMES = {"make": ("gmake", "mingw32-make"), "pio": ("platformio",)}
PICO_SDK = ("PICO_SDK_PATH", "the Pico SDK, for RP2040 projects",
            "git clone --branch 2.1.1 https://github.com/raspberrypi/pico-sdk, in it `git submodule update --init`, and set "
            "PICO_SDK_PATH to that folder (or install the Raspberry Pi Pico extension of VS Code)")


def _places(name: str) -> list[Path]:
    """Folders that may hold the program, the newest version first."""
    home, env = Path.home(), os.environ
    local, files = Path(env.get("LOCALAPPDATA") or home), [Path(env[k]) for k in ("ProgramFiles", "ProgramFiles(x86)") if env.get(k)]
    pio = Path(env.get("PLATFORMIO_CORE_DIR") or home / ".platformio")
    arduino = [local / "Arduino15", home / ".arduino15", home / "Library/Arduino15"]
    found: list[Path] = []

    def look(root: Path, pattern: str):
        def version(p: Path):
            return [int(n) for n in re.findall(r"\d+", str(p))]
        try:
            found.extend(sorted((p for p in root.glob(pattern) if p.is_dir()), key=version, reverse=True))
        except OSError:                 # a folder we may not look into
            pass
    if name == "arm-none-eabi-gcc":
        for root in files:
            look(root, "Arm GNU Toolchain arm-none-eabi/*/bin")
            look(root, "GNU Arm Embedded Toolchain/*/bin")
        look(home / ".pico-sdk/toolchain", "*/bin")
        look(Path("C:/ST"), "STM32CubeCLT*/GNU-tools-for-STM32/bin")
        look(pio / "packages", "toolchain-gccarmnoneeabi*/bin")
        for a in arduino:
            look(a / "packages", "*/tools/arm-none-eabi-gcc/*/bin")
    elif name == "avr-gcc":
        for a in arduino:
            look(a / "packages", "arduino/tools/avr-gcc/*/bin")
        look(pio / "packages", "toolchain-atmelavr*/bin")
    elif name == "pio":
        found += [pio / "penv" / "Scripts", pio / "penv" / "bin", home / ".local" / "bin"]
    elif name == "arduino-cli":
        for root in [*files, local / "Programs"]:
            found += [root / "Arduino CLI", root / "Arduino IDE/resources/app/lib/backend/resources"]
    elif name in ("cmake", "ninja"):
        found += [root / "CMake" / "bin" for root in files] if name == "cmake" else []
        look(home / ".pico-sdk" / name, "*/bin" if name == "cmake" else "*")
    return found


def find(name: str) -> str | None:
    """The full path of a program of PROGRAMS, or None."""
    names = (name, *OTHER_NAMES.get(name, ()))
    return (next((w for n in names if (w := shutil.which(n))), None)
            or next((w for d in _places(name) for n in names if (w := shutil.which(n, path=str(d)))), None))


def how_to_install(name: str) -> str:
    what, windows, linux = PROGRAMS[name]
    return f"{name} ({what}) isn't on this computer. Windows: {windows}. Debian or Ubuntu: {linux}. Then start boardman again"


def need(name: str) -> str:
    """The full path of a program, or an error that says how to install it."""
    exe = find(name)
    if not exe:
        raise FileNotFoundError(how_to_install(name))
    return exe


def pico_sdk() -> Path | None:
    """The Pico SDK: PICO_SDK_PATH, else the newest that the VS Code extension fetched."""
    v = os.environ.get("PICO_SDK_PATH")
    if v:
        return Path(v) if (Path(v) / "pico_sdk_init.cmake").is_file() else None
    kept = [p.parent for p in (Path.home() / ".pico-sdk" / "sdk").glob("*/pico_sdk_init.cmake")]
    return max(kept, key=lambda p: [int(n) for n in re.findall(r"\d+", p.name)], default=None)


def need_pico_sdk() -> Path:
    sdk = pico_sdk()
    if sdk is None:
        said = os.environ.get("PICO_SDK_PATH")
        raise FileNotFoundError((f"PICO_SDK_PATH={said} has no pico_sdk_init.cmake" if said else f"{PICO_SDK[1]}, isn't on this computer")
                                + f": {PICO_SDK[2]}. Then start boardman again")
    return sdk


def environment() -> dict:
    """What a build sees: our environment, with the programs found elsewhere on PATH too, and messages in English."""
    on_path = os.environ.get("PATH", "")
    extra = [str(Path(exe).parent) for name in PROGRAMS if not shutil.which(name) and (exe := find(name))]
    out = {**os.environ, "PATH": os.pathsep.join([on_path, *dict.fromkeys(extra)]), "LC_MESSAGES": "C", "LANGUAGE": "C",
           "GCC_COLORS": "", "CLICOLOR": "0", "NO_COLOR": "1", "PYTHONIOENCODING": "utf-8"}
    out.pop("LC_ALL", None)
    out.pop("PYTHONHOME", None)         # KiCad's Python on Windows; PlatformIO brings its own
    if sdk := pico_sdk():
        out["PICO_SDK_PATH"] = str(sdk)
    return out

