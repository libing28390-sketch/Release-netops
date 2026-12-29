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

# ── Stage 2: Python Runtime ──────────────────────────────────────────
# Pin the production runtime to Python 3.11 on Debian Bookworm so upstream
# floating tags (e.g. Debian Trixie transitions) do not invalidate apt/pip cache.
FROM python:3.11-slim-bookworm
LABEL maintainer="NetOps Team"
LABEL python.version="3.11"
LABEL description="Nexora NetOps Platform"

ARG APT_MIRROR=
ARG PIP_INDEX_URL=

# System dependencies. Build images on a connected build host, then transfer
# the resulting images to isolated/offline deployment hosts when required.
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
        libssl-dev \
        libcap2-bin \
        iputils-ping \
        iproute2 \
        git \
        tzdata && \
    command -v ping && \
    ln -snf /usr/share/zoneinfo/Asia/Shanghai /etc/localtime && \
    echo "Asia/Shanghai" > /etc/timezone && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Python dependencies (install before copying code for better layer caching)
COPY backend/requirements.txt /app/backend/requirements.txt
RUN if [ -n "$PIP_INDEX_URL" ]; then \
        pip install --no-cache-dir --upgrade pip -i "$PIP_INDEX_URL" && \
        pip install --no-cache-dir -i "$PIP_INDEX_URL" -r /app/backend/requirements.txt; \
    else \
        pip install --no-cache-dir --upgrade pip && \
        pip install --no-cache-dir -r /app/backend/requirements.txt; \
    fi

# Copy backend source
COPY backend/ /app/backend/

# Copy the reviewed, read-only RackVision visual registry. GLB files are
# published through the frontend build under public/assets/3d; the backend
# needs this catalog to resolve exact/family/generic metadata consistently.
COPY assets/catalog/ /app/assets/catalog/

# Package the reviewed product catalog and alias seeds used by AI Center.
COPY docs/knowledge-engine/catalog/ /app/docs/knowledge-engine/catalog/

# Copy environment template
COPY .env.example /app/.env.example

# Keep the loopback Terminal Agent installer available for Linux workstations.
COPY scripts/terminal_agent.py /app/scripts/terminal_agent.py
COPY scripts/install-terminal-agent.sh /app/scripts/install-terminal-agent.sh
COPY scripts/sync-frontend-dist.sh /app/scripts/sync-frontend-dist.sh
RUN chmod +x /app/scripts/sync-frontend-dist.sh

# Keep release-owned TextFSM templates outside the persistent /app/data volume.
# The parser checks this directory after user templates, so every rebuilt image
# receives the latest public-repository templates without overwriting user edits.
COPY data/textfsm_templates/ /app/release-textfsm-templates/

# Seed the shared monitoring volume with a safe empty configuration.  The
# control plane replaces these files atomically when a collector configuration
# is published; vmagent and snmp-exporter read the same named volume.
COPY monitoring/vmagent/ /app/artifacts/monitoring/runtime/vmagent/
COPY monitoring/snmp-exporter/ /app/artifacts/monitoring/runtime/snmp_exporter/
# Keep a copy outside the named volume so an existing volume can be seeded or
# migrated when the container image is upgraded.
COPY monitoring/vmagent/ /app/monitoring-defaults/vmagent/
COPY monitoring/snmp-exporter/ /app/monitoring-defaults/snmp_exporter/

# Keep an immutable copy in the image, then seed the shared frontend volume.
# The runtime sync copies hashed assets before publishing index.html and keeps
# old assets available for browsers that still have a previous HTML snapshot.
COPY --from=frontend-build /app/dist /app/frontend-dist
RUN mkdir -p /app/dist && cp -a /app/frontend-dist/. /app/dist/

# Create runtime directories
RUN mkdir -p /app/data /app/data/telemetry-control /app/data/vm-runtime /app/data/remote_desktop_recordings /app/backup /app/data/storage /app/data/spool /app/data/logs /app/artifacts/monitoring/versions /app/artifacts/monitoring/queue /app/artifacts/monitoring/runtime/telemetry && \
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

# Non-root user for security
RUN useradd --create-home --shell /bin/bash --uid 1000 netops && \
    chown -R netops:netops /app
USER netops

# Persistent data volumes
VOLUME ["/app/data", "/app/backup"]

# Keep one worker by default because the lifespan-owned telemetry loops must
# run once per deployment, not once per Uvicorn worker process. Set WORKERS to
# override this deliberately for API-only scaling scenarios.
CMD ["/app/scripts/sync-frontend-dist.sh"]
