"""Bring a branch from before kicad_mcp was split into folders up to date. Delete this script when none is left.

Merging main straight into such a branch conflicts in many files. This does not:

    MOVE=26fba522dea2450f59ceffce78c277a06c745b99
    git merge MOVE~1                         # the last main before the move: any real conflict shows here
    git merge -s ours --no-commit MOVE       # say the move is in ...
    git show main:scripts/move_modules.py > ../move_modules.py
    python ../move_modules.py .              # ... and do it to this branch
    git commit
    git merge main

README's list of modules is docs/modules.md now: lines a branch added to it go there.

It only changes where the server's modules are and the import paths. A module it doesn't know is named at the end
and stays where it is: put it into a folder of MAP.md, and add it to FOLDERS below to have its imports follow. A path that your own new
module builds from __file__ needs one parent more; the modules with such a path are named too."""
import ast
import re
import subprocess
import sys
from pathlib import Path

FOLDERS = {
    "kicad": "sexpr _fill_worker "
             "storage sch_labels",                                          # branches storage-layer and kicad-polish
    "sch": "schematic schematic_extra hierarchy sch_units_buses sch_graphics_variants sch_router sch_power sch_autoplace "
           "sch_project_more sch_nets sch_tidy style sch_drawing_check "
           "drawing_rules sch_net_names sch_text",                         # the last three: branch kicad-polish
    "pcb": "board board_shapes layout placer place_anneal pcb_extra pcb_more pcb_vias_arcs pcb_models_stackup routing rules "
           "specctra guided_route board_repair edge_check diff_pairs highspeed panelize courtyard live "
           "edge_silk pour_vias live_edit "
           "fabs",                                                         # branch claude/seamless-pcb-7w4wgy
    "lib": "custom_parts symbol_editor footprint_editor image_convert pcm _libedit",
    "calc": "calculators calculators_more line_field "
            "choices copper_heat",                                         # branch claude/seamless-pcb-7w4wgy
    "checks": "design_check check_voltages copper_check signals stress dc_currents analog_check bus_checks simulate cli_tools "
              "verdict power_widths spice_measure spice_study "
              "conductors",                                               # branch cpu-and-usb
    "explore": "explore_core explore_pcb explore_sch layout_checks finish",
    "sim": "firmware fwsim backend backend_renode renode_parts usb_overlay hid_report bench bench_web bench_worker cosim cosim_spice "
           "cosim_tools elf_info gdb_stub renode_debug renode_session renode_tools renode_trace "
           "fw_build fw_chips fw_create fw_pins fw_run fw_tools",
    "datasheets": "datasheet_tools pdf_tables register_check register_draft renode_stub",
    "generated_tests": "properties property_tests circuit_props fw_props circuit_tests",
    "output": "fab exports cost gerber_view drawing_sheet part_ranking",
    "silicon": "own_chips",
    "design": "project checkpoints batch sync netlist_design",
}
STAY = {"__init__", "app", "answer", "compact", "families", "tool_profiles", "recipes"}
WHERE = {m: f for f, ms in FOLDERS.items() for m in ms.split()}
PKG = "kicad_mcp"
NAMES = "|".join(sorted(WHERE, key=len, reverse=True))


def git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True, encoding="utf-8").stdout


def new_dotted(parts):
    """('board', ...) below kicad_mcp -> its new dotted parts."""
    return [WHERE[parts[0]], *parts] if parts and parts[0] in WHERE else list(parts)


