"""SPICE simulation of a schematic: kicad-cli writes the netlist, ngspice (KiCad's own ngspice.dll,
driven through its shared-library API with ctypes) runs it, and the result comes back as numbers and
an optional PNG plot drawn with PIL.

ngspice can be initialised only once per process, keeps global state between circuits and may call
exit() on a fatal error, so it never runs inside the server: every simulation starts this file as a
script (`python simulate.py <job.json>`) in a fresh process of the same interpreter. The worker loads
the DLL, registers its callbacks (kept referenced for the life of the process, since ngspice calls
them from its own threads), loads the code models KiCad ships, sources the circuit, runs one
analysis in the foreground (no bg_run, so no background thread to wait for), reads every vector of
the new plot with ngGet_Vec_Info and writes them to a JSON file. A crash, hang or exit() in ngspice
only ends that process.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

try:  # as part of the package; run as a script (the ngspice worker) there is no package
    from ..answer import near
    from ..app import KICAD_BIN, mcp
    _tool = mcp.tool
except ImportError:
    KICAD_BIN = mcp = None

    def _tool(*a, **k):
        return lambda f: f


# ============================================================================= worker (subprocess)
def _worker(job_path: str) -> int:
    import ctypes as C

    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    out_path = job["out"]
    log: list[str] = []
    state = {"exit": None}

    def emit(result: dict):
        result["log"] = log[-200:]
        Path(out_path).write_text(json.dumps(result), encoding="utf-8")

    dll_dir = job["dll_dir"]
    if hasattr(os, "add_dll_directory"):
        os.add_dll_directory(dll_dir)
    os.environ["PATH"] = dll_dir + os.pathsep + os.environ.get("PATH", "")
    name = "ngspice.dll" if os.name == "nt" else "libngspice.so"
    lib = Path(dll_dir) / name
    if not lib.exists() and os.name != "nt":
        # Linux KiCad packages ship no ngspice of their own; they use the system's libngspice
        import ctypes.util
        lib = ctypes.util.find_library("ngspice") or "libngspice.so.0"
    try:
        ng = C.CDLL(str(lib))
    except OSError as e:
        emit({"error": f"cannot load ngspice ({lib}): {e}. `install.py ngspice` installs it on Linux; "
                       "KiCad for Windows has its own"})
        return 2

    SendChar = C.CFUNCTYPE(C.c_int, C.c_char_p, C.c_int, C.c_void_p)
    SendStat = C.CFUNCTYPE(C.c_int, C.c_char_p, C.c_int, C.c_void_p)
    ControlledExit = C.CFUNCTYPE(C.c_int, C.c_int, C.c_bool, C.c_bool, C.c_int, C.c_void_p)
    SendData = C.CFUNCTYPE(C.c_int, C.c_void_p, C.c_int, C.c_int, C.c_void_p)
    SendInitData = C.CFUNCTYPE(C.c_int, C.c_void_p, C.c_int, C.c_void_p)
    BGThreadRunning = C.CFUNCTYPE(C.c_int, C.c_bool, C.c_int, C.c_void_p)

    def on_char(s, _id, _u):
        log.append((s or b"").decode("utf-8", "replace"))
        return 0

    def on_stat(_s, _id, _u):
        return 0

    def on_exit(status, _unload, _quit, _id, _u):
        state["exit"] = status
        return 0

    def on_data(_d, _n, _id, _u):
        return 0

    def on_init(_d, _id, _u):
        return 0

    def on_bg(_running, _id, _u):
        return 0

    # ngspice calls these from its own code (and threads): keep every one referenced until exit.
    cbs = (SendChar(on_char), SendStat(on_stat), ControlledExit(on_exit), SendData(on_data),
           SendInitData(on_init), BGThreadRunning(on_bg))
    _worker.callbacks = cbs

    class VecInfo(C.Structure):
        _fields_ = [("vname", C.c_char_p), ("vtype", C.c_int), ("vflags", C.c_short),
                    ("vrealdata", C.POINTER(C.c_double)), ("vcompdata", C.POINTER(C.c_double)),
                    ("vlength", C.c_int)]

    ng.ngSpice_Init.argtypes = [SendChar, SendStat, ControlledExit, SendData, SendInitData, BGThreadRunning,
                                C.c_void_p]
    ng.ngSpice_Init.restype = C.c_int
    ng.ngSpice_Command.argtypes = [C.c_char_p]
    ng.ngSpice_Command.restype = C.c_int
    ng.ngSpice_Circ.argtypes = [C.POINTER(C.c_char_p)]
    ng.ngSpice_Circ.restype = C.c_int
    ng.ngSpice_CurPlot.restype = C.c_char_p
    ng.ngSpice_AllVecs.argtypes = [C.c_char_p]
    ng.ngSpice_AllVecs.restype = C.POINTER(C.c_char_p)
    ng.ngGet_Vec_Info.argtypes = [C.c_char_p]
    ng.ngGet_Vec_Info.restype = C.POINTER(VecInfo)
    ng.ngSpice_AllPlots.restype = C.POINTER(C.c_char_p)

    def all_plots() -> list[str]:
        ps, out, k = ng.ngSpice_AllPlots(), [], 0
        while ps and ps[k]:
            out.append(ps[k].decode("utf-8", "replace"))
            k += 1
        return out

    ng.ngSpice_Init(*cbs, None)

    def cmd(c: str) -> int:
        return ng.ngSpice_Command(c.encode())

    # pz (the one printed) ends the process in ps mode when the circuit has a diode (ngspice 42)
    for c in ("set noaskquit", "set nomoremode", *(() if job.get("printed") else ("set ngbehavior=ps",))):
        cmd(c)
    for cm in job.get("codemodels", []):
        cmd(f"codemodel {cm}")

    lines = [ln.encode("utf-8", "replace") for ln in job["netlist"]]
    arr = (C.c_char_p * (len(lines) + 1))(*lines, None)
    rc = ng.ngSpice_Circ(arr)
    if rc != 0 or state["exit"] is not None:
        emit({"error": "ngspice rejected the netlist"})
        return 3
    before = (ng.ngSpice_CurPlot() or b"").decode()
    plots_before = set(all_plots())
    cmd(job["analysis"])
    plot = (ng.ngSpice_CurPlot() or b"").decode()
    if state["exit"] is not None or not plot or plot == before or plot == "const":
        emit({"error": "ngspice analysis failed"})
        return 4

    keep = {k.lower() for k in job["keep"]} if "keep" in job else None     # only these curves are wanted

    def read(pl: str) -> dict:
        vecs = {}
        names = ng.ngSpice_AllVecs(pl.encode())
        i = 0
        while names and names[i]:
            vn = names[i].decode("utf-8", "replace")
            i += 1
            if keep is not None and vn.lower() not in keep:
                continue
            info = ng.ngGet_Vec_Info(f"{pl}.{vn}".encode())
            if not info:
                continue
            v = info.contents
            n = v.vlength
            if v.vrealdata:
                vecs[vn] = {"re": v.vrealdata[:n]}
            elif v.vcompdata:
                both = v.vcompdata[:2 * n]
                vecs[vn] = {"re": both[::2], "im": both[1::2]}
        return vecs

    if job.get("printed"):      # pz: what it finds is called pole(1), which can't be asked for by name
        said = len(log)
        cmd("print all")
        emit({"printed": log[said:]})
        sys.stdout.flush()
        os._exit(0)
    if "runs" in job:           # the same analysis again with some values changed (spice_study.py), each run's own curves
        runs, logs = [read(plot)], [log[:]]
        for changes in job["runs"]:
            said = len(log)
            cmd(f"destroy {plot}")
            for c in (*changes, job["analysis"]):
                cmd(c)
            plot = (ng.ngSpice_CurPlot() or b"").decode()
            logs.append(log[said:])
            if state["exit"] is not None or not plot or plot == "const":
                runs.append({"error": " | ".join(log[said:]) or "ngspice analysis failed"})
                if state["exit"] is not None:
                    break
                continue
            runs.append(read(plot))
        emit({"runs": runs, "logs": logs})
        sys.stdout.flush()
        os._exit(0)
    # some analyses make more than one plot (noise: the spectrum in noise1, the totals in noise2)
    new = [pl for pl in all_plots() if pl not in plots_before and pl != "const"] or [plot]
    plots = {pl: read(pl) for pl in new}
    emit({"plot": plot, "vectors": plots.get(plot) or read(plot), **({"plots": plots} if len(plots) > 1 else {})})
    sys.stdout.flush()
    os._exit(0)  # skip ngspice's own teardown: it is not needed and can hang at exit


# ============================================================================= server side
_NUM = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)(e[+-]?\d+)?(meg|mil|[fpnumkgt])?[a-z]*$", re.I)
_ANALYSES = ("op", "tran", "ac", "dc", "noise", "tf", "sens", "pz")
_NODE = re.compile(r"[^\s(),;=*]{1,80}")
_UNSAFE = re.compile(r"^\s*\.(control|endc)\b", re.I)


def _num(v, what: str) -> str:
    """A SPICE number ('1u', '10k', 2.5e-3) as text; anything else is refused (no command injection)."""
    if isinstance(v, bool) or v is None:
        raise ValueError(f"{what} must be a number, got {v!r}")
    if isinstance(v, (int, float)):
        if not math.isfinite(v):
            raise ValueError(f"{what} must be finite, got {v!r}")
        return repr(float(v))
    s = str(v).strip()
    if not _NUM.match(s) or len(s) > 32:
        raise ValueError(f"{what} {v!r} is not a SPICE number like 1u, 10k, 2.5e-3")
    return s


_RKM = re.compile(r"^(\d*)([RrKkMmunp])(\d+)$")   # 4k7, 0R47, R47, 1M5: the letter is the decimal point


def _spice_value(s: str) -> float:
    if rkm := _RKM.match(s.strip()):
        s = f"{rkm[1] or 0}.{rkm[3]}" + {"R": "", "r": "", "M": "meg"}.get(rkm[2], rkm[2])
    m = re.match(r"^([+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?)(meg|mil|[fpnumkgt])?", s.strip(), re.I)
    mult = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "meg": 1e6, "g": 1e9,
            "t": 1e12, "mil": 25.4e-6}
    return float(m.group(1)) * mult.get((m.group(2) or "").lower(), 1.0)


_SI = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "": 1.0, "k": 1e3, "M": 1e6, "G": 1e9, "T": 1e12}
_PART_UNIT = {"R": r"(?:Ω|[Oo][Hh][Mm][Ss]?|OHMS?|R)", "C": r"(?:[Ff](?:arads?)?)", "L": r"(?:[Hh](?:enrys?|enries)?)",
              "V": "V", "A": "A", "H": "Hz"}
_UNIT_OF = {"R": "a resistor", "C": "a capacitor", "L": "an inductor", "V": "a voltage", "A": "a current",
            "H": "a frequency"}
_ANY_UNIT = "(?:Hz|" + "|".join(_PART_UNIT.values()) + ")"
_PREFIX = r"(?:[Mm][Ee][Gg]|[pPnNuUμmkKMGgTt]|f)"
_NUMBER = r"(?:\d{1,3}(?: \d{3})+(?:[.,]\d+)?|[\d.,]*\d[\d.,]*(?:[eE][+-]?\d+)?)"
_END = r"(?=$|[\s,;/_(±+-])"
_PLAIN = re.compile(rf"({_NUMBER}) ?({_PREFIX}?) ?({_ANY_UNIT}?){_END}")
_RKM = re.compile(rf"(\d*)({_PREFIX}|[RΩ])(\d{{1,3}})({_ANY_UNIT}?){_END}")
_SIZE = re.compile(r"0075|0100|0201|0402|0603|0805|1008|1206|1210|1218|1806|1808|1812|2010|2220|2225|2512|2816|"
                   r"3216|3225|1005|1608|2012|2520")
_NOTE = re.compile(r"[±+-]?/?-?\d+(?:[.,]\d+)?\s*(?:%|ppm(?:/.*)?|[mkµμ]?V(?:DC|AC|dc|ac)?\d*|m?A|m?W)|\d+/\d+\s*W", re.A)


def _number(s: str) -> float:
    """The digits, with '.' and ',' read as KiCad reads them."""
    exp = re.search(r"[eE][+-]?\d+$", s)
    tail, s = (exp[0], s[:exp.start()]) if exp else ("", s)
    s = s.replace(" ", "")
    marks = [c for c in s if c in ".,"]
    if len(set(marks)) == 2:                       # both: the last is the decimal point
        dec = marks[-1]
        if marks.count(dec) > 1 or not re.fullmatch(rf"\d{{1,3}}(?:[.,]\d{{3}})*{re.escape(dec)}\d*", s):
            raise ValueError
        s = s.replace("," if dec == "." else ".", "").replace(dec, ".")
    elif len(marks) > 1:                           # the same one twice: thousands
        if not re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", s):
            raise ValueError
        s = re.sub("[.,]", "", s)
    elif marks == [","]:
        whole, _, frac = s.partition(",")
        s = whole + frac if len(frac) == 3 and whole not in ("", "0") else f"{whole}.{frac}"
    return float(s + tail)


def read_value(text, kind: str = "") -> float:
    """The number a part's Value states, in base units: what kicad_value returns, or ValueError saying why it
    can't be read, for a check that reports the reason.

    The rules are KiCad's own, from SIM_MODEL::InferSimModel (eeschema/sim/sim_model.cpp, KiCad 10), which writes
    the SPICE netlist from the same Values:
    - prefixes f p n u m k M G T; 'Meg' is mega too; k, p, n and u also as capitals; either micro sign.
    - '10 k', '10kΩ', '10 kohm', '100 nF': spaces and the unit are allowed.
    - 4k7, 4R7, 0R47, 2u2: the letter is the decimal point. '4E7' and '1E3' are exponents.
    - one '.' or ',' is a decimal point, unless exactly three digits follow a ',' ('3,300u' is 3300u; '0,100u'
      is 0.1u). With both, the last is the decimal point.
    Read here though KiCad does not: R47 and 4k02 (IEC 60062), and a tolerance, rating, size or word after the
    value ('10k 1%', '100n 16V X7R'). Refused though KiCad reads it, because it has two meanings: '10 5' (KiCad:
    105). With kind 'R', 'C' or 'L' (a reference like 'R12' works too) another kind's unit is refused, and so are
    a resistor in femto, pico or nano, a capacitor '104' or '0.1' (KiCad: 104 and 0.1 farad) and a capacitor or inductor in kilo or mega."""
    raw = str(text)
    kind = kind[:1].upper()

    def no(why):
        return ValueError(f"value {raw!r} {why}")
    s = " ".join(unicodedata.normalize("NFKC", raw).replace("Ω", "Ω").split())
    if m := _RKM.match(s):
        whole, prefix, frac, unit = m.groups()
        if prefix in "RΩ":
            prefix, unit = "", unit or "R"
        num = float(f"{whole or 0}.{frac}")
    elif m := _PLAIN.match(s):
        try:
            num = _number(m[1])
        except ValueError:
            raise no("is not a number") from None
        prefix, unit = m[2], m[3]
        if prefix and "e" in m[1].lower():
            raise no("has an exponent and a prefix")
    else:
        raise no("is not a number with an optional prefix and unit, like 4.7k, 4k7, 100 nF")
    if prefix.lower() == "meg":
        prefix = "M"
    prefix = prefix if prefix in ("m", "M", "") else {"μ": "u", "g": "G", "t": "T"}.get(prefix.lower(), prefix.lower())
    if unit:
        is_a = next(k for k, u in _PART_UNIT.items() if re.fullmatch(u, unit))
        if kind in ("R", "C", "L") and is_a != kind:
            raise no(f"has the unit of {_UNIT_OF[is_a]}")
    if not (prefix or unit) and re.match(r"/\d+\s*W", s[m.end():]):
        raise no("is a power rating")
    for note in re.split(r"[\s;,/_()]+(?!\d+\s*W)", s[m.end():].strip()):
        note = note.strip()
        if not note or _NOTE.fullmatch(note) or _SIZE.fullmatch(note):
            continue
        if not (prefix or unit) or note[0].isdigit() and (note.isdigit() or _PLAIN.match(note) or _RKM.match(note)):
            raise no(f"can be read more than one way (what is {note!r}?)")
    if kind == "R" and prefix in ("f", "p", "n"):
        raise no("would be a resistor of under a micro-ohm")
    if kind in ("C", "L"):
        if prefix in ("k", "M", "G", "T"):
            raise no(f"would be {'a capacitor' if kind == 'C' else 'an inductor'} of {num:g} "
                     f"{({'k': 'kilo', 'M': 'mega', 'G': 'giga', 'T': 'tera'})[prefix]}{'farad' if kind == 'C' else 'henry'}")
        if not prefix and not unit and (num >= 1 or not re.match(r"[\d.,]+e", s, re.I)):     # 1e-7 is farads, 0.1 mostly microfarads
            raise no(f"has no prefix or unit: {'pF, µF' if kind == 'C' else 'nH, µH'}, or a three-digit code?")
    return num * _SI[prefix]


def kicad_value(s, kind: str = "") -> float | None:
    """A part's Value as KiCad draws it (SI notation: '1M' is 1 MΩ, '10 k' 10 kΩ, 4k7, R47, '1,5k', '100n 16V'), or
    None when it is not a value: a name ('DNP', ''), a rating or tolerance alone ('1/4W', '5%'), or text with two
    meanings. The one reader of drawn Values; read_value is the same with the reason. SPICE's rule (M = milli) is
    _spice_value, for netlist tokens. A caller lists a None as an error or as not checked."""
    try:
        return read_value(s, kind)
    except ValueError:
        return None


_NGSPICE_TOKEN = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?(meg|mil|[fpnumkgt])?[a-z]*$", re.I)


def ngspice_value(tok) -> float | None:
    """A netlist token as ngspice reads it: a number, an optional scale (M is milli, Meg mega) and letters it
    ignores.  None for anything else, RKM included ('4k7', 'R47'): ngspice does not read those as drawn, so a
    check comparing with what it ran can not take them as equal."""
    t = str(tok or "").strip()
    m = _NGSPICE_TOKEN.match(t)
    if not m:
        return None
    lead = re.match(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?", t, re.I).group(0)
    mult = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3, "k": 1e3, "meg": 1e6, "g": 1e9,
            "t": 1e12, "mil": 25.4e-6}.get((m.group(1) or "").lower(), 1.0)
    return float(lead) * mult


def _sweep(p: dict, what: str) -> str:
    """'dec 20 1 1meg' from params variation, points, fstart, fstop (ac and noise)."""
    p = {{"start": "fstart", "stop": "fstop"}.get(k, k): v for k, v in p.items()}
    var = str(p.get("variation", "dec")).lower()
    if var not in ("dec", "oct", "lin"):
        raise ValueError(f"{what} variation must be dec, oct or lin")
    pts = p.get("points", 20)
    if isinstance(pts, bool) or not isinstance(pts, (int, float)) or not 1 <= pts <= 10000:
        raise ValueError(f"{what} points must be a number from 1 to 10000")
    f0 = _num(p.get("fstart", 1), f"{what} fstart")
    f1 = _num(p.get("fstop", "1meg"), f"{what} fstop")
    if not 0 < _spice_value(f0) <= _spice_value(f1):
        raise ValueError(f"{what} needs 0 < fstart <= fstop")
    return f"{var} {int(pts)} {f0} {f1}"


def _noise_cmd(p: dict, nodes: dict) -> str:
    """noise v(out[,ref]) <source> <sweep>; nodes maps what a user writes (lower case, no '/') to
    the netlist's node, so only nodes that exist get into the command."""
    out = p.get("output")
    outs = [out] if isinstance(out, str) else list(out) if isinstance(out, (list, tuple)) else []
    if not 1 <= len(outs) <= 2 or not all(isinstance(o, str) for o in outs):
        raise ValueError("noise needs params.output: a node like 'OUT', or ['OUTP', 'OUTN'] for a difference")
    got = []
    for o in outs:
        key = _written(o, nodes)
        if key not in nodes:
            raise KeyError(f"noise output: no node {o!r}; nodes: {near(nodes, o)}")
        got.append(nodes[key].lower())  # libngspice matches node names here case-sensitively, in lower
        # case, and gives an all-zero answer (no error) for a node spelt otherwise
    src = str(p.get("source", ""))
    if not re.fullmatch(r"[VvIi][A-Za-z0-9_]{0,30}", src):
        raise ValueError("noise needs params.source: an independent V or I source with an AC value, like 'V1'")
    return f"noise v({','.join(got)}) {src.lower()} {_sweep(p, 'noise')}"


