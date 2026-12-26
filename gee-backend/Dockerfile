# ==============================================
# GEE Backend - Multi-stage Dockerfile
# ==============================================

# --- Build stage (with compiler toolchain) ---
FROM python:3.15.2-slim-trixie@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e AS build

WORKDIR /app

# Install compiler and geospatial runtime dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libgdal-dev \
    libexpat1 \
    libgl1 \
    xvfb \
    && rm -rf /var/lib/apt/lists/*

# Environment variables
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1

# Copy requirements first for caching. requirements.lock is the resolved,
# hash-pinned closure of requirements.txt (see requirements.txt header for how
# to regenerate); requirements.txt ships too so the image documents its intent.
COPY requirements.txt requirements.lock ./

# Install Python dependencies plus the last pkg_resources-compatible setuptools.
# Whitebox imports pkg_resources; setuptools 80.10.2 also carries fixed vendored
# jaraco.context and wheel metadata. Keep top-level wheel on the safe release too.
# --require-hashes makes the build fail closed if the lock is ever tampered
# with; --no-deps is required because the lock is a full closure that Wave C5
# resolved with overrides.txt (fastapi-users-db-sqlalchemy still declares
# sqlalchemy<2.1). setuptools/wheel are installed separately because they are
# build-time pins, not part of the application closure.
RUN pip install --no-cache-dir --no-deps --require-hashes -r requirements.lock \
    && pip uninstall -y setuptools wheel || true \
    && pip install --no-cache-dir \
    "setuptools==80.10.2" \
    "wheel==0.46.3"

# --- WhiteboxTools binary: SHA-pinned bake (issue #733) ---
# The whitebox pip wrapper only pins the wrapper, NOT the binary: on first
# use it downloads an UNVERSIONED zip from whiteboxgeo.com (no checksum) —
# WBT 2.4.0 broke d8_flow_accumulation in silence that way (#730). Placing
# <pkg>/WBT by hand suppresses that download (wrapper v2.3.6 skips when the
# dir exists). Values MUST mirror app/domains/geo/wbt_version.py — enforced
# by tests/test_ci_workflow_contracts.py.
ARG WBT_VERSION=2.4.0
ARG WBT_SHA256=370493b569aaf84977fde95921f96d4a39c1820a2d36d907da9d53772295f440
RUN set -eux; \
    pkg_dir="$(python3 -c 'import whitebox, os; print(os.path.dirname(whitebox.__file__))')"; \
    n=0; \
    until python3 -c "import urllib.request; urllib.request.urlretrieve('https://www.whiteboxgeo.com/WBT_Linux/WhiteboxTools_linux_amd64.zip', '/tmp/wbt-pinned.zip')" \
        && echo "${WBT_SHA256}  /tmp/wbt-pinned.zip" | sha256sum -c -; do \
        n=$((n+1)); \
        if [ "$n" -ge 5 ]; then echo "pinned WBT download failed after $n attempts" >&2; exit 1; fi; \
        sleep $((n * 8)); \
        rm -f /tmp/wbt-pinned.zip; \
    done; \
    python3 -m zipfile -e /tmp/wbt-pinned.zip /tmp/wbt-pinned; \
    mv /tmp/wbt-pinned/WhiteboxTools_linux_amd64/WBT "${pkg_dir}/WBT"; \
    cp -r "${pkg_dir}/WBT/img" "${pkg_dir}/img"; \
    cp -r "${pkg_dir}/WBT/plugins" "${pkg_dir}/plugins"; \
    cp "${pkg_dir}/WBT/whitebox_tools" "${pkg_dir}/whitebox_tools"; \
    chmod 755 "${pkg_dir}/WBT/whitebox_tools" "${pkg_dir}/whitebox_tools"; \
    "${pkg_dir}/WBT/whitebox_tools" --version | grep -F "v${WBT_VERSION}"; \
    python3 -c "import whitebox; wbt = whitebox.WhiteboxTools(); v = wbt.version(); assert isinstance(v, str) and 'v' + '$WBT_VERSION' in v, repr(v); print('WBT ready:', v)"; \
    rm -rf /tmp/wbt-pinned.zip /tmp/wbt-pinned

# --- Development stage ---
FROM build AS development

# Install dev dependencies (if any)
RUN pip install --no-cache-dir watchfiles

# Copy application code and alembic config
COPY app/ ./app/
COPY alembic.ini ./

# Create credentials directory
RUN mkdir -p credentials

# Expose port
EXPOSE 8000

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD ["python", "-m", "app.healthcheck"]

# Run with hot reload
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]

# zlib 1.4 and expat 2.10.0 from the upstream release tarballs, packed as
# zlib1g and libexpat1. Trixie still ships 1.3.1 and 2.9.0. SONAME stays
# libz.so.1 and libexpat.so.1, so OSMesa and CPython keep loading them.
# zlib 1.4 changes deflateReset, raw-deflate completion, and gzopen("x").
# Build tools stay in this stage; production only receives the .debs.
FROM python:3.15.2-slim-trixie@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e AS upstream-c-libs

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates \
        dpkg-dev \
        g++ \
        gcc \
        libc6-dev \
        make \
    && rm -rf /var/lib/apt/lists/*

COPY docker/upstream-c-libs/build.sh /tmp/build-upstream-c-libs.sh
RUN bash /tmp/build-upstream-c-libs.sh

# --- Production stage (clean, no gcc) ---
FROM python:3.15.2-slim-trixie@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e AS production

WORKDIR /app

# Environment variables
ENV PYTHONUNBUFFERED=1
ENV PYTHONDONTWRITEBYTECODE=1
# Force VTK/PyVista onto the headless OSMesa backend used by geo rendering.
ENV VTK_DEFAULT_OPENGL_WINDOW=vtkOSOpenGLRenderWindow
# Uvicorn reads this variable when --proxy-headers is enabled. Trust only
# loopback by default; production may inject the exact reverse-proxy IP.
ENV FORWARDED_ALLOW_IPS=127.0.0.1

# Install only measured shared runtime dependencies. OSMesa provides the
# software OpenGL backend required by /api/v2/geo/render without an X server.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libexpat1 \
    libosmesa6 \
    && rm -rf /var/lib/apt/lists/*

# Security hotfix (CVE-2026-14456, OpenSSL DoS via unbounded memory, HIGH):
# Debian trixie-security ships the fixed openssl 3.5.7-1~deb13u2, but the
# pinned slim-trixie base still carries 3.5.6-1~deb13u2. Same pattern as the
# util-linux hotfix below: --only-upgrade + installed-version assertion, base
# digest untouched. This block sits BEFORE the CVE-2026-53615 marker on purpose:
# tests/test_image_security_policy.py extracts that hotfix by comment markers
# and executes it. REMOVE this block when the pinned slim-trixie digest
# carries openssl >= 3.5.7-1~deb13u2.
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends --only-upgrade \
    libssl3t64 \
    openssl \
    openssl-provider-legacy; \
    fixed_version="3.5.7-1~deb13u2"; \
    for package in \
        libssl3t64 \
        openssl \
        openssl-provider-legacy; \
    do \
        package_record="$(dpkg-query --show --showformat='${db:Status-Status}|${Version}' "$package")"; \
        package_state="${package_record%%|*}"; \
        installed_version="${package_record#*|}"; \
        if [ "$package_state" != "installed" ]; then \
            echo "security upgrade did not install $package" >&2; \
            exit 1; \
        fi; \
        if ! dpkg --compare-versions "$installed_version" ge "$fixed_version"; then \
            echo "$package remains below $fixed_version: $installed_version" >&2; \
            exit 1; \
        fi; \
    done; \
    rm -rf /var/lib/apt/lists/*

# Security hotfix (CVE-2026-53615): Debian trixie-security ships the fixed
# util-linux 2.41.5-0+deb13u1, but both pinned slim-trixie base images still
# carry the vulnerable 2.41-5 binaries. Upgrade the nine affected packages in
# the production image explicitly. --only-upgrade keeps the transaction to
# already-installed binaries; the explicit installed-version assertion below
# fails early if one is absent or remains vulnerable. Trivy is authoritative
# for the final image. The upgrade leaves the frozen base digest untouched.
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends --only-upgrade \
    bsdutils \
    libblkid1 \
    liblastlog2-2 \
    libmount1 \
    libsmartcols1 \
    libuuid1 \
    login \
    mount \
    util-linux; \
    fixed_version="2.41.5-0+deb13u1"; \
    for package in \
        bsdutils \
        libblkid1 \
        liblastlog2-2 \
        libmount1 \
        libsmartcols1 \
        libuuid1 \
        login \
        mount \
        util-linux; \
    do \
        package_record="$(dpkg-query --show --showformat='${db:Status-Status}|${Version}' "$package")"; \
        package_state="${package_record%%|*}"; \
        installed_version="${package_record#*|}"; \
        if [ "$package_state" != "installed" ]; then \
            echo "security upgrade did not install $package" >&2; \
            exit 1; \
        fi; \
        normalized_version="${installed_version#*:}"; \
        if [ "$package" = "login" ]; then \
            case "$normalized_version" in \
                *+really*) normalized_version="${normalized_version#*+really}" ;; \
                *) echo "unexpected login version: $installed_version" >&2; exit 1 ;; \
            esac; \
        fi; \
        if ! dpkg --compare-versions "$normalized_version" ge "$fixed_version"; then \
            echo "$package remains below $fixed_version: $installed_version" >&2; \
            exit 1; \
        fi; \
    done; \
    rm -rf /var/lib/apt/lists/*

# Security hotfix (Debian 13.7 perl): the 13.7 point release (2026-09-12)
# ships perl 5.40.1-6+deb13u1, which closes most of the perl-base CVEs frozen
# in security/frozen-image-debt.json (CVE-2026-13221, -42496, -42497, -48962,
# -57432, -57433, -8376). The pinned slim-trixie base still carries 5.40.1-6.
# Same pattern as openssl/util-linux: --only-upgrade + installed-version
# assertion, base digest untouched. CVE-2026-9538 is [trixie] postponed and may
# remain; Trivy is authoritative. REMOVE this block when the base digest is
# bumped to one carrying perl-base >= 5.40.1-6+deb13u1.
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends --only-upgrade \
    perl-base; \
    fixed_version="5.40.1-6+deb13u1"; \
    for package in \
        perl-base; \
    do \
        package_record="$(dpkg-query --show --showformat='${db:Status-Status}|${Version}' "$package")"; \
        package_state="${package_record%%|*}"; \
        installed_version="${package_record#*|}"; \
        if [ "$package_state" != "installed" ]; then \
            echo "security upgrade did not install $package" >&2; \
            exit 1; \
        fi; \
        if ! dpkg --compare-versions "$installed_version" ge "$fixed_version"; then \
            echo "$package remains below $fixed_version: $installed_version" >&2; \
            exit 1; \
        fi; \
    done; \
    rm -rf /var/lib/apt/lists/*

# Security hotfix (Debian 13.7 gzip, CVE-2026-41992): the 13.7 point release
# ships gzip 1.13-1+deb13u1; the pinned base still carries 1.13-1. REMOVE this
# block when the base digest is bumped to one carrying gzip >= 1.13-1+deb13u1.
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends --only-upgrade \
    gzip; \
    fixed_version="1.13-1+deb13u1"; \
    for package in \
        gzip; \
    do \
        package_record="$(dpkg-query --show --showformat='${db:Status-Status}|${Version}' "$package")"; \
        package_state="${package_record%%|*}"; \
        installed_version="${package_record#*|}"; \
        if [ "$package_state" != "installed" ]; then \
            echo "security upgrade did not install $package" >&2; \
            exit 1; \
        fi; \
        if ! dpkg --compare-versions "$installed_version" ge "$fixed_version"; then \
            echo "$package remains below $fixed_version: $installed_version" >&2; \
            exit 1; \
        fi; \
    done; \
    rm -rf /var/lib/apt/lists/*

# Security hotfix (Debian 13.7 sqlite, CVE-2026-11822 / CVE-2026-11824): the
# 13.7 point release ships libsqlite3-0 3.46.1-7+deb13u2; the pinned base still
# carries 3.46.1-7+deb13u1. REMOVE this block when the base digest is bumped to
# one carrying libsqlite3-0 >= 3.46.1-7+deb13u2.
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends --only-upgrade \
    libsqlite3-0; \
    fixed_version="3.46.1-7+deb13u2"; \
    for package in \
        libsqlite3-0; \
    do \
        package_record="$(dpkg-query --show --showformat='${db:Status-Status}|${Version}' "$package")"; \
        package_state="${package_record%%|*}"; \
        installed_version="${package_record#*|}"; \
        if [ "$package_state" != "installed" ]; then \
            echo "security upgrade did not install $package" >&2; \
            exit 1; \
        fi; \
        if ! dpkg --compare-versions "$installed_version" ge "$fixed_version"; then \
            echo "$package remains below $fixed_version: $installed_version" >&2; \
            exit 1; \
        fi; \
    done; \
    rm -rf /var/lib/apt/lists/*

# Security hotfix (pcre2 CVE-2026-86145 / CVE-2026-89157 / CVE-2026-89161,
# HIGH): trixie-security ships libpcre2-8-0 10.46-1~deb13u2; the pinned base
# still carries 10.46-1~deb13u1. Trivy reports these with a FixedVersion, and
# the image policy refuses to freeze any finding that has one, so this upgrade
# is mandatory for the gate. REMOVE this block when the base digest is bumped
# to one carrying libpcre2-8-0 >= 10.46-1~deb13u2.
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends --only-upgrade \
    libpcre2-8-0; \
    fixed_version="10.46-1~deb13u2"; \
    for package in \
        libpcre2-8-0; \
    do \
        package_record="$(dpkg-query --show --showformat='${db:Status-Status}|${Version}' "$package")"; \
        package_state="${package_record%%|*}"; \
        installed_version="${package_record#*|}"; \
        if [ "$package_state" != "installed" ]; then \
            echo "security upgrade did not install $package" >&2; \
            exit 1; \
        fi; \
        if ! dpkg --compare-versions "$installed_version" ge "$fixed_version"; then \
            echo "$package remains below $fixed_version: $installed_version" >&2; \
            exit 1; \
        fi; \
    done; \
    rm -rf /var/lib/apt/lists/*

# Security hotfix (glibc CVE-2026-136270, HIGH): trixie-security ships
# libc6/libc-bin 2.41-12+deb13u6; the pinned slim-trixie base still carries
# 2.41-12+deb13u5. Trivy reports Status=fixed, and the image policy refuses
# any finding that already has a FixedVersion. --only-upgrade stays on the
# packages the base already installed. REMOVE this block when the base
# digest carries libc6 >= 2.41-12+deb13u6.
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends --only-upgrade \
    libc-bin \
    libc6; \
    fixed_version="2.41-12+deb13u6"; \
    for package in \
        libc-bin \
        libc6; \
    do \
        package_record="$(dpkg-query --show --showformat='${db:Status-Status}|${Version}' "$package")"; \
        package_state="${package_record%%|*}"; \
        installed_version="${package_record#*|}"; \
        if [ "$package_state" != "installed" ]; then \
            echo "security upgrade did not install $package" >&2; \
            exit 1; \
        fi; \
        if ! dpkg --compare-versions "$installed_version" ge "$fixed_version"; then \
            echo "$package remains below $fixed_version: $installed_version" >&2; \
            exit 1; \
        fi; \
    done; \
    rm -rf /var/lib/apt/lists/*

# Security hotfix (zstd CVE-2026-124851, HIGH): trixie-security ships
# libzstd1 1.5.7+dfsg-1+deb13u1; the pinned base still carries 1.5.7+dfsg-1.
# Trivy reports Status=fixed. REMOVE this block when the base digest carries
# libzstd1 >= 1.5.7+dfsg-1+deb13u1.
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends --only-upgrade \
    libzstd1; \
    fixed_version="1.5.7+dfsg-1+deb13u1"; \
    for package in \
        libzstd1; \
    do \
        package_record="$(dpkg-query --show --showformat='${db:Status-Status}|${Version}' "$package")"; \
        package_state="${package_record%%|*}"; \
        installed_version="${package_record#*|}"; \
        if [ "$package_state" != "installed" ]; then \
            echo "security upgrade did not install $package" >&2; \
            exit 1; \
        fi; \
        if ! dpkg --compare-versions "$installed_version" ge "$fixed_version"; then \
            echo "$package remains below $fixed_version: $installed_version" >&2; \
            exit 1; \
        fi; \
    done; \
    rm -rf /var/lib/apt/lists/*

# Security hotfix (shadow CVE-2026-150246, HIGH): trixie-security ships
# passwd/login.defs 1:4.17.5-0+deb13u1; the pinned base still carries
# 1:4.17.4-2. Trivy reports Status=fixed. REMOVE this block when the base
# digest carries passwd >= 1:4.17.5-0+deb13u1.
RUN set -eu; \
    apt-get update; \
    apt-get install -y --no-install-recommends --only-upgrade \
    login.defs \
    passwd; \
    fixed_version="1:4.17.5-0+deb13u1"; \
    for package in \
        login.defs \
        passwd; \
    do \
        package_record="$(dpkg-query --show --showformat='${db:Status-Status}|${Version}' "$package")"; \
        package_state="${package_record%%|*}"; \
        installed_version="${package_record#*|}"; \
        if [ "$package_state" != "installed" ]; then \
            echo "security upgrade did not install $package" >&2; \
            exit 1; \
        fi; \
        if ! dpkg --compare-versions "$installed_version" ge "$fixed_version"; then \
            echo "$package remains below $fixed_version: $installed_version" >&2; \
            exit 1; \
        fi; \
    done; \
    rm -rf /var/lib/apt/lists/*

# Replace trixie's zlib1g and libexpat1 after every apt transaction. A later
# apt install of the distro packages would put the vulnerable libraries back,
# so they are held. The Python check loads the SONAMEs the process will use.
COPY --from=upstream-c-libs /out/zlib1g.deb /out/libexpat1.deb /tmp/upstream-c-libs/
RUN <<'EOS'
set -eu
dpkg -i /tmp/upstream-c-libs/zlib1g.deb /tmp/upstream-c-libs/libexpat1.deb
rm -rf /tmp/upstream-c-libs
ldconfig
apt-mark hold zlib1g libexpat1
dpkg-query -W zlib1g | grep -q '1:1.4-1+consorcio1'
dpkg-query -W libexpat1 | grep -q '2.10.0-1+consorcio1'
python - << 'PY'
import ctypes
import pathlib
import zlib

runtime = zlib.ZLIB_RUNTIME_VERSION
if runtime != "1.4":
    raise SystemExit(f"loaded zlib runtime {runtime!r}, expected 1.4")
zlib.compress(b"consorcio")
expat = ctypes.CDLL("libexpat.so.1")
expat.XML_ExpatVersion.restype = ctypes.c_char_p
expat_version = expat.XML_ExpatVersion().decode()
if "2.10.0" not in expat_version:
    raise SystemExit(f"loaded expat {expat_version!r}, expected 2.10.0")
maps = pathlib.Path("/proc/self/maps").read_text(encoding="utf-8", errors="replace")
loaded = sorted({line.split()[-1] for line in maps.splitlines() if "libz.so" in line or "libexpat.so" in line})
print("loaded", loaded)
if not any(path.endswith("libz.so.1.4") for path in loaded):
    raise SystemExit(f"libz 1.4 was not the mapped file: {loaded}")
if not any(path.endswith("libexpat.so.1.13.1") for path in loaded):
    raise SystemExit(f"libexpat 2.10.0 was not the mapped file: {loaded}")
PY
leftovers="$(
    find /usr /lib \( -name 'libz.so.1.*' -o -name 'libexpat.so.1.*' \) -print \
        | sed 's|^/lib/|/usr/lib/|' \
        | sort -u
)"
printf '%s\n' "$leftovers"
test "$(printf '%s\n' "$leftovers" | wc -l)" -eq 2
printf '%s\n' "$leftovers" | grep -q 'libz.so.1.4$'
printf '%s\n' "$leftovers" | grep -q 'libexpat.so.1.13.1$'
EOS

# COPY merges directories, so remove the base image's packaging artifacts
# before importing the prepared build tree. Otherwise stale setuptools
# dist-info can shadow the secure runtime version.
RUN rm -rf \
    /usr/local/lib/python3.15/site-packages/_distutils_hack \
    /usr/local/lib/python3.15/site-packages/distutils-precedence.pth \
    /usr/local/lib/python3.15/site-packages/pkg_resources \
    /usr/local/lib/python3.15/site-packages/setuptools \
    /usr/local/lib/python3.15/site-packages/setuptools-*.dist-info \
    /usr/local/lib/python3.15/site-packages/wheel \
    /usr/local/lib/python3.15/site-packages/wheel-*.dist-info \
    /usr/local/lib/python3.15/site-packages/urllib3 \
    /usr/local/lib/python3.15/site-packages/urllib3-*.dist-info \
    /usr/local/lib/python3.15/site-packages/msgpack \
    /usr/local/lib/python3.15/site-packages/msgpack-*.dist-info

# Copy installed Python packages from build stage
COPY --from=build /usr/local/lib/python3.15/site-packages /usr/local/lib/python3.15/site-packages
COPY --from=build /usr/local/bin /usr/local/bin

# python:3.15 slim vendors msgpack 1.1.2, urllib3 2.7.0 and setuptools 70.3.0
# inside pip/_vendor (and ensurepip's pip wheel). Trivy python-pkg reports
# those with FixedVersion. Production does not need pip; drop it after COPY.
RUN rm -rf \
    /usr/local/lib/python3.15/ensurepip \
    /usr/local/lib/python3.15/site-packages/pip \
    /usr/local/lib/python3.15/site-packages/pip-*.dist-info \
    /usr/local/bin/pip \
    /usr/local/bin/pip3 \
    /usr/local/bin/pip3.15

# Create non-root user
RUN addgroup --system app && adduser --system --ingroup app app

# Prepare writable runtime directories before the named uploads volume is
# initialized and before the image switches to the non-root user.
RUN mkdir -p credentials uploads /var/run/celery

# Copy application code and alembic config
COPY app/ ./app/
COPY alembic.ini ./

# Set ownership for the app user. The whitebox package dir must be writable
# too: WhiteboxTools writes settings/logs next to its binary at runtime
# (same precedent as Dockerfile.geo); the pinned binary is baked into
# site-packages in the build stage (issue #733).
RUN chown -R app:app /app /var/run/celery \
    && chown -R app:app "$(python3 -c 'import whitebox, os; print(os.path.dirname(whitebox.__file__))')"

# Expose port
EXPOSE 8000

# Switch to non-root user
USER app

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD ["python", "-m", "app.healthcheck"]

# Run without reload
# Phase 3 / F3-J: 2 workers (out of 4 vCPU on the prod CX33). Each
# worker is an independent Python process, so DB pool / Redis pool /
# GEE auth state is duplicated. The pool sizes in app/db/session.py
# were bumped in F3-K so 2 workers stay below max_connections.
#
# Proxy headers are accepted only from FORWARDED_ALLOW_IPS. The production
# launcher resolves configured Docker hostnames to their exact current IPs
# before Uvicorn binds. Never use a whole RFC1918 range or "*".
CMD ["python", "-m", "app.server"]
