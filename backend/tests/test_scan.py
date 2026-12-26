"""The vulnerability check of a package (packages/scan.py), without Docker."""

import sys

from tests.test_packages import REPO_DIR

sys.path.insert(0, str(REPO_DIR / "packages"))

import scan  # noqa: E402


def finding(name, severity, package="lib", fixed=None):
    found = {"VulnerabilityID": name, "Severity": severity, "PkgName": package, "InstalledVersion": "1.0"}
    return found | ({"FixedVersion": fixed} if fixed else {})


def test_only_a_serious_one_with_a_fix_stops_a_delivery():
    report = {"Results": [
        {"Target": "debian", "Vulnerabilities": [
            finding("CVE-1", "LOW", fixed="1.1"), finding("CVE-2", "HIGH"), finding("CVE-3", "CRITICAL", fixed="1.1")]},
        {"Target": "Python"},
        {"Target": "usr/local/bin/gosu", "Vulnerabilities": [finding("CVE-4", "HIGH", "stdlib", "1.1")]},
    ]}
    rows = scan.rows_of(report, "app:1")
    assert [row["vulnerability"] for row in rows] == ["CVE-3", "CVE-2", "CVE-4", "CVE-1"]
    assert [row["vulnerability"] for row in scan.to_fix(rows)] == ["CVE-3"]
    assert rows[2]["note"].startswith("Starts PostgreSQL")


def test_one_row_for_one_vulnerability_of_several_packages():
    report = {"Results": [{"Target": "debian", "Vulnerabilities": [
        finding("CVE-1", "HIGH", "mount"), finding("CVE-1", "HIGH", "login"), finding("CVE-1", "HIGH", "login")]}]}
    assert [row["packages"] for row in scan.rows_of(report, "app:1")] == ["mount 1.0, login 1.0"]


def test_nothing_found():
    assert scan.rows_of({}, "app:1") == scan.to_fix([]) == []


def test_the_scanner_is_named_by_its_digest():
    assert "@sha256:" in scan.TRIVY
