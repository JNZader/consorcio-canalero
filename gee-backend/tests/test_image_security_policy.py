"""Fail-closed contracts for frozen production image vulnerability debt."""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

import pytest


REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "gee-backend/scripts/validate_image_security_policy.py"
REPO_POLICY = REPO_ROOT / "gee-backend/security/frozen-image-debt.json"
FIXTURES = Path(__file__).parent / "fixtures/image_security"
SOURCE_REPOSITORY = "https://github.com/JNZader/consorcio-canalero"
SOURCE_REVISION = "a" * 40
BACKEND_REF = "local/consorcio-backend:test"
BACKEND_DAEMON_IMAGE_ID = "sha256:" + ("1" * 64)
BACKEND_REGISTRY_MANIFEST_DIGEST = "sha256:" + ("6" * 64)
BACKEND_PLATFORM_MANIFEST_DIGEST = "sha256:" + ("7" * 64)
BACKEND_CONFIG_DIGEST = "sha256:" + ("8" * 64)
GEO_REF = "local/consorcio-geo-worker:test"
GEO_DAEMON_IMAGE_ID = "sha256:" + ("5" * 64)
GEO_PLATFORM_MANIFEST_DIGEST = "sha256:" + ("9" * 64)
GEO_CONFIG_DIGEST = "sha256:" + ("0" * 64)
UTIL_LINUX_PACKAGES = (
    "bsdutils",
    "libblkid1",
    "liblastlog2-2",
    "libmount1",
    "libsmartcols1",
    "libuuid1",
    "login",
    "mount",
    "util-linux",
)
BACKEND_BASE = (
    "python:3.15.2-slim-trixie@"
    "sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e"
)
GEO_BASE = (
    "ghcr.io/osgeo/gdal:ubuntu-small-3.13.4@"
    "sha256:8e046b5a136714258d371e3b6b56a231832654ed05bf101a116d92db1effa1bf"
)


def _load_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _retag_report(report: dict[str, Any], image_ref: str) -> None:
    old_ref = report["ArtifactName"]
    report["ArtifactName"] = image_ref
    report["Metadata"]["Reference"] = image_ref
    report["Metadata"]["RepoTags"] = [
        image_ref if tag == old_ref else tag for tag in report["Metadata"]["RepoTags"]
    ]
    for result in report["Results"]:
        target = result.get("Target")
        if isinstance(target, str) and (target == old_ref or target.startswith(f"{old_ref} ")):
            result["Target"] = image_ref + target[len(old_ref) :]


def _write_json(path: Path, value: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
    return path


def _finding() -> dict[str, Any]:
    return {
        "target": "Debian GNU/Linux 13 (trixie)",
        "class": "os-pkgs",
        "type": "debian",
        "cve": "CVE-2026-10001",
        "pkg_id": "libexample@1.0.0",
        "purl": "pkg:deb/debian/libexample@1.0.0?arch=amd64",
        "installed": "1.0.0",
        "severity": "HIGH",
        "status": "affected",
        "fixed": "",
        "count": 1,
    }


def _scanner_metadata() -> dict[str, Any]:
    return {
        "Version": "0.70.0",
        "VulnerabilityDB": {
            "Version": 2,
            "UpdatedAt": "2026-07-22T23:00:00Z",
            "DownloadedAt": "2026-07-22T23:30:00Z",
            "NextUpdate": "2026-07-24T00:00:00Z",
        },
    }


def _provenance(image_ref: str, image_id: str, role: str) -> dict[str, Any]:
    platform_manifest_digest = (
        BACKEND_PLATFORM_MANIFEST_DIGEST if role == "backend" else GEO_PLATFORM_MANIFEST_DIGEST
    )
    config_digest = BACKEND_CONFIG_DIGEST if role == "backend" else GEO_CONFIG_DIGEST
    base_image = BACKEND_BASE if role == "backend" else GEO_BASE
    return {
        "source_revision": SOURCE_REVISION,
        "image_ref": image_ref,
        "image_id": image_id,
        "platform_manifest_digest": platform_manifest_digest,
        "config_digest": config_digest,
        "report_sha256": "sha256:" + ("f" * 64),
        "scanned_at": "2026-07-23T00:00:00Z",
        "platform": "linux/amd64",
        "base_image": base_image,
        "scanner": {
            "name": "trivy",
            "version": "0.70.0",
            "report_schema_version": 2,
            "vulnerability_db": {
                "version": 2,
                "updated_at": "2026-07-22T23:00:00Z",
                "downloaded_at": "2026-07-22T23:30:00Z",
                "next_update": "2026-07-24T00:00:00Z",
            },
        },
    }


def _active_policy() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "active": True,
        "issue": "https://github.com/JNZader/consorcio-canalero/issues/9",
        "owner": "JNZader",
        "renewal_allowed": False,
        "scanner": {
            "name": "trivy",
            "version": "0.70.0",
            "report_schema_version": 2,
        },
        "platform": "linux/amd64",
        "source_repository": SOURCE_REPOSITORY,
        "deadlines": {
            "CRITICAL": "2026-07-29T00:00:00Z",
            "HIGH": "2026-08-05T00:00:00Z",
            "absolute_sunset": "2026-08-21T00:00:00Z",
        },
        "images": {
            "backend": {
                "dockerfile": "gee-backend/Dockerfile",
                "base_image": BACKEND_BASE,
                "allowed_repositories": [
                    "local/consorcio-backend",
                    "ghcr.io/jnzader/consorcio-canalero/backend",
                ],
                "baseline_generated_from": _provenance(
                    BACKEND_REF,
                    BACKEND_DAEMON_IMAGE_ID,
                    "backend",
                ),
                "findings": [_finding()],
            },
            "geo-worker": {
                "dockerfile": "gee-backend/Dockerfile.geo",
                "base_image": GEO_BASE,
                "allowed_repositories": [
                    "local/consorcio-geo-worker",
                    "ghcr.io/jnzader/consorcio-canalero/geo-worker",
                ],
                "baseline_generated_from": _provenance(
                    GEO_REF,
                    GEO_DAEMON_IMAGE_ID,
                    "geo-worker",
                ),
                "findings": [],
            },
        },
    }


def _write_dockerfiles(root: Path) -> None:
    backend = root / "gee-backend/Dockerfile"
    geo = root / "gee-backend/Dockerfile.geo"
    backend.parent.mkdir(parents=True, exist_ok=True)
    backend.write_text(
        f"FROM {BACKEND_BASE} AS build\n"
        "FROM build AS development\n"
        f"FROM {BACKEND_BASE} AS production\n",
        encoding="utf-8",
    )
    geo.write_text(f"FROM {GEO_BASE}\n", encoding="utf-8")


def _run(
    tmp_path: Path,
    *,
    role: str = "backend",
    policy: dict[str, Any] | None = None,
    report: dict[str, Any] | None = None,
    expected_ref: str | None = None,
    expected_id: str | None = None,
    expected_manifest_digest: str | None = None,
    now: str = "2026-07-23T00:00:00Z",
    command: str = "validate",
) -> subprocess.CompletedProcess[str]:
    _write_dockerfiles(tmp_path)
    policy_path = _write_json(tmp_path / "policy.json", policy or _active_policy())
    if report is None:
        fixture = "trivy-backend-one-finding.json" if role == "backend" else "trivy-geo-empty.json"
        report = _load_fixture(fixture)
    report_path = _write_json(tmp_path / "report.json", report)
    expected_ref = expected_ref or (BACKEND_REF if role == "backend" else GEO_REF)
    expected_id = expected_id or (
        BACKEND_DAEMON_IMAGE_ID if role == "backend" else GEO_DAEMON_IMAGE_ID
    )
    command_line = [
        sys.executable,
        str(SCRIPT),
        command,
        "--policy",
        str(policy_path),
        "--report",
        str(report_path),
        "--image-role",
        role,
        "--expected-image-ref",
        expected_ref,
        "--expected-image-id",
        expected_id,
        "--expected-source-revision",
        SOURCE_REVISION,
        "--expected-source-repository",
        SOURCE_REPOSITORY,
        "--repo-root",
        str(tmp_path),
        "--now",
        now,
    ]
    if expected_manifest_digest is not None:
        command_line += ["--expected-manifest-digest", expected_manifest_digest]
    if command == "snapshot":
        scanner_metadata_path = _write_json(
            tmp_path / "trivy-version.json",
            _scanner_metadata(),
        )
        platform_manifest_digest = (
            BACKEND_PLATFORM_MANIFEST_DIGEST if role == "backend" else GEO_PLATFORM_MANIFEST_DIGEST
        )
        config_digest = BACKEND_CONFIG_DIGEST if role == "backend" else GEO_CONFIG_DIGEST
        command_line += [
            "--scanner-metadata",
            str(scanner_metadata_path),
            "--platform-manifest-digest",
            platform_manifest_digest,
            "--image-config-digest",
            config_digest,
            "--output",
            str(tmp_path / "snapshot.json"),
        ]
    return subprocess.run(
        command_line,
        cwd=tmp_path,
        text=True,
        capture_output=True,
        check=False,
    )


