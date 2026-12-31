#!/usr/bin/env bash
set -Eeuo pipefail

# Docker deployment helper for the Nexora release repository.
# It never pushes to Git and never runs a host-wide Docker prune.

readonly DEFAULT_RELEASE_REPO="https://gitee.com/leerbon/nexora.git"
readonly RELEASE_REPO="${NETOPS_RELEASE_REPO:-}"
readonly RELEASE_BRANCH="${NETOPS_RELEASE_BRANCH:-main}"

die() {
    echo "[ERROR] $*" >&2
    exit 1
}

log() {
    echo "[NetOps] $*"
}

usage() {
    cat <<'EOF'
Usage:
  bash scripts/deploy-docker.sh install [deployment-directory]
  bash scripts/deploy-docker.sh update [deployment-directory] [--force] [--skip-db-backup|--with-db-backup]
  bash scripts/deploy-docker.sh save-images [archive-path]
  bash scripts/deploy-docker.sh load-images <archive-path>
  bash scripts/deploy-docker.sh backup-release [deployment-directory]
  bash scripts/deploy-docker.sh start-offline
  bash scripts/deploy-docker.sh prune-legacy-dashboard [deployment-directory]
  bash scripts/deploy-docker.sh redis-status [deployment-directory]
  bash scripts/deploy-docker.sh redis-logs [deployment-directory]
  bash scripts/deploy-docker.sh reset-data [deployment-directory] [--yes]

Commands:
  install    Clone/sync the release, initialize .env, build, and start.
  update     Preserve .env, Docker volumes, and nginx/ssl; report environment
             parameter changes, sync the release, and rebuild only when
             the release content changed. By default, full PostgreSQL pg_dump
             runs only when database migrations/schema/seed files changed
             (use --skip-db-backup to skip pg_dump, --with-db-backup to force
             it, and --force to rebuild unconditionally).
  save-images Save the Compose images (including monitoring services,
             Guacamole, and Redis when enabled) to a
             gzip-compressed archive and write a SHA-256 checksum alongside
             it. This command does not build images or access a registry.
  load-images Load a previously saved image archive and verify all required
             Compose image tags are available locally.
  backup-release Create a PostgreSQL custom dump, redacted Source Manifest,
             and private configuration/config-snapshot archives before release.
  start-offline Start the stack, including monitoring services, Guacamole,
                 and the Redis sidecar when enabled, using only local images, without
                 building or pulling images.
  prune-legacy-dashboard Remove only the retired `nexora-server-metrics`
                         dashboard from the running Grafana instance.
  redis-status Show the Redis sidecar status through the same Compose project.
  redis-logs   Follow the Redis sidecar logs (use Ctrl-C to stop following).
  reset-data Stop the stack and delete this Compose project's volumes, local
             build images, and generated TLS files. It does not affect other
             Docker projects. Use --yes or NETOPS_CONFIRM=YES for automation.

Environment:
  NETOPS_RELEASE_REPO    Override the release URL. Defaults to the existing
                         origin, or the Gitee release URL for a fresh install.
  NETOPS_RELEASE_BRANCH  Override the release branch (default: main).
  NETOPS_DIR              Default deployment directory (default: current dir).
  RELEASE_BACKUP_DIR      Backup destination (default: ../netops-release-backups).
  RELEASE_BACKUP_KEEP     Number of release backup directories to retain
                          (default: 5; set to 0 to disable pruning).
  COMPOSE_PROJECT_NAME    Explicit Compose project name. When unset, reuse the
                          existing nexora-db container's project label, then
                          fall back to nexora for a new installation.
  NETOPS_BUILD_PULL       Set to 1 to always pull newer base images while
                          building. By default local base images are reused and
                          the registry is only contacted for missing images.
  NETOPS_REDIS_ENABLED    Set to 0 to run db/netops/monitoring/nginx without Redis.
                          Default: 1. With the default Redis URL, install
                          generates a URL-safe REDIS_PASSWORD and updates
                          REDIS_URL.
  --mode <full|pilot>     Deployment profile (default: full; env: NEXORA_DEPLOY_MODE).
                          `pilot` uses docker-compose.pilot.yml (core DB/Redis/
                          netops/nginx only; zero monitoring, AI, or remote-desktop).
  --split-scheduler       Enable the optional `split-scheduler` profile in pilot mode
                          (netops runs RUN_SCHEDULER=0; netops-scheduler runs it).
  --no-env-merge          Skip automatic 3-way .env sync during update (report only).
  NETOPS_STARTUP_RECOVERY_TIMEOUT_SECONDS
                          Maximum wait after a transient Compose startup
                          health failure before the original error is returned
                          (default: 120).
EOF
}

# Preserve release state forwarded across `exec env NETOPS_POST_SYNC_REEXEC=1`
# when `update` reloads itself with a newly synced scripts/deploy-docker.sh.
RELEASE_CHANGED="${RELEASE_CHANGED:-0}"
RELEASE_DB_CHANGED="${RELEASE_DB_CHANGED:-0}"
RELEASE_BUILD_TARGETS="${RELEASE_BUILD_TARGETS:-}"
DB_BACKUP_MODE="${DB_BACKUP_MODE:-auto}"
ENV_MERGE_MODE="${ENV_MERGE_MODE:-auto}"
DEPLOY_MODE="${NEXORA_DEPLOY_MODE:-full}"
SPLIT_SCHEDULER="${NEXORA_SPLIT_SCHEDULER:-0}"
ENV_BACKUP_PATH="${ENV_BACKUP_PATH:-}"
RELEASE_BACKUP_PATH="${RELEASE_BACKUP_PATH:-}"
declare -A ENV_INITIALIZED_KEYS=()
declare -A ENV_REMOVED_KEYS=()
declare -A ENV_AUTO_ADDED_KEYS=()
declare -A ENV_AUTO_UPDATED_KEYS=()

require_command() {
    command -v "$1" >/dev/null 2>&1 || die "Required command not found: $1"
}

require_docker() {
    require_command docker
    docker compose version >/dev/null 2>&1 || die "Docker Compose v2 is required"
}

COMPOSE_FILES=()

is_pilot_mode() {
    [[ "${DEPLOY_MODE,,}" == "pilot" ]]
}

split_scheduler_is_enabled() {
    case "${SPLIT_SCHEDULER,,}" in
        1|true|yes|on) return 0 ;;
        *) return 1 ;;
    esac
}

validate_deploy_mode() {
    DEPLOY_MODE="${DEPLOY_MODE,,}"
    case "$DEPLOY_MODE" in
        full|pilot) ;;
        *) die "Invalid deployment mode: $DEPLOY_MODE (expected full or pilot)" ;;
    esac
}

configure_compose_files() {
    validate_deploy_mode
    if is_pilot_mode; then
        COMPOSE_FILES=(-f docker-compose.pilot.yml)
    else
        COMPOSE_FILES=(-f docker-compose.yml)
    fi
}

