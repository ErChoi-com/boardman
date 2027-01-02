"""The config of a chip, and blocks of a project's own in C# (kicad_mcp/sim/chip_config.py, docs/chip-configs.md).

What a config says is checked against what it gives without running anything; then the example in data/chip_config, a step counter on an nRF52840, runs on a board.

Needs Renode (RENODE), kicad-cli and arm-none-eabi-gcc for the last ones. About half a minute.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import kicad_mcp  # noqa: F401
from kicad_mcp.sim import chip_config as C
from kicad_mcp.sim import chip_platforms as CP
from kicad_mcp.sim import firmware as F

HERE = Path(__file__).resolve().parent
EXAMPLE = HERE / "data" / "chip_config"
MODELS = C.CHIPS.parent
sys.path.insert(0, str(HERE.parent / "modelgen" / "gen"))
import parts  # noqa: E402


@pytest.fixture
def mine(tmp_path):
    """The example, to change."""
    return Path(shutil.copytree(EXAMPLE, tmp_path / "chip"))


def _config(folder: Path, blocks: str) -> Path:
    path = folder / "pad.jsonc"
    path.write_text('{"like": "nrf52840", "blocks": {' + blocks + "}}", encoding="utf-8")
    return path


# ---------------------------------------------------------------------------- configs
@pytest.mark.parametrize("chip", C.shipped())
def test_a_shipped_config_gives_the_shipped_chip(chip):
    """Catches: a figure changed in a config and not in the chip that runs, or the other way round."""
    blocks, repl, about = C.build(C.CONFIGS / f"{chip}.jsonc")

    def entries(text):
        return sorted(e[2] for e in parts.entries(text) if e[0])
    assert entries(repl) == entries(parts.whole(C.CHIPS / f"{chip}.repl"))
    assert blocks == C.known(chip)[0]
    assert about == json.loads((C.CHIPS / "index.json").read_text(encoding="utf-8"))[chip]


@pytest.mark.parametrize("chip", C.shipped())
def test_the_file_to_start_from_gives_the_same_chip(chip, tmp_path):
    """As made, with every setting commented out, and with every `//` taken off a setting. Catches: a value listed that isn't the chip's, a line that isn't valid once it is used."""
    (tmp_path / "a.jsonc").write_text(C.starter(chip), encoding="utf-8")
    (tmp_path / "b.jsonc").write_text(re.sub(r'^( *)// (?=")', r"\1", C.starter(chip), flags=re.M), encoding="utf-8")
    want = C.build(C.CONFIGS / f"{chip}.jsonc")
    defaults = {(k, json.dumps(v["default"])) for m in C.settings()["models"].values() for k, v in m["settings"].items() if "default" in v}
    for name in ("a.jsonc", "b.jsonc"):
        got = C.build(tmp_path / name)
        for block, now in got[0].items():           # a figure that the config leaves to the model is spelled out: the model's own
            options = now.get("options", {})
            for k in set(options) - set(want[0][block].get("options", {})):
                assert (k, json.dumps(options.pop(k))) in defaults, (block, k)
        assert got[0] == want[0], name
        assert sorted(e[2] for e in parts.entries(got[1]) if e[0]) == sorted(e[2] for e in parts.entries(want[1]) if e[0]), name