def _assert_rejected(result: subprocess.CompletedProcess[str], fragment: str) -> None:
    assert result.returncode == 1, result.stdout
    assert fragment.lower() in result.stderr.lower()


def _hotfix_body(start_marker: str) -> str:
    """Return the RUN body of the hotfix block that starts at ``start_marker``.

    Each hotfix is delimited by its own ``# Security hotfix (...)`` comment and
    ends at the next hotfix marker or at the ``# COPY merges directories``
    comment that follows the last one, so adding a block never leaks into the
    body extracted for its predecessor.
    """
    dockerfile = (REPO_ROOT / "gee-backend/Dockerfile").read_text(encoding="utf-8")
    after_start = dockerfile.split(start_marker, 1)[1]
    end = len(after_start)
    for terminator in ("\n# Security hotfix (", "\n# COPY merges directories"):
        index = after_start.find(terminator)
        if index != -1:
            end = min(end, index)
    return after_start[:end].split("RUN ", 1)[1].strip()


def _util_linux_hotfix_body() -> str:
    return _hotfix_body("# Security hotfix (CVE-2026-53615):")


OPENSSL_HOTFIX_PACKAGES = (
    "libssl3t64",
    "openssl",
    "openssl-provider-legacy",
)
# Single-package hotfixes added 2026-09-24: (marker, package, fixed version).
# The first three come from the Debian 13.7 point release; pcre2 comes from
# trixie-security and is mandatory because Trivy reports a FixedVersion.
DEBIAN_13_7_HOTFIXES = (
    ("# Security hotfix (Debian 13.7 perl)", "perl-base", "5.40.1-6+deb13u1"),
    ("# Security hotfix (Debian 13.7 gzip", "gzip", "1.13-1+deb13u1"),
    ("# Security hotfix (Debian 13.7 sqlite", "libsqlite3-0", "3.46.1-7+deb13u2"),
    ("# Security hotfix (pcre2 CVE-2026-86145", "libpcre2-8-0", "10.46-1~deb13u2"),
)


def _openssl_hotfix_body() -> str:
    return _hotfix_body("# Security hotfix (CVE-2026-14456")


def _write_fake_executable(path: Path, body: str) -> None:
    path.write_text(f"#!/bin/sh\nset -eu\n{body}", encoding="utf-8")
    path.chmod(0o755)


def _run_util_linux_hotfix(
    tmp_path: Path,
    *,
    version_suffix: str = "deb13u1",
    record_overrides: dict[str, tuple[str, str] | None] | None = None,
) -> tuple[subprocess.CompletedProcess[str], Path]:
    host_dpkg = Path("/usr/bin/dpkg")
    assert host_dpkg.is_file(), "behavioral version checks require /usr/bin/dpkg"

    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    records_path = tmp_path / "package-records"
    query_log = tmp_path / "dpkg-query.log"
    compare_log = tmp_path / "dpkg-compare.log"
    apt_log = tmp_path / "apt-get.log"
    rm_log = tmp_path / "rm.log"

    fixed_version = f"2.41.5-0+{version_suffix}"
    records = {package: ("installed", fixed_version) for package in UTIL_LINUX_PACKAGES}
    records["bsdutils"] = ("installed", f"1:{fixed_version}")
    records["login"] = ("installed", f"1:4.16.0+really{fixed_version}")
    for package, record in (record_overrides or {}).items():
        if record is None:
            records.pop(package)
        else:
            records[package] = record
    records_path.write_text(
        "".join(f"{package}|{state}|{version}\n" for package, (state, version) in records.items()),
        encoding="utf-8",
    )

    _write_fake_executable(
        fake_bin / "apt-get",
        'printf "%s\\n" "$*" >> "$FAKE_APT_LOG"\n',
    )
    _write_fake_executable(
        fake_bin / "rm",
        'printf "%s\\n" "$*" >> "$FAKE_RM_LOG"\n',
    )
    _write_fake_executable(
        fake_bin / "dpkg-query",
        """package=""
for argument in "$@"; do package="$argument"; done
printf "%s\\n" "$package" >> "$FAKE_DPKG_QUERY_LOG"
while IFS='|' read -r candidate state version; do
    [ "$candidate" = "$package" ] || continue
    printf "%s|%s" "$state" "$version"
    exit 0
done < "$FAKE_DPKG_RECORDS"
exit 1
""",
    )
    _write_fake_executable(
        fake_bin / "dpkg",
        """[ "$#" -eq 4 ]
[ "$1" = "--compare-versions" ]
printf "%s|%s|%s\\n" "$2" "$3" "$4" >> "$FAKE_DPKG_COMPARE_LOG"
exec /usr/bin/dpkg "$@"
""",
    )

    result = subprocess.run(
        ["/bin/sh", "-c", _util_linux_hotfix_body()],
        cwd=tmp_path,
        env={
            "PATH": str(fake_bin),
            "FAKE_APT_LOG": str(apt_log),
            "FAKE_DPKG_COMPARE_LOG": str(compare_log),
            "FAKE_DPKG_QUERY_LOG": str(query_log),
            "FAKE_DPKG_RECORDS": str(records_path),
            "FAKE_RM_LOG": str(rm_log),
        },
        text=True,
        capture_output=True,
        check=False,
    )
    return result, tmp_path


