"""install.py and dependencies.json: the list is whole and is the only place that says what boardman uses, and the script installs from
any such list without harm. What it does to a real computer, .github/workflows/setup.yml tries on empty ones.

The lists here are small ones made up for the test; their downloads are files in the test's own folder."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

import install as I
from kicad_mcp import installed

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import write_setup  # noqa: E402

LIST = json.loads((ROOT / "dependencies.json").read_text(encoding="utf-8"))
UBUNTU = I.system_names("Linux", "x86_64", {"ID": "ubuntu", "VERSION_ID": "24.04", "ID_LIKE": "debian"})
SYSTEMS = {"ubuntu": UBUNTU, "windows": I.system_names("Windows", "AMD64")}
ITEM = {"title", "group", "for", "needs", "comes_with", "only", "on", "tested", "min", "below", "site", "program", "known", "in", "by_path", "folder", "has", "file", "all", "packages",
        "requirements", "version", "version_is", "code", "code_fails", "env", "set", "path", "get", "down", "mb", "then"}
WAY = {"apt", "winget", "choco", "brew", "download", "deb", "git", "venv", "copy", "run", "hash", "to", "strip", "leave", "at", "submodules", "from", "must", "pip", "system_packages", "version", "admin",
       "repository", "then"}


# ----------------------------------------------------------------------------- the real list
def each():
    """(system, item as it is there) for all that a system can install."""
    env = {"ProgramFiles": "C:/Program Files", "LOCALAPPDATA": "C:/L", "APPDATA": "C:/R"}
    for system, names in SYSTEMS.items():
        d = I.Dependencies(LIST, names, env)
        for item in d.chosen(["all"]):
            yield system, d, item


def test_every_item_says_what_the_script_needs():
    """Catches a misspelled word (it would be passed over in silence), a way that the script doesn't know, a download without a hash, an item
    that can be installed but not found, and one that needs an item which isn't there."""
    groups, seen = set(LIST["groups"]), set()
    for name, raw in LIST["items"].items():
        for part in (raw, *raw.get("on", {}).values()):
            assert not set(part) - ITEM, (name, set(part) - ITEM)
        assert raw["group"] in groups and raw["title"] and raw["for"], name
    for system, d, item in each():
        where = (system, item["name"])
        if not {"get", "comes_with", "packages"} & set(item):
            continue
        seen.add(item["name"])
        assert {"program", "folder", "file", "packages"} & set(item), where
        assert "packages" in item or "comes_with" in item or item["get"], where
        assert all(n in d.items for n in [*item["needs"], *([item["comes_with"]] if "comes_with" in item else [])]), where
        installer = I.Installer(d)
        for way in item.get("get", []):
            assert not set(way) - WAY and hasattr(installer, f"get_{installer.by(way)}"), (where, way)
            assert ("hash" in way) == bool({"download", "deb"} & set(way)), where
            if "hash" in way:
                kind, digest = way["hash"].split(":")
                assert re.fullmatch(r"[0-9a-f]+", digest) and len(digest) == 2 * hashlib.new(kind).digest_size, where
        known = set(d.folders) | set(d.items) | {"to"}
        assert not {n for n in re.findall(r"\{([\w.+-]+)(?::dir)?\}", json.dumps({k: v for k, v in item.items() if k != "code"}))} - known, where
    assert seen == set(LIST["items"]), "no system can install these"


def test_an_item_comes_after_the_ones_it_needs():
    for system, names in SYSTEMS.items():
        d = I.Dependencies(LIST, names, {})
        order = [i["name"] for i in d.chosen(["all"])]
        for i in d.chosen(["all"]):
            assert all(order.index(n) < order.index(i["name"]) for n in i["needs"] if n in order), (system, i["name"])
    assert "renode" in order and "librelane" not in [i["name"] for i in d.chosen([])]


def test_what_is_written_from_the_list_is_up_to_date():
    """README's table, docs/setup.md and the requirements files."""
    for file, text in write_setup.texts().items():
        assert file.read_text(encoding="utf-8") == text, f"{file.name} is not what dependencies.json says: run python scripts/write_setup.py"