def _analysis_cmd(analysis: str, params: dict) -> str:
    p = dict(params or {})
    if analysis == "op":
        return "op"
    if analysis in ("tf", "sens", "pz"):        # spice_study.figures() checks its params against the netlist
        return analysis
    if analysis == "noise":  # its output node is checked against the netlist later (_noise_cmd)
        _sweep(p, "noise")
        return "noise"
    if analysis == "tran":
        step = _num(p.get("step", p.get("tstep")), "tran step")
        stop = _num(p.get("stop", p.get("tstop")), "tran stop")
        if _spice_value(stop) <= 0 or _spice_value(step) <= 0:
            raise ValueError("tran step and stop must be > 0")
        if _spice_value(stop) / _spice_value(step) > 5e6:
            raise ValueError("tran stop/step is over 5 million points; use a larger step")
        start = p.get("start", p.get("tstart"))
        return f"tran {step} {stop}" + (f" {_num(start, 'tran start')}" if start is not None else "")
    if analysis == "ac":
        return f"ac {_sweep(p, 'ac')}"
    if analysis == "dc":
        src = str(p.get("source", ""))
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,30}", src):
            raise ValueError("dc needs params.source, the name of a V or I source like 'V1'")
        a, b, s = (_num(p.get(k), f"dc {k}") for k in ("start", "stop", "step"))
        if _spice_value(s) == 0 or abs((_spice_value(b) - _spice_value(a)) / _spice_value(s)) > 1e6:
            raise ValueError("dc step must be non-zero and give at most a million points")
        return f"dc {src.lower()} {a} {b} {s}"  # ngspice lower-cases instance names
    raise ValueError(f"analysis must be one of {_ANALYSES}, got {analysis!r}")