def test_repository_policy_is_active_with_exact_stage2b2_observations() -> None:
    policy = json.loads(REPO_POLICY.read_text(encoding="utf-8"))
    backend = policy["images"]["backend"]
    backend_findings = backend["findings"]
    geo = policy["images"]["geo-worker"]
    backend_provenance = backend["baseline_generated_from"]
    geo_provenance = geo["baseline_generated_from"]

    assert policy["active"] is True
    assert "activation_blocker" not in policy
    assert backend["allowed_repositories"] == [
        "local/consorcio-backend",
        "ghcr.io/jnzader/consorcio-canalero/backend",
    ]
    assert geo["allowed_repositories"] == [
        "local/consorcio-geo-worker",
        "ghcr.io/jnzader/consorcio-canalero/geo-worker",
    ]
    # 30 -> 24 el 2026-07-30: Debian arreglo libexpat1 y el ratchet exigio
    # sacar esos 6 CVEs del baseline. 24 -> 15 el 2026-08-18: hotfix
    # CVE-2026-53615 (Debian trixie-security arreglo util-linux 2.41.5; los 9
    # paquetes se actualizan en el stage de produccion, ver Dockerfile).
    # 15 -> 18 el 2026-08-18 (re-scan CI, Trivy 0.70.0, DB v2 del mismo dia):
    # se agregan 3 filas HIGH CVE-2026-14456 (openssl, libssl3t64 y
    # openssl-provider-legacy 3.5.6-1~deb13u2,
    # fix_deferred, sin FixedVersion) reveladas por la DB v2 actual; el
    # baseline se refresco con snapshot honesto (ver PR #193).
    # 2026-08-22: siguen 18 filas, pero CVE-2026-57433 (perl-base) fue
    # RECLASIFICADO por la DB de CRITICAL a HIGH — mismo paquete, misma
    # version, mismo status `affected`, sigue sin FixedVersion. El reparto
    # pasa de 13 HIGH + 5 CRITICAL a 14 HIGH + 4 CRITICAL.
    # 18 -> 17 el 2026-08-26: hotfix CVE-2026-14456 (trixie-security publico
    # openssl 3.5.7-1~deb13u2; los 3 paquetes se actualizan en el stage de
    # produccion, ver Dockerfile) saca las 3 filas openssl; entran 2 filas
    # HIGH `affected` de libsqlite3-0 (CVE-2026-11822 / CVE-2026-11824, sin
    # FixedVersion) reveladas por la DB actual. El reparto pasa de
    # 14 HIGH + 4 CRITICAL a 13 HIGH + 4 CRITICAL.
    # 17 -> 18 el 2026-08-31: Trivy 0.70.0 + DB v2 del dia revela
    # CVE-2026-66046 libexpat1@2.8.3-1~deb13u1 HIGH affected, sin
    # FixedVersion. Debian tracker: trixie/sid unfixed, no-dsa; no hay
    # hotfix de paquete (a diferencia de util-linux/openssl). El ratchet
    # exige la fila nueva. sqlite 11822/11824 y la ausencia de 14456 se
    # mantienen. 13 HIGH + 4 CRITICAL -> 14 HIGH + 4 CRITICAL; affected 14->15.
    # 18 -> 56 el 2026-09-24 (Trivy 0.70.0, DB v2 del dia, imagen etiquetada
    # con c75343dd). Debian 13.7 habilito perl-base 5.40.1-6+deb13u1, gzip
    # 1.13-1+deb13u1 y libsqlite3-0 3.46.1-7+deb13u2, y trixie-security
    # libpcre2-8-0 10.46-1~deb13u2: los cuatro son hotfix --only-upgrade en el
    # stage de produccion (ver Dockerfile). Salen 7 filas perl, 1 gzip y 2
    # sqlite; CVE-2026-9538 (perl, postponed) persiste sobre la version nueva.
    # La DB del dia REVELA deuda sin fix en trixie que agosto no conocia:
    # util-linux 4 CVE x 9 paquetes (36), libxml2 +7, libexpat1 +3, systemd 2.
    # 14 HIGH + 4 CRITICAL -> 55 HIGH + 1 CRITICAL; affected 55, fix_deferred 1.
    # 57 -> 52 el 2026-10-21. El reporte Trivy 0.70.0 de la imagen de
    # produccion (artifact image-security-backend del run 39677401343) trae
    # unexpected vacio y le faltan exactamente las cinco filas
    # libexpat1@2.8.3-1~deb13u1. El stage de build del mismo job instalo
    # libexpat1-dev 2.9.0-1~deb13u1. Ese reporte no trae VulnerabilityDB,
    # asi que snapshot no puede reescribir la procedencia:
    # baseline_generated_from sigue siendo el de 2026-09-24. validate compara
    # el multiset, y ese es el que baja.
    # 52 -> 53 el 2026-11-02: CVE-2026-119373 sobre libsqlite3-0
    # 3.46.1-7+deb13u2, HIGH affected, sin FixedVersion. Debian trixie y sid
    # siguen unfixed; no hay hotfix de paquete.
    # 53 -> 55 el 2026-11-03: CVE-2026-117610 y CVE-2026-118370 sobre libexpat1
    # 2.9.0-1~deb13u1, HIGH affected, sin FixedVersion. Debian trixie y sid
    # siguen unfixed; no hay remediacion de paquete disponible.
    # 55 -> 53 el 2026-11-06: el gate del job 127687487454 (run 42154703699,
    # SHA 1c21ddce) reporto unexpected vacio y missing exactamente esas dos
    # filas despues de instalar expat 2.10.0. CVE-2026-113351 y CVE-2026-76844
    # no aparecen. No se agrega ninguna fila.
    # 53 -> 55 el 2026-11-17: CVE-2026-119374 y CVE-2026-119379 sobre
    # libsqlite3-0 3.46.1-7+deb13u2, HIGH affected, sin FixedVersion (drift
    # de trixie visto en el build del PR #729). Multiset regenerado del
    # reporte Trivy de ese run de CI y validado contra el antes del commit.
    # 55 -> 58 el 2026-11-21: CVE-2026-124709 sobre libssl3t64, openssl y
    # openssl-provider-legacy 3.5.9-1~deb13u1, HIGH affected, sin FixedVersion
    # (OpenSSL QUIC stream-handling memory leak; drift de trixie visto en
    # PR #774 / run 44965196948). Multiset regenerado del reporte Trivy de ese
    # run de CI y validado contra el antes del commit.
    # 58 -> 61 el 2026-11-25: CVE-2026-107494 sobre los mismos tres paquetes
    # openssl 3.5.9-1~deb13u1, HIGH affected, sin FixedVersion (drift de
    # trixie visto al rebuildar backend por sqlalchemy 2.1.9 / PR #777 run
    # 45538550175). Multiset regenerado del reporte Trivy de ese run.
    # 61 -> 60 el 2026-12-26: Debian 13.8 + hotfixes de glibc, zstd y shadow
    # sacan las filas con FixedVersion. El re-scan Trivy 0.70.0 deja 59 HIGH
    # + 1 CRITICAL, todas sin fix. Salen openssl 3.5.10 y CVE-2026-86139;
    # entran sqlite, glibc CVE-2026-146838 y dpkg, sin FixedVersion.
    assert len(backend_findings) == 60
    assert sum(finding["count"] for finding in backend_findings) == 60
    assert {finding["count"] for finding in backend_findings} == {1}
    assert {finding["target"] for finding in backend_findings} == {"<image> (debian 13.8)"}
    assert sum(finding["severity"] == "HIGH" for finding in backend_findings) == 59
    assert sum(finding["severity"] == "CRITICAL" for finding in backend_findings) == 1
    assert sum(finding["status"] == "affected" for finding in backend_findings) == 59
    assert sum(finding["status"] == "fix_deferred" for finding in backend_findings) == 1
    assert all(finding["fixed"] == "" for finding in backend_findings)
    assert all("layer" not in finding for finding in backend_findings)
    assert [finding for finding in backend_findings if finding["cve"] == "CVE-2026-53615"] == []
    assert [finding for finding in backend_findings if finding["cve"] == "CVE-2026-14456"] == []
    # Remediated by the Debian 13.7 / trixie-security hotfixes: gone.
    remediated_cves = {
        "CVE-2026-13221",
        "CVE-2026-42496",
        "CVE-2026-42497",
        "CVE-2026-48962",
        "CVE-2026-57432",
        "CVE-2026-57433",
        "CVE-2026-8376",
        "CVE-2026-41992",
        "CVE-2026-11822",
        "CVE-2026-11824",
        "CVE-2026-86145",
        "CVE-2026-89157",
        "CVE-2026-89161",
        "CVE-2026-66046",
        "CVE-2026-76956",
        "CVE-2026-76957",
        "CVE-2026-77214",
        "CVE-2026-93990",
        "CVE-2026-136270",
        "CVE-2026-124851",
        "CVE-2026-150246",
        "CVE-2026-107494",
        "CVE-2026-124709",
        "CVE-2026-86139",
    }
    assert [finding for finding in backend_findings if finding["cve"] in remediated_cves] == []
    assert [finding for finding in backend_findings if finding["pkg_id"].startswith("gzip@")] == []
    sqlite = [
        finding for finding in backend_findings if finding["pkg_id"].startswith("libsqlite3-0@")
    ]
    assert [finding["cve"] for finding in sqlite] == [
        "CVE-2026-119373",
        "CVE-2026-119374",
        "CVE-2026-119379",
        "CVE-2026-119586",
        "CVE-2026-154739",
        "CVE-2026-154740",
    ]
    assert sqlite[0]["installed"] == "3.46.1-7+deb13u2"
    assert sqlite[0]["fixed"] == ""
    assert sqlite[0]["status"] == "affected"
    assert [
        finding for finding in backend_findings if finding["pkg_id"].startswith("libpcre2-8-0@")
    ] == []
    installed_by_package = {
        finding["pkg_id"].partition("@")[0]: finding["installed"] for finding in backend_findings
    }
    assert "libexpat1" not in installed_by_package
    assert "openssl" not in installed_by_package
    assert "libssl3t64" not in installed_by_package
    assert "libzstd1" not in installed_by_package
    assert "passwd" not in installed_by_package
    assert installed_by_package["libc6"] == "2.41-12+deb13u6"
    assert installed_by_package["libc-bin"] == "2.41-12+deb13u6"
    assert installed_by_package["perl-base"] == "5.40.1-6+deb13u1"
    assert installed_by_package["util-linux"] == "2.41.5-0+deb13u1"
    rows_by_cve = {
        cve: sorted(
            finding["pkg_id"].partition("@")[0]
            for finding in backend_findings
            if finding["cve"] == cve
        )
        for cve in {finding["cve"] for finding in backend_findings}
    }
    ncurses = ["libncursesw6", "libtinfo6", "ncurses-base", "ncurses-bin"]
    util_linux = sorted(UTIL_LINUX_PACKAGES)
    assert rows_by_cve == {
        "CVE-2025-69720": ncurses,
        "CVE-2026-119373": ["libsqlite3-0"],
        "CVE-2026-119374": ["libsqlite3-0"],
        "CVE-2026-119379": ["libsqlite3-0"],
        "CVE-2026-119586": ["libsqlite3-0"],
        "CVE-2026-146838": ["libc-bin", "libc6"],
        "CVE-2026-154739": ["libsqlite3-0"],
        "CVE-2026-154740": ["libsqlite3-0"],
        "CVE-2026-16742": ["libsystemd0", "libudev1"],
        "CVE-2026-54369": ["libacl1"],
        "CVE-2026-6653": ["libxml2"],
        "CVE-2026-74860": ["libxml2"],
        "CVE-2026-76642": util_linux,
        "CVE-2026-78408": util_linux,
        "CVE-2026-78409": util_linux,
        "CVE-2026-78410": util_linux,
        "CVE-2026-86138": ["libxml2"],
        "CVE-2026-86140": ["libxml2"],
        "CVE-2026-86142": ["libxml2"],
        "CVE-2026-86143": ["libxml2"],
        "CVE-2026-86144": ["libxml2"],
        "CVE-2026-91094": ["dpkg"],
        "CVE-2026-9538": ["perl-base"],
    }
    critical = [finding for finding in backend_findings if finding["severity"] == "CRITICAL"]
    assert [(finding["cve"], finding["pkg_id"]) for finding in critical] == [
        ("CVE-2026-6653", "libxml2@2.12.7+dfsg+really2.9.14-2.1+deb13u3")
    ]
    deferred = [finding for finding in backend_findings if finding["status"] == "fix_deferred"]
    assert [(finding["cve"], finding["pkg_id"]) for finding in deferred] == [
        ("CVE-2026-9538", "perl-base@5.40.1-6+deb13u1")
    ]
    expat = [finding for finding in backend_findings if finding["pkg_id"].startswith("libexpat1@")]
    assert expat == []
    assert geo["findings"] == []
    assert backend_provenance["report_sha256"] == (
        "sha256:3e9102d39b8006b9f966940dfba3f35c353c482f9bb18feb7beb9bb7ba5ff188"
    )
    assert geo_provenance["report_sha256"] == (
        "sha256:21eedc171a92b12f338aa9f714fc15fd701a0f2f35aed3997fa1bf711d09db51"
    )
    assert backend_provenance["source_revision"] == ("31bb586454f2e1ded5abd5b9637c626f43fd668d")
    assert backend_provenance["image_ref"] == (
        "local/consorcio-backend:31bb586454f2e1ded5abd5b9637c626f43fd668d"
    )
    # geo-worker baseline is NOT refreshed by this change (distinct revision):
    assert geo_provenance["source_revision"] == ("96cf15d0f36577c2500d2708dc5c1b899035177f")
    assert backend_provenance["platform"] == "linux/amd64"
    assert geo_provenance["platform"] == "linux/amd64"
    assert backend_provenance["base_image"] == BACKEND_BASE
    assert geo_provenance["base_image"] == GEO_BASE
    assert backend_provenance["scanner"]["version"] == "0.70.0"
    assert geo_provenance["scanner"]["version"] == "0.70.0"
    assert backend_provenance["scanner"]["vulnerability_db"]["version"] == 2
    assert geo_provenance["scanner"]["vulnerability_db"]["version"] == 2


