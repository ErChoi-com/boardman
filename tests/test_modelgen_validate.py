"""validate.py grades every downloaded SVD and records how far its source is trusted, from data
(sources.json), so a new source needs no code; common.py finds Renode and the files pairs.tsv names on
Windows or Linux alike.

pair.py ranks SVDs by source strength first, so a file graded under the wrong source can pair a chip with a
community guess over the vendor's own file; a path misread on one OS makes every later step read nothing.
Each test writes the folders it reads.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _modelgen_chips as C  # noqa: E402
import common as CM  # noqa: E402
import validate as M  # noqa: E402

from quality import properties as P  # noqa: E402


def test_source_of_follows_the_first_matching_pattern():
    """Community folders of cmsis-svd-data are community, the rest of it a vendor mirror; Antmicro's svd/ copies
    (one level only) a mirror; TI conversions under svd_extra/ti converted; other vendor packs vendor; anything
    else unknown; Windows separators read the same. Catches: a community file graded as a vendor file (it
    then outranks the vendor's), a nested file under svd/ taken as Antmicro's."""
    want = {"x/dl/cmsis-svd-data/data/Foo-Community/a.svd": "community",
            "x/dl/cmsis-svd-data/data/STMicro/STM32F0x0.svd": "vendor-mirror",
            "dl/svd/STM32F103.svd": "vendor-mirror", "dl/svd/sub/X.svd": "unknown",
            r"C:\m\dl\svd_extra\ti\cc\x.svd": "converted", "dl/svd_extra/renesas2/r.svd": "vendor-mirror",
            "dl/svd_extra/nxp/mcux/LPC55S69.svd": "vendor", "elsewhere/X.svd": "unknown"}
    got = {p: M.source_of(Path(p)) for p in want}
    assert got == want, {p: (got[p], want[p]) for p in want if got[p] != want[p]}
    assert set(json.loads(M.SOURCES_FILE.read_text())["strength"]) >= {s for _, s in M.SOURCES} | {"unknown"}


def test_a_new_source_is_data_only(work):
    """A source added to the list (packs/**) is found and graded with no code change; a .gz beside its unpacked
    copy is the same file; a file with no .svd in its name is not an SVD; sources are walked in order and a
    file is listed once, under the first pattern that names it. Catches: a hard-coded folder list, the same
    device graded twice from its .gz."""
    dl = work / "dl"
    for f in ("packs/v/A.svd", "packs/v/B.svd.gz", "packs/v/B.svd", "packs/v/readme.txt", "svd/C.svd", "other/D.svd"):
        (dl / f).parent.mkdir(parents=True, exist_ok=True)
        (dl / f).write_text("x")
    srcs = [("svd/*", "vendor-mirror"), ("packs/**", "vendor"), ("packs/v/*", "community")]
    got = [p.relative_to(dl).as_posix() for p in M.svd_files(dl, srcs)]
    assert got == ["svd/C.svd", "packs/v/A.svd", "packs/v/B.svd"], got
    assert M.source_of(dl / "packs/v/A.svd", srcs) == "vendor"


def test_validate_keeps_the_strongest_source_per_device_and_records_why(work):
    """DEMOA from Antmicro's copy (vendor mirror) and from a community folder with a higher score: the mirror
    is kept and the community file marked superseded by it; the same for DEMOB, whose community file is graded
    first and the mirror second; each records its source and SHA-256; a file that
    does not parse, and a stub of two peripherals, are defective; an SVD with no cpu element is noted. ELF
    blobs named with their size and SHA-1 are checked against them. Catches: score before source, a
    defective file kept, a firmware download with a wrong checksum passed, a stronger file graded after a
    weaker one judged by score alone."""
    dl = work / "dl"
    (dl / "svd").mkdir(parents=True)
    (dl / "cmsis-svd-data" / "data" / "Demo-Community").mkdir(parents=True)
    (dl / "elf").mkdir()
    mirror = dl / "svd" / "DEMOA.svd"
    mirror.write_text(C.chip_svd("DEMOA"))
    comm = dl / "cmsis-svd-data" / "data" / "Demo-Community" / "DEMOA.svd"
    comm.write_text(C.chip_svd("DEMOA", timers=(2, 3, 4, 5), cpu=None))
    comm_b = dl / "cmsis-svd-data" / "data" / "Demo-Community" / "DEMOB.svd"      # graded before the mirror below
    comm_b.write_text(C.chip_svd("DEMOB", timers=(2, 3, 4, 5)))
    (dl / "cmsis-svd-data" / "data" / "Demo").mkdir()
    mirror_b = dl / "cmsis-svd-data" / "data" / "Demo" / "DEMOB.svd"
    mirror_b.write_text(C.chip_svd("DEMOB"))
    (dl / "svd" / "BROKEN.svd").write_text("<device><name>")
    (dl / "svd" / "STUB.svd").write_text(C.svd_text("STUB", [{"name": "A", "base": 1, "regs": [C.reg("R", 0)]}]))
    import hashlib
    blob = b"\x7fELF\x01\x01" + b"\0" * 10 + b"\x02\x00\x28\x00" + b"\0" * 40
    ok = dl / "elf" / f"fw.elf-s_{len(blob)}-{hashlib.sha1(blob).hexdigest()}"
    ok.write_bytes(blob)
    (dl / "elf" / f"bad.elf-s_{len(blob)}-{'0' * 40}").write_bytes(blob)
    out = work / "samples.json"
    M.main(dl, out)
    S = json.loads(out.read_text())
    svd = {Path(s["file"]).relative_to(dl).as_posix(): s for s in S["svd"]}
    m, c = svd["svd/DEMOA.svd"], svd["cmsis-svd-data/data/Demo-Community/DEMOA.svd"]
    assert (m["source"], c["source"]) == ("vendor-mirror", "community") and c["score"] > m["score"], (m, c)
    assert "superseded_by" not in m and c["superseded_by"] == str(mirror), c
    mb, cb = svd["cmsis-svd-data/data/Demo/DEMOB.svd"], svd["cmsis-svd-data/data/Demo-Community/DEMOB.svd"]
    assert cb["score"] > mb["score"] and "superseded_by" not in mb and cb["superseded_by"] == str(mirror_b), (mb, cb)
    assert m["sha256"] == hashlib.sha256(mirror.read_bytes()).hexdigest() and "no cpu element" in c["notes"]
    assert svd["svd/BROKEN.svd"]["defects"][0].startswith("parse") and svd["svd/STUB.svd"]["defects"] == ["only 1 peripherals"]
    elf = {e["file"]: e for e in S["elf"]}
    assert elf[ok.name]["defects"] == [] and elf[ok.name]["arch"] == "arm", elf[ok.name]
    assert any(e["defects"] == ["sha1 mismatch"] for e in S["elf"]), S["elf"]
    C.run_script("validate.py", dl, work / "cli.json")
    assert json.loads((work / "cli.json").read_text()) == S


# ---------------------------------------------------------------------------- common
def test_local_path_reads_windows_and_posix_rows_the_same():
    """'dl\\svd\\X.svd' and 'dl/svd/X.svd' are one file under modelgen; an absolute path stays; reading a result
    again changes nothing (idempotent). Catches: Windows rows of pairs.tsv read as one long file name on Linux."""
    assert CM.local_path("dl\\svd\\X.svd") == CM.local_path("dl/svd/X.svd") == CM.MODELGEN / "dl" / "svd" / "X.svd"
    P.idempotent(CM.local_path, lambda rng: rng.choice(["dl\\a\\b.svd", "dl/x.svd", str(Path.cwd() / "y.svd")]),
                 seeds=range(20))


def test_read_pairs_takes_the_first_two_columns(work):
    """Blank lines and comments are skipped, a third column (other cores' SVDs) is ignored, and the repl is
    taken from platforms/cpus. Catches: a multi-core row failing to unpack, a comment read as a chip."""
    t = work / "pairs.tsv"
    t.write_text("# chip\tsvd\n\nchip_a.repl\tdl\\svd\\A.svd\nchip_b.repl\tdl/svd/B0.svd\tdl/svd/B1.svd\n")
    cpus = work / "cpus"
    assert CM.read_pairs(t, cpus) == [(cpus / "chip_a.repl", CM.MODELGEN / "dl/svd/A.svd"),
                                      (cpus / "chip_b.repl", CM.MODELGEN / "dl/svd/B0.svd")]


def test_renode_is_found_in_every_layout(work):
    """The folder given, else $RENODE, else modelgen/renode/<version> (one holding platforms/), else the folder
    of the renode on PATH, else the package's install folder when a renode is on PATH;
    the command is the portable launcher, else dotnet with bin/Renode.dll (the Linux package), else renode on
    PATH; the robot runner's server is the launcher or the dll's folder. None of these: an error that says
    how to point at Renode. Catches: a Linux package (no launcher in the folder) taken for no Renode, the
    runner pointed at a launcher that does not exist."""
    portable, package, home = work / "portable", work / "package", work / "mg"
    for d in (portable / "platforms", package / "platforms", package / "bin", home / "renode" / "1.17" / "platforms"):
        d.mkdir(parents=True)
    (portable / "renode").write_text("")
    (package / "bin" / "Renode.dll").write_text("")
    fake_which = {"renode": str(package / "bin" / "renode"), "dotnet": "/usr/bin/dotnet"}
    old = os.environ.pop(CM.RENODE_ENV, None)
    try:
        assert CM.renode_root(portable) == portable.resolve()
        os.environ[CM.RENODE_ENV] = str(package)
        assert CM.renode_root() == package.resolve()
        del os.environ[CM.RENODE_ENV]
        (home / "renode" / "1.16").mkdir()                     # an older download, unpacked elsewhere
        with C.patched(CM, MODELGEN=home):
            assert CM.renode_root() == home / "renode" / "1.17"
        with C.patched(CM, MODELGEN=work / "none"), C.patched(CM.shutil, which={"renode": str(portable / "renode")}.get):
            assert CM.renode_root() == portable.resolve()
        (work / "usr" / "bin").mkdir(parents=True)              # the package's launcher, away from its folder
        launcher = {"renode": str(work / "usr" / "bin" / "renode")}.get
        with C.patched(CM, MODELGEN=work / "none", INSTALL_DIRS=(package,)), C.patched(CM.shutil, which=launcher):
            assert CM.renode_root() == package
        for which in (lambda n: None, launcher):
            with C.patched(CM, MODELGEN=work / "none", INSTALL_DIRS=()), C.patched(CM.shutil, which=which):
                try:
                    CM.renode_root()
                    raise AssertionError("no Renode, yet one was found")
                except FileNotFoundError as e:
                    assert CM.RENODE_ENV in str(e)
    finally:
        if old is not None:
            os.environ[CM.RENODE_ENV] = old
    assert CM.renode_cmd(portable) == [str(portable / "renode")]
    with C.patched(CM.shutil, which=fake_which.get):
        assert CM.renode_cmd(package) == ["/usr/bin/dotnet", str(package / "bin" / "Renode.dll")]
        assert CM.renode_cmd(work) == [fake_which["renode"]]
    with C.patched(CM.shutil, which=lambda n: None):
        for f in (CM.renode_cmd, CM.renode_server):
            try:
                f(work)
                raise AssertionError(f"{f.__name__} found Renode in an empty folder")
            except FileNotFoundError:
                pass
    assert CM.renode_server(portable) == (portable, "renode")
    assert CM.renode_server(package) == (package / "bin", "Renode.dll")
