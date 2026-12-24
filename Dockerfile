# AnnRakshak, as one image: the farmer app, the officer console and the API.
#
# One origin on purpose. The browser app and the API behind the same host means
# the session cookie is a first-party cookie, no CORS is involved at all, and
# the /media photographs are fetched with the viewer's own session — which is
# what makes them private. Split them across two domains and you need
# ANNRAKSHAK_ORIGINS, and you are responsible for the cookie reaching back.
#
#   docker build -t annrakshak .
#   docker run --env-file .env -p 8010:8010 \
#     -v "$PWD/ml/artifacts:/app/ml/artifacts:ro" -v annrakshak-data:/data annrakshak
#
# That is the image alone, for a laptop. A server runs docker-compose.yml,
# which puts HTTPS in front of it and backs it up.
#
# The trained model is not in the image: it is 80 MB of weights that change on
# their own schedule, so it is mounted. Get it with `ml/model_release.py fetch`,
# which checks every file against the release ml/model_release.json pins.
# Without it, or with weights that fail their checksum or a photo screen
# missing, production refuses to start; set ANNRAKSHAK_VISION=stub to run the
# labelled stub on purpose.

# One Node for every build of the app: this image, CI (setup-node reads .nvmrc)
# and a laptop. CI fails if this default and .nvmrc ever disagree.
ARG NODE_VERSION=24

# ---------------------------------------------------------------- the app ---
FROM node:${NODE_VERSION}-alpine AS web
WORKDIR /build
COPY package.json package-lock.json ./
COPY frontend/landing/package.json frontend/landing/
RUN npm ci --workspaces --include-workspace-root
COPY frontend/ frontend/
# The officers' map tiles. Vite bakes VITE_ variables into the bundle at build
# time, and .env never reaches this stage (.dockerignore keeps it out), so the
# tile server has to come in as a build argument: docker-compose.yml passes it
# from .env. Left empty, the map falls back to OpenStreetMap's public tiles,
# which are for light use and which some venue networks block.
ARG VITE_MAP_TILE_URL=""
ARG VITE_MAP_TILE_ATTRIBUTION=""
ENV VITE_MAP_TILE_URL=$VITE_MAP_TILE_URL \
    VITE_MAP_TILE_ATTRIBUTION=$VITE_MAP_TILE_ATTRIBUTION
RUN npm run build -w frontend/landing

# ------------------------------------------------------------- the server ---
# Pinned to the exact image; Dependabot moves the pin, one reviewed change at a time.
FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS api
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    ANNRAKSHAK_ENV=production \
    ANNRAKSHAK_DATA_DIR=/data \
    ANNRAKSHAK_WEB_DIR=/app/web

WORKDIR /app

# curl for the health check, tzdata because the app keeps India's clock
# (app/clock.py reads Asia/Kolkata) and a slim image is not promised to carry
# the zone files; the rest of the image stays slim. torch comes from the CPU
# index: the GPU build is gigabytes and this server never trains.
RUN apt-get update && apt-get install -y --no-install-recommends curl tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 annrakshak \
    && mkdir -p /data && chown annrakshak:annrakshak /data

COPY backend/requirements.txt backend/requirements.txt
RUN pip install --extra-index-url https://download.pytorch.org/whl/cpu \
    -r backend/requirements.txt

# Owned by the app's user as they are copied. A `chown -R /app` afterwards
# wrote every file a second time into a layer of its own, doubling the code
# and the built app in the image a server has to pull.
#
# Only what the server runs: its code and its knowledge base. This was
# `COPY backend/ backend/`, which took whatever else a working checkout had
# lying in backend/ — the server's own log (phone numbers, emails, and before
# the redaction the SMS callback secret in a path), the translation-review
# exports, notes, the seeding and translation scripts. .dockerignore leaves
# those out too, but a list of what to leave out is always one file behind;
# a list of what to take is not. The server's shell commands (app.admin,
# app.redecide) live in app/.
COPY --chown=annrakshak:annrakshak backend/app/ backend/app/
COPY --chown=annrakshak:annrakshak backend/kb/ backend/kb/
COPY --chown=annrakshak:annrakshak --from=web /build/frontend/landing/dist/ web/

# Not root: a bug in a photo parser should not own the container.
USER annrakshak

EXPOSE 8010
# /ready, not /health: a process that is up but cannot reach its database is
# not something to send a farmer to.
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8010/ready || exit 1

# One worker per container: the container's CPU limit is what the photo model
# sizes its threads to, and a second worker in the same container would split
# it. Scale by running more containers (README, "Scaling past one container");
# the watcher's lease in Redis keeps its alerts to one of them.
# No --proxy-headers: uvicorn would rewrite the client address from a header
# the caller can write, which is the per-IP limit gone. Whether to believe
# X-Forwarded-For is one decision and it is ANNRAKSHAK_TRUST_PROXY's (how many
# proxies stand in front), made by whoever actually put a proxy there.
CMD ["uvicorn", "app.main:app", "--app-dir", "backend", "--host", "0.0.0.0", "--port", "8010"]