def test_backend_dockerfile_enforces_fixed_util_linux_source_version() -> None:
    hotfix = _util_linux_hotfix_body()

    assert hotfix.count('fixed_version="2.41.5-0+deb13u1"') == 1
    assert hotfix.count("dpkg-query --show --showformat=") == 1
    assert "${db:Status-Status}|${Version}" in hotfix
    assert 'package_state="${package_record%%|*}"' in hotfix
    assert 'normalized_version="${installed_version#*:}"' in hotfix
    assert 'normalized_version="${normalized_version#*+really}"' in hotfix
    assert 'dpkg --compare-versions "$normalized_version" ge "$fixed_version"' in hotfix
    assert hotfix.index("dpkg-query --show") < hotfix.index("dpkg --compare-versions")
    assert hotfix.index("dpkg --compare-versions") < hotfix.index("rm -rf /var/lib/apt/lists/*")
    install_block, version_gate = hotfix.split('fixed_version="2.41.5-0+deb13u1"', 1)
    install_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in install_block.splitlines()
    }
    gate_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in version_gate.splitlines()
    }
    for package in UTIL_LINUX_PACKAGES:
        assert package in install_lines
        assert package in gate_lines


def test_backend_dockerfile_enforces_fixed_openssl_source_version() -> None:
    hotfix = _openssl_hotfix_body()

    assert hotfix.count('fixed_version="3.5.7-1~deb13u2"') == 1
    assert hotfix.count("dpkg-query --show --showformat=") == 1
    assert "${db:Status-Status}|${Version}" in hotfix
    assert 'package_state="${package_record%%|*}"' in hotfix
    assert 'dpkg --compare-versions "$installed_version" ge "$fixed_version"' in hotfix
    assert hotfix.index("dpkg-query --show") < hotfix.index("dpkg --compare-versions")
    assert hotfix.index("dpkg --compare-versions") < hotfix.index("rm -rf /var/lib/apt/lists/*")
    install_block, version_gate = hotfix.split('fixed_version="3.5.7-1~deb13u2"', 1)
    install_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in install_block.splitlines()
    }
    gate_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in version_gate.splitlines()
    }
    for package in OPENSSL_HOTFIX_PACKAGES:
        assert package in install_lines
        assert package in gate_lines


@pytest.mark.parametrize(
    ("marker", "package", "fixed_version"),
    DEBIAN_13_7_HOTFIXES,
    ids=[package for _, package, _ in DEBIAN_13_7_HOTFIXES],
)
def test_backend_dockerfile_enforces_fixed_debian_13_7_source_versions(
    marker: str,
    package: str,
    fixed_version: str,
) -> None:
    hotfix = _hotfix_body(marker)

    assert hotfix.count(f'fixed_version="{fixed_version}"') == 1
    assert hotfix.count("dpkg-query --show --showformat=") == 1
    assert "${db:Status-Status}|${Version}" in hotfix
    assert 'package_state="${package_record%%|*}"' in hotfix
    assert 'dpkg --compare-versions "$installed_version" ge "$fixed_version"' in hotfix
    assert hotfix.index("--only-upgrade") < hotfix.index("dpkg-query --show")
    assert hotfix.index("dpkg-query --show") < hotfix.index("dpkg --compare-versions")
    assert hotfix.index("dpkg --compare-versions") < hotfix.index("rm -rf /var/lib/apt/lists/*")
    install_block, version_gate = hotfix.split(f'fixed_version="{fixed_version}"', 1)
    install_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in install_block.splitlines()
    }
    gate_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in version_gate.splitlines()
    }
    assert package in install_lines
    assert package in gate_lines


GEO_CURL_PACKAGES = (
    "libcurl3t64-gnutls",
    "libcurl4t64",
)


def _geo_hotfix_body(start_marker: str) -> str:
    dockerfile = (REPO_ROOT / "gee-backend/Dockerfile.geo").read_text(encoding="utf-8")
    after_start = dockerfile.split(start_marker, 1)[1]
    end = len(after_start)
    for terminator in ("\n# Security hotfix", "\n# Install ALL", "\nENV PYTHONUNBUFFERED"):
        index = after_start.find(terminator)
        if index != -1:
            end = min(end, index)
    return after_start[:end].split("RUN ", 1)[1].strip()


def test_geo_dockerfile_upgrades_libcurl_past_cve_2026_92392() -> None:
    hotfix = _geo_hotfix_body("# Security hotfix (CVE-2026-92392")

    assert hotfix.count('fixed_version="8.18.0-1ubuntu2.8"') == 1
    assert hotfix.count("dpkg-query --show --showformat=") == 1
    assert "${db:Status-Status}|${Version}" in hotfix
    assert 'package_state="${package_record%%|*}"' in hotfix
    assert 'dpkg --compare-versions "$installed_version" ge "$fixed_version"' in hotfix
    assert hotfix.index("--only-upgrade") < hotfix.index("dpkg-query --show")
    assert hotfix.index("dpkg-query --show") < hotfix.index("dpkg --compare-versions")
    assert hotfix.index("dpkg --compare-versions") < hotfix.index("rm -rf /var/lib/apt/lists/*")
    install_block, version_gate = hotfix.split('fixed_version="8.18.0-1ubuntu2.8"', 1)
    install_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in install_block.splitlines()
    }
    gate_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in version_gate.splitlines()
    }
    for package in GEO_CURL_PACKAGES:
        assert package in install_lines
        assert package in gate_lines