def test_every_setting_that_a_model_reads_is_explained_and_has_the_value_said():
    """settings.json is what the configs' comments, the checks and the starting file say. Catches: a setting added in C# that nobody can find, one explained that nothing reads, a
    default that the model hasn't got."""
    said = C.settings()["models"]
    classes = {}
    for f in (f for f in MODELS.glob("BoardmanNrf*.cs") if f.stem != "BoardmanNrf"):
        for part in re.split(r"^(?=    public (?:\w+ )*class )", f.read_text(encoding="utf-8"), flags=re.M)[1:]:
            classes[re.search(r"class (\w+)", part)[1]] = part
    for model, about in said.items():
        text = classes[model]
        for _ in range(2):          # what several models share, and what that uses
            text += "".join(body for n, body in classes.items() if n not in said and body not in text and re.search(rf"\b{n}\b", text))
        read = {n: d for n, d in re.findall(r'\bOption(?:Ps)?\("(\w+)"(?:, (0x\w+|[-\d.]+))?', text)}
        read |= {n: "" for n in re.findall(r'\bOptions(?:\[|\.TryGetValue\(|\.ContainsKey\()"(\w+)"', text)}
        read |= {n: d for a, b, d in re.findall(r'\bOptionPs\(.*\? "(\w+)" : "(\w+)", ([\d.]+)', text) for n in (a, b)}
        settings = {n: s for n, s in about.get("settings", {}).items() if not s.get("argument") and n != "from"}     # from: done when the chip is built
        assert set(read) == set(settings), model
        for name, s in settings.items():
            assert s["what"] and (s.get("kind") or s.get("unit") or {"least", "may_be"} & set(s)), (model, name)
            if read[name] and "default" in s and s["default"] is not None:
                assert (int(read[name], 16) if "x" in read[name] else float(read[name])) == float(s["default"]), (model, name)


STEPS = '"steps": {"code": "StepCounter.cs", "at": "0x40030000", "irq": 48'
WRONG = [
    ('"temp": {"celcius": 41.5}', "blocks.temp: there is no setting 'celcius' (is 'celsius' meant?)"),
    ('"temp": {"celsius": 900}', "blocks.temp.celsius (how warm the chip is, in degrees C): 900 isn't possible: -40 to 125"),
    ('"steps": {"code": "StepCounter.cs"}', "blocks.steps: nrf52840 has no such block"),
    (STEPS + "}", "StepCounter.cs uses the task 'START', which this block hasn't got"),
    (STEPS.replace("30000", "0C000") + "}", "blocks.steps.at: 0x4000c000 is temp's"),
    (STEPS.replace("30000", "30100") + "}", "a block starts at a multiple of 0x1000"),
    (STEPS.replace("StepCounter", "Steps") + "}", "blocks.steps.code: there is no "),
    (STEPS.replace("StepCounter.cs", "empty.cs") + "}", "empty.cs"),
]


@pytest.mark.parametrize("blocks, says", WRONG)
def test_a_wrong_config_says_what_and_where(blocks, says, mine):
    """Catches: a slip of the pen that changes nothing without a word."""
    (mine / "empty.cs").write_text("// nothing yet\n", encoding="utf-8")
    with pytest.raises(C.Wrong) as e:
        C.build(_config(mine, blocks))
    assert str(e.value).startswith("pad.jsonc: ") and says in str(e.value)


def test_a_slip_in_the_file_itself_has_its_line(tmp_path):
    (tmp_path / "pad.jsonc").write_text('{"like": "nrf52840",  // a comment, with "quotes"\n "blocks": {"temp": {"celsius": 41.5}\n}', encoding="utf-8")
    with pytest.raises(C.Wrong, match=r"pad\.jsonc, line 3: "):
        C.build(tmp_path / "pad.jsonc")


def test_one_config_can_start_from_another_and_take_a_block_out(mine):
    """Catches: a file's own C# looked for beside the config that only starts from it; a block that is gone and still has its figures."""
    (mine / "more").mkdir()
    (mine / "more" / "b.jsonc").write_text('{"like": "../pad52840.jsonc", "blocks": {"temp": null, "steps": {"settings": {"step_us": 5}}}}', encoding="utf-8")
    blocks, repl, about = C.build(mine / "more" / "b.jsonc")
    assert "TEMP" not in blocks and "PWM3" not in blocks and blocks["STEPS"]["options"]["step_us"] == 5
    assert about["code"] == [(mine / "StepCounter.cs").resolve().as_posix()]
    assert "temp:" not in repl and "pwm3" not in repl


def test_the_command_line_makes_and_checks_a_config(tmp_path):
    def run(*args):
        return subprocess.run([sys.executable, "-I", C.__file__, *map(str, args)], capture_output=True, text=True)
    assert run("new", "nrf54l15", tmp_path / "a.jsonc").returncode == 0
    assert "nRF54L15, from nrf54l15: cortex-m33 at 128 MHz" in run("check", tmp_path / "a.jsonc").stdout
    again = run("new", "nrf54l15", tmp_path / "a.jsonc")
    assert again.returncode == 1 and "is there already" in again.stderr


