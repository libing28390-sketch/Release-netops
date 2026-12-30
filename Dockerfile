# ── Stage 1: Frontend Build ──────────────────────────────────────────
FROM node:22.22.2-alpine AS frontend-build
WORKDIR /app
ARG NPM_REGISTRY=
COPY package.json package-lock.json* ./
# Keep developer tools such as Promptfoo out of the image build dependency tree.
# Promptfoo pulls in native better-sqlite3, which is unrelated to the PostgreSQL runtime.
RUN if [ -n "$NPM_REGISTRY" ]; then npm config set registry "$NPM_REGISTRY"; fi && \
    npm ci --omit=dev
# Copy only frontend build inputs so backend/script-only changes keep the
# Vite build layer 100% cached.
COPY index.html vite.config.ts tsconfig.json ./
COPY scripts/build-frontend.mjs ./scripts/build-frontend.mjs
COPY public/ ./public/
COPY src/ ./src/
RUN npm run build

# ── Stage 2: Python Dependency Builder (compilers stay out of runtime) ──
FROM python:3.11-slim-bookworm AS python-deps
ARG APT_MIRROR=
ARG PIP_INDEX_URL=

RUN if [ -n "$APT_MIRROR" ]; then \
        sed -i "s|http://deb.debian.org|${APT_MIRROR}|g; s|https://deb.debian.org|${APT_MIRROR}|g" /etc/apt/sources.list.d/debian.sources 2>/dev/null || true; \
        sed -i "s|http://deb.debian.org|${APT_MIRROR}|g; s|https://deb.debian.org|${APT_MIRROR}|g" /etc/apt/sources.list 2>/dev/null || true; \
    fi && \
    apt-get update && \
    apt-get install -y --no-install-recommends \
        build-essential \
        python3-dev \
        libcairo2-dev \
        pkg-config \
        libffi-dev \
        libssl-dev && \
    rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt /tmp/requirements.txt
RUN if [ -n "$PIP_INDEX_URL" ]; then \
        pip install --no-cache-dir --prefix=/install -i "$PIP_INDEX_URL" -r /tmp/requirements.txt; \
    else \
        pip install --no-cache-dir --prefix=/install -r /tmp/requirements.txt; \
    fi && \
    find /install -type d -name '__pycache__' -exec rm -rf {} + 2>/dev/null || true

# ── Stage 3: Slim Python Runtime ─────────────────────────────────────
# Pin the production runtime to Python 3.11 on Debian Bookworm so upstream
# floating tags (e.g. Debian Trixie transitions) do not invalidate apt/pip cache.
FROM python:3.11-slim-bookworm
LABEL maintainer="NetOps Team"
LABEL python.version="3.11"
LABEL description="Nexora NetOps Platform"

ARG APT_MIRROR=

# Runtime shared libraries and network tools only (no build-essential/gcc/dev headers).
RUN if [ -n "$APT_MIRROR" ]; then \
        sed -i "s|http://deb.debian.org|${APT_MIRROR}|g; s|https://deb.debian.org|${APT_MIRROR}|g" /etc/apt/sources.list.d/debian.sources 2>/dev/null || true; \
        sed -i "s|http://deb.debian.org|${APT_MIRROR}|g; s|https://deb.debian.org|${APT_MIRROR}|g" /etc/apt/sources.list 2>/dev/null || true; \
    fi && \
    apt-get update && \
    apt-get install -y --no-install-recommends \
        libcairo2 \
        libffi8 \
        libssl3 \
        libcap2-bin \
        iputils-ping \
        iproute2 \
        git \
        tzdata && \
    command -v ping && \
    ln -snf /usr/share/zoneinfo/Asia/Shanghai /etc/localtime && \
    echo "Asia/Shanghai" > /etc/timezone && \
    rm -rf /var/lib/apt/lists/* && \
    useradd --create-home --shell /bin/bash --uid 1000 netops

COPY --from=python-deps /install /usr/local

WORKDIR /app

# Copy backend source with direct --chown to avoid duplicating /app in a chown layer.
COPY --chown=netops:netops backend/ /app/backend/

# Copy the reviewed, read-only RackVision visual registry.
COPY --chown=netops:netops assets/catalog/ /app/assets/catalog/

# Package the reviewed product catalog and alias seeds used by AI Center.
COPY --chown=netops:netops docs/knowledge-engine/catalog/ /app/docs/knowledge-engine/catalog/

# Copy environment template
COPY --chown=netops:netops .env.example /app/.env.example

# Keep the loopback Terminal Agent installer available for Linux workstations.
COPY --chown=netops:netops scripts/terminal_agent.py /app/scripts/terminal_agent.py
COPY --chown=netops:netops scripts/install-terminal-agent.sh /app/scripts/install-terminal-agent.sh
COPY --chown=netops:netops --chmod=755 scripts/sync-frontend-dist.sh /app/scripts/sync-frontend-dist.sh

# Keep release-owned TextFSM templates outside the persistent /app/data volume.
COPY --chown=netops:netops data/textfsm_templates/ /app/release-textfsm-templates/

# Seed the shared monitoring volume and keep a defaults copy outside the volume.
COPY --chown=netops:netops monitoring/vmagent/ /app/artifacts/monitoring/runtime/vmagent/
COPY --chown=netops:netops monitoring/snmp-exporter/ /app/artifacts/monitoring/runtime/snmp_exporter/
COPY --chown=netops:netops monitoring/vmagent/ /app/monitoring-defaults/vmagent/
COPY --chown=netops:netops monitoring/snmp-exporter/ /app/monitoring-defaults/snmp_exporter/

# Keep a single immutable frontend bundle in the image; sync-frontend-dist.sh
# publishes it atomically into /app/dist at container startup.
COPY --from=frontend-build --chown=netops:netops /app/dist /app/frontend-dist

# Create runtime directories owned by netops (zero file duplication).
# Seed /app/dist with a 0-byte marker so Docker always initializes a fresh
# nexora-dist named volume with netops:netops ownership (rather than nginx's
# root-owned default /usr/share/nginx/html).
RUN mkdir -p /app/dist /app/data /app/data/telemetry-control /app/data/vm-runtime /app/data/remote_desktop_recordings /app/backup /app/data/storage /app/data/spool /app/data/logs /app/artifacts/monitoring/versions /app/artifacts/monitoring/queue /app/artifacts/monitoring/runtime/telemetry && \
    touch /app/dist/.nexora-dist && \
    chown -R netops:netops /app/dist /app/data /app/backup /app/artifacts && \
    chmod 2770 /app/data/vm-runtime

# Runtime environment
ENV NODE_ENV=production
ENV PYTHONPATH=/app/backend
ENV ENVIRONMENT=production
ENV TZ=Asia/Shanghai
# CREDENTIAL_ENCRYPTION_KEY must be set via .env or docker-compose environment
# Do NOT hardcode secrets here

EXPOSE 8003

# Health check
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.environ.get('PORT', '8003'); urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f'http://127.0.0.1:{port}/api/health/live', timeout=3)" || exit 1

USER netops

# Persistent data volumes
VOLUME ["/app/data", "/app/backup"]

CMD ["/app/scripts/sync-frontend-dist.sh"]