def test_geo_dockerfile_upgrades_libbrotli_past_cve_2026_111497() -> None:
    hotfix = _geo_hotfix_body("# Security hotfix (CVE-2026-111497")

    assert hotfix.count('fixed_version="1.2.0-3ubuntu0.1"') == 1
    assert hotfix.count("dpkg-query --show --showformat=") == 1
    assert "${db:Status-Status}|${Version}" in hotfix
    assert 'package_state="${package_record%%|*}"' in hotfix
    assert 'dpkg --compare-versions "$installed_version" ge "$fixed_version"' in hotfix
    assert hotfix.index("--only-upgrade") < hotfix.index("dpkg-query --show")
    assert hotfix.index("dpkg-query --show") < hotfix.index("dpkg --compare-versions")
    assert hotfix.index("dpkg --compare-versions") < hotfix.index("rm -rf /var/lib/apt/lists/*")
    install_block, version_gate = hotfix.split('fixed_version="1.2.0-3ubuntu0.1"', 1)
    install_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in install_block.splitlines()
    }
    gate_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in version_gate.splitlines()
    }
    assert "libbrotli1" in install_lines
    assert "libbrotli1" in gate_lines


def test_backend_dockerfile_upgrades_glibc_past_cve_2026_136270() -> None:
    hotfix = _hotfix_body("# Security hotfix (glibc CVE-2026-136270")

    assert hotfix.count('fixed_version="2.41-12+deb13u6"') == 1
    assert hotfix.count("dpkg-query --show --showformat=") == 1
    assert "${db:Status-Status}|${Version}" in hotfix
    assert 'package_state="${package_record%%|*}"' in hotfix
    assert 'dpkg --compare-versions "$installed_version" ge "$fixed_version"' in hotfix
    assert hotfix.index("--only-upgrade") < hotfix.index("dpkg-query --show")
    assert hotfix.index("dpkg-query --show") < hotfix.index("dpkg --compare-versions")
    assert hotfix.index("dpkg --compare-versions") < hotfix.index("rm -rf /var/lib/apt/lists/*")
    install_block, version_gate = hotfix.split('fixed_version="2.41-12+deb13u6"', 1)
    install_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in install_block.splitlines()
    }
    gate_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in version_gate.splitlines()
    }
    for package in ("libc-bin", "libc6"):
        assert package in install_lines
        assert package in gate_lines


def test_backend_dockerfile_upgrades_zstd_past_cve_2026_124851() -> None:
    hotfix = _hotfix_body("# Security hotfix (zstd CVE-2026-124851")

    assert hotfix.count('fixed_version="1.5.7+dfsg-1+deb13u1"') == 1
    assert hotfix.count("dpkg-query --show --showformat=") == 1
    assert "${db:Status-Status}|${Version}" in hotfix
    assert 'package_state="${package_record%%|*}"' in hotfix
    assert 'dpkg --compare-versions "$installed_version" ge "$fixed_version"' in hotfix
    assert hotfix.index("--only-upgrade") < hotfix.index("dpkg-query --show")
    assert hotfix.index("dpkg-query --show") < hotfix.index("dpkg --compare-versions")
    assert hotfix.index("dpkg --compare-versions") < hotfix.index("rm -rf /var/lib/apt/lists/*")
    install_block, version_gate = hotfix.split('fixed_version="1.5.7+dfsg-1+deb13u1"', 1)
    install_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in install_block.splitlines()
    }
    gate_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in version_gate.splitlines()
    }
    assert "libzstd1" in install_lines
    assert "libzstd1" in gate_lines


def test_backend_dockerfile_upgrades_shadow_past_cve_2026_150246() -> None:
    hotfix = _hotfix_body("# Security hotfix (shadow CVE-2026-150246")

    assert hotfix.count('fixed_version="1:4.17.5-0+deb13u1"') == 1
    assert hotfix.count("dpkg-query --show --showformat=") == 1
    assert "${db:Status-Status}|${Version}" in hotfix
    assert 'package_state="${package_record%%|*}"' in hotfix
    assert 'dpkg --compare-versions "$installed_version" ge "$fixed_version"' in hotfix
    assert hotfix.index("--only-upgrade") < hotfix.index("dpkg-query --show")
    assert hotfix.index("dpkg-query --show") < hotfix.index("dpkg --compare-versions")
    assert hotfix.index("dpkg --compare-versions") < hotfix.index("rm -rf /var/lib/apt/lists/*")
    install_block, version_gate = hotfix.split('fixed_version="1:4.17.5-0+deb13u1"', 1)
    install_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in install_block.splitlines()
    }
    gate_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in version_gate.splitlines()
    }
    for package in ("login.defs", "passwd"):
        assert package in install_lines
        assert package in gate_lines


def test_geo_dockerfile_upgrades_apt_past_cve_2026_109518() -> None:
    hotfix = _geo_hotfix_body("# Security hotfix (CVE-2026-109518")

    assert hotfix.count('fixed_version="3.2.1ubuntu0.1"') == 1
    assert hotfix.count("dpkg-query --show --showformat=") == 1
    assert "${db:Status-Status}|${Version}" in hotfix
    assert 'package_state="${package_record%%|*}"' in hotfix
    assert 'dpkg --compare-versions "$installed_version" ge "$fixed_version"' in hotfix
    assert hotfix.index("--only-upgrade") < hotfix.index("dpkg-query --show")
    assert hotfix.index("dpkg-query --show") < hotfix.index("dpkg --compare-versions")
    assert hotfix.index("dpkg --compare-versions") < hotfix.index("rm -rf /var/lib/apt/lists/*")
    install_block, version_gate = hotfix.split('fixed_version="3.2.1ubuntu0.1"', 1)
    install_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in install_block.splitlines()
    }
    gate_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in version_gate.splitlines()
    }
    for package in ("apt", "libapt-pkg7.0"):
        assert package in install_lines
        assert package in gate_lines


def test_geo_dockerfile_upgrades_shadow_past_cve_2026_150246() -> None:
    hotfix = _geo_hotfix_body("# Security hotfix (CVE-2026-150246")

    assert hotfix.count('fixed_version="1:4.17.4-2ubuntu3.2"') == 1
    assert hotfix.count("dpkg-query --show --showformat=") == 1
    assert "${db:Status-Status}|${Version}" in hotfix
    assert 'package_state="${package_record%%|*}"' in hotfix
    assert 'dpkg --compare-versions "$installed_version" ge "$fixed_version"' in hotfix
    assert hotfix.index("--only-upgrade") < hotfix.index("dpkg-query --show")
    assert hotfix.index("dpkg-query --show") < hotfix.index("dpkg --compare-versions")
    assert hotfix.index("dpkg --compare-versions") < hotfix.index("rm -rf /var/lib/apt/lists/*")
    install_block, version_gate = hotfix.split('fixed_version="1:4.17.4-2ubuntu3.2"', 1)
    install_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in install_block.splitlines()
    }
    gate_lines = {
        line.strip().removesuffix("\\").strip().removesuffix(";")
        for line in version_gate.splitlines()
    }
    for package in ("login.defs", "passwd"):
        assert package in install_lines
        assert package in gate_lines


def test_backend_dockerfile_hotfix_blocks_are_ordered_before_site_packages_copy() -> None:
    dockerfile = (REPO_ROOT / "gee-backend/Dockerfile").read_text(encoding="utf-8")
    production = dockerfile.split(" AS production", 1)[1]
    markers = [
        "# Security hotfix (CVE-2026-14456",
        "# Security hotfix (CVE-2026-53615)",
        *(marker for marker, _, _ in DEBIAN_13_7_HOTFIXES),
        "# Security hotfix (glibc CVE-2026-136270",
        "# Security hotfix (zstd CVE-2026-124851",
        "# Security hotfix (shadow CVE-2026-150246",
        "# COPY merges directories",
    ]
    positions = [production.index(marker) for marker in markers]

    assert positions == sorted(positions)
    assert production.count("# Security hotfix (") == len(markers) - 1