_NO_MODEL = re.compile(r"^\s*(\S+)\s+__\S*\s*$")  # kicad-cli's line for a part with no SPICE model


class NothingToSimulate(ValueError):
    pass


def _netlist(schematic_path: str, skipped: list | None = None) -> list[str]:
    sch = Path(schematic_path)
    if not sch.exists() or sch.suffix != ".kicad_sch":
        raise FileNotFoundError(f"No schematic at {sch}")
    from ..sch.netlist import exported
    lines = exported(str(sch), "spice").splitlines()
    body, in_ctl = [], False
    for ln in lines:  # drop .control blocks and old analysis lines: the analysis is ours to run
        if _UNSAFE.match(ln):
            in_ctl = ln.strip().lower().startswith(".control")
            continue
        if in_ctl:
            continue
        if re.match(r"^\s*\.(op|tran|ac|dc|noise|tf|sens|pz|disto|end)\b", ln, re.I):
            continue
        m = _NO_MODEL.match(ln)
        if m:  # connectors, test points, holes...: nothing to simulate, and ngspice can't parse the line
            if skipped is not None:
                skipped.append(m.group(1))
            continue
        body.append(ln)
    if not any(ln.strip() and not ln.lstrip().startswith(("*", ".")) for ln in body[1:]):
        raise NothingToSimulate("The schematic has no simulatable parts (the SPICE netlist is empty)")
    if open_ := sorted({ln.split()[0] for ln in body[1:] if re.match(r"[A-Za-z]\w*\?\s", ln)}):       # ngspice can't parse such a name
        raise ValueError(f"parts with no number yet ({', '.join(open_)}): all that share such a name would be one part in the simulation. Number "
                         "them first with tidy(annotate={...})")
    # KiCad names the ground net GND; ngspice's ground is node 0. Rename unless a net is called 0 already; a value of 0
    # (a 0 ohm resistor, a source's DC 0) is no node.
    from .check_voltages import _elements
    if not any("0" in nodes for _, _, nodes, _ in _elements(body[1:])):
        body = [body[0]] + [re.sub(r"(?<=\s)GND(?=\s|$)", "0", ln) for ln in body[1:]]
    if not body or not body[0].lstrip().startswith((".title", "*")):
        body.insert(0, ".title kicad-mcp")
    return _expression_nodes(body) + [".end"]


