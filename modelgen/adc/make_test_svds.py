"""Write the SVDs the ADC recipe tests read (tests/data/modelgen_adc/svd) and list those to fetch.

    python3 -I make_test_svds.py <svd root> <out dir>

An SVD under a licence that lets it be shared (ST's Apache-2.0 files, whose header says so) is cut to the
recipe's ADC block, its header with the licence notice kept as it is. cmsis-svd-data's STMicro files, most of
them under ST's end-user licence, are not copied: tests/fetch_modelgen_svds.py fetches them at a pinned commit
and checks their hash, from the list this writes (fetch.json).
"""
import glob
import hashlib
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def cut(text, keep):
    head, rest = text.split("<peripherals>", 1)
    blocks = re.findall(r"[ \t]*<peripheral\b.*?</peripheral>\s*?\n", rest, re.S)
    named = {re.search(r"<name>\s*([^<]+?)\s*</name>", b).group(1): b for b in blocks}
    want = set(keep)
    for k in list(want):                      # a derived block needs the one it derives from
        m = re.search(r'derivedFrom="([^"]+)"', named[k].split(">", 1)[0])
        if m:
            want.add(m.group(1))
    body = "".join(b for n, b in named.items() if n in want)
    return head + "<peripherals>\n" + body + "  </peripherals>\n</device>\n"


def main(root, out):
    fetch = []
    for path in sorted(glob.glob(os.path.join(HERE, "recipes", "*.json"))):
        rc = json.load(open(path))
        src = os.path.join(root, rc["svd_file"])
        text = open(src, encoding="utf-8").read()
        repo, rel = rc["svd_file"].split("/", 1)
        if "SPDX-License-Identifier: Apache-2.0" in text[:2000] and repo != "cmsis-svd-data":
            dst = os.path.join(out, rc["svd_file"])
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "w", encoding="utf-8") as f:
                f.write(cut(text, [rc["svd_peripheral"]]))
            print(f"{rc['svd_file']}: cut to {rc['svd_peripheral']}")
            continue
        commit = subprocess.run(["git", "-C", os.path.join(root, repo), "rev-parse", "HEAD"],
                                capture_output=True, text=True, check=True).stdout.strip()
        url = subprocess.run(["git", "-C", os.path.join(root, repo), "remote", "get-url", "origin"],
                             capture_output=True, text=True, check=True).stdout.strip()
        url = url.removesuffix(".git").replace("https://github.com/", "https://raw.githubusercontent.com/")
        fetch.append({"path": rc["svd_file"], "url": f"{url}/{commit}/{rel}",
                      "sha256": hashlib.sha256(open(src, "rb").read()).hexdigest()})
        print(f"{rc['svd_file']}: to fetch")
    with open(os.path.join(out, "fetch.json"), "w") as f:
        json.dump(fetch, f, indent=1)
        f.write("\n")


if __name__ == "__main__":
    main(*sys.argv[1:3])