def test_util_linux_hotfix_accepts_fixed_versions_and_queries_all_packages(
    tmp_path: Path,
) -> None:
    result, run_dir = _run_util_linux_hotfix(tmp_path)

    assert result.returncode == 0, result.stderr
    assert (run_dir / "dpkg-query.log").read_text(encoding="utf-8").splitlines() == list(
        UTIL_LINUX_PACKAGES
    )
    assert len((run_dir / "dpkg-compare.log").read_text(encoding="utf-8").splitlines()) == len(
        UTIL_LINUX_PACKAGES
    )
    assert (run_dir / "apt-get.log").read_text(encoding="utf-8").splitlines() == [
        "update",
        "install -y --no-install-recommends --only-upgrade " + " ".join(UTIL_LINUX_PACKAGES),
    ]
    assert (run_dir / "rm.log").read_text(encoding="utf-8").strip().startswith("-rf ")


def test_util_linux_hotfix_accepts_later_debian_security_revisions(
    tmp_path: Path,
) -> None:
    result, _ = _run_util_linux_hotfix(tmp_path, version_suffix="deb13u2")

    assert result.returncode == 0, result.stderr


def test_util_linux_hotfix_rejects_package_below_fixed_version(tmp_path: Path) -> None:
    result, _ = _run_util_linux_hotfix(
        tmp_path,
        record_overrides={"mount": ("installed", "2.41.4-0+deb13u9")},
    )

    assert result.returncode != 0
    assert "mount remains below 2.41.5-0+deb13u1" in result.stderr


@pytest.mark.parametrize(
    "record",
    [
        None,
        ("not-installed", "2.41.5-0+deb13u1"),
    ],
    ids=["missing", "not-installed"],
)
def test_util_linux_hotfix_rejects_missing_or_not_installed_package(
    tmp_path: Path,
    record: tuple[str, str] | None,
) -> None:
    result, _ = _run_util_linux_hotfix(
        tmp_path,
        record_overrides={"libuuid1": record},
    )

    assert result.returncode != 0
    if record is not None:
        assert "security upgrade did not install libuuid1" in result.stderr


def test_util_linux_hotfix_rejects_login_without_really_source_marker(
    tmp_path: Path,
) -> None:
    result, _ = _run_util_linux_hotfix(
        tmp_path,
        record_overrides={"login": ("installed", "1:2.41.5-0+deb13u2")},
    )

    assert result.returncode != 0
    assert "unexpected login version" in result.stderr


def test_valid_exact_backend_and_empty_geo_reports_pass(tmp_path: Path) -> None:
    backend = _run(tmp_path / "backend")
    geo = _run(tmp_path / "geo", role="geo-worker")

    assert backend.returncode == 0, backend.stderr
    assert geo.returncode == 0, geo.stderr


@pytest.mark.parametrize("repo_digests", ["absent", None, []])
@pytest.mark.parametrize(
    ("role", "fixture"),
    [
        ("backend", "trivy-backend-one-finding.json"),
        ("geo-worker", "trivy-geo-empty.json"),
    ],
)
def test_loaded_local_reports_do_not_require_registry_repo_digests(
    tmp_path: Path,
    role: str,
    fixture: str,
    repo_digests: str | list[Any] | None,
) -> None:
    report = _load_fixture(fixture)
    if repo_digests == "absent":
        report["Metadata"].pop("RepoDigests")
    else:
        report["Metadata"]["RepoDigests"] = repo_digests

    result = _run(tmp_path, role=role, report=report)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("repo_digests", [False, 0, "", {}])
def test_non_null_non_list_repo_digests_are_rejected(
    tmp_path: Path,
    repo_digests: Any,
) -> None:
    report = _load_fixture("trivy-backend-one-finding.json")
    report["Metadata"]["RepoDigests"] = repo_digests

    _assert_rejected(_run(tmp_path, report=report), "RepoDigests must be a list")


def test_runtime_daemon_image_identity_is_not_statically_bound_to_provenance(
    tmp_path: Path,
) -> None:
    policy = _active_policy()
    policy["images"]["backend"]["baseline_generated_from"]["image_id"] = "sha256:" + ("2" * 64)

    result = _run(tmp_path, policy=policy)

    assert result.returncode == 0, result.stderr


def test_omitted_fixed_version_is_canonicalized_to_empty_string(tmp_path: Path) -> None:
    report = _load_fixture("trivy-backend-one-finding.json")
    report["Results"][0]["Vulnerabilities"][0].pop("FixedVersion")

    result = _run(tmp_path, report=report)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("value", [None, 0, False, [], {}])
def test_present_non_string_fixed_version_is_rejected(
    tmp_path: Path,
    value: Any,
) -> None:
    report = _load_fixture("trivy-backend-one-finding.json")
    report["Results"][0]["Vulnerabilities"][0]["FixedVersion"] = value

    _assert_rejected(_run(tmp_path, report=report), "FixedVersion must be a string")


def test_optional_manifest_digest_is_bound_separately_from_daemon_image_identity(
    tmp_path: Path,
) -> None:
    report = _load_fixture("trivy-backend-one-finding.json")
    repository = BACKEND_REF.rsplit(":", 1)[0]
    report["Metadata"]["RepoDigests"] = [f"{repository}@{BACKEND_REGISTRY_MANIFEST_DIGEST}"]

    accepted = _run(
        tmp_path / "accepted",
        report=report,
        expected_manifest_digest=BACKEND_REGISTRY_MANIFEST_DIGEST,
    )
    assert accepted.returncode == 0, accepted.stderr

    missing_manifest = copy.deepcopy(report)
    missing_manifest["Metadata"]["RepoDigests"] = []
    _assert_rejected(
        _run(
            tmp_path / "missing-manifest",
            report=missing_manifest,
            expected_manifest_digest=BACKEND_REGISTRY_MANIFEST_DIGEST,
        ),
        "manifest digest",
    )

    daemon_identity_only = copy.deepcopy(report)
    daemon_identity_only["Metadata"]["RepoDigests"] = [f"{repository}@{BACKEND_DAEMON_IMAGE_ID}"]
    _assert_rejected(
        _run(
            tmp_path / "daemon-identity-is-not-manifest",
            report=daemon_identity_only,
            expected_manifest_digest=BACKEND_REGISTRY_MANIFEST_DIGEST,
        ),
        "manifest digest",
    )

    malformed = copy.deepcopy(report)
    malformed["Metadata"]["RepoDigests"] = [42]
    _assert_rejected(
        _run(tmp_path / "malformed-repo-digest", report=malformed),
        "RepoDigests",
    )


@pytest.mark.parametrize("repo_digests", ["absent", None, []])
def test_expected_manifest_digest_rejects_missing_local_repo_digest(
    tmp_path: Path,
    repo_digests: str | list[Any] | None,
) -> None:
    report = _load_fixture("trivy-backend-one-finding.json")
    if repo_digests == "absent":
        report["Metadata"].pop("RepoDigests")
    else:
        report["Metadata"]["RepoDigests"] = repo_digests

    _assert_rejected(
        _run(
            tmp_path,
            report=report,
            expected_manifest_digest=BACKEND_REGISTRY_MANIFEST_DIGEST,
        ),
        "manifest digest binding mismatch",
    )


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (
            lambda report: report["Results"][0]["Vulnerabilities"][0]["PkgIdentifier"].__setitem__(
                "PURL", ""
            ),
            "purl",
        ),
        (
            lambda report: report["Results"][0]["Vulnerabilities"][0].pop("Status"),
            "status",
        ),
        (lambda report: report.pop("Metadata"), "metadata"),
    ],
)
def test_missing_required_report_metadata_fails(
    tmp_path: Path,
    mutate: Callable[[dict[str, Any]], Any],
    message: str,
) -> None:
    report = _load_fixture("trivy-backend-one-finding.json")
    mutate(report)

    _assert_rejected(_run(tmp_path, report=report), message)