def _expression_nodes(body: list[str]) -> list[str]:
    """V(OUT) in a behavioural source's expression is the net OUT, as in probes and measure: KiCad's netlist calls a net
    with a label /OUT, and ngspice takes the V(OUT) of an expression for one more node, that nothing is on."""
    nodes = {t.lower() for ln in body[1:] if ln[:1].isalpha() for t in ln.split("{")[0].split()[1:] if _NODE.fullmatch(t)}

    def spelt(m):
        return "V(" + ",".join(f"/{n}" if n.lower() not in nodes and f"/{n.lower()}" in nodes else n
                               for n in (x.strip() for x in m[1].split(","))) + ")"
    return [re.sub(r"(?i)(?<![\w.])v\(([^()=]+)\)", spelt, ln) if ln[:1].isalpha() and "=" in ln else ln for ln in body]


def _run_worker(netlist: list[str], analysis_cmd: str, work: Path, timeout: float, study: dict | None = None) -> dict:
    if analysis_cmd == "op" and not any(ln[:1].isalpha() for ln in netlist[1:]):
        return {"vectors": {}}          # no part that conducts: ngspice crashes on a circuit without one
    job = work / "job.json"
    out = work / "result.json"
    cm_dir = Path(KICAD_BIN).parent / "lib" / "ngspice"
    job.write_text(json.dumps({
        "dll_dir": str(KICAD_BIN), "netlist": netlist, "analysis": analysis_cmd, "out": str(out),
        "codemodels": [str(p).replace("\\", "/") for p in sorted(cm_dir.glob("*.cm"))],
        **(study or {})}), encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # own console: a stray Ctrl-C event can't stop it
    for _ in range(3):
        out.unlink(missing_ok=True)  # never read an earlier run's answer as this one's
        try:
            r = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), str(job)], capture_output=True,
                               text=True, timeout=timeout, stdin=subprocess.DEVNULL, cwd=str(work),
                               creationflags=flags)
        except subprocess.TimeoutExpired:
            raise RuntimeError(f"ngspice did not finish in {timeout:g} s (stopped)")
        if out.exists() or r.returncode != 0xC000013A:  # 0xC000013A: stopped by a console Ctrl-C: run again
            break
    if not out.exists():
        raise RuntimeError(f"ngspice worker died (exit {r.returncode}): {r.stderr or r.stdout}")
    res = json.loads(out.read_text(encoding="utf-8"))
    if "error" in res:
        log = res.get("log", [])
        errs = [ln for ln in log if ("rror" in ln or "warning" in ln.lower()) and "spinit" not in ln]
        raise RuntimeError(f"{res['error']}: " + " | ".join(errs or log) + _blame(netlist, log))
    _whole_run(analysis_cmd, res)
    return res


