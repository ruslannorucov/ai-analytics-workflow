"""Download the 9 Olist CSV files and verify their integrity.

Usage (from the backend/ folder):
    python modules/demos/scripts/download_olist.py                 # download missing files
    python modules/demos/scripts/download_olist.py --verify-only   # only check files already in data/raw

The official source is Kaggle ("Brazilian E-Commerce Public Dataset by Olist",
license CC BY-NC-SA 4.0), which needs a login. You can download the zip there
and extract it into data/raw, then run with --verify-only.

By default the files are fetched from a public GitHub mirror (OLIST_BASE_URL).
A mirror is a third party, so every file is checked against the SHA-256
checksum of the original Kaggle file before it is used.
"""

import argparse
import hashlib
import os
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts"))

from db_common import load_env  # noqa: E402
from olist_tables import DEFAULT_DATA_DIR  # noqa: E402

DEFAULT_BASE_URL = "https://media.githubusercontent.com/media/oelghareeb/ITI-Graduation-Olist/HEAD/data"

# File name -> SHA-256 of the original Kaggle file.
FILES = {
    "olist_customers_dataset.csv": "983a422239e1712ded753b3bf9ecf47dc73f144d306029dcfa99e70a226883d2",
    "olist_geolocation_dataset.csv": "b514f6fc991b9566aeba02aa5d67e2c3630f034b60a0e05aa0d082a3b66d88d6",
    "olist_order_items_dataset.csv": "0bc4d068c4fe38cbb01bd90e8746e3c613fe7b4baef75fab7b0e329701c3e279",
    "olist_order_payments_dataset.csv": "4f713964f2815dbbaa40b9488268c55aac3627bfce5aa96cf58d1f3616de3cc0",
    "olist_order_reviews_dataset.csv": "012b61c7593e34f51fa614efdf802b9c7056ce6aae5307ddb93236e7cfc797d7",
    "olist_orders_dataset.csv": "8df58ef3d2d7e9944010f7beecd9b75367f5588ec6e3c91cec19ae3345ef9ecf",
    "olist_products_dataset.csv": "3e6569628a17fbc75fd206ee357b59e20364b9afa90f5b6cd5b4d624c58aa9cc",
    "olist_sellers_dataset.csv": "1f643d2b950373b85735e7794b20986f528d7a000432e7c6f9bcbb44d0846a0e",
    "product_category_name_translation.csv": "a81f0d1f27b27e7293f761bc79e3ce8f348ee39c4b3ed3e49bde38f478586278",
}


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def is_valid(path: Path, expected: str) -> bool:
    return path.exists() and sha256_of(path) == expected


def download(url: str, target: Path, expected: str) -> bool:
    partial = target.with_name(target.name + ".part")
    try:
        with urllib.request.urlopen(url, timeout=60) as response, partial.open("wb") as out:
            while chunk := response.read(1024 * 1024):
                out.write(chunk)
    except OSError as exc:
        partial.unlink(missing_ok=True)
        print(f"[FAIL] {target.name}: download error: {exc}")
        return False
    if sha256_of(partial) != expected:
        partial.unlink()
        print(f"[FAIL] {target.name}: checksum mismatch, file discarded")
        return False
    partial.replace(target)
    return True


def main() -> int:
    load_env()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--base-url", default=os.getenv("OLIST_BASE_URL", DEFAULT_BASE_URL))
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()

    args.data_dir.mkdir(parents=True, exist_ok=True)
    ok = True
    for name, expected in FILES.items():
        target = args.data_dir / name
        if is_valid(target, expected):
            print(f"[ OK ] {name} (verified)")
        elif args.verify_only:
            print(f"[FAIL] {name}: {'checksum mismatch' if target.exists() else 'missing'}")
            ok = False
        elif download(f"{args.base_url.rstrip('/')}/{name}", target, expected):
            print(f"[ OK ] {name} (downloaded, {target.stat().st_size / 1e6:.1f} MB)")
        else:
            ok = False
    print(f"Data folder: {args.data_dir}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