@pytest.mark.parametrize(
    "layer_value",
    [
        "absent",
        None,
        "not-an-object",
        {},
        {"Digest": 42, "DiffID": ["not-a-digest"]},
        {
            "Digest": "sha256:" + ("a" * 64),
            "DiffID": "sha256:" + ("b" * 64),
        },
    ],
)
def test_layer_metadata_is_ignored_for_frozen_debt_identity(
    tmp_path: Path,
    layer_value: Any,
) -> None:
    report = _load_fixture("trivy-backend-one-finding.json")
    vulnerability = report["Results"][0]["Vulnerabilities"][0]
    if layer_value == "absent":
        vulnerability.pop("Layer")
    else:
        vulnerability["Layer"] = layer_value

    result = _run(tmp_path, report=report)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "mutate",
    [
        lambda finding: finding.__setitem__("VulnerabilityID", "CVE-2026-99999"),
        lambda finding: finding.__setitem__("PkgID", "libother@1.0.0"),
        lambda finding: finding["PkgIdentifier"].__setitem__(
            "PURL", "pkg:deb/debian/libother@1.0.0?arch=amd64"
        ),
        lambda finding: finding.__setitem__("InstalledVersion", "9.9.9"),
        lambda finding: finding.__setitem__("Severity", "CRITICAL"),
        lambda finding: finding.__setitem__("Status", "fix_deferred"),
        lambda finding: finding.__setitem__("FixedVersion", "1.0.1"),
    ],
)
def test_security_identity_mutations_are_rejected(
    tmp_path: Path,
    mutate: Callable[[dict[str, Any]], Any],
) -> None:
    report = _load_fixture("trivy-backend-one-finding.json")
    mutate(report["Results"][0]["Vulnerabilities"][0])

    assert _run(tmp_path, report=report).returncode == 1


@pytest.mark.parametrize("mutation", ["remove", "duplicate"])
def test_report_finding_multiplicity_mutations_are_rejected(
    tmp_path: Path,
    mutation: str,
) -> None:
    report = _load_fixture("trivy-backend-one-finding.json")
    vulnerabilities = report["Results"][0]["Vulnerabilities"]
    if mutation == "remove":
        vulnerabilities.clear()
    else:
        vulnerabilities.append(copy.deepcopy(vulnerabilities[0]))

    _assert_rejected(_run(tmp_path, report=report), "multiset mismatch")


@pytest.mark.parametrize(
    ("field", "value"),
    [("FixedVersion", "1.0.1"), ("Status", "fixed")],
)
def test_fixed_findings_can_never_be_frozen(
    tmp_path: Path,
    field: str,
    value: str,
) -> None:
    report = _load_fixture("trivy-backend-one-finding.json")
    report["Results"][0]["Vulnerabilities"][0][field] = value

    _assert_rejected(_run(tmp_path, report=report), "fixed")


@pytest.mark.parametrize(
    ("report_target", "policy_target"),
    [
        (BACKEND_REF, "<image>"),
        (f"{BACKEND_REF} (debian 13.6)", "<image> (debian 13.6)"),
    ],
)
def test_image_target_normalizes_only_the_artifact_name_and_distro_suffix(
    tmp_path: Path,
    report_target: str,
    policy_target: str,
) -> None:
    report = _load_fixture("trivy-backend-one-finding.json")
    report["Results"][0]["Target"] = report_target
    policy = _active_policy()
    policy["images"]["backend"]["findings"][0]["target"] = policy_target

    result = _run(tmp_path, policy=policy, report=report)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "target",
    [
        f"{BACKEND_REF}-sidecar (debian 13.6)",
        f"{BACKEND_REF}/usr/lib",
        f"{BACKEND_REF} (debian 13.6)/usr/lib",
        "Python",
    ],
)
def test_image_target_normalization_preserves_unrelated_targets(
    tmp_path: Path,
    target: str,
) -> None:
    report = _load_fixture("trivy-backend-one-finding.json")
    report["Results"][0]["Target"] = target
    policy = _active_policy()
    policy["images"]["backend"]["findings"][0]["target"] = target

    result = _run(tmp_path, policy=policy, report=report)

    assert result.returncode == 0, result.stderr


def test_layer_metadata_does_not_change_canonical_snapshot(tmp_path: Path) -> None:
    policy = _active_policy()
    policy["active"] = False
    policy["images"]["backend"]["findings"] = {"unactivated": True}
    original = _load_fixture("trivy-backend-one-finding.json")
    changed = copy.deepcopy(original)
    changed["Results"][0]["Vulnerabilities"][0]["Layer"] = {
        "Digest": "not-a-digest",
        "DiffID": ["not-a-diff-id"],
    }

    without_layer = copy.deepcopy(original)
    without_layer["Results"][0]["Vulnerabilities"][0].pop("Layer")
    first = _run(tmp_path / "first", policy=policy, report=without_layer, command="snapshot")
    second = _run(tmp_path / "second", policy=policy, report=changed, command="snapshot")

    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    first_snapshot = json.loads((tmp_path / "first/snapshot.json").read_text(encoding="utf-8"))
    second_snapshot = json.loads((tmp_path / "second/snapshot.json").read_text(encoding="utf-8"))
    assert first_snapshot["findings"] == second_snapshot["findings"]
    assert "layer" not in first_snapshot["findings"][0]


def test_different_image_tags_produce_the_same_canonical_snapshot(
    tmp_path: Path,
) -> None:
    policy = _active_policy()
    policy["active"] = False
    policy["images"]["backend"]["findings"] = {"unactivated": True}
    first_report = _load_fixture("trivy-backend-one-finding.json")
    first_report["Results"][0]["Target"] = f"{BACKEND_REF} (debian 13.6)"
    second_ref = "local/consorcio-backend:other-build"
    second_report = copy.deepcopy(first_report)
    _retag_report(second_report, second_ref)

    first = _run(
        tmp_path / "first",
        policy=policy,
        report=first_report,
        command="snapshot",
    )
    second = _run(
        tmp_path / "second",
        policy=policy,
        report=second_report,
        expected_ref=second_ref,
        command="snapshot",
    )

    assert first.returncode == 0, first.stderr
    assert second.returncode == 0, second.stderr
    first_snapshot = json.loads((tmp_path / "first/snapshot.json").read_text(encoding="utf-8"))
    second_snapshot = json.loads((tmp_path / "second/snapshot.json").read_text(encoding="utf-8"))
    assert first_snapshot["findings"] == second_snapshot["findings"]
    assert first_snapshot["findings"][0]["target"] == "<image> (debian 13.6)"


def test_timezone_aware_created_at_is_normalized_to_utc(tmp_path: Path) -> None:
    report = _load_fixture("trivy-backend-one-finding.json")
    report["CreatedAt"] = "2026-07-23T03:00:00+03:00"
    policy = _active_policy()
    policy["active"] = False
    policy["images"]["backend"]["findings"] = {"unactivated": True}

    validation = _run(tmp_path / "validate", report=report)
    snapshot = _run(
        tmp_path / "snapshot",
        policy=policy,
        report=report,
        command="snapshot",
    )

    assert validation.returncode == 0, validation.stderr
    assert snapshot.returncode == 0, snapshot.stderr
    normalized = json.loads((tmp_path / "snapshot/snapshot.json").read_text(encoding="utf-8"))
    assert normalized["baseline_generated_from"]["scanned_at"] == ("2026-07-23T00:00:00Z")


@pytest.mark.parametrize(
    "created_at",
    [
        "2026-07-23T00:00:00",
        "2026-07-23 00:00:00Z",
        "not-a-timestamp",
    ],
)
def test_naive_or_malformed_created_at_is_rejected(
    tmp_path: Path,
    created_at: str,
) -> None:
    report = _load_fixture("trivy-backend-one-finding.json")
    report["CreatedAt"] = created_at

    _assert_rejected(_run(tmp_path, report=report), "CreatedAt")


def test_cli_describes_image_id_as_opaque_daemon_identity() -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "validate", "--help"],
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "opaque Docker daemon/Trivy image identity" in result.stdout
    assert "configuration image ID" not in result.stdout


def test_exact_counter_rejects_new_decreased_changed_and_duplicate_counts(
    tmp_path: Path,
) -> None:
    base_policy = _active_policy()
    base_report = _load_fixture("trivy-backend-one-finding.json")

    new_report = copy.deepcopy(base_report)
    extra = copy.deepcopy(new_report["Results"][0]["Vulnerabilities"][0])
    extra["VulnerabilityID"] = "CVE-2026-10002"
    new_report["Results"][0]["Vulnerabilities"].append(extra)
    _assert_rejected(_run(tmp_path / "new", report=new_report), "unexpected")

    decreased = copy.deepcopy(base_policy)
    decreased["images"]["backend"]["findings"][0]["count"] = 2
    _assert_rejected(_run(tmp_path / "decreased", policy=decreased), "missing")

    changed = copy.deepcopy(base_policy)
    changed["images"]["backend"]["findings"][0]["installed"] = "0.9.0"
    _assert_rejected(_run(tmp_path / "changed", policy=changed), "mismatch")

    duplicate = copy.deepcopy(base_policy)
    duplicate["images"]["backend"]["findings"].append(
        copy.deepcopy(duplicate["images"]["backend"]["findings"][0])
    )
    _assert_rejected(_run(tmp_path / "duplicate", policy=duplicate), "duplicate")