# ---------------------------------------------------------------------------- on a board
@pytest.fixture(scope="module")
def steps(tmp_path_factory):
    if not shutil.which("arm-none-eabi-gcc"):
        pytest.skip("needs arm-none-eabi-gcc")
    elf = tmp_path_factory.mktemp("steps") / "steps.elf"
    subprocess.run(["arm-none-eabi-gcc", "-mcpu=cortex-m4", "-mthumb", "-Os", "-ffreestanding", "-nostdlib", "-Wl,--section-start=.vectors=0", "-Wl,-Ttext=0x400",
                    "-Wl,-Tbss=0x20000000", "-Wl,--defsym=_estack=0x20020000", "-Wl,-evectors", "-o", str(elf), str(EXAMPLE / "steps.c"), "-lgcc"], check=True)
    return str(elf)


def _run(elf, config):
    from test_bluetooth import _board
    return F.run_firmware(_board(), elf, seconds=.05, chips=config and str(config))


def test_a_projects_own_block_runs_on_its_board(steps, mine):
    """A step every 20 us for 10.5 ms, FULL at 50: ten interrupts and 25 steps more; 41.5 degrees from the config's thermometer. Catches: C# of one's own that isn't loaded, its
    interrupt, shortcut or settings not reaching it. Without the config the same program finds nothing there and 25 degrees: the chip hasn't changed."""
    out = _run(steps, mine / "pad52840.jsonc")
    assert out["uart"]["uart0"].split() == ["full", "10", "count", "25", "temp/4", "166"] and not out["errors"], out
    assert out["chip_config"]["chip"] == "Pad52840" and out["chip_config"]["own_code"] == [(mine / "StepCounter.cs").resolve().as_posix()]
    plain = _run(steps, None)
    assert plain["uart"]["uart0"].split() == ["full", "0", "count", "0", "temp/4", "100"] and "chip_config" not in plain


def test_code_that_does_not_compile_says_where(steps, mine):
    text = (mine / "StepCounter.cs").read_text(encoding="utf-8")
    (mine / "StepCounter.cs").write_text(text.replace("run++);", "run++)"), encoding="utf-8")
    line = next(i for i, ln in enumerate(text.splitlines(), 1) if "run++);" in ln)
    with pytest.raises(ValueError, match=rf"^StepCounter\.cs: doesn't compile\. StepCounter\.cs, line {line}: ; expected"):
        _run(steps, mine / "pad52840.jsonc")
    from test_bluetooth import _board
    from kicad_mcp.sim import bench as B
    with pytest.raises(Exception, match=rf"StepCounter\.cs, line {line}: ; expected"):
        B.make_bench(_board(), steps, chips=str(mine / "pad52840.jsonc"))


def test_a_config_is_for_the_boards_own_microcontroller(mine):
    """Catches: an nRF52840's config put on an STM32 board without a word."""
    import fw_boards
    sch = fw_boards.board("MCU_ST_STM32F1:STM32F103C8Tx", "STM32F103C8T6", {"LED_G": "PA0"})
    with pytest.raises(ValueError, match="NRF52840, and U1 on the board is STM32F103C8T6"):
        F.export_renode(sch, str(mine / "sim"), chips=str(mine / "pad52840.jsonc"))


def test_the_page_in_the_docs_says_what_the_example_is():
    page = (HERE.parent / "docs" / "chip-configs.md").read_text(encoding="utf-8")
    code = re.search(r"```csharp\n(.*?)```", page, re.S)[1]

    def bare(text):
        return re.sub(r"[\s{}]+", "", re.sub(r"//.*", "", text))
    assert bare(code) == bare((EXAMPLE / "StepCounter.cs").read_text(encoding="utf-8"))
    assert {n for n in re.findall(r"`(run_firmware|export_renode|bench_open|cosimulate)", page)} == {"run_firmware", "export_renode", "bench_open", "cosimulate"}
    assert CP.cpu_for("nRF52840") == "nrf52840"
