"""After install.py: starts the server as a client does, with an environment that knows nothing of what was installed, lists its tools and
does the jobs named. What a job lacks is installed on the way: this client says yes when the server asks, and prints what it was asked. With
--cannot-ask it is a client that can't put a question to its user. By hand, and in .github/workflows/setup.yml on computers that start empty.

    .venv/bin/python tests/setup_check.py --cannot-ask boards voltages lacking
    .venv/bin/python tests/setup_check.py boards firmware example avr pico projects extras chips fpga
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import ElicitResult

ROOT = Path(__file__).resolve().parents[1]
# what a desktop gives a program, and no more: none of the variables that install.py found values for
KEPT = ("PATH", "HOME", "USER", "LANG", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)", "SYSTEMROOT", "TEMP", "TMP", "COMSPEC",
        "PATHEXT", "NUMBER_OF_PROCESSORS", "HTTPS_PROXY", "SSL_CERT_FILE", "BOARDMAN_TOOLS")
LED_BOARD = """U1 MCU_ST_STM32F0:STM32F030F4Px STM32F030F4P6 -
J1 Connector_Generic:Conn_01x02 power Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical
R1 R 1k 0603
D1 LED red 0603
C1-C2 C 100n 0603
+3V3: U1.VDD U1.VDDA J1.1 C1.1 C2.1
GND: U1.VSS U1.BOOT0 J1.2 C1.2 C2.2 D1.1
LED: U1.PA4 R1.1
LA: R1.2 D1.2
NC: U1.*"""
BLINK = "void setup() { pinMode(13, OUTPUT); }\nvoid loop() { digitalWrite(13, HIGH); delay(100); digitalWrite(13, LOW); delay(100); }\n"
CHIP = {"avr": ("MCU_Microchip_ATmega:ATmega328P-P ATmega328P Package_DIP:DIP-28_W7.62mm", "VCC AVCC", "PB5", ""),
        "pico": ("MCU_RaspberryPi:RP2040 RP2040", "IOVDD USB_VDD ADC_AVDD VREG_VIN", "GPIO25", "\n+1V1: U1.VREG_VOUT U1.DVDD")}
DIVIDER = "V1 Simulation_SPICE:VDC 3 Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical\nR1 R 1k 0603\nR2 R 2k 0603\nIN: V1.1 R1.1\nOUT: R1.2 R2.1\nGND: V1.2 R2.2"


async def boards(call, work: Path):
    made = await call("design_from_netlist", directory=str(work / "led"), name="led", netlist=LED_BOARD)
    done = await call("finish_board", board_path=str(work / "led" / "led.kicad_pcb"))
    assert made["ok"] and not done["left"], (made, done)
    return f"a board of {made['parts']} parts drawn, placed and routed"


async def voltages(call, work: Path):
    await call("design_from_netlist", directory=str(work / "divider"), name="divider", netlist=DIVIDER, pcb=False)
    out = json.dumps(await call("simulate", schematic_path=str(work / "divider" / "divider.kicad_sch"), probes=["OUT"]))
    assert "2.0" in out, out
    return f"3 V over a divider in ngspice: {out[:120]}"


async def firmware(call, work: Path):
    sch = str(work / "led" / "led.kicad_sch")
    made = await call("create", firmware={"schematic": sch})
    ran = await call("run_firmware", schematic=sch, elf=made["dir"], seconds=1.1)
    assert ran["build"]["ok"] and len(ran["leds"]) > 2 and not ran["errors"], ran
    return f"a new STM32 project compiled and run: its LED changed {len(ran['leds'])} times in {ran['ran_seconds']} s"


async def example(call, work: Path):
    r = subprocess.run([sys.executable, str(ROOT / "examples" / "gamepad-two-stick" / "play.py")], capture_output=True, text=True, timeout=600)
    assert r.returncode == 0 and "the PC receives A pressed" in r.stdout, r.stdout + r.stderr
    return "README's example says what the PC receives"


async def lacking(call, work: Path):
    """What a call needs and isn't here is named with its size and the way to get it, and nothing is installed."""
    made = await call("create", firmware={"schematic": str(work / "led" / "led.kicad_sch")})
    said = {}
    for item, tool, args in (("arm-gcc", "run_firmware", {"elf": made["dir"], "build": {"only": True}}), ("pdf", "read_datasheet_tables", {"pdf": "none.pdf"}),
                             ("verilator", "check", {"own_chip": {"path": str(ROOT / "examples" / "chips" / "btn8")}})):
        try:
            said[item] = f"no error: {await call(tool, **args)}"
        except AssertionError as e:
            said[item] = str(e)
    assert all(f"install(what=['{i}'])" in s and " MB to download" in s for i, s in said.items()), said
    return f"named: {', '.join(said)}"


