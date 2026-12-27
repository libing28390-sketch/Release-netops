import os
from pydantic import model_validator
from pydantic_settings import BaseSettings
BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROJECT_ROOT = os.path.dirname(BACKEND_DIR)
_ENV_FILE = os.path.join(PROJECT_ROOT, '.env')
_ENV_LOCAL_FILE = os.path.join(PROJECT_ROOT, '.env.local')

class Settings(BaseSettings):
    PROJECT_NAME: str = "NetOps Automation Platform"
    DATABASE_URL: str = ""
    REDIS_URL: str = "redis://localhost:6379/0"
    ALERT_NOTIFICATION_CELERY_ENABLED: bool = False
    IP_LOCATOR_CACHE_BACKEND: str = "redis"
    IP_LOCATOR_REDIS_NAMESPACE: str = "nexora:production:locator:v1"
    IP_LOCATOR_REDIS_CONNECT_TIMEOUT_SECONDS: float = 1.0
    IP_LOCATOR_REDIS_SOCKET_TIMEOUT_SECONDS: float = 1.0
    IP_LOCATOR_REDIS_FAILURE_COOLDOWN_SECONDS: float = 30.0
    IP_LOCATOR_ROUTE_FRESH_SECONDS: int = 300
    IP_LOCATOR_ROUTE_RETAIN_SECONDS: int = 1800
    IP_LOCATOR_ARP_FRESH_SECONDS: int = 300
    IP_LOCATOR_ARP_RETAIN_SECONDS: int = 1800
    IP_LOCATOR_MAC_FRESH_SECONDS: int = 120
    IP_LOCATOR_MAC_RETAIN_SECONDS: int = 900
    IP_LOCATOR_RESULT_FRESH_SECONDS: int = 120
    IP_LOCATOR_RESULT_RETAIN_SECONDS: int = 900
    IP_LOCATOR_SUBNET_FRESH_SECONDS: int = 900
    IP_LOCATOR_SUBNET_RETAIN_SECONDS: int = 86400
    IP_LOCATOR_TOPOLOGY_FRESH_SECONDS: int = 172800
    IP_LOCATOR_TOPOLOGY_RETAIN_SECONDS: int = 259200
    IP_LOCATOR_NEGATIVE_CACHE_SECONDS: int = 15
    IP_LOCATOR_CLI_GLOBAL_CONCURRENCY: int = 5
    IP_LOCATOR_CLI_PER_DEVICE_CONCURRENCY: int = 1
    IP_LOCATOR_CLI_IDLE_SECONDS: int = 15
    IP_LOCATOR_TASK_DEADLINE_SECONDS: int = 180
    # Opt in after lab validation; the existing CLI fallback remains default.
    IP_LOCATOR_TARGETED_SNMP_ENABLED: bool = False
    SECRET_KEY: str = "supersecret"
    CREDENTIAL_ENCRYPTION_KEY: str = "change-me-to-a-random-secret"
    # AI provider key encryption (M14).  "kid:secret[,kid:secret]"; empty means
    # derive kid "c1" from CREDENTIAL_ENCRYPTION_KEY with a separate HKDF info.
    AI_PROVIDER_KEY_ENCRYPTION_KEYS: str = ""
    AI_PROVIDER_KEY_ID: str = ""
    # Retired provider-key ciphertexts are dropped after this many days.
    AI_PROVIDER_KEY_HISTORY_RETENTION_DAYS: int = 30
    # Key for the opaque user id sent to AI providers (>=16 chars). Empty:
    # derived from CREDENTIAL_ENCRYPTION_KEY.
    AI_HASH_SALT: str = ""
    ENVIRONMENT: str = "development"
    # Offline Ed25519 license verification (fail-closed across all environments).
    NEXORA_LICENSE_PATH: str = os.path.join(PROJECT_ROOT, "data", "license.lic")
    NEXORA_LICENSE_PUBLIC_KEY: str = ""
    NEXORA_LICENSE_PUBLIC_KEY_FILE: str = ""
    NEXORA_TRIAL_ANCHOR_PATH: str = ""
    # Application logs keep operational summaries at INFO. Ordinary successful
    # HTTP access records are emitted at DEBUG; warnings/errors remain visible.
    LOG_LEVEL: str = "INFO"
    LOG_SLOW_REQUEST_MS: float = 500.0
    # The file logger is bounded independently from Docker's stdout/stderr
    # rotation so an application restart loop cannot fill the data volume.
    LOG_FILE_MAX_BYTES: int = 10 * 1024 * 1024
    LOG_FILE_BACKUP_COUNT: int = 5
    # Keep the application boundary aligned with nginx's 150m limit.  Route
    # models and upload handlers may impose smaller limits for their payloads.
    REQUEST_BODY_MAX_BYTES: int = 150 * 1024 * 1024
    # Blob storage is provider-neutral.  ``local`` keeps the lightweight
    # single-process deployment; ``s3`` targets SeaweedFS ``weed mini`` or
    # another S3-compatible endpoint.  The application never falls back from
    # one provider to the other at runtime.
    STORAGE_BACKEND: str = "local"
    STORAGE_LOCAL_ROOT: str = os.path.join(PROJECT_ROOT, "data", "storage")
    STORAGE_SPOOL_ROOT: str = os.path.join(PROJECT_ROOT, "data", "spool")
    STORAGE_RETRY_INTERVAL_SECONDS: int = 60
    S3_ENDPOINT_URL: str = ""
    S3_BUCKET: str = "nexora"
    S3_ACCESS_KEY_ID: str = ""
    S3_SECRET_ACCESS_KEY: str = ""
    S3_FORCE_PATH_STYLE: bool = True
    S3_VERIFY_TLS: bool = True
    S3_CONNECT_TIMEOUT_SECONDS: float = 5.0
    S3_READ_TIMEOUT_SECONDS: float = 60.0
    SESSION_TTL_SECONDS: int = 86400
    SESSION_IDLE_TIMEOUT_SECONDS: int = 1800
    # 0 means unlimited concurrent sessions per user (default for demo sharing).
    MAX_CONCURRENT_SESSIONS_PER_USER: int = 0
    TELEMETRY_RAW_RETENTION_HOURS: int = 48
    TELEMETRY_ROLLUP_RETENTION_DAYS: int = 365
    # Outbound probe samples are operational history and remain queryable for
    # one month by default, independently of the generic telemetry cleanup.
    OUTBOUND_PROBE_RETENTION_DAYS: int = 30
    PLAYBOOK_RAW_OUTPUT_RETENTION_DAYS: int = 30
    ALERT_INTERFACE_DOWN_ENABLED: bool = True
    ALERT_INTERFACE_UTIL_THRESHOLD: float = 85.0
    ALERT_CPU_THRESHOLD: float = 90.0
    ALERT_MEMORY_THRESHOLD: float = 90.0
    ALERT_NOTIFY_WEBHOOK_URL: str = ""
    # Unified network access budgets.  SSH/CLI and SNMP are intentionally
    # separate because SNMP is UDP polling rather than a login session.
    NETWORK_SSH_GLOBAL_CONCURRENCY: int = 20
    NETWORK_SSH_PER_DEVICE_CONCURRENCY: int = 1
    # Review #2: peak demand of the collection loops is ~70 concurrent SNMP
    # requests; 30 made healthy devices time out while queueing.
    NETWORK_SNMP_GLOBAL_CONCURRENCY: int = 64
    NETWORK_SNMP_PER_DEVICE_CONCURRENCY: int = 1
    NETWORK_SNMP_FABRIC: bool = False
    NETWORK_SNMP_SITE_CONCURRENCY: int = 16
    NETWORK_PROBE_GLOBAL_CONCURRENCY: int = 50
    NETWORK_PROBE_PER_DEVICE_CONCURRENCY: int = 4
    NETWORK_ACCESS_ACQUIRE_TIMEOUT: float = 120.0
    NETWORK_INSPECTION_CONCURRENCY: int = 10
    # Idle SSH sessions are reused briefly to reduce login churn, then closed
    # automatically so long-running collectors do not leak device sessions.
    NETWORK_POOL_IDLE_SECONDS: int = 300
    NETWORK_POOL_MAX_SIZE: int = 100
    INSPECTION_MASTER_CRON: str = "30 2,14 * * *"
    # 「前往平台处理」按钮跳转地址，留空则不显示按钮
    PLATFORM_URL: str = ""
    # 外部配置管理 API
    # Optional external configuration-management API. Keep it disabled by
    # default so standalone and Docker installations read the local database
    # without waiting for an unreachable private-network endpoint.
    CONFIG_MANAGEMENT_URL: str = ""
    CONFIG_MANAGEMENT_TIMEOUT_SECONDS: float = 1.0
    # LibreNMS is a separately operated native runtime. Outbound API calls
    # are restricted to explicitly allowed hosts so an instance record cannot
    # turn the control plane into a generic HTTP proxy.
    LIBRENMS_ALLOWED_HOSTS: str = "librenms,localhost,127.0.0.1"
    LIBRENMS_API_TIMEOUT_SECONDS: float = 10.0
    # External AI is opt-in.  Security gateway failures, kill-switch state,
    # oversized payloads, and provider URL policy are all enforced before an
    # HTTP request is constructed.
    AI_ENABLED: bool = False
    EXTERNAL_AI_ENABLED: bool = False
    AI_KILL_SWITCH: bool = False
    # AI_DEV_PASSTHROUGH_ENABLED / AI_DEV_PASSTHROUGH_MAX_MINUTES were removed
    # (review L1): nothing read them; the temporary test mode is gated by the
    # normal AI flags.  Older .env files that still set them keep parsing
    # because Settings ignores unknown keys (Config.extra = "ignore").
    AI_SECURITY_VAULT_TTL_SECONDS: int = 3600
    AI_KNOWN_HOSTNAME_TTL_SECONDS: int = 300
    AI_MAX_PAYLOAD_BYTES: int = 256000
    # Deployment-level hard ceiling for provider adapters. The stored AI
    # security policy may narrow this list, but cannot add provider types.
    AI_PROVIDER_ALLOWLIST: str = "anthropic,deepseek,openai,openai_compatible,azure_openai,ollama,local,qwen"
    # Seconds between checks for policy / kill-switch changes made by other
    # worker processes.  Every worker follows a change within this interval.
    AI_POLICY_REFRESH_SECONDS: float = 3.0
    # Optional deployment-level ceiling for remote Provider hosts, e.g.
    # "api.deepseek.com,*.openai.azure.com". Explicit Provider proxies require
    # entries here. With no ceiling, direct Providers use their own rules.
    AI_PROVIDER_ENDPOINT_ALLOWLIST: str = ""
    # Hard limits for the generic /api/v1/ai/chat contract.
    AI_CHAT_MAX_OUTPUT_TOKENS: int = 8192
    # Copilot answer length; clamped to each model's max_output_tokens.
    AI_COPILOT_MAX_OUTPUT_TOKENS: int = 8192
    AI_CHAT_DAILY_REQUEST_LIMIT: int = 500
    # Per-user daily limit for Copilot (/api/ai/assistant/chat[-stream]). 0 = unlimited.
    AI_COPILOT_DAILY_REQUEST_LIMIT: int = 1000
    # AI / knowledge chain safety switches (see .env.example).  Both default
    # off: AI tools may not change devices or use production credentials
    # unless the deployment explicitly allows it.
    NETWORK_WRITE_ENABLED: bool = False
    PRODUCTION_CREDENTIALS_ALLOWED: bool = False
    # Deprecated (review L1): no runtime code reads this flag.  Kept because
    # scripts/ai_rag_release_config_check.py requires AI_DEBUG_PAYLOAD=0 as a
    # release safe default; remove both together in a later release.
    AI_DEBUG_PAYLOAD: bool = False
    # Deployment-controlled proxy for public web retrieval only. Web lookup is
    # separately gated by AI_WEB_SEARCH_ENABLED and the shared AI egress policy;
    # Provider-model traffic uses each Provider's proxy_url and endpoint list.
    AI_OUTBOUND_PROXY_URL: str = ""
    # One provider-agnostic, read-only web retrieval capability.  It is used
    # for explicitly current/public questions and as a fallback after a
    # network-knowledge miss; it never grants device write or tenant access.
    # Off unless public web egress is approved for the deployment.
    AI_WEB_SEARCH_ENABLED: bool = False
    AI_WEB_SEARCH_ENDPOINT: str = "https://html.duckduckgo.com/html/"
    AI_WEB_ALLOWED_HOSTS: str = ""
    AI_WEB_TIMEOUT_SECONDS: float = 8.0
    AI_WEB_MAX_RESULTS: int = 5
    AI_WEB_MAX_PAGE_FETCHES: int = 3
    AI_WEB_MAX_PAGE_CHARS: int = 6000
    AI_WEB_MAX_RESPONSE_BYTES: int = 1_000_000
    AI_WEB_USER_AGENT: str = "NexoraAIWeb/1.0"
    AI_PROVIDER_MAX_CONCURRENCY: int = 8
    AI_TENANT_MAX_CONCURRENCY: int = 4
    AI_USER_MAX_CONCURRENCY: int = 2
    AI_CONCURRENCY_ACQUIRE_TIMEOUT_SECONDS: float = 10.0
    AI_CIRCUIT_FAILURE_THRESHOLD: int = 3
    AI_CIRCUIT_COOLDOWN_SECONDS: float = 30.0
    # A half-open probe that never reports back is abandoned after this long.
    AI_CIRCUIT_PROBE_TIMEOUT_SECONDS: float = 120.0
    # Longest Retry-After (seconds) worth waiting for inside one request.
    AI_RETRY_AFTER_MAX_SECONDS: float = 10.0
    # Upper bound on a whole streamed answer, in seconds.
    AI_STREAM_MAX_SECONDS: float = 300.0
    # Connection pool size of each shared provider HTTP client.
    AI_HTTP_MAX_CONNECTIONS: int = 50
    AI_HEALTH_BACKOFF_SECONDS: int = 30
    # Model probes are intentionally sparse and tiny: one probe per enabled
    # chat/reasoning model every ten minutes by default.  The gateway still
    # enforces the normal security, concurrency and circuit-breaker controls.
    AI_MODEL_HEALTH_MONITOR_ENABLED: bool = True
    AI_MODEL_HEALTH_INTERVAL_MINUTES: int = 10
    AI_MODEL_HEALTH_MAX_CONCURRENCY: int = 2
    AI_HEALTH_LIGHTWEIGHT_SCHEDULED_PROBE: bool = True
    # Token-saving local execution & caching switches (all default on).
    AI_COPILOT_AGENTIC_CHAT_ENABLED: bool = True
    AI_COPILOT_MAX_TOOL_ROUNDS: int = 2
    AI_COPILOT_AGENTIC_HISTORY_TURNS: int = 12
    AI_COPILOT_AGENTIC_HISTORY_TOKEN_BUDGET: int = 12000
    AI_NEURAL_MEMORY_ENABLED: bool = True
    AI_MODULE_BUS_ENABLED: bool = True
    AI_LOCAL_KNOWLEDGE_DIRECT_ENABLED: bool = True
    AI_LOCAL_KNOWLEDGE_DIRECT_THRESHOLD: float = 0.85
    AI_SEMANTIC_CACHE_ENABLED: bool = True
    AI_SEMANTIC_CACHE_THRESHOLD: float = 0.94
    AI_SEMANTIC_CACHE_TTL_HOURS: int = 24
    AI_MODEL_HEALTH_MAX_TOKENS: int = 64
    AI_MODEL_HEALTH_RETENTION_DAYS: int = 90
    AI_DAILY_BUDGET_USD: float = 0.0
    # With a budget configured, block calls when spend cannot be read.
    AI_BUDGET_FAIL_CLOSED: bool = True
    # PAM Web terminal compatibility control. Host-key registration is not a
    # login prerequisite; legacy algorithms still require explicit opt-in.
    PAM_ALLOW_LEGACY_SSH: bool = False
    VAULT_ENABLED: bool = False
    VAULT_ADDR: str = "http://127.0.0.1:8200"
    VAULT_TOKEN: str = ""
    VAULT_MOUNT: str = "secret"               # KV v2 mount path
    VAULT_PREFIX: str = "netops/devices"       # key prefix under mount
    # Password rotation
    PASSWORD_ROTATION_ENABLED: bool = False
    PASSWORD_ROTATION_INTERVAL_DAYS: int = 90
    PASSWORD_ROTATION_NOTIFY_DAYS: int = 14    # warn N days before expiry
    PASSWORD_SYNC_MAX_WORKERS: int = 5
    PASSWORD_SYNC_DEVICE_TIMEOUT_SECONDS: int = 240
    PASSWORD_SYNC_CONNECT_TIMEOUT_SECONDS: int = 20
    PASSWORD_SYNC_COMMAND_READ_TIMEOUT_SECONDS: int = 60
    PASSWORD_SYNC_RETRY_LIMIT: int = 1
    class Config:
        # .env.local 优先级高于 .env（后面的文件覆盖前面的）
        # pydantic-settings 按列表顺序加载，后加载的值覆盖先加载的
        env_file = (_ENV_FILE, _ENV_LOCAL_FILE)
        env_file_encoding = 'utf-8'
        extra = "ignore"
    @model_validator(mode="after")
    def validate_ip_locator_configuration(self) -> "Settings":
        storage_backend = str(self.STORAGE_BACKEND or "").strip().lower()
        if storage_backend not in {"local", "s3"}:
            raise ValueError("STORAGE_BACKEND must be local or s3")
        if not str(self.STORAGE_LOCAL_ROOT or "").strip():
            raise ValueError("STORAGE_LOCAL_ROOT must be non-empty")
        if not str(self.STORAGE_SPOOL_ROOT or "").strip():
            raise ValueError("STORAGE_SPOOL_ROOT must be non-empty")
        if int(self.STORAGE_RETRY_INTERVAL_SECONDS) <= 0:
            raise ValueError("STORAGE_RETRY_INTERVAL_SECONDS must be positive")
        if storage_backend == "s3":
            if not str(self.S3_ENDPOINT_URL or "").strip():
                raise ValueError("S3_ENDPOINT_URL is required when STORAGE_BACKEND=s3")
            if not str(self.S3_BUCKET or "").strip():
                raise ValueError("S3_BUCKET is required when STORAGE_BACKEND=s3")
            if not str(self.S3_ACCESS_KEY_ID or "").strip() or not str(self.S3_SECRET_ACCESS_KEY or "").strip():
                raise ValueError("S3 credentials are required when STORAGE_BACKEND=s3")
        if float(self.S3_CONNECT_TIMEOUT_SECONDS) <= 0 or float(self.S3_READ_TIMEOUT_SECONDS) <= 0:
            raise ValueError("S3 timeouts must be positive")
        backend = str(self.IP_LOCATOR_CACHE_BACKEND or "").strip().lower()
        if backend not in {"redis", "postgres"}:
            raise ValueError("IP_LOCATOR_CACHE_BACKEND must be redis or postgres")
        namespace = str(self.IP_LOCATOR_REDIS_NAMESPACE or "").strip()
        if not namespace or any(char.isspace() for char in namespace):
            raise ValueError("IP_LOCATOR_REDIS_NAMESPACE must be non-empty and contain no whitespace")
        if len(namespace) > 128:
            raise ValueError("IP_LOCATOR_REDIS_NAMESPACE must be at most 128 characters")
        if self.IP_LOCATOR_REDIS_CONNECT_TIMEOUT_SECONDS <= 0:
            raise ValueError("IP_LOCATOR_REDIS_CONNECT_TIMEOUT_SECONDS must be positive")
        if self.IP_LOCATOR_REDIS_SOCKET_TIMEOUT_SECONDS <= 0:
            raise ValueError("IP_LOCATOR_REDIS_SOCKET_TIMEOUT_SECONDS must be positive")
        if self.IP_LOCATOR_REDIS_FAILURE_COOLDOWN_SECONDS <= 0:
            raise ValueError("IP_LOCATOR_REDIS_FAILURE_COOLDOWN_SECONDS must be positive")
        policies = (
            ("ROUTE", self.IP_LOCATOR_ROUTE_FRESH_SECONDS, self.IP_LOCATOR_ROUTE_RETAIN_SECONDS),
            ("ARP", self.IP_LOCATOR_ARP_FRESH_SECONDS, self.IP_LOCATOR_ARP_RETAIN_SECONDS),
            ("MAC", self.IP_LOCATOR_MAC_FRESH_SECONDS, self.IP_LOCATOR_MAC_RETAIN_SECONDS),
            ("RESULT", self.IP_LOCATOR_RESULT_FRESH_SECONDS, self.IP_LOCATOR_RESULT_RETAIN_SECONDS),
            ("SUBNET", self.IP_LOCATOR_SUBNET_FRESH_SECONDS, self.IP_LOCATOR_SUBNET_RETAIN_SECONDS),
            ("TOPOLOGY", self.IP_LOCATOR_TOPOLOGY_FRESH_SECONDS, self.IP_LOCATOR_TOPOLOGY_RETAIN_SECONDS),
        )
        for name, fresh, retain in policies:
            if int(fresh) <= 0 or int(retain) < int(fresh):
                raise ValueError(f"IP_LOCATOR_{name}_RETAIN_SECONDS must be >= positive FRESH_SECONDS")
        if int(self.IP_LOCATOR_NEGATIVE_CACHE_SECONDS) <= 0:
            raise ValueError("IP_LOCATOR_NEGATIVE_CACHE_SECONDS must be positive")
        if int(self.IP_LOCATOR_CLI_GLOBAL_CONCURRENCY) <= 0:
            raise ValueError("IP_LOCATOR_CLI_GLOBAL_CONCURRENCY must be positive")
        if int(self.IP_LOCATOR_CLI_PER_DEVICE_CONCURRENCY) <= 0:
            raise ValueError("IP_LOCATOR_CLI_PER_DEVICE_CONCURRENCY must be positive")
        if int(self.IP_LOCATOR_CLI_IDLE_SECONDS) <= 0:
            raise ValueError("IP_LOCATOR_CLI_IDLE_SECONDS must be positive")
        if int(self.IP_LOCATOR_TASK_DEADLINE_SECONDS) <= 0:
            raise ValueError("IP_LOCATOR_TASK_DEADLINE_SECONDS must be positive")
        return self