def _whole_run(analysis_cmd: str, res: dict) -> None:
    """Raise when a transient stopped before its end: ngspice keeps the points it got to and calls that a result. Of a
    study's runs with changed values, one that did is an error in that run's place."""
    kind, *args = analysis_cmd.split()
    if kind != "tran":
        return
    end = ngspice_value(args[1])

    def short(vectors: dict, log: list) -> str | None:
        t = ((vectors.get("time") or {}).get("re") or [0.0])[-1]
        if not end or t >= end * (1 - 1e-6):
            return None
        why = [ln for ln in log if re.search(r"imestep too small|aborted|singular", ln)]
        return (f"ngspice stopped at {t:.3g} s of {end:g} s (it couldn't converge): "
                + (" | ".join(dict.fromkeys(why)) or "no result is better than a cut-short one"))
    if "runs" not in res:
        if why := short(res["vectors"], res.get("log", [])):
            raise RuntimeError(why)
        return
    for i, (run, log) in enumerate(zip(res["runs"], res["logs"])):
        if "error" not in run and (why := short(run, log)):
            if not i:           # the values as drawn: there is nothing to compare the others with
                raise RuntimeError(why)
            res["runs"][i] = {"error": why}


def _blame(netlist: list[str], log: list[str]) -> str:
    """The netlist lines ngspice names in its errors, and the parts that name a model nobody defined
    (kicad-cli writes a diode's Value as its model: an LED with Value 'Green' asks for model 'green')."""
    text = " ".join(log)
    out = []
    for n in dict.fromkeys(int(m) for m in re.findall(r"Error on line (\d+)", text)):
        if 0 < n <= len(netlist):
            out.append(f"netlist line {n}: '{netlist[n - 1].strip()}'")
    missing = {m.lower() for m in re.findall(r"can't find model '([^']+)'", text, re.I)}
    users = [ln.split()[0] for ln in netlist if len(ln.split()) > 2 and ln.split()[-1].lower() in missing
             and not ln.lstrip().startswith(("*", ".", "+"))]
    if users:
        out.append(f"no SPICE model for {', '.join(users)} (its Value is read as a model name): give it Sim.* "
                   "fields, or leave it out with set.symbol_flags exclude_from_sim")
    return (" || " + "; ".join(out)) if out else ""


