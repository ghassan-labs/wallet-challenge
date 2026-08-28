# syntax=docker/dockerfile:1
FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /srv/app

COPY requirements.txt ./
RUN pip install -r requirements.txt

# ---- test image: adds dev deps and the test suite ----
FROM base AS test
COPY requirements-dev.txt ./
RUN pip install -r requirements-dev.txt
COPY . .
CMD ["pytest", "-q"]

# ---- production image ----
FROM base AS prod
COPY app/ app/
COPY migrations/ migrations/
COPY scripts/ scripts/
RUN useradd --create-home --uid 10001 appuser
USER appuser
EXPOSE 8000
# Runs migrations (advisory-locked, safe with multiple replicas), then the API.
CMD ["/bin/sh", "scripts/start.sh"]
