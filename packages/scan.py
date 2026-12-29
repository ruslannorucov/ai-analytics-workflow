"""Look through the images of a package for known vulnerabilities, and list what is in them.

    python packages/scan.py dist/analytics-bank-0.5.0-1a2b3c4d-amd64.tar.gz

Next to the file it writes, for the security team of the customer:

    ....vulnerabilities.csv              every known vulnerability of both images (opens in Excel)
    ....app.cdx.json, ....db.cdx.json    the parts list of each image (SBOM, CycloneDX)

It fails when an update would fix a serious one (HIGH, CRITICAL). One without a fix does not stop a
delivery: nobody could do anything about it. install/documents/security.md says how to read the list.

Trivy (an open-source scanner) runs in a container and gets the images as files: no access to Docker
and no secrets. It is named by its digest, not only by a tag: in March 2026 tags of Trivy were
replaced by a malicious version (CVE-2026-33634).
"""

import argparse
import csv
import json
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

TRIVY = "aquasec/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36"
SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN")
SERIOUS = ("CRITICAL", "HIGH")
COLUMNS = ("image", "severity", "vulnerability", "packages", "fixed_in", "title", "note")

#: Files whose findings do not stop a delivery, and why. They stay in the list, with this note.
ACCEPTED = {
    "usr/local/bin/gosu": "Starts PostgreSQL as an unprivileged user and ends; no network. Scanners list the holes "
                          "of its whole Go version; its authors publish which of them it has.",
}


def rows_of(report: dict, image: str) -> list[dict]:
    """The findings of one Trivy report, the worst first. One row for a vulnerability of several packages."""
    rows: dict[tuple, dict] = {}
    for target in report.get("Results") or []:
        note = ACCEPTED.get(target["Target"], "")
        for found in target.get("Vulnerabilities") or []:
            package = f"{found['PkgName']} {found['InstalledVersion']}"
            row = rows.setdefault((found["VulnerabilityID"], note), {
                "image": image, "severity": found["Severity"], "vulnerability": found["VulnerabilityID"],
                "packages": package, "fixed_in": "", "title": found.get("Title", ""), "note": note})
            if package not in row["packages"].split(", "):
                row["packages"] += f", {package}"
            row["fixed_in"] = row["fixed_in"] or found.get("FixedVersion", "")
    return sorted(rows.values(), key=lambda row: (SEVERITIES.index(row["severity"]), row["packages"]))


def to_fix(rows: list[dict]) -> list[dict]:
    return [row for row in rows if row["severity"] in SERIOUS and row["fixed_in"] and not row["note"]]


def trivy(image_file: Path, cache: Path, *options: str) -> bytes:
    command = ["docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}",
               "--volume", f"{cache}:/cache", "--volume", f"{image_file.parent}:/work:ro",
               "--env", "TRIVY_CACHE_DIR=/cache", "--env", "TRIVY_SKIP_DB_UPDATE",
               TRIVY, "image", "--quiet", "--skip-version-check", "--input", f"/work/{image_file.name}", *options]
    return subprocess.run(command, check=True, stdout=subprocess.PIPE).stdout


def scan(package: Path, cache: Path) -> list[dict]:
    """Write the lists next to the package. Returns the findings of both images."""
    rows = []
    base = package.name.removesuffix(".tar.gz")
    with tempfile.TemporaryDirectory() as folder:
        with tarfile.open(package) as archive:
            for member in archive:
                name = Path(member.name).name
                if name in ("package.env", "images.tar.gz"):
                    (Path(folder) / name).write_bytes(archive.extractfile(member).read())
        settings = (line.split("=", 1) for line in (Path(folder) / "package.env").read_text().splitlines() if "=" in line)
        images = {name.removesuffix("_IMAGE").lower(): value for name, value in settings}
        subprocess.run(["docker", "load", "--quiet", "--input", f"{folder}/images.tar.gz"], check=True,
                       stdout=subprocess.DEVNULL)
        for part, image in images.items():
            file = Path(folder) / f"{part}.tar"
            subprocess.run(["docker", "save", image, "--output", file], check=True)
            rows += rows_of(json.loads(trivy(file, cache, "--scanners", "vuln", "--format", "json")), image)
            (package.parent / f"{base}.{part}.cdx.json").write_bytes(trivy(file, cache, "--format", "cyclonedx"))
    with (package.parent / f"{base}.vulnerabilities.csv").open("w", encoding="utf-8-sig", newline="") as file:
        table = csv.DictWriter(file, COLUMNS)
        table.writeheader()
        table.writerows(rows)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description="Look for known vulnerabilities in a package")
    parser.add_argument("package", type=Path, help="the .tar.gz of packages/release.sh")
    parser.add_argument("--cache", type=Path, default=Path.home() / ".cache" / "trivy",
                        help="where the list of known vulnerabilities is kept (about 1 GB)")
    options = parser.parse_args()
    options.cache.mkdir(parents=True, exist_ok=True)
    rows = scan(options.package.resolve(), options.cache.resolve())
    for image in dict.fromkeys(row["image"] for row in rows):
        counts = [f"{sum(row['image'] == image and row['severity'] == name for row in rows)} {name}" for name in SEVERITIES]
        print(f"[ .. ] {image}: {', '.join(counts)}")
    for row in to_fix(rows):
        print(f"[FAIL] {row['packages']}: {row['vulnerability']}, fixed in {row['fixed_in']}")
    if to_fix(rows):
        return 1
    print("[ OK ] no serious vulnerability that an update would fix")
    return 0


if __name__ == "__main__":
    sys.exit(main())