def rewrite_py(text, old_pkg, new_pkg):
    """old_pkg / new_pkg: the file's package parts below kicad_mcp before and after ([] at its top), or None outside it."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return text
    lines = text.splitlines(keepends=True)
    raw = [ln.encode("utf-8") for ln in lines]
    edits = []
    for n in ast.walk(tree):
        if not isinstance(n, ast.ImportFrom):
            continue
        if n.level:
            if old_pkg is None:
                continue
            up = n.level - 1
            if up > len(old_pkg):
                continue
            base = old_pkg[:len(old_pkg) - up] + (n.module.split(".") if n.module else [])
        elif n.module and n.module.split(".")[0] == PKG:
            base = n.module.split(".")[1:]
        else:
            continue
        groups, late = {}, False
        for a in n.names:
            late = late or a.name == "families"             # __init__: families takes in the tools imported before it
            if late and not base:
                groups.setdefault((*new_dotted([a.name])[:-1], None), []).append(a)
            elif not base and a.name in WHERE:
                groups.setdefault((WHERE[a.name],), []).append(a)
            else:
                groups.setdefault(tuple(new_dotted(base)), []).append(a)

        def source(target):
            target = tuple(t for t in target if t)
            if not n.level:
                return ".".join([PKG, *target])
            common = 0
            while common < min(len(target), len(new_pkg)) and target[common] == new_pkg[common]:
                common += 1
            return "." * (len(new_pkg) - common + 1) + ".".join(target[common:])
        out = [f"from {source(t)} import " + ", ".join(a.name + (f" as {a.asname}" if a.asname else "") for a in names)
               for t, names in groups.items()]
        seg = b"".join(raw[n.lineno - 1:n.end_lineno]).decode("utf-8")
        s, e = n.col_offset, n.end_col_offset
        head, tail = raw[n.lineno - 1][:s].decode("utf-8"), raw[n.end_lineno - 1][e:].decode("utf-8")
        if len(out) == 1:                                   # keep the written names, brackets and line breaks
            stmt = seg[len(head):len(seg) - len(tail)]
            stmt = re.sub(r"^from\s+\S+\s+import", out[0].split(" import ")[0] + " import", stmt)
            edits.append((n.lineno, n.end_lineno, head + stmt + tail))
        elif head.strip():                                  # after a ';' or a ':': stay on the line
            edits.append((n.lineno, n.end_lineno, head + "; ".join(out) + tail))
        else:
            nl = "\r\n" if tail.endswith("\r\n") else "\n"
            note = tail.strip()
            rows = [head + o + (f"  {note}" if note.startswith("#") else "") for o in out]
            if note and not note.startswith("#"):
                rows = [head + "; ".join(out) + tail.rstrip("\r\n")]
            edits.append((n.lineno, n.end_lineno, nl.join(rows) + nl))
    for a, b, new in sorted(edits, reverse=True):
        lines[a - 1:b] = [new]
    return "".join(lines)


def rewrite_text(text):
    """Dotted names and paths in strings, comments, docs and workflows."""
    # `python -m kicad_mcp.bench` / `.fwsim` / `.fw_chips` stay the commands people type (forwarders at the package's top)
    text = re.sub(rf"(?<!-m ){PKG}\.({NAMES})\b(?!\()", lambda m: f"{PKG}.{WHERE[m[1]]}.{m[1]}", text)
    text = re.sub(rf"\bfrom {PKG} import ({NAMES})(?= as \w+\s*$|\s*$)", lambda m: f"from {PKG}.{WHERE[m[1]]} import {m[1]}", text, flags=re.M)
    text = re.sub(rf"\b{PKG}/({NAMES})\.py\b", lambda m: f"{PKG}/{WHERE[m[1]]}/{m[1]}.py", text)
    return text


def main(repo: str):
    repo = Path(repo).resolve()
    pkg = repo / PKG
    if git(repo, "ls-files", f"{PKG}/sch"):
        sys.exit("already moved")
    files = [repo / f for f in git(repo, "ls-files", "-z").split("\0") if f]
    moved, unknown = {}, []
    for p in sorted(pkg.glob("*.py")):
        if p.stem in WHERE:
            moved[p] = pkg / WHERE[p.stem] / p.name
        elif p.stem not in STAY:
            unknown.append(p.name)
    text_like = {".py", ".md", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".sh", ".ps1"}
    for p in files:
        if p.suffix not in text_like or "_copper" in p.parts and p.suffix != ".py" or "reports" in p.parts:
            continue
        data = p.read_bytes()
        bom = data.startswith(b"\xef\xbb\xbf")
        text = data.decode("utf-8-sig")
        old = new = None
        if pkg in p.parents:
            old = list(p.relative_to(pkg).parts[:-1])
            new = [WHERE[p.stem]] if p in moved else old
        out = rewrite_py(text, old, new) if p.suffix == ".py" else text
        out = rewrite_text(out)
        if out != text:
            p.write_bytes((b"\xef\xbb\xbf" if bom else b"") + out.encode("utf-8"))
    for f in FOLDERS:
        (pkg / f).mkdir(exist_ok=True)
        init = pkg / f / "__init__.py"
        if not init.exists() and any(m.parent.name == f for m in moved.values()):
            init.write_bytes(b"")
    for a, b in moved.items():
        git(repo, "mv", str(a), str(b))
    if (pkg / "bench_ui").is_dir():
        git(repo, "mv", str(pkg / "bench_ui"), str(pkg / "sim" / "bench_ui"))
    git(repo, "add", "-A")
    print(f"{len(moved)} modules moved; not known here, left in place: {unknown or 'none'}")
    print("find a file through __file__:", ", ".join(sorted(b.relative_to(pkg).as_posix() for b in moved.values()
                                                            if "__file__" in b.read_text(encoding="utf-8-sig"))))


if __name__ == "__main__":
    main(sys.argv[1])
