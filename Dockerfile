# A pinned environment for building the StationWalk database. osmium-tool comes from
# Debian 12 (1.15.0); it is a separate program under its own licence (GPL-3.0) and
# isn't part of StationWalk.
FROM python:3.12.10-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates osmium-tool gcc libc6-dev zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /opt/stationwalk
COPY pyproject.toml README.md LICENSE ./
COPY stationwalk ./stationwalk
RUN pip install .
USER 1000:1000
ENTRYPOINT ["python", "-m", "stationwalk"]
