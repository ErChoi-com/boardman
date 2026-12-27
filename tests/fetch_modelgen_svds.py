"""Fetch the SVDs the ADC recipe tests read that may not be copied into this repository (ST's end-user licence),
each at the pinned commit tests/data/modelgen_adc/svd/fetch.json names, and check its hash.

    python tests/fetch_modelgen_svds.py
"""
import hashlib
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

SVD = Path(__file__).resolve().parent / "data" / "modelgen_adc" / "svd"

# CI's jobs all ask at once, and the server then turns some away (503) for longer than a few seconds
TRIES, LONGEST_WAIT = 9, 45      # about four minutes in all


def download(url):
    for n in range(1, TRIES + 1):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                return r.read()
        except (urllib.error.URLError, OSError) as e:
            refused = isinstance(e, urllib.error.HTTPError) and e.code < 500 and e.code != 429
            if refused or n == TRIES:
                raise
            print(f"{url}: {e}; try {n + 1} of {TRIES}", flush=True)
            time.sleep(min(2 ** n, LONGEST_WAIT))


def main():
    for item in json.loads((SVD / "fetch.json").read_text()):
        dst = SVD / item["path"]
        if dst.exists() and hashlib.sha256(dst.read_bytes()).hexdigest() == item["sha256"]:
            continue
        data = download(item["url"])
        got = hashlib.sha256(data).hexdigest()
        if got != item["sha256"]:
            sys.exit(f"{item['path']}: sha256 {got}, expected {item['sha256']}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        print(f"{item['path']}: fetched, hash checked")


if __name__ == "__main__":
    main()
