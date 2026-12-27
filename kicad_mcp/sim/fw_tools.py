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
# name on PATH: (what it is for, install on Windows, install on Debian / Ubuntu, folders to look in beside PATH). Another program is another
# entry. {home}, {local}, {files}, {pio} and {arduino} stand for the folders of _roots
PROGRAMS = {
    "arm-none-eabi-gcc": ("compiles for STM32, RP2040 and other Arm chips", "winget install Arm.GnuArmEmbeddedToolchain",
                          APT + "gcc-arm-none-eabi libnewlib-arm-none-eabi libstdc++-arm-none-eabi-newlib",
                          ["{files}/Arm GNU Toolchain arm-none-eabi/*/bin", "{files}/GNU Arm Embedded Toolchain/*/bin", "{home}/.pico-sdk/toolchain/*/bin",
                           "C:/ST/STM32CubeCLT*/GNU-tools-for-STM32/bin", "{pio}/packages/toolchain-gccarmnoneeabi*/bin",
                           "{arduino}/packages/*/tools/arm-none-eabi-gcc/*/bin"]),
    "avr-gcc": ("compiles for ATmega and ATtiny", "winget install ZakKemble.avr-gcc (or the Arduino IDE with its AVR boards)",
                APT + "gcc-avr avr-libc", ["{arduino}/packages/arduino/tools/avr-gcc/*/bin", "{pio}/packages/toolchain-atmelavr*/bin"]),
    "make": ("builds a folder with a Makefile", "winget install ezwinports.make", APT + "make", []),
    "cmake": ("builds a folder with a CMakeLists.txt, as Pico SDK projects are", "winget install Kitware.CMake", APT + "cmake",
              ["{files}/CMake/bin", "{home}/.pico-sdk/cmake/*/bin"]),
    "ninja": ("does CMake's work", "winget install Ninja-build.Ninja", APT + "ninja-build", ["{home}/.pico-sdk/ninja/*"]),
    "pio": ("builds a PlatformIO project", "python -m pip install platformio (or its extension for VS Code)", "pipx install platformio",
            ["{pio}/penv/Scripts", "{pio}/penv/bin", "{home}/.local/bin"]),
    "arduino-cli": ("builds an Arduino sketch; then once `arduino-cli core install arduino:avr`, or your board's core",
                    "winget install ArduinoSA.CLI", "https://arduino.github.io/arduino-cli/latest/installation/",
                    [f"{{{root}}}/{d}" for root in ("files", "local") for d in ("Arduino CLI", "Programs/Arduino CLI", "Arduino IDE/resources/app/lib/backend/resources",
                                                                               "Programs/Arduino IDE/resources/app/lib/backend/resources")]),
}
OTHER_NAMES = {"make": ("gmake", "mingw32-make"), "pio": ("platformio",)}
PICO_SDK = ("PICO_SDK_PATH", "the Pico SDK, for RP2040 projects",
            "git clone --branch 2.1.1 https://github.com/raspberrypi/pico-sdk, in it `git submodule update --init`, and set "
            "PICO_SDK_PATH to that folder (or install the Raspberry Pi Pico extension of VS Code)")


def _roots() -> dict[str, list[Path]]:
    home, env = Path.home(), os.environ
    local = Path(env.get("LOCALAPPDATA") or home)
    return {"home": [home], "local": [local], "files": [Path(env[k]) for k in ("ProgramFiles", "ProgramFiles(x86)") if env.get(k)],
            "pio": [Path(env.get("PLATFORMIO_CORE_DIR") or home / ".platformio")],
            "arduino": [local / "Arduino15", home / ".arduino15", home / "Library/Arduino15"]}


def _places(name: str) -> list[Path]:
    """Folders that may hold the program, the newest version of each installer's first."""
    roots, found = _roots(), []

    def version(p: Path):
        return [int(n) for n in re.findall(r"\d+", str(p))]
    for place in PROGRAMS[name][3]:
        m = re.match(r"\{(\w+)\}/(.*)", place)
        for root, pattern in [(r, m[2]) for r in roots[m[1]]] if m else [(Path(place[:3]), place[3:])]:
            try:
                found += sorted((p for p in root.glob(pattern) if p.is_dir()), key=version, reverse=True)
            except OSError:             # a folder we may not look into
                pass
    return found


def find(name: str) -> str | None:
    """The full path of a program of PROGRAMS, or None."""
    names = (name, *OTHER_NAMES.get(name, ()))
    return (next((w for n in names if (w := shutil.which(n))), None)
            or next((w for d in _places(name) for n in names if (w := shutil.which(n, path=str(d)))), None))


def how_to_install(name: str) -> str:
    what, windows, linux, _ = PROGRAMS[name]
    return f"{name} ({what}) isn't on this computer. Windows: {windows}. Debian or Ubuntu: {linux}. Then start boardman again"


def need(name: str) -> str:
    """The full path of a program, or an error that says how to install it. name may also be one the caller names: another program
    on PATH, or a path."""
    exe = find(name) if name in PROGRAMS else shutil.which(name)
    if not exe and name not in PROGRAMS:
        raise FileNotFoundError(f"no program {name} on this computer: give its whole path, or a name that is on PATH")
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


# what a compiler says when Debian's or Ubuntu's package of a library beside it isn't installed -> what is missing, the package. Arm's own
# toolchain for Windows, macOS and Linux has them all
LIBRARIES = [
    (r"fatal error: (?:c(?:std\w+|assert|math|errno|limits|ctype|time|float)|algorithm|array|atomic|functional|memory|new|string|type_traits|utility|vector): No such file",
     "the C++ library for arm-none-eabi-gcc", APT + "libstdc++-arm-none-eabi-newlib"),
    (r"cannot read spec file '?(?:nano|nosys)\.specs|fatal error: (?:std\w+|string|math)\.h: No such file|cannot find -l(?:c|m|c_nano|nosys)\b",
     "the C library for arm-none-eabi-gcc", APT + "libnewlib-arm-none-eabi"),
]


def missing_library(output: str) -> str | None:
    """What to install when a build's output says that the ARM compiler has no C or C++ library, else None."""
    if "arm-none-eabi" not in output:
        return None
    return next((f"{what} isn't on this computer. Debian or Ubuntu: {how}" for pattern, what, how in LIBRARIES if re.search(pattern, output)), None)


def missing_for(family: str) -> list[str]:
    """What a new project for this family of chips can't be compiled without and isn't here, each with how to install it."""
    names = {"stm32": ("arm-none-eabi-gcc",), "avr": ("avr-gcc",), "rp2040": ("arm-none-eabi-gcc", "cmake")}[family]
    out = [how_to_install(n) for n in names if not find(n)]
    if family == "rp2040" and pico_sdk() is None:
        try:
            need_pico_sdk()
        except FileNotFoundError as e:
            out.append(str(e))
    return out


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