resolve_compose_project_name() {
    local project_name="${COMPOSE_PROJECT_NAME:-}"
    if [[ -z "$project_name" && -f .env ]]; then
        project_name="$(env_value COMPOSE_PROJECT_NAME)"
    fi

    # Releases created before the project name was pinned can have a legacy
    # Compose label (for example `nexora-redis` from the last overlay file).
    # Reuse that label so update can back up the running database before any
    # containers are recreated. Explicit shell/.env configuration still wins.
    if [[ -z "$project_name" ]]; then
        project_name="$(
            docker inspect \
                --format '{{with index .Config.Labels "com.docker.compose.project"}}{{.}}{{end}}' \
                nexora-db 2>/dev/null || true
        )"
    fi

    project_name="${project_name:-nexora}"
    [[ "$project_name" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || die "Invalid COMPOSE_PROJECT_NAME"
    printf '%s' "$project_name"
}

compose() {
    [[ ${#COMPOSE_FILES[@]} -gt 0 ]] || configure_compose_files
    local project_name profile_args=()
    local -a env_overrides=()
    project_name="$(resolve_compose_project_name)"
    if storage_backend_is_s3; then
        profile_args+=(--profile object-storage)
    fi
    if is_pilot_mode; then
        if split_scheduler_is_enabled; then
            profile_args+=(--profile split-scheduler)
            env_overrides+=(NETOPS_WEB_RUN_SCHEDULER=0)
        fi
    elif remote_desktop_is_enabled; then
        profile_args+=(--profile remote-desktop)
    fi
    env "${env_overrides[@]}" docker compose --project-name "$project_name" "${COMPOSE_FILES[@]}" "${profile_args[@]}" "$@"
}

compose_service_args() {
    if is_pilot_mode; then
        printf '%s\n' db netops nginx
        if [[ "${NETOPS_REDIS_ENABLED:-1}" != "0" ]]; then
            printf '%s\n' redis
        fi
        if split_scheduler_is_enabled; then
            printf '%s\n' netops-scheduler
        fi
        if storage_backend_is_s3; then
            printf '%s\n' seaweedfs
        fi
        return 0
    fi
    printf '%s\n' \
        db netops redis alert-notify-worker \
        postgres-exporter victoriametrics snmp-exporter node-exporter vmagent grafana nginx \
        docker-socket-proxy cadvisor
    if remote_desktop_is_enabled; then
        printf '%s\n' guacamole guacd
    fi
    if storage_backend_is_s3; then
        printf '%s\n' seaweedfs
    fi
}

verify_no_pilot_sidecars_running() {
    is_pilot_mode || return 0
    local svc
    local -a forbidden=(
        victoriametrics snmp-exporter node-exporter postgres-exporter vmagent
        docker-socket-proxy cadvisor grafana alert-notify-worker
        wan-probe-worker embedding-sidecar telemetry-vmagent
        telemetry-collector guacamole guacd
        librenms librenms-db librenms-redis librenms-dispatcher
    )
    local running_services=""
    running_services="$(compose ps --services --status running 2>/dev/null || true)"
    for svc in "${forbidden[@]}"; do
        if grep -Fxq "$svc" <<< "$running_services"; then
            die "Pilot mode forbids running sidecar service: $svc"
        fi
    done
    # Also verify no legacy monitoring/AI/RD container remains running inside the
    # same Compose project from an earlier full-stack deployment.
    local project_name all_project_services=""
    project_name="$(resolve_compose_project_name)"
    all_project_services="$(
        docker ps --filter "label=com.docker.compose.project=${project_name}" \
            --format '{{.Label "com.docker.compose.service"}}' 2>/dev/null || true
    )"
    for svc in "${forbidden[@]}"; do
        if grep -Fxq "$svc" <<< "$all_project_services"; then
            die "Pilot mode forbids running sidecar container in project ${project_name}: $svc (drain and stop non-pilot containers first)"
        fi
    done
}

stop_disabled_redis() {
    if [[ "${NETOPS_REDIS_ENABLED:-1}" == "0" ]]; then
        # Redis remains defined in the unified Compose file. Stop an existing
        # container explicitly when an operator disables it for this run.
        compose stop redis >/dev/null 2>&1 || true
    fi
}

set_env_value() {
    local key="$1" value="$2" existing_line existing_value normalized_value changed=1
    normalized_value="$(normalize_env_value "$value")"
    if grep -qE "^${key}=" .env; then
        changed=0
        while IFS= read -r existing_line; do
            existing_value="$(normalize_env_value "${existing_line#*=}")"
            if [[ "$existing_value" != "$normalized_value" ]]; then
                changed=1
                break
            fi
        done < <(grep -E "^${key}=" .env)
        local escaped_value="${value//\\/\\\\}"
        escaped_value="${escaped_value//&/\\&}"
        escaped_value="${escaped_value//|/\\|}"
        sed -i "s|^${key}=.*|${key}=${escaped_value}|" .env
    else
        printf '%s=%s\n' "$key" "$value" >> .env
    fi
    if (( changed )); then ENV_INITIALIZED_KEYS["$key"]=1; fi
}

normalize_env_value() {
    local value="$1"
    # Values are dotenv data, so normalize the formatting that Compose accepts
    # without evaluating the value as shell code. This also handles CRLF files
    # and the common outer-quote forms produced by Windows editors.
    value="${value//$'\r'/}"
    value="${value#"${value%%[![:space:]]*}"}"
    value="${value%"${value##*[![:space:]]}"}"
    case "$value" in
        \"*\") value="${value:1:${#value}-2}" ;;
        \'*\') value="${value:1:${#value}-2}" ;;
    esac
    value="${value#"${value%%[![:space:]]*}"}"
    value="${value%"${value##*[![:space:]]}"}"
    printf '%s' "$value"
}

env_value() {
    local key="$1" value
    value="$(grep -E "^${key}=" .env | tail -n 1 | cut -d= -f2- || true)"
    normalize_env_value "$value"
}

load_env_snapshot() {
    local snapshot_path="$1" destination_name="$2" line key value
    local -n destination="$destination_name"
    [[ -f "$snapshot_path" ]] || return 0
    while IFS= read -r line || [[ -n "$line" ]]; do
        [[ "$line" =~ ^[[:space:]]*([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]] || continue
        key="${BASH_REMATCH[1]}"
        value="$(normalize_env_value "${BASH_REMATCH[2]}")"
        destination["$key"]="$value"
    done < "$snapshot_path"
}

storage_backend_is_s3() {
    local backend
    backend="$(env_value STORAGE_BACKEND)"
    [[ "${backend,,}" == "s3" ]]
}

remote_desktop_is_enabled() {
    local flag="${REMOTE_DESKTOP_ENABLED:-}"
    if [[ -z "$flag" && -f .env ]]; then
        flag="$(env_value REMOTE_DESKTOP_ENABLED)"
    fi
    case "${flag,,}" in
        1|true|yes|on) return 0 ;;
        *) return 1 ;;
    esac
}

is_placeholder() {
    case "$1" in
        ""|postgres|localhost|127.0.0.1|replace-*|change-me*|__CHANGE_ME__*) return 0 ;;
        *) return 1 ;;
    esac
}

initialize_env() {
    if [[ ! -f .env ]]; then
        [[ -f .env.example ]] || die ".env.example is missing"
        cp .env.example .env
        log "Created .env from .env.example"
    fi

    # Remove the retired opt-in switch from preserved deployments. Docker
    # Compose loads all of .env into netops through env_file, so keeping this
    # stale key would continue exposing a configuration that no longer exists.
    if grep -q '^NETOPS_REMOTE_DESKTOP_ENABLED=' .env; then
        sed -i '/^NETOPS_REMOTE_DESKTOP_ENABLED=/d' .env
        ENV_REMOVED_KEYS[NETOPS_REMOTE_DESKTOP_ENABLED]=1
    fi

    require_command openssl
    local db_user db_name db_password server_name redis_password redis_url grafana_password grafana_root_url guacamole_key
    db_user="$(env_value POSTGRES_USER)"
    db_name="$(env_value POSTGRES_DB)"
    db_user="${db_user:-postgres}"
    db_name="${db_name:-netops}"

    if is_placeholder "$(env_value POSTGRES_PASSWORD)"; then
        set_env_value POSTGRES_PASSWORD "$(openssl rand -hex 16)"
    fi
    if is_placeholder "$(env_value SECRET_KEY)"; then
        set_env_value SECRET_KEY "$(openssl rand -hex 32)"
    fi
    if is_placeholder "$(env_value CREDENTIAL_ENCRYPTION_KEY)"; then
        set_env_value CREDENTIAL_ENCRYPTION_KEY "$(openssl rand -hex 32)"
    fi
    if ! is_pilot_mode; then
        if [[ -z "$(env_value POSTGRES_EXPORTER_USER)" ]]; then
            set_env_value POSTGRES_EXPORTER_USER nexora_metrics
        fi
        if is_placeholder "$(env_value POSTGRES_EXPORTER_PASSWORD)"; then
            set_env_value POSTGRES_EXPORTER_PASSWORD "$(openssl rand -hex 24)"
        fi
        if is_placeholder "$(env_value GRAFANA_ADMIN_PASSWORD)"; then
            grafana_password="$(openssl rand -hex 24)"
            set_env_value GRAFANA_ADMIN_PASSWORD "$grafana_password"
        fi
        if is_placeholder "$(env_value ALERT_NOTIFICATION_BROKER_PASSWORD)"; then
            # Keep the shared alert Redis broker password unique per deployment.
            # The prefix makes its purpose recognizable without exposing the value
            # in logs or committing a common credential to the example template.
            set_env_value ALERT_NOTIFICATION_BROKER_PASSWORD "nexora$(openssl rand -hex 24)"
        fi

        # Guacamole's JSON authentication key is independent from Nexora's
        # credential encryption key. Preserve a valid key; repair missing or
        # malformed values with a fresh 128-bit hexadecimal key.
        guacamole_key="$(env_value GUACAMOLE_JSON_SECRET_KEY)"
        if [[ ! "$guacamole_key" =~ ^[[:xdigit:]]{32}$ ]]; then
            set_env_value GUACAMOLE_JSON_SECRET_KEY "$(openssl rand -hex 16)"
        fi
    fi

    # Docker deployments use the bundled SeaweedFS service by default. Keep
    # the access and secret values in the deployment dotenv file so Compose
    # passes the exact same credentials to both netops and SeaweedFS. Existing
    # real values are preserved; only empty or clearly marked placeholders are
    # replaced during initialization.
    if storage_backend_is_s3; then
        if is_placeholder "$(env_value S3_ACCESS_KEY_ID)"; then
            set_env_value S3_ACCESS_KEY_ID "$(openssl rand -hex 24)"
        fi
        if is_placeholder "$(env_value S3_SECRET_ACCESS_KEY)"; then
            set_env_value S3_SECRET_ACCESS_KEY "$(openssl rand -hex 32)"
        fi
    fi

    db_password="$(env_value POSTGRES_PASSWORD)"
    if [[ -z "$(env_value DATABASE_URL)" || "$(env_value DATABASE_URL)" == *127.0.0.1* || "$(env_value DATABASE_URL)" == *localhost* ]]; then
        set_env_value DATABASE_URL "postgresql://${db_user}:${db_password}@db:5432/${db_name}"
    fi

    server_name="$(env_value TLS_COMMON_NAME)"
    if is_placeholder "$server_name"; then
        server_name="$(hostname -I 2>/dev/null | awk '{print $1}')"
        server_name="${server_name:-localhost}"
        set_env_value TLS_COMMON_NAME "$server_name"
    fi

    if ! is_pilot_mode; then
        # Grafana is served through the HTTPS Nginx path, not directly from its
        # internal port.  The stock %(domain)s template resolves to Grafana's
        # default localhost domain and makes browser redirects escape to the local
        # workstation. Derive the public URL when the value is absent or still a
        # localhost/template placeholder; preserve an explicitly configured domain.
        grafana_root_url="$(env_value GRAFANA_ROOT_URL)"
        case "$grafana_root_url" in
            ""|*'%(protocol)s'*|*'%(domain)s'*|*replace-with-your-server-host*|*replace-with-your-domain*|*change-me*|http://localhost*|https://localhost*|http://127.0.0.1*|https://127.0.0.1*)
                set_env_value GRAFANA_ROOT_URL "https://${server_name}/grafana/"
                ;;
        esac
    fi

    # The optional Redis sidecar is part of the standard Compose deployment.
    # Generate a URL-safe password only for the untouched local service URL;
    # an explicitly configured LAN/external Redis endpoint is preserved.
    if [[ "${NETOPS_REDIS_ENABLED:-1}" != "0" ]]; then
        redis_password="$(env_value REDIS_PASSWORD)"
        redis_url="$(env_value REDIS_URL)"
        if [[ "$redis_url" == "redis://redis:6379/0" || "$redis_url" == "redis://nexora@redis:6379/0" ]]; then
            if [[ -z "$redis_password" ]]; then
                redis_password="$(openssl rand -hex 24)"
                set_env_value REDIS_PASSWORD "$redis_password"
            fi
            set_env_value REDIS_URL "redis://nexora:${redis_password}@redis:6379/0"
        fi
    fi
    chmod 600 .env
}

set_release_remote() {
    local current
    if git remote get-url origin >/dev/null 2>&1; then
        current="$(git remote get-url origin)"
        if [[ -n "$RELEASE_REPO" && "$current" != "$RELEASE_REPO" ]]; then
            log "Updating origin to the configured release repository"
            git remote set-url origin "$RELEASE_REPO"
        fi
    else
        git remote add origin "${RELEASE_REPO:-$DEFAULT_RELEASE_REPO}"
    fi
}

sync_release() {
    set_release_remote
    local current_commit remote_commit current_tree remote_tree
    current_commit="$(git rev-parse HEAD)"
    git fetch --prune origin "$RELEASE_BRANCH"
    remote_commit="$(git rev-parse "origin/${RELEASE_BRANCH}")"
    current_tree="$(git rev-parse "${current_commit}^{tree}")"
    remote_tree="$(git rev-parse "${remote_commit}^{tree}")"

    if [[ "$current_tree" == "$remote_tree" ]]; then
        RELEASE_CHANGED=0
        if [[ "$current_commit" != "$remote_commit" ]]; then
            log "Release commit changed but source content is unchanged"
            log "  ${current_commit:0:7} -> ${remote_commit:0:7}"
            git reset --hard "$remote_commit" >/dev/null
        else
            log "Release is already up to date at ${remote_commit:0:7}"
        fi
        return 0
    fi

    RELEASE_CHANGED=1
    log "Release source changed: ${current_commit:0:7} -> ${remote_commit:0:7}"
    git --no-pager diff --stat "$current_commit" "$remote_commit" || true
    git --no-pager diff --name-status "$current_commit" "$remote_commit" | sed -n '1,80p' || true
    git reset --hard "$remote_commit"
}

prepare_source() {
    local deployment_dir="$1"
    if [[ ! -d "$deployment_dir/.git" ]]; then
        if [[ -e "$deployment_dir" ]] && find "$deployment_dir" -mindepth 1 -maxdepth 1 -print -quit | grep -q .; then
            die "$deployment_dir exists and is not an empty Git deployment directory"
        fi
        mkdir -p "$(dirname "$deployment_dir")"
        log "Cloning the release repository into $deployment_dir"
        git clone --branch "$RELEASE_BRANCH" "${RELEASE_REPO:-$DEFAULT_RELEASE_REPO}" "$deployment_dir"
    fi
    cd "$deployment_dir"
    if is_pilot_mode; then
        [[ -f docker-compose.pilot.yml ]] || die "docker-compose.pilot.yml is missing in $deployment_dir"
    else
        [[ -f docker-compose.yml ]] || die "docker-compose.yml is missing in $deployment_dir"
    fi
    sync_release
}

backup_env() {
    ENV_BACKUP_PATH=""
    if [[ -f .env ]]; then
        local backup=".env.backup.$(date +%Y%m%d%H%M%S)"
        cp -a .env "$backup"
        ENV_BACKUP_PATH="$backup"
        log "Saved environment backup to $backup"
    fi
}

inspect_pending_release_changes() {
    set_release_remote
    local current_commit remote_commit current_tree remote_tree changed_files
    current_commit="$(git rev-parse HEAD)"
    git fetch --prune origin "$RELEASE_BRANCH"
    remote_commit="$(git rev-parse "origin/${RELEASE_BRANCH}")"
    current_tree="$(git rev-parse "${current_commit}^{tree}")"
    remote_tree="$(git rev-parse "${remote_commit}^{tree}")"
    RELEASE_CHANGED=0
    RELEASE_DB_CHANGED=0
    RELEASE_SCRIPT_CHANGED=0
    RELEASE_BUILD_TARGETS=""
    if [[ "$current_tree" != "$remote_tree" ]]; then
        RELEASE_CHANGED=1
        changed_files="$(git diff --name-only "$current_commit" "$remote_commit" 2>/dev/null || true)"
        if grep -qE '^(backend/database/migrations/|backend/database/baseline_schema\.sql|backend/database/seed\.py)' <<< "$changed_files"; then
            RELEASE_DB_CHANGED=1
        fi
        if grep -qx 'scripts/deploy-docker.sh' <<< "$changed_files"; then
            RELEASE_SCRIPT_CHANGED=1
        fi
        local -a targets=()
        if grep -qE '^docker/postgres/' <<< "$changed_files" || ! docker image inspect nexora-postgres:latest >/dev/null 2>&1; then
            targets+=(db)
        fi
        if grep -qE '^(Dockerfile|package\.json|package-lock\.json|index\.html|vite\.config\.ts|tsconfig\.json|src/|public/|backend/|assets/catalog/|docs/knowledge-engine/catalog/|data/textfsm_templates/|monitoring/vmagent/|monitoring/snmp-exporter/|scripts/build-frontend\.mjs|scripts/sync-frontend-dist\.sh|scripts/terminal_agent\.py|scripts/install-terminal-agent\.sh|\.env\.example)' <<< "$changed_files" \
            || ! docker image inspect nexora-netops:latest >/dev/null 2>&1; then
            targets+=(netops)
        fi
        if grep -qE '^nginx/' <<< "$changed_files" || ! docker image inspect nexora-nginx:latest >/dev/null 2>&1; then
            targets+=(nginx)
        fi
        RELEASE_BUILD_TARGETS="${targets[*]}"
    fi
}

prune_old_release_backups() {
    local backup_root="$1"
    local keep="${RELEASE_BACKUP_KEEP:-5}"
    if ! [[ "$keep" =~ ^[0-9]+$ ]] || (( keep <= 0 )); then
        return 0
    fi
    local -a dirs=()
    mapfile -t dirs < <(find "$backup_root" -maxdepth 1 -mindepth 1 -type d -name 'release-*' 2>/dev/null | sort -r)
    if (( ${#dirs[@]} > keep )); then
        local idx
        for (( idx = keep; idx < ${#dirs[@]}; idx++ )); do
            rm -rf "${dirs[$idx]}"
            log "Pruned old release backup: ${dirs[$idx]}"
        done
    fi
}

backup_release_state() {
    local config_only=0
    [[ "${1:-}" == "--config-only" ]] && config_only=1
    local backup_root="${RELEASE_BACKUP_DIR:-../netops-release-backups}"
    local stamp="$(date +%Y%m%d-%H%M%S)"
    local backup_dir="${backup_root%/}/release-${stamp}"
    local dump_path="${backup_dir}/database.dump"
    local dump_partial="${dump_path}.partial"
    local manifest_path="${backup_dir}/source-manifest.json"
    local manifest_partial="${manifest_path}.partial"
    local config_path="${backup_dir}/deployment-config.tar.gz"
    local config_partial="${config_path}.partial"
    local snapshot_path="${backup_dir}/config-snapshots.tar.gz"
    local snapshot_partial="${snapshot_path}.partial"

    RELEASE_BACKUP_PATH="$backup_dir"

    [[ -f .env ]] || die "Cannot create release backup: .env is missing"
    mkdir -p "$backup_dir"
    chmod 700 "$backup_dir"

    if (( ! config_only )); then
        # Read only the database identifiers needed by pg_dump.  Do not source the
        # whole dotenv file: cron expressions and other values may contain spaces
        # or shell metacharacters and must remain data, not executable shell code.
        local postgres_user postgres_db
        postgres_user="$(env_value POSTGRES_USER)"
        postgres_db="$(env_value POSTGRES_DB)"

        # The database service supplies its own local credentials; the password is
        # never interpolated into the command line or written to a log.
        if compose exec -T db pg_dump \
            --format=custom --no-owner \
            --username="${postgres_user:-postgres}" \
            --dbname="${postgres_db:-netops}" > "$dump_partial"; then
            [[ -s "$dump_partial" ]] || die "Release backup failed: empty PostgreSQL dump"
            mv -f "$dump_partial" "$dump_path"
        else
            rm -f "$dump_partial"
            die "Release backup failed: PostgreSQL pg_dump did not complete"
        fi

        # Export the manifest through the running application so it uses the same
        # PostgreSQL connection and metadata authority as production.
        if compose exec -T netops sh -c \
            'set -eu; rm -f /tmp/nexora-source-manifest.json; PYTHONPATH=/app/backend python -m database.backup manifest --output /tmp/nexora-source-manifest.json >/dev/null; cat /tmp/nexora-source-manifest.json' \
            > "$manifest_partial"; then
            [[ -s "$manifest_partial" ]] || die "Release backup failed: empty Source Manifest"
            mv -f "$manifest_partial" "$manifest_path"
        else
            rm -f "$manifest_partial"
            die "Release backup failed: Source Manifest export did not complete"
        fi
    fi

    # Keep runtime configuration private. This archive may contain the
    # encrypted .env and TLS material and is therefore never committed.
    local config_entries=(.env)
    [[ -f .env.example ]] && config_entries+=(.env.example)
    [[ -d nginx/ssl ]] && config_entries+=(nginx/ssl)
    if tar -czf "$config_partial" -C . "${config_entries[@]}"; then
        [[ -s "$config_partial" ]] || die "Release backup failed: empty deployment configuration archive"
        chmod 600 "$config_partial"
        mv -f "$config_partial" "$config_path"
    else
        rm -f "$config_partial"
        die "Release backup failed: deployment configuration archive did not complete"
    fi

    if (( ! config_only )); then
        # The Docker backup volume contains device configuration snapshots. Keep a
        # separate private archive so a database restore is never mistaken for a
        # device-config restore.
        if compose exec -T netops tar -czf - -C /app/backup . > "$snapshot_partial"; then
            [[ -s "$snapshot_partial" ]] || die "Release backup failed: empty configuration snapshot archive"
            chmod 600 "$snapshot_partial"
            mv -f "$snapshot_partial" "$snapshot_path"
        else
            rm -f "$snapshot_partial"
            die "Release backup failed: configuration snapshot archive did not complete"
        fi

        chmod 600 "$dump_path" "$manifest_path"
        log "Release backup complete: $backup_dir"
        log "  PostgreSQL dump, Source Manifest, deployment config, and config snapshots are present"
    else
        log "Lightweight config-only backup complete: $backup_dir (skipped PostgreSQL pg_dump; pass --with-db-backup to force)"
    fi

    prune_old_release_backups "$backup_root"
}

is_protected_env_key() {
    local key="$1"
    case "$key" in
        *_PASSWORD|*_PASS|*_SECRET|*_SECRET_*|*_KEY|*_KEY_*|*_TOKEN|*_TOKEN_*|*_URL|TLS_COMMON_NAME|POSTGRES_USER|POSTGRES_DB|POSTGRES_EXPORTER_USER|STORAGE_BACKEND|ENVIRONMENT|TZ|NEXORA_LICENSE_*)
            return 0
            ;;
        *)
            return 1
            ;;
    esac
}

sync_env_from_template() {
    # Safe 3-way merge of .env.example updates into an existing .env without
    # ever overwriting secrets or operator-customized values:
    #   1) Append keys present in the updated template but missing from .env.
    #   2) Update non-protected keys ONLY when current .env still equals the
    #      pre-update template default (proving the operator never edited them).
    [[ "${ENV_MERGE_MODE:-auto}" == "auto" ]] || return 0
    [[ -f .env && -f .env.example ]] || return 0

    local old_template_path=""
    local old_template_available=0
    local -A previous_template_values=() next_template_values=() current_env_values=()
    local -a ordered_new_keys=() pending_append_keys=()
    local line key raw_val

    if [[ -n "${RELEASE_BACKUP_PATH:-}" && -f "${RELEASE_BACKUP_PATH}/deployment-config.tar.gz" ]]; then
        if tar -tzf "${RELEASE_BACKUP_PATH}/deployment-config.tar.gz" 2>/dev/null | grep -Fx '.env.example' >/dev/null; then
            old_template_path="${RELEASE_BACKUP_PATH}/env-template-merge.tmp"
            tar -xOzf "${RELEASE_BACKUP_PATH}/deployment-config.tar.gz" .env.example > "$old_template_path"
            load_env_snapshot "$old_template_path" previous_template_values
            old_template_available=1
            rm -f "$old_template_path"
        fi
    fi

    load_env_snapshot .env current_env_values
    while IFS= read -r line || [[ -n "$line" ]]; do
        [[ "$line" =~ ^[[:space:]]*([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]] || continue
        key="${BASH_REMATCH[1]}"
        raw_val="${BASH_REMATCH[2]//$'\r'/}"
        if [[ ! ${next_template_values[$key]+present} ]]; then
            ordered_new_keys+=("$key")
        fi
        next_template_values["$key"]="$raw_val"
    done < .env.example

    for key in "${ordered_new_keys[@]}"; do
        if [[ ! ${current_env_values[$key]+present} ]]; then
            pending_append_keys+=("$key")
        elif (( old_template_available )) \
            && ! is_protected_env_key "$key" \
            && [[ ${previous_template_values[$key]+present} ]]; then
            local norm_next
            norm_next="$(normalize_env_value "${next_template_values[$key]}")"
            if [[ "${previous_template_values[$key]}" != "$norm_next" \
                && "${current_env_values[$key]}" == "${previous_template_values[$key]}" ]]; then
                set_env_value "$key" "${next_template_values[$key]}"
                ENV_AUTO_UPDATED_KEYS["$key"]=1
            fi
        fi
    done

    if (( ${#pending_append_keys[@]} > 0 )); then
        printf '\n# --- Added by deploy-docker.sh update (%s) ---\n' "$(date '+%Y-%m-%d')" >> .env
        for key in "${pending_append_keys[@]}"; do
            printf '%s=%s\n' "$key" "${next_template_values[$key]}" >> .env
            ENV_AUTO_ADDED_KEYS["$key"]=1
        done
    fi
    chmod 600 .env
}

report_env_parameter_changes() {
    local report_path="${RELEASE_BACKUP_PATH}/env-change-report.txt"
    local old_template_path="${RELEASE_BACKUP_PATH}/env-template-before-update.tmp"
    local old_template_available=0 new_template_available=0 comparison_unavailable=0
    local previous_env_path="${ENV_BACKUP_PATH:-}"
    local key
    local -A previous_template_values=() next_template_values=() previous_env_values=()
    local -a added_keys=() changed_default_keys=() removed_keys=() initialized_keys=() auto_removed_keys=() auto_added_keys=() auto_updated_keys=()

    if [[ -z "$RELEASE_BACKUP_PATH" || ! -f "${RELEASE_BACKUP_PATH}/deployment-config.tar.gz" ]]; then
        die "Cannot compare environment parameters: release configuration backup is missing"
    fi

    if tar -tzf "${RELEASE_BACKUP_PATH}/deployment-config.tar.gz" 2>/dev/null | grep -Fx '.env.example' >/dev/null; then
        tar -xOzf "${RELEASE_BACKUP_PATH}/deployment-config.tar.gz" .env.example > "$old_template_path"
        old_template_available=1
        load_env_snapshot "$old_template_path" previous_template_values
    fi
    if [[ -f .env.example ]]; then
        new_template_available=1
        load_env_snapshot .env.example next_template_values
    fi
    if (( ! old_template_available || ! new_template_available )); then comparison_unavailable=1; fi
    if [[ -n "$previous_env_path" && -f "$previous_env_path" ]]; then
        load_env_snapshot "$previous_env_path" previous_env_values
    fi

    if (( old_template_available && new_template_available )); then
        for key in "${!next_template_values[@]}"; do
            if [[ ! ${previous_template_values[$key]+present} ]]; then
                added_keys+=("$key")
            elif [[ "${previous_template_values[$key]}" != "${next_template_values[$key]}" ]]; then
                changed_default_keys+=("$key")
            fi
        done
        for key in "${!previous_template_values[@]}"; do
            if [[ ! ${next_template_values[$key]+present} ]]; then
                removed_keys+=("$key")
            fi
        done
    fi

    for key in "${!ENV_INITIALIZED_KEYS[@]}"; do initialized_keys+=("$key"); done
    for key in "${!ENV_REMOVED_KEYS[@]}"; do auto_removed_keys+=("$key"); done
    for key in "${!ENV_AUTO_ADDED_KEYS[@]}"; do auto_added_keys+=("$key"); done
    for key in "${!ENV_AUTO_UPDATED_KEYS[@]}"; do auto_updated_keys+=("$key"); done
    : > "$report_path"
    {
        printf 'Environment parameter change report\n'
        printf 'Generated: %s\n' "$(date '+%Y-%m-%d %H:%M:%S %z')"
        printf 'This report contains parameter names and change types only; it never contains parameter values or secrets.\n\n'

        if (( ! old_template_available )); then
            printf 'Previous .env.example was not available in the pre-update backup.\n'
        elif (( ! new_template_available )); then
            printf 'The updated release does not contain .env.example; template comparison was skipped.\n'
        elif (( ${#added_keys[@]} + ${#changed_default_keys[@]} + ${#removed_keys[@]} == 0 )); then
            printf 'No parameter changes were found between the previous and updated .env.example.\n'
        else
            printf 'Template parameter changes:\n'
            if (( ${#added_keys[@]} > 0 )); then
                printf 'Added in the updated template:\n'
                while IFS= read -r key; do
                    if [[ ${ENV_AUTO_ADDED_KEYS[$key]+present} ]]; then
                        printf '  + %s (automatically appended to .env with template default)\n' "$key"
                    elif [[ -n "$previous_env_path" && -f "$previous_env_path" && ${previous_env_values[$key]+present} ]]; then
                        printf '  + %s (already present in the saved .env)\n' "$key"
                    elif [[ -n "$previous_env_path" && -f "$previous_env_path" ]]; then
                        printf '  + %s (not present in the saved .env; review whether it is required)\n' "$key"
                    else
                        printf '  + %s (no pre-update .env snapshot was available)\n' "$key"
                    fi
                done < <(printf '%s\n' "${added_keys[@]}" | LC_ALL=C sort)
            fi
            if (( ${#changed_default_keys[@]} > 0 )); then
                printf 'Template defaults changed (untouched defaults auto-synced; customized values preserved):\n'
                while IFS= read -r key; do
                    if [[ ${ENV_AUTO_UPDATED_KEYS[$key]+present} ]]; then
                        printf '  ~ %s (untouched default auto-updated in .env)\n' "$key"
                    else
                        printf '  ~ %s (existing .env value preserved)\n' "$key"
                    fi
                done < <(printf '%s\n' "${changed_default_keys[@]}" | LC_ALL=C sort)
            fi
            if (( ${#removed_keys[@]} > 0 )); then
                printf 'Removed from the updated template; existing .env values were not deleted:\n'
                while IFS= read -r key; do printf '  - %s\n' "$key"; done < <(printf '%s\n' "${removed_keys[@]}" | LC_ALL=C sort)
            fi
        fi

        if (( ${#initialized_keys[@]} > 0 )); then
            printf '\nParameters generated or adjusted by update initialization:\n'
            while IFS= read -r key; do printf '  * %s\n' "$key"; done < <(printf '%s\n' "${initialized_keys[@]}" | LC_ALL=C sort)
        fi
        if (( ${#auto_removed_keys[@]} > 0 )); then
            printf '\nRetired parameters removed by update initialization:\n'
            while IFS= read -r key; do printf '  * %s\n' "$key"; done < <(printf '%s\n' "${auto_removed_keys[@]}" | LC_ALL=C sort)
        fi
    } > "$report_path"
    chmod 600 "$report_path"
    rm -f "$old_template_path"

    local template_change_count=$(( ${#added_keys[@]} + ${#changed_default_keys[@]} + ${#removed_keys[@]} ))
    local initialized_change_count=$(( ${#initialized_keys[@]} + ${#auto_removed_keys[@]} ))
    if (( template_change_count + initialized_change_count > 0 )); then
        printf '\n'
        printf '========== ENVIRONMENT PARAMETERS NEED REVIEW ==========\n'
        log "Detected ${#added_keys[@]} added, ${#changed_default_keys[@]} changed-default, and ${#removed_keys[@]} removed template parameter(s)."
        log "Update initialization changed ${initialized_change_count} parameter(s); affected names are listed in the report."
        log "Review the parameter names and change types: $report_path"
        log "No parameter values or secrets are printed in this summary."
        printf '=========================================================\n\n'
    elif (( comparison_unavailable )); then
        printf '\n'
        printf '========== ENVIRONMENT PARAMETERS NOT COMPARED ==========\n'
        log "The previous or updated .env.example was unavailable; review the report: $report_path"
        log "No parameter values or secrets are printed in this summary."
        printf '=========================================================\n\n'
    else
        log "Environment parameters unchanged; report: $report_path"
    fi
}

validate_compose() {
    configure_compose_files
    compose config --quiet || die "Docker Compose configuration is invalid"
}

wait_for_netops_health() {
    local timeout_seconds="${NETOPS_STARTUP_RECOVERY_TIMEOUT_SECONDS:-120}"
    local deadline health="" last_health="" netops_id=""
    [[ "$timeout_seconds" =~ ^[0-9]+$ ]] || timeout_seconds=120
    deadline=$((SECONDS + timeout_seconds))

    while (( SECONDS <= deadline )); do
        netops_id="$(compose ps -aq netops 2>/dev/null || true)"
        if [[ -n "$netops_id" ]]; then
            health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$netops_id" 2>/dev/null || true)"
        else
            health="missing"
        fi
        health="${health:-unknown}"
        if [[ "$health" != "$last_health" ]]; then
            log "Startup recovery: netops health=$health"
            last_health="$health"
        fi
        [[ "$health" == "healthy" ]] && return 0
        sleep 2
    done

    log "Startup recovery timed out after ${timeout_seconds}s; current netops health=${last_health:-unknown}"
    dump_netops_failure_logs
    return 1
}

dump_netops_failure_logs() {
    local netops_id=""
    netops_id="$(compose ps -aq netops 2>/dev/null || true)"
    [[ -n "$netops_id" ]] || return 0
    log "=== Last 40 lines of nexora-netops logs ==="
    docker logs --tail 40 "$netops_id" 2>&1 || true
    log "=== End of nexora-netops logs ==="
}

prune_dangling_nexora_images() {
    docker image prune -f --filter "label=maintainer=NetOps Team" >/dev/null 2>&1 || true
}

install_vm_storage_env_sync() {
    local deployment_dir="${DEPLOYMENT_DIR:-$PWD}"
    local installer="$deployment_dir/scripts/monitoring/install_vm_storage_env_sync.sh"
    [[ -f "$deployment_dir/.env" && -f "$installer" ]] || return 0
    if [[ ! -d /run/systemd/system ]]; then
        log "Host .env threshold sync is available on Linux/systemd only; skipping this host"
        return 0
    fi

    if (( EUID == 0 )); then
        if ! bash "$installer" "$deployment_dir"; then
            log "WARNING: host .env threshold sync could not be installed; the storage setting will remain unavailable in the UI"
        fi
    elif command -v sudo >/dev/null 2>&1 && sudo -n true >/dev/null 2>&1; then
        if ! sudo -n bash "$installer" "$deployment_dir"; then
            log "WARNING: host .env threshold sync could not be installed; the storage setting will remain unavailable in the UI"
        fi
    else
        log "WARNING: host .env threshold sync requires root; run the installer with sudo before changing the storage setting"
    fi
}

cleanup_stale_renamed_containers() {
    local cid name state removed=0
    while read -r cid name state; do
        [[ -n "$cid" && -n "$name" ]] || continue
        [[ "$name" =~ ^[0-9a-f]{12}_nexora- ]] || continue
        if [[ "$state" != "running" ]]; then
            log "Removing stale Compose-renamed container ${name} (${cid}, state=${state}); volumes are preserved"
            docker rm -f "$cid" >/dev/null 2>&1 || true
            removed=1
        fi
    done < <(docker ps -a --format '{{.ID}} {{.Names}} {{.State}}' 2>/dev/null || true)
    return $(( removed == 0 ))
}

warn_running_renamed_containers() {
    local cid name state found=0
    while read -r cid name state; do
        [[ -n "$cid" && -n "$name" ]] || continue
        [[ "$name" =~ ^[0-9a-f]{12}_nexora- && "$state" == "running" ]] || continue
        log "WARNING: Compose-renamed container ${name} (${cid}) is still running; stop and remove it without -v before retrying: docker stop ${name} && docker rm ${name}"
        found=1
    done < <(docker ps -a --format '{{.ID}} {{.Names}} {{.State}}' 2>/dev/null || true)
    return $(( found == 0 ))
}

start_compose_services() {
    local start_mode="${1:-build}" startup_status=0 retry_status=0 stale_container_err=0 compose_log=""
    shift || true
    local service_args=("$@") initial_args=()
    if [[ "$start_mode" == "build" ]]; then
        # Images were already built by build_and_start; avoid re-evaluating build
        # contexts (for example netops and alert-notify-worker) during `up -d`.
        if [[ "${FORCE_UPDATE:-}" == "--force" ]]; then
            initial_args=(--no-build --force-recreate --remove-orphans)
        else
            initial_args=(--no-build --remove-orphans)
        fi
    else
        initial_args=(--no-build --pull never --remove-orphans)
    fi

    cleanup_stale_renamed_containers || true

    # Piping directly through tee disables isatty() detection and makes Docker
    # Compose emit append-only Downloading lines on every tick. On interactive
    # terminals, preserve a real PTY via `script` when available (or run Compose
    # directly and inspect renamed containers on failure).
    compose_log="$(mktemp "${TMPDIR:-/tmp}/nexora-compose-up.XXXXXX" 2>/dev/null || true)"
    if [[ -t 1 && -t 2 ]]; then
        if [[ -n "$compose_log" ]] && command -v script >/dev/null 2>&1 \
            && script --help 2>&1 | grep -q -- '--command' \
            && script --help 2>&1 | grep -q -- '--return'; then
            local -a compose_argv=()
            local -a compose_env_overrides=()
            local project_name="" quoted_cmd=""
            project_name="$(resolve_compose_project_name)"
            [[ ${#COMPOSE_FILES[@]} -gt 0 ]] || configure_compose_files
            compose_argv=(docker compose --project-name "$project_name" "${COMPOSE_FILES[@]}")
            if storage_backend_is_s3; then
                compose_argv+=(--profile object-storage)
            fi
            if is_pilot_mode; then
                if split_scheduler_is_enabled; then
                    compose_argv+=(--profile split-scheduler)
                    compose_env_overrides+=(NETOPS_WEB_RUN_SCHEDULER=0)
                fi
            elif remote_desktop_is_enabled; then
                compose_argv+=(--profile remote-desktop)
            fi
            compose_argv+=(up -d "${initial_args[@]}" "${service_args[@]}")
            if (( ${#compose_env_overrides[@]} > 0 )); then
                compose_argv=(env "${compose_env_overrides[@]}" "${compose_argv[@]}")
            fi
            printf -v quoted_cmd '%q ' "${compose_argv[@]}"
            SHELL="$(command -v bash)" script -q -e -c "$quoted_cmd" "$compose_log" || startup_status=$?
        else
            compose up -d "${initial_args[@]}" "${service_args[@]}" || startup_status=$?
            if (( startup_status != 0 )) && docker ps -a --format '{{.Names}}' 2>/dev/null | grep -Eq '^[0-9a-f]{12}_nexora-'; then
                stale_container_err=1
            fi
        fi
    elif [[ -n "$compose_log" ]]; then
        compose up -d "${initial_args[@]}" "${service_args[@]}" 2>&1 | tee "$compose_log" || startup_status=$?
    else
        compose up -d "${initial_args[@]}" "${service_args[@]}" || startup_status=$?
    fi
    if [[ -n "$compose_log" ]]; then
        if (( startup_status != 0 )) && grep -Eq 'No such container|is already in use by container' "$compose_log"; then
            stale_container_err=1
        fi
        rm -f "$compose_log"
    fi

    if (( startup_status == 0 )); then
        is_pilot_mode || install_vm_storage_env_sync
        return 0
    fi

    if (( stale_container_err == 1 )); then
        log "Detected Docker Compose recreate race or stale renamed container error; cleaning up stopped <id>_nexora-* containers and retrying without --force-recreate (volumes preserved)"
        cleanup_stale_renamed_containers || true
        retry_status=0
        compose up -d --no-build --pull never --remove-orphans "${service_args[@]}" || retry_status=$?
        if (( retry_status == 0 )); then
            is_pilot_mode || install_vm_storage_env_sync
            return 0
        fi
        warn_running_renamed_containers || true
        log "Compose recreate retry failed with exit status ${retry_status}; initial startup exit status was ${startup_status}"
        return "$retry_status"
    fi

    log "Initial Compose startup failed with exit status ${startup_status}; preserving the error while waiting for netops health"
    if ! wait_for_netops_health; then
        log "Compose startup recovery did not reach a healthy netops container; returning initial exit status ${startup_status}"
        return "$startup_status"
    fi

    log "netops is healthy; retrying Compose startup without rebuilding or pulling images"
    retry_status=0
    compose up -d --no-build --pull never --remove-orphans "${service_args[@]}" || retry_status=$?
    if (( retry_status != 0 )); then
        log "Compose startup recovery failed with exit status ${retry_status}; initial startup exit status was ${startup_status}"
        return "$retry_status"
    fi
    is_pilot_mode || install_vm_storage_env_sync
    return 0
}

build_and_start() {
    validate_compose
    verify_no_pilot_sidecars_running
    local -a build_args=()
    if [[ "${FORCE_UPDATE:-}" == "--force" || "${COMMAND:-}" == "install" ]]; then
        build_args=(db netops nginx)
    elif [[ -n "${RELEASE_BUILD_TARGETS:-}" ]]; then
        read -r -a build_args <<< "$RELEASE_BUILD_TARGETS"
    fi
    local service_args=()
    mapfile -t service_args < <(compose_service_args)
    if (( ${#build_args[@]} > 0 )); then
        log "Building changed Docker image(s): ${build_args[*]}"
        # Local images win: without --pull, BuildKit uses locally available FROM
        # images and only contacts the registry when one is missing. Hosts with
        # reliable registry access can set NETOPS_BUILD_PULL=1 to force refreshing
        # base images.
        [[ "${NETOPS_BUILD_PULL:-0}" == "1" ]] && build_args=(--pull "${build_args[@]}")
        # Build the database image first so pgvector and pg_trgm are present before
        # the application container starts its migrations.
        compose build "${build_args[@]}"
    else
        log "No Docker image inputs changed; skipping image build"
    fi
    start_compose_services build "${service_args[@]}"
    if is_pilot_mode; then
        stop_disabled_redis
        verify_no_pilot_sidecars_running
    else
        ensure_postgres_monitoring_objects
        start_deferred_vmagent
        stop_disabled_redis
        if ! prune_legacy_grafana_dashboard; then
            log "Warning: legacy Grafana dashboard cleanup did not complete; retry with 'bash scripts/deploy-docker.sh prune-legacy-dashboard'"
        fi
    fi
    prune_dangling_nexora_images
    compose ps "${service_args[@]}"
}

start_deferred_vmagent() {
    # Compose normally starts vmagent after the bootstrap exporter becomes
    # healthy. Keep this bounded fallback for Compose versions or persisted
    # runtime migrations that leave the dependent container in `Created`; it
    # is safe with both an empty target file and a published artifact.
    local exporter_id="" health="" attempt
    exporter_id="$(compose ps -q snmp-exporter 2>/dev/null || true)"
    [[ -n "$exporter_id" ]] || return 0
    for attempt in {1..15}; do
        health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$exporter_id" 2>/dev/null || true)"
        if [[ "$health" == "healthy" ]]; then
            compose up -d vmagent
            return 0
        fi
        sleep 2
    done
    log "SNMP exporter is not healthy after the bounded startup wait; vmagent remains deferred until the exporter recovers"
}

ensure_postgres_monitoring_objects() {
    local db_user db_name
    db_user="$(env_value POSTGRES_USER)"
    db_name="$(env_value POSTGRES_DB)"
    db_user="${db_user:-postgres}"
    db_name="${db_name:-netops}"
    # psql's \gexec prints each generated statement as a result row. Keep
    # successful setup output out of deployment logs because it contains the
    # exporter password; errors still reach stderr and preserve the exit code.
    compose exec -T db psql --username "$db_user" --dbname "$db_name" --set=ON_ERROR_STOP=1 <<'SQL' >/dev/null
\getenv exporter_user POSTGRES_EXPORTER_USER
\getenv exporter_password POSTGRES_EXPORTER_PASSWORD

SET client_min_messages = warning;

CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'exporter_user', :'exporter_password')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'exporter_user');
\gexec

SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', :'exporter_user', :'exporter_password');
\gexec

SELECT format('GRANT pg_monitor TO %I', :'exporter_user');
\gexec
SQL
}

prune_legacy_grafana_dashboard() {
    local allow_prompt="${1:-0}" grafana_id="" health="" attempt response status body
    local auth_mode="container" api_user="" api_password="" input_user=""
    grafana_id="$(compose ps -q grafana 2>/dev/null || true)"
    if [[ -z "$grafana_id" ]]; then
        log "Grafana container is not present in this Compose project"
        return 1
    fi

    for attempt in {1..30}; do
        health="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$grafana_id" 2>/dev/null || true)"
        [[ "$health" == "healthy" ]] && break
        sleep 2
    done
    if [[ "$health" != "healthy" ]]; then
        log "Grafana did not become healthy; skipped legacy dashboard cleanup"
        return 1
    fi

    response="$(compose exec -T grafana sh -c '
        set -eu
        : "${GF_SECURITY_ADMIN_PASSWORD:?Grafana admin password is missing in the container}"
        auth_header="$(printf "%s:%s" "${GF_SECURITY_ADMIN_USER:-admin}" "$GF_SECURITY_ADMIN_PASSWORD" | base64 | tr -d "\\r\\n")"
        printf "header = \"Authorization: Basic %s\"\\n" "$auth_header" | \
          curl -sS -w "\\n%{http_code}" --config - "http://127.0.0.1:3000/api/dashboards/uid/nexora-server-metrics"
    ' 2>/dev/null)" || {
        log "Could not query Grafana for legacy dashboard UID nexora-server-metrics"
        return 1
    }
    status="${response##*$'\n'}"
    body="${response%$'\n'*}"
    if [[ ("$status" == "401" || "$status" == "403") && "$allow_prompt" == "1" && -t 0 ]]; then
        api_user="$(compose exec -T grafana sh -c 'printf "%s" "${GF_SECURITY_ADMIN_USER:-admin}"' 2>/dev/null || printf admin)"
        read -r -p "Grafana admin username [$api_user]: " input_user
        [[ -z "$input_user" ]] || api_user="$input_user"
        read -r -s -p "Grafana admin password (input hidden): " api_password
        printf '\n' >&2
        response="$(printf '%s\n%s\n' "$api_user" "$api_password" | compose exec -T grafana sh -c '
            set -eu
            IFS= read -r api_user
            IFS= read -r api_password
            auth_header="$(printf "%s:%s" "$api_user" "$api_password" | base64 | tr -d "\\r\\n")"
            printf "header = \"Authorization: Basic %s\"\\n" "$auth_header" | \
              curl -sS -w "\\n%{http_code}" --config - "http://127.0.0.1:3000/api/dashboards/uid/nexora-server-metrics"
        ' 2>/dev/null)" || {
            unset api_password
            log "Could not query Grafana with the supplied admin credentials"
            return 1
        }
        auth_mode="prompted"
        status="${response##*$'\n'}"
        body="${response%$'\n'*}"
    fi
    case "$status" in
        404)
            log "Legacy Grafana dashboard UID nexora-server-metrics is already absent"
            return 0
            ;;
        200) ;;
        401|403)
            log "Grafana rejected authentication while checking legacy dashboard UID nexora-server-metrics"
            return 1
            ;;
        *)
            log "Grafana lookup for legacy dashboard UID nexora-server-metrics returned HTTP $status"
            return 1
            ;;
    esac

    if [[ "$body" != *"Server & Host Metrics"* ]]; then
        log "Grafana UID nexora-server-metrics exists, but its title does not match the retired dashboard; left it untouched"
        return 1
    fi

    if [[ "$auth_mode" == "prompted" ]]; then
        status="$(printf '%s\n%s\n' "$api_user" "$api_password" | compose exec -T grafana sh -c '
            set -eu
            IFS= read -r api_user
            IFS= read -r api_password
            auth_header="$(printf "%s:%s" "$api_user" "$api_password" | base64 | tr -d "\\r\\n")"
            printf "header = \"Authorization: Basic %s\"\\n" "$auth_header" | \
              curl -sS -o /dev/null -w "%{http_code}" --config - --request DELETE "http://127.0.0.1:3000/api/dashboards/uid/nexora-server-metrics"
        ' 2>/dev/null)" || {
            unset api_password
            log "Could not delete retired Grafana dashboard UID nexora-server-metrics"
            return 1
        }
    else
        status="$(compose exec -T grafana sh -c '
            set -eu
            : "${GF_SECURITY_ADMIN_PASSWORD:?Grafana admin password is missing in the container}"
            auth_header="$(printf "%s:%s" "${GF_SECURITY_ADMIN_USER:-admin}" "$GF_SECURITY_ADMIN_PASSWORD" | base64 | tr -d "\\r\\n")"
            printf "header = \"Authorization: Basic %s\"\\n" "$auth_header" | \
              curl -sS -o /dev/null -w "%{http_code}" --config - --request DELETE "http://127.0.0.1:3000/api/dashboards/uid/nexora-server-metrics"
        ' 2>/dev/null)" || {
            unset api_password
            log "Could not delete retired Grafana dashboard UID nexora-server-metrics"
            return 1
        }
    fi
    unset api_password
    case "$status" in
        200) log "Removed retired Grafana dashboard UID nexora-server-metrics" ;;
        404) log "Legacy Grafana dashboard UID nexora-server-metrics is already absent" ;;
        401|403) log "Grafana rejected authentication or delete permission for the retired dashboard"; return 1 ;;
        *) log "Grafana delete for legacy dashboard UID nexora-server-metrics returned HTTP $status"; return 1 ;;
    esac
}

required_images() {
    if is_pilot_mode; then
        printf '%s\n' \
            "nexora-netops:latest" \
            "nexora-nginx:latest" \
            "nexora-postgres:latest"
        if [[ "${NETOPS_REDIS_ENABLED:-1}" != "0" ]]; then
            printf '%s\n' "redis:7.4.11-alpine"
        fi
        if storage_backend_is_s3; then
            printf '%s\n' "chrislusf/seaweedfs:4.59"
        fi
        return 0
    fi
    printf '%s\n' \
        "nexora-netops:latest" \
        "nexora-nginx:latest" \
        "nexora-postgres:latest" \
        "victoriametrics/victoria-metrics:v1.159.0" \
        "victoriametrics/vmagent:v1.159.0" \
        "prom/snmp-exporter:v0.31.0" \
        "prom/node-exporter:v1.9.1" \
        "quay.io/prometheuscommunity/postgres-exporter:v0.20.1" \
        "grafana/grafana:12.4.18"
    if [[ "${NETOPS_REDIS_ENABLED:-1}" != "0" ]]; then
        printf '%s\n' "redis:7.4.11-alpine"
    fi
    if remote_desktop_is_enabled; then
        printf '%s\n' "guacamole/guacamole:1.6.0" "guacamole/guacd:1.6.0"
    fi
}

verify_required_images() {
    local image
    while IFS= read -r image; do
        docker image inspect "$image" >/dev/null 2>&1 || die "Required image is missing locally: $image"
    done < <(required_images)
}

save_images() {
    local archive_path="${1:-nexora-images-$(date +%Y%m%d-%H%M%S).tar.gz}"
    local partial_path="${archive_path}.partial"
    require_command gzip
    require_command sha256sum
    verify_required_images
    mkdir -p "$(dirname "$archive_path")"
    rm -f "$partial_path"
    log "Saving Compose images to $archive_path"
    required_images | xargs docker save | gzip -c > "$partial_path"
    mv "$partial_path" "$archive_path"
    (cd "$(dirname "$archive_path")" && sha256sum "$(basename "$archive_path")") > "${archive_path}.sha256"
    log "Image archive and checksum created"
    ls -lh "$archive_path" "${archive_path}.sha256"
}

load_images() {
    local archive_path="${1:-}"
    [[ -n "$archive_path" ]] || die "Usage: bash scripts/deploy-docker.sh load-images <archive-path>"
    [[ -f "$archive_path" ]] || die "Image archive not found: $archive_path"
    require_command gzip
    if [[ -f "${archive_path}.sha256" ]]; then
        (cd "$(dirname "$archive_path")" && sha256sum -c "$(basename "$archive_path").sha256") || die "Image archive checksum verification failed"
    fi
    if [[ "$archive_path" == *.gz ]]; then
        gzip -dc "$archive_path" | docker load
    else
        docker load --input "$archive_path"
    fi
    verify_required_images
    log "All required images are available locally"
}

start_offline() {
    cd "$DEPLOYMENT_DIR"
    validate_compose
    verify_no_pilot_sidecars_running
    verify_required_images
    local service_args=()
    mapfile -t service_args < <(compose_service_args)
    start_compose_services offline "${service_args[@]}"
    if is_pilot_mode; then
        stop_disabled_redis
        verify_no_pilot_sidecars_running
    else
        ensure_postgres_monitoring_objects
        stop_disabled_redis
        if ! prune_legacy_grafana_dashboard; then
            log "Warning: legacy Grafana dashboard cleanup did not complete; retry with 'bash scripts/deploy-docker.sh prune-legacy-dashboard'"
        fi
    fi
    compose ps "${service_args[@]}"
}

redis_status() {
    cd "$DEPLOYMENT_DIR"
    [[ "${NETOPS_REDIS_ENABLED:-1}" != "0" ]] || die "Redis sidecar is disabled by NETOPS_REDIS_ENABLED=0"
    configure_compose_files
    compose ps redis
}

redis_logs() {
    cd "$DEPLOYMENT_DIR"
    [[ "${NETOPS_REDIS_ENABLED:-1}" != "0" ]] || die "Redis sidecar is disabled by NETOPS_REDIS_ENABLED=0"
    configure_compose_files
    compose logs --timestamps -f --tail=200 redis
}

reset_data() {
    local deployment_dir="$1" confirmed="${NETOPS_CONFIRM:-}"
    cd "$deployment_dir"
    if is_pilot_mode; then
        [[ -f docker-compose.pilot.yml ]] || die "docker-compose.pilot.yml is missing in $deployment_dir"
    else
        [[ -f docker-compose.yml ]] || die "docker-compose.yml is missing in $deployment_dir"
    fi
    if [[ "${2:-}" != "--yes" && "$confirmed" != "YES" ]]; then
        read -r -p "Delete NetOps containers, volumes, local images, and TLS files? [y/N] " answer
        [[ "$answer" == "y" || "$answer" == "Y" ]] || { log "Cancelled"; exit 0; }
    fi
    # Reset removes the integrated Redis service and volume even when this
    # invocation opts out of Redis for normal deployments.
    configure_compose_files
    compose down -v --remove-orphans --rmi local
    # Explicit image tags are not always covered by --rmi local.
    local local_images=(nexora-netops nexora-nginx nexora-postgres redis:7.4.11-alpine)
    docker image rm -f "${local_images[@]}" >/dev/null 2>&1 || true
    rm -f nginx/ssl/netops.crt nginx/ssl/netops.key
    log "NetOps Docker data reset complete"
}

if [[ "${NETOPS_DOCKER_SCRIPT_SOURCE_ONLY:-0}" != "1" ]]; then
COMMAND="${1:-help}"
shift || true
ORIGINAL_COMMAND_ARGS=("$@")
DEPLOYMENT_DIR="${NETOPS_DIR:-$PWD}"
YES_FLAG=""
FORCE_UPDATE=""
ARCHIVE_PATH=""
while (( $# > 0 )); do
    argument="$1"
    shift
    case "$argument" in
        --yes) YES_FLAG="--yes" ;;
        --force) FORCE_UPDATE="--force" ;;
        --skip-db-backup) DB_BACKUP_MODE="skip" ;;
        --with-db-backup) DB_BACKUP_MODE="force" ;;
        --no-env-merge) ENV_MERGE_MODE="skip" ;;
        --mode)
            (( $# > 0 )) || die "Missing value for --mode (expected full or pilot)"
            DEPLOY_MODE="$1"
            shift
            ;;
        --mode=*) DEPLOY_MODE="${argument#--mode=}" ;;
        --split-scheduler) SPLIT_SCHEDULER="1" ;;
        -h|--help) usage; exit 0 ;;
        -*) die "Unknown option: $argument" ;;
        *)
            if [[ ("$COMMAND" == "save-images" || "$COMMAND" == "load-images") && -z "$ARCHIVE_PATH" ]]; then
                ARCHIVE_PATH="$argument"
            else
                DEPLOYMENT_DIR="$argument"
            fi
            ;;
    esac
done
validate_deploy_mode

case "$COMMAND" in
    -h|--help|help) usage ;;
    install)
        require_docker
        require_command git
        prepare_source "$DEPLOYMENT_DIR"
        initialize_env
        mkdir -p nginx/ssl
        build_and_start
        log "Initial Docker installation complete"
        ;;
    update)
        require_docker
        require_command git
        [[ -d "$DEPLOYMENT_DIR/.git" ]] || die "Not a Git deployment: $DEPLOYMENT_DIR"
        cd "$DEPLOYMENT_DIR"
        if [[ "${NETOPS_POST_SYNC_REEXEC:-0}" != "1" ]]; then
            # Repair/initialize dotenv values before the first Compose call. The
            # release backup itself uses `docker compose exec`; if an older .env
            # lacks a newly required variable (for example Grafana's password),
            # validating Compose before initialize_env makes the update fail before
            # the repair can run. Keep the pre-update .env backup before mutating it.
            backup_env
            initialize_env
            inspect_pending_release_changes
            if [[ "$DB_BACKUP_MODE" == "force" ]]; then
                log "Full database backup requested (--with-db-backup)"
                backup_release_state
            elif [[ "$DB_BACKUP_MODE" == "skip" ]]; then
                log "Skipping PostgreSQL pg_dump (--skip-db-backup)"
                backup_release_state --config-only
            elif [[ "$RELEASE_DB_CHANGED" == "1" ]]; then
                log "Database migration/schema changes detected in incoming release; running full backup"
                backup_release_state
            else
                log "No database migration/schema changes detected; running lightweight config-only backup"
                backup_release_state --config-only
            fi
            sync_release
            if [[ "${RELEASE_SCRIPT_CHANGED:-0}" == "1" ]]; then
                log "Deployment script updated by incoming release; reloading with the new scripts/deploy-docker.sh"
                exec env \
                    NETOPS_POST_SYNC_REEXEC=1 \
                    NEXORA_DEPLOY_MODE="$DEPLOY_MODE" \
                    NEXORA_SPLIT_SCHEDULER="$SPLIT_SCHEDULER" \
                    RELEASE_CHANGED="${RELEASE_CHANGED:-0}" \
                    RELEASE_DB_CHANGED="${RELEASE_DB_CHANGED:-0}" \
                    RELEASE_BUILD_TARGETS="${RELEASE_BUILD_TARGETS:-}" \
                    RELEASE_BACKUP_PATH="${RELEASE_BACKUP_PATH:-}" \
                    ENV_BACKUP_PATH="${ENV_BACKUP_PATH:-}" \
                    DB_BACKUP_MODE="${DB_BACKUP_MODE:-auto}" \
                    ENV_MERGE_MODE="${ENV_MERGE_MODE:-auto}" \
                    bash "$DEPLOYMENT_DIR/scripts/deploy-docker.sh" update "${ORIGINAL_COMMAND_ARGS[@]}"
            fi
        fi
        sync_env_from_template
        initialize_env
        report_env_parameter_changes
        if [[ "${FORCE_UPDATE:-}" != "--force" && "$RELEASE_CHANGED" != "1" ]]; then
            configure_compose_files
            service_args=()
            mapfile -t service_args < <(compose_service_args)
            stop_disabled_redis
            if is_pilot_mode; then
                verify_no_pilot_sidecars_running
            else
                install_vm_storage_env_sync
                if ! prune_legacy_grafana_dashboard; then
                    log "Warning: legacy Grafana dashboard cleanup did not complete; retry with 'bash scripts/deploy-docker.sh prune-legacy-dashboard'"
                fi
            fi
            compose ps "${service_args[@]}"
            log "No release content changes; skipped image pull, build, and container recreation"
            log "Docker update check complete; .env, volumes, and nginx/ssl were preserved"
        else
            [[ "${FORCE_UPDATE:-}" == "--force" ]] && log "Force update requested; rebuilding the Docker stack"
            build_and_start
            log "Docker update complete; .env, volumes, and nginx/ssl were preserved"
        fi
        ;;
    save-images)
        require_docker
        save_images "$ARCHIVE_PATH"
        ;;
    load-images)
        require_docker
        load_images "$ARCHIVE_PATH"
        ;;
    backup-release)
        require_docker
        [[ -d "$DEPLOYMENT_DIR/.git" ]] || die "Not a Git deployment: $DEPLOYMENT_DIR"
        cd "$DEPLOYMENT_DIR"
        backup_release_state
        ;;
    start-offline)
        require_docker
        start_offline
        ;;
    prune-legacy-dashboard)
        require_docker
        cd "$DEPLOYMENT_DIR"
        configure_compose_files
        prune_legacy_grafana_dashboard 1 || die "Legacy Grafana dashboard cleanup failed; inspect the Grafana container and admin credentials"
        ;;
    redis-status)
        require_docker
        redis_status
        ;;
    redis-logs)
        require_docker
        redis_logs
        ;;
    reset-data)
        require_docker
        reset_data "$DEPLOYMENT_DIR" "$YES_FLAG"
        ;;
    *)
        usage
        die "Unknown command: $COMMAND"
        ;;
esac
fi
