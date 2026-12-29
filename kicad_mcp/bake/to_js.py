"""BakedCircuit.cs as JavaScript. Renode compiles C#, avr8js and rp2040js run in Node: one solver, written once.

    python -m kicad_mcp.bake.to_js          # writes data/bake/BakedCircuit.mjs; tests/test_bake.py says when it is out of date

It knows the small part of C# that file keeps to (see its head), and nothing else."""
from __future__ import annotations

import re
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "data" / "bake" / "BakedCircuit.cs"
TARGET = SOURCE.with_suffix(".mjs")
TYPE = r"(?:void|bool|int|double|BakedBlock|BakedModel)(?:\[\])?"
ARRAYS = {"double": "Float64Array", "int": "Int32Array"}


def to_js(text: str) -> str:
    out = ["// Made from BakedCircuit.cs by kicad_mcp/bake/to_js.py. Change that file, not this one."]
    for ln in text.split("namespace", 1)[1].split("\n")[2:]:
        ln = ln[4:] if ln.startswith("    ") else ln
        ln = re.sub(r"^public class (\w+)", r"export class \1", ln)
        if re.match(rf"\s*public {TYPE} \w+;", ln):
            ln = re.sub(rf"public {TYPE} (\w+);", r"\1;", ln)
        elif m := re.match(rf"(\s*)public {TYPE} (\w+)\((.*)\)(.*)", ln):
            args = ", ".join(a.split()[-1] for a in m[3].split(",") if a.strip())
            ln = f"{m[1]}{m[2]}({args}){m[4]}"
        ln = re.sub(r"new (double|int)\[([^\]]+)\]", lambda m: f"new {ARRAYS[m[1]]}({m[2]})", ln)
        ln = re.sub(rf"(^\s*|for\()(?:int|double|bool|BakedBlock)(?:\[\])? (\w+) =", r"\1let \2 =", ln)
        ln = ln.replace("(int)(", "Math.trunc(")
        ln = re.sub(r"\bMath\.([A-Z])", lambda m: "Math." + m[1].lower(), ln)
        ln = re.sub(r"\.Length\b", ".length", ln)
        ln = ln.replace(" == ", " === ").replace(" != ", " !== ")
        out.append(ln.rstrip())
    while out[-1] != "}":
        out.pop()
    return "\n".join(out[:-1]).rstrip() + "\n"


if __name__ == "__main__":
    TARGET.write_text(to_js(SOURCE.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
    print(TARGET)