def test_deadline_ceilings_are_the_documented_dates() -> None:
    """Pin the hard-coded ceilings so extending them cannot ride along silently.

    The ceiling check compares the policy JSON against ``DEADLINE_CEILINGS`` —
    nothing compares the constant against anything, so editing it is a one-line
    change CI would otherwise never notice (both past extensions proved it).
    This pin turns any future extension into a code-AND-test change in one
    reviewed commit, which is the actual contract the security README states.
    """
    spec = importlib.util.spec_from_file_location("image_policy_pin", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    assert module.DEADLINE_CEILINGS == {
        "CRITICAL": "2027-02-06T00:00:00Z",
        "HIGH": "2027-02-06T00:00:00Z",
        "absolute_sunset": "2027-02-06T00:00:00Z",
    }


@pytest.mark.parametrize(
    ("mutate_policy", "now", "message"),
    [
        (
            lambda policy: policy["deadlines"].__setitem__("HIGH", "2027-02-07T00:00:00Z"),
            "2026-07-23T00:00:00Z",
            "ceiling",
        ),
        (
            lambda policy: None,
            "2026-08-05T00:00:00Z",
            "expired",
        ),
        (
            lambda policy: None,
            "2026-08-21T00:00:00Z",
            "sunset",
        ),
    ],
)
def test_deadline_ceilings_expiry_and_absolute_sunset_fail(
    tmp_path: Path,
    mutate_policy: Callable[[dict[str, Any]], Any],
    now: str,
    message: str,
) -> None:
    policy = _active_policy()
    mutate_policy(policy)

    _assert_rejected(_run(tmp_path, policy=policy, now=now), message)


def test_scanner_platform_source_image_and_base_bindings_fail_closed(
    tmp_path: Path,
) -> None:
    report = _load_fixture("trivy-backend-one-finding.json")

    wrong_scanner = copy.deepcopy(report)
    wrong_scanner["Trivy"]["Version"] = "0.69.0"
    _assert_rejected(_run(tmp_path / "scanner", report=wrong_scanner), "scanner")

    wrong_platform = copy.deepcopy(report)
    wrong_platform["Metadata"]["ImageConfig"]["architecture"] = "arm64"
    _assert_rejected(_run(tmp_path / "platform", report=wrong_platform), "platform")

    wrong_source = copy.deepcopy(report)
    labels = wrong_source["Metadata"]["ImageConfig"]["config"]["Labels"]
    labels["org.opencontainers.image.source"] = "https://example.invalid/repo"
    _assert_rejected(_run(tmp_path / "source", report=wrong_source), "source")

    _assert_rejected(
        _run(tmp_path / "image-ref", expected_ref="local/consorcio-backend:other"),
        "image",
    )
    _assert_rejected(
        _run(tmp_path / "image-id", expected_id="sha256:" + ("9" * 64)),
        "image",
    )

    base_root = tmp_path / "base"
    _write_dockerfiles(base_root)
    (base_root / "gee-backend/Dockerfile").write_text(
        "FROM python:latest AS production\n", encoding="utf-8"
    )
    policy_path = _write_json(base_root / "policy.json", _active_policy())
    report_path = _write_json(base_root / "report.json", report)
    result = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "validate",
            "--policy",
            str(policy_path),
            "--report",
            str(report_path),
            "--image-role",
            "backend",
            "--expected-image-ref",
            BACKEND_REF,
            "--expected-image-id",
            BACKEND_DAEMON_IMAGE_ID,
            "--expected-source-revision",
            SOURCE_REVISION,
            "--expected-source-repository",
            SOURCE_REPOSITORY,
            "--repo-root",
            str(base_root),
            "--now",
            "2026-07-23T00:00:00Z",
        ],
        cwd=base_root,
        text=True,
        capture_output=True,
        check=False,
    )
    _assert_rejected(result, "base")


@pytest.mark.parametrize(
    "report",
    [{}, {"SchemaVersion": 2, "Results": []}],
)
def test_malformed_or_empty_untrusted_reports_fail(
    tmp_path: Path,
    report: dict[str, Any],
) -> None:
    _assert_rejected(_run(tmp_path, report=report), "report")


def test_geo_worker_rejects_any_finding(tmp_path: Path) -> None:
    report = _load_fixture("trivy-geo-empty.json")
    result = copy.deepcopy(_load_fixture("trivy-backend-one-finding.json")["Results"][0])
    report["Results"].append(result)

    _assert_rejected(_run(tmp_path, role="geo-worker", report=report), "geo-worker")


def test_snapshot_outputs_sorted_counter_and_report_provenance(tmp_path: Path) -> None:
    policy = _active_policy()
    policy["active"] = False
    policy["images"]["backend"]["findings"] = {"unactivated": True}
    report = _load_fixture("trivy-backend-one-finding.json")
    repository = BACKEND_REF.rsplit(":", 1)[0]
    report["Metadata"]["RepoDigests"] = [f"{repository}@{BACKEND_REGISTRY_MANIFEST_DIGEST}"]
    report["Results"][0]["Vulnerabilities"].append(
        copy.deepcopy(report["Results"][0]["Vulnerabilities"][0])
    )
    result = _run(
        tmp_path,
        policy=policy,
        report=report,
        expected_manifest_digest=BACKEND_REGISTRY_MANIFEST_DIGEST,
        command="snapshot",
    )

    assert result.returncode == 0, result.stderr
    snapshot = json.loads((tmp_path / "snapshot.json").read_text(encoding="utf-8"))
    assert snapshot["findings"][0]["count"] == 2
    provenance = snapshot["baseline_generated_from"]
    assert provenance["image_id"] == BACKEND_DAEMON_IMAGE_ID
    assert provenance["manifest_digest"] == BACKEND_REGISTRY_MANIFEST_DIGEST
    assert provenance["platform_manifest_digest"] == BACKEND_PLATFORM_MANIFEST_DIGEST
    assert provenance["config_digest"] == BACKEND_CONFIG_DIGEST
    assert provenance["platform"] == "linux/amd64"
    assert provenance["base_image"] == BACKEND_BASE
    assert provenance["scanner"] == {
        "name": "trivy",
        "version": "0.70.0",
        "report_schema_version": 2,
        "vulnerability_db": {
            "version": 2,
            "updated_at": "2026-07-22T23:00:00Z",
            "downloaded_at": "2026-07-22T23:30:00Z",
            "next_update": "2026-07-24T00:00:00Z",
        },
    }
    report_bytes = (tmp_path / "report.json").read_bytes()
    assert snapshot["baseline_generated_from"]["report_sha256"] == (
        "sha256:" + hashlib.sha256(report_bytes).hexdigest()
    )


def test_upstream_zlib_and_expat_replace_the_trixie_packages() -> None:
    """zlib 1.4 and expat 2.10.0 are built from pinned upstream tarballs.

    They are installed as zlib1g and libexpat1 so dpkg drops the trixie
    libraries. The recipe must not pull sid or testing binaries.
    """
    script = (REPO_ROOT / "gee-backend/docker/upstream-c-libs/build.sh").read_text(encoding="utf-8")
    dockerfile = (REPO_ROOT / "gee-backend/Dockerfile").read_text(encoding="utf-8")
    assert "02dd159783677a749c04adbdd02b55b8a2bcc7e054f51b76b549199a916ad584" in script
    assert "5466a341f9c692ef7a958a6881311be597f8e1ce345984cf78414f54793dea4c" in script
    assert "1:1.4-1+consorcio1" in script
    assert "2.10.0-1+consorcio1" in script
    assert "zlib-1.4.tar.gz" in script
    assert "expat-2.10.0.tar.gz" in script
    for forbidden in ("debian sid", "deb.debian.org/debian sid", " unstable", "testing"):
        assert forbidden not in script
        assert forbidden not in dockerfile
    assert (
        "dpkg -i /tmp/upstream-c-libs/zlib1g.deb /tmp/upstream-c-libs/libexpat1.deb" in dockerfile
    )
    assert "apt-mark hold zlib1g libexpat1" in dockerfile
    assert "ZLIB_RUNTIME_VERSION" in dockerfile
    compiled = subprocess.run(
        ["bash", "-n", str(REPO_ROOT / "gee-backend/docker/upstream-c-libs/build.sh")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert compiled.returncode == 0, compiled.stderr