def test_the_workflows_install_from_the_list_alone():
    """Catches a version, address or package that is written into a workflow again, where nobody would keep it in step."""
    named = {str(v) for i in LIST["items"].values() for part in (i, *i.get("on", {}).values()) for g in part.get("get", [])
             for v in (g.get("hash", "").partition(":")[2], g.get("at"), g.get("download"), g.get("deb"), *g.get("pip", []), *g.get("apt", [])) if v and len(str(v)) > 6}
    for f in (ROOT / ".github" / "workflows").glob("*.yml"):
        text = "\n".join(ln.partition(" #")[0] for ln in f.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith("#"))
        # one that runs no command of its own, as the web page's, has nothing to install
        assert "install.py --yes" in text or not re.search(r"^\s*(- )?run:", text, re.M), f.name
        assert not [n for n in named if n in text], f.name
        assert not re.findall(r"choco install|winget install|pacman -S|pip install|add-apt-repository", text), f.name


def test_the_code_agrees_with_the_list():
    """Versions that the code has to know too, and the packages that its messages name."""
    from kicad_mcp.silicon import layout, makers
    from kicad_mcp.sim import fw_tools, fwsim
    items = LIST["items"]
    assert {n: v for n, (v, _) in fwsim.PACKAGES.items()} == {n: items[n]["tested"] for n in fwsim.PACKAGES}
    assert str(fwsim.NODE_MIN) == items["node"]["min"]
    assert I.numbers(items["klayout"]["min"]) == layout.KLAYOUT_MIN
    usb = (ROOT / "tests" / "test_usb.py").read_text(encoding="utf-8")
    assert items["libopencm3"]["on"]["linux"]["get"][0]["at"] in usb
    # each folder that boardman looks in by itself: nothing in one of these is fetched again or called missing
    for name, (_, what, places) in fw_tools.PROGRAMS.items():
        assert items[{"firmware": "arm-gcc", "avr": "avr-gcc"}.get(what, what)].get("known", []) == places, name
    pip = {re.split(r"[<>=\[]", p)[0].lower() for p in items["librelane"]["on"]["linux-x86_64"]["get"][0]["pip"]}
    for maker in vars(makers).values():
        if isinstance(maker, makers.Maker):
            assert {p.lower() for p in maker.needs.values()} <= pip, maker.name
    folder = I.Dependencies(LIST, UBUNTU, {}).tools
    assert os.environ.get(installed.TOOLS_ENV) or folder == installed.tools_dir()


def test_what_a_message_says_to_install_is_on_the_list():
    """Catches a message that names a group which has gone, or was given another name."""
    named = {w for f in (ROOT / "kicad_mcp").rglob("*.py") for m in re.findall(r"""how_to_get\(['"]([^'"]+)['"]\)""", f.read_text(encoding="utf-8")) for w in m.split()}
    assert len(named) > 8 and named <= {*LIST["groups"], *LIST["items"]}, named - {*LIST["groups"], *LIST["items"]}


def test_the_environment_is_made_with_a_python_that_has_all_of_kicads_modules():
    """Catches .venv made with a newer Python beside the system's own, which finds pcbnew but not wx, so that no module of boardman starts."""
    kicads = {"wx", "pcbnew"}
    assert kicads <= set(re.findall(r"^import (\w+)", (ROOT / "kicad_mcp" / "app.py").read_text(encoding="utf-8"), re.M))
    item = LIST["items"]["python"]
    for code in (item["code"], *(way["must"] for on in item["on"].values() for way in on["get"])):
        assert kicads <= set(re.findall(r"\w+", code.split(";")[0])), code


def test_readme_names_what_each_job_needs():
    """Catches a job whose item has gone, and one that README lists though the usual install brings it."""
    usual = {i["name"] for names in SYSTEMS.values() for i in I.Dependencies(LIST, names, {}).chosen([])}
    assert all(set(j) <= {"job", "brings", "items", "beside"} and {*j["items"], *j.get("beside", [])} <= set(LIST["items"]) - usual for j in LIST["jobs"])
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert all(f"**{j['job']}:** {j['brings']}, " in readme for j in LIST["jobs"])


def test_the_usual_install_stays_small():
    """Without a name it brings what boards need; the rest is installed when a call needs it. Catches a download that grows unseen."""
    for system, names in SYSTEMS.items():
        d = I.Dependencies(LIST, names, {})
        usual, whole = d.chosen([]), d.chosen(["all"])
        assert {i["group"] for i in usual} == {"boards"} and I.sizes(usual)[0] < {"ubuntu": 330, "windows": 1100}[system], system
        assert all("down" in i or i["name"] in ("python", "library-tables") for i in whole if i.get("mb") and "comes_with" not in i), \
            [i["name"] for i in whole if i.get("mb") and "down" not in i]