def _spice_node(net: str) -> str:
    """A KiCad net name as kicad-cli's SPICE netlist spells it (checked against kicad-cli 10's output):
    '{slash}' becomes '/', and ( ) [ ] < > ~ , and spaces become '_' ('Net-(D1-A)' -> 'Net-_D1-A_')."""
    return re.sub(r"[()\[\]<>~, ]", "_", net.replace("{slash}", "/"))


def _pretty(vn: str) -> str:
    """ngspice vector name -> what a user writes: '/out' -> 'OUT' style is kept lower-case by ngspice."""
    m = re.fullmatch(r"(.+)#branch", vn)
    if m:
        return f"I({m.group(1).upper()})"
    vn = re.sub(r"^v\((.*)\)$", r"\1", vn)
    return vn.lstrip("/")


def _written(name: str, names) -> str:
    """What someone wrote for a net, lower case, as `names` has it: with its slash only where the same name without one is another net's."""
    s = name.strip().lower()
    return s if s in names else s.lstrip("/")


def _probe_key(p: str, names=()) -> str:
    """names: the nets by user_names, lower case; without them the slash in front of a name is left out."""
    s = str(p).strip()
    m = re.fullmatch(r"[iI]\((.+)\)", s)
    if m:
        return f"I({m.group(1).strip().upper()})"
    m = re.fullmatch(r"[vV]\((.+)\)", s)
    if m:
        s = m.group(1)
    return _written(s, names)


def _downsample(n: int, max_points: int) -> list[int]:
    if n <= max_points:
        return list(range(n))
    step = (n - 1) / (max_points - 1)
    return sorted({round(i * step) for i in range(max_points)})


def _sig(v: float) -> float:
    return float(f"{v:.6g}") if math.isfinite(v) else v


