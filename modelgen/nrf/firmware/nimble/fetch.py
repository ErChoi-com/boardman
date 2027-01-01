#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fetch the third-party sources at pinned commits into third_party/.

Plain Python 3.8+, standard library only, the same on Windows, Linux and macOS:

    python fetch.py            fetch what is missing, check what is there
    python fetch.py --check    only check
    python fetch.py --force    fetch everything again

Only the files the build needs are unpacked. Nothing is patched. Each tree is
compared with a SHA-256 taken over its file names and contents, so a changed
download or a local edit in third_party/ is noticed.
"""
import argparse
import hashlib
import io
import pathlib
import shutil
import sys
import urllib.request
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
DEST = HERE / "third_party"

N = "nimble/"
SOURCES = {
    "mynewt-nimble": dict(
        repo="apache/mynewt-nimble",
        commit="afc98b41118294eab80338a009d7c4acd722d816",   # 21 Dec 2026, after 1.11.0
        licence="Apache-2.0",
        tree="ade2395a448b64816b436694a15532b9f75554b5cf4841ad5746fb6dedd8aa8e",
        keep=["LICENSE", "NOTICE", N + "syscfg.yml", N + "include/",
              N + "controller/include/", N + "controller/src/",
              N + "controller/syscfg.yml", N + "controller/syscfg.hbd.yml",
              N + "drivers/nrf5x/",
              N + "host/syscfg.yml", N + "host/include/", N + "host/src/",
              N + "host/util/", N + "host/store/",
              N + "host/services/gap/", N + "host/services/gatt/",
              N + "host/services/bas/",
              N + "transport/include/", N + "transport/src/",
              "porting/nimble/", "porting/npl/freertos/"],
    ),
    "FreeRTOS-Kernel": dict(
        repo="FreeRTOS/FreeRTOS-Kernel",
        commit="42f31723b1badb1cf23dbf05934d3d0d8ad65435",   # V11.3.4
        licence="MIT",
        tree="cbe2873372f698932e8cc844957f4da1e73618377fc3717c2fac33ca0d66c512",
        keep=["LICENSE.md", "include/", "tasks.c", "queue.c", "list.c",
              "timers.c", "portable/GCC/ARM_CM4F/",
              "portable/MemMang/heap_3.c"],
    ),
    "nrfx": dict(
        repo="NordicSemiconductor/nrfx",
        commit="5822caf07442042310103c391dd91cbcaaaa1beb",   # v4.7.1
        licence="BSD-3-Clause (two MDK start-up files: Apache-2.0)",
        tree="036e159372219a71e7533892387468d5b7c81b922cac121127d3ae67d254e9c7",
        keep=["LICENSE", "nrfx.h", "hal/", "haly/nrfy_common.h",
              "drivers/nrfx_", "templates/", "bsp/stable/nrfx_",
              "bsp/stable/soc/", "bsp/stable/templates/nrfx_templates_config.h",
              "bsp/stable/templates/nrfx_config_ext.h",
              "bsp/stable/templates/nrfx_config_nrf52840.h",
              "bsp/stable/mdk/nrf", "bsp/stable/mdk/common/"],
        drop=[".svd", "/mdk/nrf51/", "/mdk/nrf53/", "/mdk/nrf54h/",
              "/mdk/nrf54l/", "/mdk/nrf71/", "/mdk/nrf91/", "/mdk/nrf92/"],
    ),
    "CMSIS_6": dict(
        repo="ARM-software/CMSIS_6",
        commit="840f74e17d601d0e3836faf2f054accddcd9c855",   # 18 Dec 2026
        licence="Apache-2.0",
        tree="0c34587ae56729e2429c22baf1f1dead1c9596b0b086ace4caca63ade9d1e5b9",
        keep=["LICENSE", "CMSIS/Core/Include/"],
    ),
    "mbedtls": dict(
        repo="Mbed-TLS/mbedtls",
        commit="82e69999f91126589a28b70dd75b69fbcabe2711",   # v3.6.8 (LTS)
        licence="Apache-2.0 OR GPL-2.0-or-later",
        tree="6494b4a14518c2e006e688bed9704270be4329f92c1fbcc2584ecae53c07d389",
        keep=["LICENSE", "include/", "library/"],
    ),
}


def tree_hash(root):
    h = hashlib.sha256()
    files = [p for p in root.rglob("*") if p.is_file()]
    for p in sorted(files, key=lambda q: q.relative_to(root).as_posix()):
        h.update(p.relative_to(root).as_posix().encode() + b"\0")
        h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def fetch(name, src):
    url = "https://codeload.github.com/%s/zip/%s" % (src["repo"], src["commit"])
    print("fetching %s @ %s" % (src["repo"], src["commit"][:10]), flush=True)
    with urllib.request.urlopen(url, timeout=120) as r:
        data = r.read()
    root = DEST / name
    if root.exists():
        shutil.rmtree(root)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            rel = info.filename.split("/", 1)[1]
            if ".." in rel.split("/") or rel.startswith("/"):
                raise SystemExit("unsafe path in archive: " + rel)
            if not any(rel.startswith(k) for k in src["keep"]):
                continue
            if any(d in "/" + rel for d in src.get("drop", ())):
                continue
            out = root / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(z.read(info))


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="only check")
    ap.add_argument("--force", action="store_true", help="fetch again")
    args = ap.parse_args()
    bad = 0
    for name, src in SOURCES.items():
        root = DEST / name
        have = tree_hash(root) if root.exists() else None
        if not args.check and (args.force or have != src["tree"]):
            fetch(name, src)
            have = tree_hash(root)
        ok = have == src["tree"]
        bad += not ok
        print("%-16s %s  %s" % (name, src["commit"][:10],
                                "ok" if ok else "MISSING" if have is None
                                else "DIFFERS: " + have))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