async def avr(call, work: Path, chip: str = "avr"):
    """A lamp on the chip: a new project for it compiled and run."""
    part, supply, led, more = CHIP[chip]
    at = work / chip
    await call("design_from_netlist", directory=str(at), name=chip, pcb=False, netlist=f"U1 {part}\nR1 R 330 0603\nD1 LED red 0603\nLED: U1.{led} R1.1\nLA: R1.2 D1.2\n"
               f"+3V3: {' '.join(f'U1.{p}' for p in supply.split())}\nGND: U1.GND D1.1{more}\nNC: U1.*")
    made = await call("create", firmware={"schematic": str(at / f"{chip}.kicad_sch")})
    ran = await call("run_firmware", schematic=str(at / f"{chip}.kicad_sch"), elf=made["dir"], seconds=1.1)
    assert ran["build"]["ok"] and len(ran["leds"]) > 2 and not ran["errors"], ran
    return f"a new project for it compiled and run: its LED changed {len(ran['leds'])} times"


async def pico(call, work: Path):
    return await avr(call, work, "pico")


async def extras(call, work: Path):
    import pdfgen
    pdfgen.write(work / "sheet.pdf", [pdfgen.table(60, 100, [80, 200], [["Address", "Name"], ["0x00", "CONFIG"]])])
    out = await call("read_datasheet_tables", pdf=str(work / "sheet.pdf"))
    try:
        await call("live", status={})
    except AssertionError as e:             # no editor is open here, and that is all it lacks
        assert "Could not reach a running KiCad" in str(e), e
    return f"a PDF of {out['page_count']} page read, and KiCad's editor looked for"


async def projects(call, work: Path):
    (work / "blink").mkdir()
    (work / "blink" / "blink.ino").write_text(BLINK, encoding="utf-8")
    out = await call("run_firmware", elf=str(work / "blink"), build={"only": True, "target": "arduino:avr:uno"})
    assert out["build"]["ok"], out
    return f"an Arduino sketch compiled: {out['build']['flash']}"


async def chips(call, work: Path, stage: str = "simulate"):
    chip = work / f"btn8-{stage}"
    shutil.copytree(ROOT / "examples" / "chips" / "btn8", chip)
    out = await call("check", own_chip={"path": str(chip), **({"stage": stage} if stage != "simulate" else {})})
    assert out["passed"], out
    return f"the chip btn8, {stage}: {out.get('says') or 'passed'}"


async def fpga(call, work: Path):
    return await chips(call, work, "fpga")


async def yes(context, params) -> ElicitResult:
    print("   asked: " + params.message.replace("\n", "\n          "), flush=True)
    return ElicitResult(action="accept", content={})


async def main(groups: list[str]) -> int:
    can_ask = {} if "--cannot-ask" in groups else {"elicitation_callback": yes}
    groups = [g for g in groups if g != "--cannot-ask"]
    known = {f.__name__: f for f in (boards, voltages, example, lacking, firmware, avr, pico, projects, extras, chips, fpga)}
    env = {k: os.environ[k] for k in KEPT if k in os.environ}
    bad = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        async with stdio_client(StdioServerParameters(command=sys.executable, args=[str(ROOT / "server.py")], cwd=tmp, env=env)) as (r, w), ClientSession(r, w, **can_ask) as s:
            await s.initialize()
            print(f"the server lists {len((await s.list_tools()).tools)} tools", flush=True)

            async def call(tool: str, **args):
                a = await s.call_tool(tool, args)
                text = "".join(c.text for c in a.content if c.type == "text")
                if a.isError:
                    raise AssertionError(text)
                return json.loads(text)
            for g in groups:
                start = time.monotonic()
                try:
                    print(f"{g}: {await known[g](call, Path(tmp))} ({time.monotonic() - start:.0f} s)", flush=True)
                except (AssertionError, KeyError, TypeError, ValueError) as e:
                    bad.append(g)
                    print(f"{g}: FAILED: {type(e).__name__}: {str(e)[:3000]}", flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
