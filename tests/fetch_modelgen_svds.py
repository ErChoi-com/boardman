"""Fetch the SVDs the ADC recipe tests read that may not be copied into this repository (ST's end-user licence),
each at the pinned commit tests/data/modelgen_adc/svd/fetch.json names, and check its hash.

    python tests/fetch_modelgen_svds.py
"""
import hashlib
import json
import sys
import urllib.request
from pathlib import Path

SVD = Path(__file__).resolve().parent / "data" / "modelgen_adc" / "svd"


def main():
    for item in json.loads((SVD / "fetch.json").read_text()):
        dst = SVD / item["path"]
        if dst.exists() and hashlib.sha256(dst.read_bytes()).hexdigest() == item["sha256"]:
            continue
        with urllib.request.urlopen(item["url"], timeout=120) as r:
            data = r.read()
        got = hashlib.sha256(data).hexdigest()
        if got != item["sha256"]:
            sys.exit(f"{item['path']}: sha256 {got}, expected {item['sha256']}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        print(f"{item['path']}: fetched, hash checked")


if __name__ == "__main__":
    main()