def _plot_png(path: Path, x: list[float], xname: str, series: dict[str, list[float]], ylabel: str,
              logx: bool, title: str):
    from PIL import Image as PImage, ImageDraw
    W, H, L, R, T, B = 900, 520, 80, 170, 40, 60
    img = PImage.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    xs = [math.log10(v) if logx else v for v in x if (v > 0 or not logx)]
    if logx:
        x = [v for v in x if v > 0]
    ys = [v for s in series.values() for v in s if math.isfinite(v)]
    if not xs or not ys:
        img.save(path)
        return
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    if x1 == x0:
        x1 = x0 + 1
    if y1 == y0:
        y0, y1 = y0 - (abs(y0) or 1) * 0.1, y1 + (abs(y1) or 1) * 0.1
    pad = (y1 - y0) * 0.05
    y0, y1 = y0 - pad, y1 + pad

    def X(v):
        return L + (v - x0) / (x1 - x0) * (W - L - R)

    def Y(v):
        return H - B - (v - y0) / (y1 - y0) * (H - T - B)

    d.rectangle([L, T, W - R, H - B], outline="black")
    for k in range(6):
        gx = x0 + (x1 - x0) * k / 5
        gy = y0 + (y1 - y0) * k / 5
        d.line([X(gx), T, X(gx), H - B], fill=(225, 225, 225))
        d.line([L, Y(gy), W - R, Y(gy)], fill=(225, 225, 225))
        d.text((X(gx) - 20, H - B + 6), f"{(10 ** gx if logx else gx):.3g}", fill="black")
        d.text((6, Y(gy) - 6), f"{gy:.4g}", fill="black")
    d.text(((W - R + L) / 2 - 30, H - 25), xname + (" (log)" if logx else ""), fill="black")
    d.text((6, 12), ylabel, fill="black")
    d.text((L, 12), title, fill="black")
    colors = [(31, 119, 180), (214, 39, 40), (44, 160, 44), (148, 103, 189), (255, 127, 14), (23, 190, 207),
              (140, 86, 75), (227, 119, 194)]
    for i, (name, ys_) in enumerate(series.items()):
        c = colors[i % len(colors)]
        pts = [(X(xv), Y(yv)) for xv, yv in zip(xs, ys_ if not logx else ys_[-len(xs):]) if math.isfinite(yv)]
        if len(pts) == 1:
            d.ellipse([pts[0][0] - 3, pts[0][1] - 3, pts[0][0] + 3, pts[0][1] + 3], fill=c)
        elif pts:
            d.line(pts, fill=c, width=2)
        d.line([W - R + 10, T + 10 + 18 * i, W - R + 30, T + 10 + 18 * i], fill=c, width=3)
        d.text((W - R + 35, T + 4 + 18 * i), name[:20], fill="black")
    img.save(path)


def user_names(tokens) -> dict:
    """{a net as the netlist spells it, lower case: what a user calls it}: without the '/' of a net of the root sheet, unless another net has
    the name without it (a local label /OUT beside a global OUT, two nets)."""
    first: dict = {}
    for t in tokens:
        first.setdefault(t.lower(), t)
    return {k: t if k.lstrip("/") != k and k.lstrip("/") in first else t.lstrip("/") for k, t in first.items()}


def node_names(netlist: list[str]) -> dict:
    """{what a user writes, lower case: the node as the netlist spells it}; user_names says which have their '/'."""
    tokens = [tok for ln in netlist[1:] if (s := ln.strip()) and not s.startswith(("*", ".", "+")) for tok in s.split()[1:] if "=" not in tok and _NODE.fullmatch(tok)]
    first: dict = {}
    for t in tokens:
        first.setdefault(t.lower(), t)
    return {name.lower(): first[k] for k, name in user_names(tokens).items()}


def _points(shown: int, of: int) -> dict:
    return {"total_points": of, **({"thinned": f"{shown} of {of} points: max_points={min(of, 100_000)} gives {'them all' if of <= 100_000 else 'more'}"} if shown < of else {})}


def _noise_result(res: dict, cmd: str, netlist: list[str], skipped: list, max_points: int, plot_path) -> dict:
    """noise1 (spectral densities, V/sqrt(Hz)) and noise2 (totals over the sweep, V rms)."""
    plots = res.get("plots") or {res["plot"]: res["vectors"]}
    spec = next((v for k, v in plots.items() if "frequency" in v), {})
    totals = {k: _sig(v["re"][0]) for p in plots.values() for k, v in p.items()
              if k.endswith("_total") and v.get("re")}
    out = {"analysis": "noise", "command": cmd, "netlist": netlist, "skipped": skipped, "totals": totals,
           "units": "spectra in V/sqrt(Hz), totals in V rms over the sweep's band"}
    if spec:
        xv = spec["frequency"]["re"]
        idx = _downsample(len(xv), max_points)
        out["x"] = {"name": "frequency", "values": [_sig(xv[i]) for i in idx]}
        out["vectors"] = {k: [_sig(v["re"][i]) for i in idx] for k, v in spec.items()
                          if k != "frequency" and v.get("re")}
        out |= _points(len(idx), len(xv))
        if plot_path:
            _plot_png(Path(plot_path), out["x"]["values"], "frequency",
                      {k: [math.log10(y) if y > 0 else -30 for y in v] for k, v in out["vectors"].items()},
                      "log10 V/sqrt(Hz)", True, f"noise: {cmd}")
            out["plot"] = str(plot_path)
    return out


