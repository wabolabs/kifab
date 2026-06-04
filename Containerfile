# SPDX-License-Identifier: GPL-3.0-or-later
# kifab CI image: KiCad 9 (kicad-cli + pcbnew) + freerouting + JRE + kifab.
# Build:  podman build -t ghcr.io/wabolabs/kifab-ci:latest -f Containerfile .
# Used by both kifab's own CI and the reusable board workflow so local and CI
# builds are byte-reproducible.
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
ARG FREEROUTING_VERSION=2.2.4

RUN apt-get update && apt-get install -y --no-install-recommends \
        software-properties-common ca-certificates curl gnupg \
        python3 python3-pip python3-venv pipx default-jre-headless \
    && add-apt-repository --yes ppa:kicad/kicad-9.0-releases \
    && apt-get update && apt-get install -y --no-install-recommends \
        kicad \
    && rm -rf /var/lib/apt/lists/*

# freerouting JAR (headless autorouter). The native distro binary is often
# GUI-only/broken headless, so we standardize on the official JAR.
RUN curl -fsSL -o /opt/freerouting.jar \
    "https://github.com/freerouting/freerouting/releases/download/v${FREEROUTING_VERSION}/freerouting-${FREEROUTING_VERSION}.jar"
ENV KIFAB_FREEROUTING_JAR=/opt/freerouting.jar

# kicad ships pcbnew into the system python; let venvs see it.
ENV PYTHONPATH=/usr/lib/python3/dist-packages

# Optional atopile frontend. atopile needs its own (newer) Python, separate from
# KiCad's pcbnew Python — kifab only ever calls `ato` as a subprocess, so an
# isolated pipx install is enough. Best-effort: if it can't install/run, the
# atopile e2e test skips rather than failing the build.
RUN pipx install atopile || echo "atopile not installed; atopile e2e will skip"
ENV PATH="/root/.local/bin:${PATH}"

WORKDIR /work