def test_a_system_goes_by_its_narrowest_name():
    assert UBUNTU == ["ubuntu-24.04-x86_64", "ubuntu-24.04", "ubuntu-x86_64", "ubuntu", "debian-x86_64", "debian", "linux-x86_64", "linux"]
    assert I.system_names("Windows", "AMD64") == ["windows-x86_64", "windows"]
    assert I.system_names("Linux", "aarch64", {}) == ["linux-aarch64", "linux"]


# ----------------------------------------------------------------------------- the script, on lists made up here
class Desk:
    """A made-up computer: its own tools folder, home and list."""

    def __init__(self, work: Path, monkeypatch):
        self.work, self.tools = work, work / "tools"
        monkeypatch.setenv("BOARDMAN_TOOLS", str(self.tools))
        monkeypatch.setenv("PATH", os.environ["PATH"])
        monkeypatch.setattr(I, "LIST", work / "list.json")
        monkeypatch.setattr(I, "WAIT_S", 0)
        self.items, self.groups = {}, {"g": {"default": True, "for": "all"}, "other": {"for": "more"}}

    def archive(self, name: str, files: dict, kind: str = "tar.gz") -> dict:
        """An archive of these files in the folder <name>/, and how a list names it."""
        at = self.work / f"{name}.{kind}"
        if kind == "zip":
            with zipfile.ZipFile(at, "w") as z:
                for f, text in files.items():
                    z.writestr(f"{name}/{f}", text)
        else:
            with tarfile.open(at, "w:gz") as t:
                for f, text in files.items():
                    info = tarfile.TarInfo(f if f.startswith("..") else f"{name}/{f}")
                    info.size, info.mode = len(text), 0o755
                    t.addfile(info, io.BytesIO(text.encode()))
        return {"download": at.as_uri(), "hash": f"sha256:{hashlib.sha256(at.read_bytes()).hexdigest()}", "to": f"{{tools}}/{name}"}

    def item(self, name: str, **more):
        self.items[name] = {"title": f"The {name}", "group": "g", "for": f"{name}'s work", **more}

    def run(self, *args) -> tuple[int, str]:
        d = {"folders": {"tools": {"any": ["$BOARDMAN_TOOLS"]}}, "next": [], "groups": self.groups, "items": self.items}
        I.LIST.write_text(json.dumps(d), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = I.main(list(args))
        return code, out.getvalue()

    def files(self) -> dict:
        return {p.relative_to(self.tools).as_posix(): p.stat().st_mtime_ns for p in self.tools.rglob("*") if p.is_file()} if self.tools.exists() else {}


@pytest.fixture
def desk(work, monkeypatch):
    return Desk(work, monkeypatch)


@pytest.mark.parametrize("kind", ["tar.gz", "zip"])
def test_a_download_is_unpacked_found_and_left_alone_the_second_time(desk, kind):
    desk.item("sdk", get=[desk.archive("sdk-1", {"a/b.txt": "x"}, kind)], folder=["{tools}/sdk-1"], has="a/b.txt", env="SDK")
    code, said = desk.run("--yes")
    assert code == 0 and (desk.tools / "sdk-1" / "a" / "b.txt").read_text() == "x", said
    assert json.loads((desk.tools / I.SETTINGS).read_text())["set"] == {"SDK": str(desk.tools / "sdk-1")}
    before = desk.files()
    code, said = desk.run("--yes")
    assert code == 0 and "Nothing to install" in said
    after = desk.files()
    before.pop(I.SETTINGS), after.pop(I.SETTINGS)
    assert before == after


def test_looking_changes_nothing(desk):
    desk.item("sdk", get=[desk.archive("sdk-1", {"a": "x"})], folder=["{tools}/sdk-1"])
    assert desk.run("--check")[0] == 1 and desk.run("--dry-run")[0] == 0 and not desk.tools.exists()
    code, said = desk.run()         # nobody at the keyboard
    assert code == 1 and "--yes" in said and not desk.tools.exists()


def test_one_that_fails_is_named_and_the_others_are_installed(desk):
    """With a download that isn't what the list says, one that is not there, and a command that ends badly."""
    changed = {**desk.archive("bad-1", {"a": "x"}), "hash": "sha256:" + "0" * 64}
    gone = {**desk.archive("gone-1", {"a": "x"}), "download": (desk.work / "nowhere.zip").as_uri()}
    desk.item("bad", get=[changed], folder=["{tools}/bad-1"], site="https://example.org/bad")
    desk.item("gone", get=[gone], folder=["{tools}/gone-1"])
    desk.item("stops", get=[{"run": [[sys.executable, "-c", "print('no such luck'); raise SystemExit(3)"]]}], folder=["{tools}/stops"])
    desk.item("on-bad", needs=["bad"], get=[desk.archive("on-1", {"a": "x"})], folder=["{tools}/on-1"])
    desk.item("good", get=[desk.archive("good-1", {"a": "x"})], folder=["{tools}/good-1"])
    code, said = desk.run("--yes")
    assert code == 1 and "1 of 5 are there" in said and (desk.tools / "good-1" / "a").is_file()
    left = said.split("1 of 5 are there")[1]
    assert left.count("NOT DONE") == 4 and "blocks: bad's work" in left and "https://example.org/bad" in left
    assert "not used" in left and "nowhere.zip" in left and "no such luck" in left and "code 3" in left and "needs The bad first" in left
    assert sorted(p.name for p in desk.tools.iterdir()) == [I.SETTINGS, "good-1", "install.log"], "a half download was left"


def test_an_archive_cannot_write_outside_its_folder(desk):
    desk.item("evil", get=[desk.archive("evil-1", {"a": "x", "../../../escaped": "x"})], folder=["{tools}/evil-1"])
    code, said = desk.run("--yes")
    assert code == 1 and "NOT DONE: The evil" in said
    assert not [p for p in desk.work.rglob("escaped")] and not (desk.tools / "evil-1").exists()


def program(folder: Path, name: str, version: str) -> Path:
    """A program that says its version."""
    folder.mkdir(parents=True, exist_ok=True)
    at = folder / (f"{name}.bat" if os.name == "nt" else name)
    at.write_text(f"@echo {name} version {version}\n" if os.name == "nt" else f"#!/bin/sh\necho {name} version {version}\n")
    at.chmod(0o755)
    return at


def test_a_version_is_taken_refused_or_replaced(desk, monkeypatch):
    old, new = program(desk.work / "old", "tool", "1.9"), program(desk.work / "new", "tool", "1.10")
    monkeypatch.setenv("PATH", str(old.parent) + os.pathsep + os.environ["PATH"])
    desk.item("tool", program="tool", version=["--version"], min="1.10", tested="1.10", get=[{"run": [[sys.executable, "-c", ""]]}])
    code, said = desk.run("--check")
    assert code == 1 and "too old" in said and "needs 1.10 or newer" in said and "1.9" in said, said
    assert "installed, but too old" in desk.run("--yes")[1]
    desk.item("tool", program="tool", version=["--version"], min="1.10", env="TOOL", get=[], **{"in": [str(new.parent).replace("\\", "/")]})
    code, said = desk.run("--yes")      # its variable can name the good one, whatever comes first on PATH
    assert code == 0 and Path(json.loads((desk.tools / I.SETTINGS).read_text())["set"]["TOOL"]).parent == new.parent, said
    desk.item("tool", program="tool", version=["--version"], below="1.5", get=[])
    assert "too new" in desk.run("--check")[1]


def test_a_variable_of_the_users_wins_and_a_wrong_one_is_told(desk, monkeypatch):
    mine = program(desk.work / "mine", "tool", "2.0")
    desk.item("tool", program="tool", version=["--version"], env="TOOL", get=[desk.archive("tool-1", {"tool": "x"})], **{"in": ["{tools}/tool-1"]})
    monkeypatch.setenv("TOOL", str(mine.parent))
    code, said = desk.run("--yes")
    assert code == 0 and "2.0" in said and json.loads((desk.tools / I.SETTINGS).read_text())["set"] == {}
    monkeypatch.setenv("TOOL", str(desk.work / "nowhere"))
    code, said = desk.run("--yes")
    assert code == 1 and "TOOL" in said.split("NOT DONE")[1] and not (desk.tools / "tool-1").exists()


def test_what_comes_with_another_is_found_once_that_is_there(desk):
    """KiCad for Windows brings ngspice: both are missing at the start and there at the end."""
    desk.item("whole", get=[desk.archive("whole-1", {"part.txt": "x"})], folder=["{tools}/whole-1"])
    desk.item("part", needs=["whole"], comes_with="whole", file=["{whole}/part.txt"])
    desk.item("lost", needs=["whole"], comes_with="whole", file=["{whole}/lost.txt"])
    code, said = desk.run("--yes")
    assert code == 1 and "2 of 3 are there" in said and "NOT DONE: The lost" in said and "comes with The whole" in said, said


def test_one_that_needs_what_comes_with_another_is_installed_in_the_same_run(desk):
    """The Pico SDK's examples on Windows: they need the C++ library, which comes with the compiler."""
    desk.item("whole", get=[desk.archive("whole-1", {"part.txt": "x"})], folder=["{tools}/whole-1"])
    desk.item("part", needs=["whole"], comes_with="whole", file=["{whole}/part.txt"])
    desk.item("lost", needs=["whole"], comes_with="whole", file=["{whole}/lost.txt"])
    desk.item("on-part", needs=["part"], get=[desk.archive("on-1", {"a": "x"})], folder=["{tools}/on-1"])
    desk.item("on-lost", needs=["lost"], get=[desk.archive("on-2", {"a": "x"})], folder=["{tools}/on-2"])
    code, said = desk.run("--yes")
    assert code == 1 and "3 of 5 are there" in said and (desk.tools / "on-1" / "a").is_file(), said
    assert "needs The lost first" in said and not (desk.tools / "on-2").exists()


def test_one_that_was_left_out_does_not_break_the_one_that_comes_with_it(desk):
    desk.item("whole", get=[desk.archive("whole-1", {"part.txt": "x"})], folder=["{tools}/whole-1"])
    desk.item("part", needs=["whole"], comes_with="whole", file=["{whole}/part.txt"])
    desk.item("good", get=[desk.archive("good-1", {"a": "x"})], folder=["{tools}/good-1"])
    code, said = desk.run("--yes", "--without", "whole")
    assert code == 1 and "1 of 2 are there" in said and "NOT DONE: The part" in said


def test_what_an_earlier_run_wrote_down_is_forgotten_when_it_is_gone(desk):
    """Catches a message about a variable that the user never set."""
    desk.item("tool", program="tool", version=["--version"], env="TOOL", get=[{"run": [[sys.executable, "-c", ""]]}], **{"in": ["{tools}/a", "{tools}/b"]})
    program(desk.tools / "a", "tool", "1.0")
    assert desk.run("--yes")[0] == 0
    (desk.tools / "a").rename(desk.tools / "b")
    (desk.tools / "a").mkdir()
    code, said = desk.run("--yes")
    assert code == 0 and "Correct it" not in said, said
    assert Path(json.loads((desk.tools / I.SETTINGS).read_text())["set"]["TOOL"]).parent == desk.tools / "b"


def test_boardman_is_not_told_what_it_finds_by_itself(desk, monkeypatch):
    program(desk.work / "bin", "tool", "1.0")
    there = str(desk.work / "bin").replace("\\", "/")
    desk.item("tool", program="tool", env="TOOL", get=[], known=[there])
    assert desk.run("--check")[0] == 0
    desk.item("tool", program="tool", env="TOOL", get=[])
    monkeypatch.setenv("PATH", str(desk.work / "bin") + os.sep + os.pathsep + os.environ["PATH"])       # as some installers write it
    assert desk.run("--check")[0] == 0


def test_windows_folders_are_found_whatever_the_case_of_their_variables():
    d = I.Dependencies(LIST, SYSTEMS["windows"], {"PROGRAMFILES": "C:\\Program Files", "PROGRAMFILES(X86)": "C:\\P86", "LOCALAPPDATA": "C:\\L"})
    assert d.folders["files"] == ["C:/Program Files", "C:/P86"] and d.folders["local"] == ["C:/L"]


def test_a_fault_nobody_thought_of_does_not_stop_the_others(desk):
    """A file with the right hash that is no archive."""
    odd = desk.work / "odd.zip"
    odd.write_text("no archive")
    desk.item("odd", get=[{"download": odd.as_uri(), "hash": f"sha256:{hashlib.sha256(odd.read_bytes()).hexdigest()}", "to": "{tools}/odd"}], folder=["{tools}/odd"])
    desk.item("good", get=[desk.archive("good-1", {"a": "x"})], folder=["{tools}/good-1"], env="GOOD")
    code, said = desk.run("--yes")
    assert code == 1 and "BadZipFile" in said and "1 of 2 are there" in said
    assert "GOOD" in json.loads((desk.tools / I.SETTINGS).read_text())["set"]


def test_what_a_run_that_was_broken_off_installed_can_be_used(desk, monkeypatch):
    desk.item("one", get=[desk.archive("one-1", {"a": "x"})], folder=["{tools}/one-1"], env="ONE")
    desk.item("two", get=[{"run": [["stop"]]}], folder=["{tools}/two"])

    def stop(self, *_):
        raise KeyboardInterrupt
    monkeypatch.setattr(I.Installer, "get_run", stop)
    with pytest.raises(KeyboardInterrupt):
        desk.run("--yes")
    assert "ONE" in json.loads((desk.tools / I.SETTINGS).read_text())["set"] and desk.run("--check", "one")[0] == 0


def test_the_check_says_what_boardman_was_not_told(desk):
    """Catches an "ok" for something that lies where only this script would look."""
    program(desk.work / "far", "tool", "2.0")
    desk.item("tool", program="tool", version=["--version"], env="TOOL", get=[], **{"in": [str(desk.work / "far").replace("\\", "/")]})
    code, said = desk.run("--check")
    assert code == 1 and "not told" in said and "boardman doesn't know that yet" in said
    assert desk.run("--yes")[0] == 0 and desk.run("--check")[0] == 0


def test_a_good_one_behind_an_old_one_on_path_is_not_fetched_again(desk, monkeypatch):
    old, new = program(desk.work / "old", "tool", "1.0"), program(desk.tools / "tool-2", "tool", "2.0")
    monkeypatch.setenv("PATH", str(old.parent) + os.pathsep + os.environ["PATH"])
    gone = {"download": (desk.work / "nowhere.zip").as_uri(), "hash": "sha256:" + "0" * 64, "to": "{tools}/tool-2"}
    desk.item("tool", program="tool", version=["--version"], min="2.0", get=[gone], **{"in": ["{tools}/tool-2"]})
    code, said = desk.run("--yes")
    assert code == 1 and "comes first on PATH" in said and "nowhere.zip" not in said and new.exists()


def test_what_cannot_be_installed_here_is_used_if_it_is_there(desk):
    program(desk.work / "bin", "tool", "2.0")
    there = str(desk.work / "bin").replace("\\", "/")
    desk.item("tool", program="tool", on={"another system": {"get": [{"apt": ["tool"]}]}})
    code, said = desk.run("--yes")
    assert code == 1 and "NOT HERE: The tool" in said and "0 of 1 are there" in said
    desk.item("tool", program="tool", on={"another system": {"get": [{"apt": ["tool"]}]}}, **{"in": [there]})
    assert desk.run("--yes")[0] == 0


def test_a_command_uses_the_folder_that_is_there(work):
    (work / "second").mkdir()
    data = {"groups": {}, "next": [], "items": {}, "folders": {"tools": {"any": [str(work)]}, "two": {"any": [f"{work}/first", f"{work}/second"]},
                                                             "one": {"first": True, "any": ["$NOT_SET/x", f"{work}/first", f"{work}/second"]}}}
    d = I.Dependencies(data, ["linux"], {})
    assert Path(d.one("{two}")) == work / "second" and Path(d.one("{one}")) == work / "first" and d.places(["{one}"]) == []


def test_a_package_source_that_has_nothing_for_this_system_is_not_added(desk, monkeypatch):
    """apt stops at such a source, for every package and from then on."""
    ran = []
    monkeypatch.setattr(I.Installer, "run", lambda self, cmd, *a, **k: ran.append(cmd))
    monkeypatch.setattr(I, "apt_sources", list)
    d = I.Dependencies({"groups": {}, "next": [], "items": {}, "folders": {"tools": {"any": [str(desk.tools)]}}}, ["linux"], {})
    source = {"name": "x", "url": (desk.work / "ppa").as_uri(), "suite": "old", "parts": "main", "same_as": ["ppa"], "key": ""}
    with pytest.raises(I.Failed):
        I.Installer(d).add_repository(source)
    assert ran == []


def test_a_name_that_is_not_on_the_list_is_refused(desk):
    desk.item("sdk", get=[], folder=["{tools}/sdk"])
    with pytest.raises(SystemExit, match="no group or item skd"):
        desk.run("skd")


def test_what_a_group_leaves_out_is_not_installed(desk):
    for n in ("a", "b"):
        desk.item(n, get=[desk.archive(n, {"x": "x"})], folder=[f"{{tools}}/{n}"])
    desk.items["b"]["group"] = "other"
    assert desk.run("--yes")[0] == 0 and [(desk.tools / n).exists() for n in "ab"] == [True, False]
    assert desk.run("--yes", "all", "--without", "other")[0] == 0 and not (desk.tools / "b").exists()
    assert desk.run("--yes", "b")[0] == 0 and (desk.tools / "b").exists()


@pytest.mark.parametrize("kind", ["tar.gz", "zip"])
def test_a_part_of_an_archive_can_be_left_out(desk, kind):
    """As the ARM compiler's libraries for processors that no microcontroller here has."""
    files = {f"lib/thumb/{core}/libc.a": "x" for core in ("v6-m", "v7e-m+fp/hard", "v7-a", "v8-a")}
    desk.item("a", get=[{**desk.archive("a", files, kind), "leave": "/thumb/(?!v6-m|v7e-m)"}], folder=["{tools}/a"])
    assert desk.run("--yes")[0] == 0
    assert sorted(p.relative_to(desk.tools / "a" / "lib" / "thumb").as_posix() for p in (desk.tools / "a").rglob("*.a")) == ["v6-m/libc.a", "v7e-m+fp/hard/libc.a"]


def test_a_group_brings_the_groups_it_names(desk):
    desk.item("a", get=[desk.archive("a", {"x": "x"})], folder=["{tools}/a"], group="other")
    desk.groups["dev"] = {"for": "work on it", "with": ["other"]}
    assert desk.run("--yes")[0] == 0 and not (desk.tools / "a").exists()
    assert desk.run("--yes", "dev", "--without", "a")[0] == 0 and not (desk.tools / "a").exists()
    assert desk.run("--yes", "dev")[0] == 0 and (desk.tools / "a").exists()


def test_a_build_finds_the_program_that_the_same_run_installed(desk):
    """Catches a library that is built with a compiler which this run has only just put into the tools folder."""
    file, says, shell = (("qqcc.bat", '@copy nul "%~f1"\n', ["cmd", "/c"]) if os.name == "nt" else ("qqcc", '#!/bin/sh\ntouch "$1"\n', ["sh", "-c"]))
    build = [*shell, "qqcc", "{to}/lib.a"] if os.name == "nt" else [*shell, 'qqcc "$0"', "{to}/lib.a"]
    desk.item("compiler", program="qqcc", get=[desk.archive("compiler", {file: says})], **{"in": ["{tools}/compiler"]})
    desk.item("library", needs=["compiler"], folder=["{tools}/library"], has="lib.a", get=[{**desk.archive("library", {"lib.c": "x"}), "then": [build]}])
    code, said = desk.run("--yes")
    assert code == 0 and (desk.tools / "library" / "lib.a").exists(), said


def test_boardman_takes_the_settings_but_not_over_the_users(work):
    """Catches a variable of the user's written over, a folder that is gone put on PATH, and a file that can't be read stopping the server."""
    file, there = work / "environment.json", work / "there"
    there.mkdir()
    file.write_text(json.dumps({"set": {"A": str(there), "B": str(there), "C": str(work / "gone")}, "path": [str(there), str(work / "gone")]}), encoding="utf-8")
    env = {"A": "mine", "PATH": "first"}
    installed.add_to(env, file)
    assert env == {"A": "mine", "B": str(there), "PATH": os.pathsep.join(["first", str(there)])}
    installed.add_to(env, file)
    assert env["PATH"].count(str(there)) == 1
    for bad in ("", "[]", "{\"set\": 3}", "nonsense"):
        file.write_text(bad, encoding="utf-8")
        installed.add_to(same := dict(env), file)
        assert same == env
    installed.add_to(same := dict(env), work / "none.json")
    assert same == env
    shutil.rmtree(there)