@_tool()
def simulate(schematic_path: str, analysis: str = "op", params: dict | None = None,
             probes: list[str] | None = None, max_points: int = 200, plot_path: str | None = None,
             timeout_s: float = 120, measure: list[str] | None = None, vary: dict | None = None) -> dict:
    """Run a SPICE simulation of the schematic with KiCad's ngspice.

    analysis, with its params (values are SPICE numbers: '10k', '1u', 2e-3):
    'op' the DC operating point; 'tran' step, stop[, start]; 'ac' variation dec|oct|lin, points, fstart, fstop (dB, degrees);
    'dc' source, start, stop, step; 'noise' output (a node or [p, n]), source (with an AC value) and ac's sweep (V/sqrt(Hz),
    V rms); 'tf' output, source: DC gain, input and output resistance; 'sens' output: how much each part moves it; 'pz'
    input, output: poles and zeros.
    probes: 'OUT', 'V(OUT)' or a source's current 'I(V1)'; default all. max_points thins the curves; plot_path (.png) draws them.
    measure: figures instead of curves, on every point: for tran rise(OUT), fall, delay(IN, OUT), freq, duty, overshoot,
    settle(OUT, 1%), thd(OUT, 1k), avg(OUT, from=1m, to=2m), rms, min, max, pp, final, at(OUT, 1m), cross(OUT, 1.65); for ac
    gain(OUT, 1k), phase(OUT, 1k), peak, f_peak, bandwidth, low_cut, and of a loop gain unity, phase_margin, gain_margin;
    'OUTP-OUTN' is a difference.
    vary: the same with other values: {'parts': {'R1': ['1k', '2k']}, 'temp': [-20, 25, 85]} runs every
    combination; {'tolerance': {'R*': '1%', 'C1': '10%'}, 'runs': 200} that many boards with random values within it. Values here and in measure are as on a schematic ('1M' is a million); in params as SPICE has
    them ('1meg').
    Returns the spread of each figure and the values at its worst; op varies the probes, the others need measure.
    Parts need SPICE models: Device:R/C/L work from their Value; sources come from Simulation_SPICE (VDC, VSIN, VPULSE)
    or Sim.* fields. GND is node 0."""
    analysis = str(analysis).lower().strip()
    cmd = _analysis_cmd(analysis, params or {})
    if isinstance(max_points, bool) or not isinstance(max_points, int) or not 2 <= max_points <= 100000:
        raise ValueError("max_points must be an integer from 2 to 100000")
    if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or not 1 <= timeout_s <= 3600:
        raise ValueError("timeout_s must be 1..3600")
    if probes is not None and (not isinstance(probes, (list, tuple)) or not all(isinstance(p, str) for p in probes)):
        raise ValueError("probes must be a list of node names like ['OUT', 'I(V1)']")
    if plot_path is not None and Path(plot_path).suffix.lower() != ".png":
        raise ValueError("plot_path must end in .png")
    if vary is not None or measure or analysis in ("tf", "sens", "pz"):
        from . import spice_study
        return spice_study.run(schematic_path, analysis, params or {}, cmd, probes, measure, vary, plot_path, float(timeout_s))
    with tempfile.TemporaryDirectory(prefix="kicad_sim_") as tmp:
        work = Path(tmp)
        skipped: list[str] = []
        netlist = _netlist(schematic_path, skipped)
        if analysis == "noise":
            cmd = _noise_cmd(params or {}, node_names(netlist))
        res = _run_worker(netlist, cmd, work, float(timeout_s))
    if analysis == "noise":
        return _noise_result(res, cmd, netlist, skipped, max_points, plot_path)

    vecs = res["vectors"]
    scale_names = {"op": None, "tran": "time", "ac": "frequency", "dc": None}
    scale = scale_names[analysis]
    if analysis == "dc":  # the sweep vector is named after the source (v-sweep / i-sweep)
        scale = next((k for k in vecs if k.endswith("-sweep")), None)
    # ngspice lower-cases node names; give them back as the schematic spells them
    case = user_names(tok for ln in netlist[1:] if ln.strip() and not ln.lstrip().startswith(("*", ".", "+")) for tok in ln.split()[1:])
    signals = {}
    for k, v in vecs.items():
        if k != scale:
            n = _pretty(k)
            signals[n if n.startswith("I(") else case.get(re.sub(r"^v\((.*)\)$", r"\1", k).lower(), n)] = v
    signals = {k: v for k, v in signals.items() if k.lower() not in ("v-sweep", "i-sweep", "frequency", "time")}
    if probes:
        have = {k if k.startswith("I(") else k.lower(): k for k in signals}
        want = {_probe_key(p, have): p for p in probes}
        missing = [p for key, p in want.items() if key not in have]
        if missing:
            raise KeyError(f"No such node/current {missing}; available: {near(signals, missing[0])}")
        signals = {want[key]: signals[have[key]] for key in want}
    out = {"analysis": analysis, "command": cmd, "netlist": netlist, "skipped": skipped}

    if analysis == "op":
        nodes = {k: _sig(v["re"][0]) for k, v in signals.items() if not k.startswith("I(") and v["re"]}
        cur = {k: _sig(v["re"][0]) for k, v in signals.items() if k.startswith("I(") and v["re"]}
        out.update(nodes=nodes, currents=cur)
        return out

    xv = vecs[scale]["re"] if scale in vecs else list(range(len(next(iter(vecs.values()))["re"])))
    idx = _downsample(len(xv), max_points)
    out["x"] = {"name": scale or "index", "values": [_sig(xv[i]) for i in idx]}
    out |= _points(len(idx), len(xv))
    series, phases = {}, {}
    for name, v in signals.items():
        if "im" in v:
            mag = [math.hypot(v["re"][i], v["im"][i]) for i in idx]
            series[name] = [_sig(20 * math.log10(m)) if m > 0 else -400.0 for m in mag]
            phases[name] = [_sig(math.degrees(math.atan2(v["im"][i], v["re"][i]))) for i in idx]
        else:
            series[name] = [_sig(v["re"][i]) for i in idx]
    out["vectors"] = series
    if phases:
        out["phase_deg"] = phases
        out["units"] = "dB / degrees (-400 dB means exactly zero)"
        if all(v <= -399 for s in series.values() for v in s):
            out["note"] = ("Every AC response is zero: no source has an AC magnitude. Use a Simulation_SPICE "
                           "VSIN source or add ac=1 to a source's Sim.Params field.")
    if plot_path:
        _plot_png(Path(plot_path), out["x"]["values"], out["x"]["name"], series,
                  "dB" if analysis == "ac" else "value", analysis == "ac", f"{analysis}: {cmd}")
        out["plot"] = str(plot_path)
    return out


if __name__ == "__main__":
    sys.exit(_worker(sys.argv[1]))