settings = Settings()
# 便于其他模块快速判断当前环境
IS_PRODUCTION = settings.ENVIRONMENT.lower() == "production"
IS_DEVELOPMENT = not IS_PRODUCTION

def validate_production_security() -> None:
    """Fail closed when production would start with unsafe configuration.

    Development/test callers retain the existing local defaults.  Production
    startup must receive real values through the environment/secret manager;
    the exception contains stable codes only and never echoes a secret.
    """
    if not IS_PRODUCTION:
        return
    errors: list[str] = []
    database_url = str(settings.DATABASE_URL or "").strip().lower()
    if not database_url.startswith(("postgresql://", "postgres://")):
        errors.append("PRODUCTION_POSTGRES_REQUIRED")
    forbidden = {
        "",
        "supersecret",
        "change-me-to-a-random-secret",
        "change-me-to-a-32-char-random-secret-key",
        "replace-with-a-very-secret-key",
        "replace-with-a-32-char-random-secret-key",
    }
    for field_name in ("SECRET_KEY", "CREDENTIAL_ENCRYPTION_KEY"):
        value = str(getattr(settings, field_name, "") or "").strip()
        if value.lower() in forbidden or len(value) < 16:
            errors.append(f"{field_name}_REQUIRED")
    if errors:
        raise RuntimeError("PRODUCTION_SECURITY_CONFIGURATION_INVALID:" + ",".join(errors))
