"""Pydantic v2 contracts, cursor pagination, ETag, and redaction helpers for Nexora Open API v1."""
from __future__ import annotations

import base64
import hashlib
import json
import re
from typing import Any, Generic, Mapping, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")

_API_KEY_TOKEN_RE = re.compile(r"nxk_(?:live|test)_[A-Za-z0-9_-]{8,}")
_SENSITIVE_KEY_NAMES = frozenset(
    {
        "password",
        "encrypted_password",
        "normal_password",
        "admin_password",
        "enable_password",
        "private_key",
        "snmp_community",
        "snmp_auth_password",
        "snmp_priv_password",
        "api_key",
        "apikey",
        "key_hash",
        "secret",
        "token",
        "authorization",
        "x-api-key",
    }
)


class ErrorDetailItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    field: str | None = None
    code: str
    message: str


class ErrorEnvelope(BaseModel):
    """RFC 9457-aligned top-level error envelope."""

    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    request_id: str
    details: list[ErrorDetailItem] = Field(default_factory=list)


class CursorPage(BaseModel, Generic[T]):
    items: list[T]
    has_more: bool
    next_cursor: str | None = None


class MeResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: str
    public_id: str
    name: str
    tenant_id: str
    source_code: str
    scopes: list[str]
    allowed_site_ids: list[str]
    writable_fields: list[str]
    rate_limit_rpm: int
    max_active_jobs: int
    expires_at: str | None = None


class AssetSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    public_id: str
    version: int = 1
    asset_type: str = "server"
    asset_tag: str = ""
    serial_number: str = ""
    vendor: str = ""
    model: str = ""
    hostname: str = ""
    management_ip: str = ""
    business_ip: str = ""
    site_id: str = ""
    site_name: str = ""
    rack_id: str | None = None
    rack: str = ""
    rack_position: str | None = None
    u_height: int = 1
    device_role: str = ""
    platform: str = ""
    status: str = "active"
    lifecycle_status: str = "staging"
    department: str = ""
    notes: str = ""
    external_id: str | None = None
    created_at: str = ""
    updated_at: str = ""


class AssetDetail(AssetSummary):
    vlan: str = ""
    uplink_switch: str = ""
    uplink_port: str = ""
    purchase_date: str = ""
    warranty_expiry: str = ""
    connection_method: str = ""
    management_port: int | None = None
    snmp_port: int | None = None
    device_category: str = ""
    function: str = ""
    zone: str = ""
    power_watts: int = 0
    is_managed: bool = False
    credential_id: str = ""
    admin_credential_id: str = ""
    snmp_credential_id: str = ""
    tags: list[str] = Field(default_factory=list)


class SiteSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    public_id: str
    version: int = 1
    site_code: str
    site_name: str
    country: str = ""
    state_province: str = ""
    city: str = ""
    district: str = ""
    timezone: str = "Asia/Shanghai"
    address: str = ""
    status: str = "active"
    external_id: str | None = None
    created_at: str = ""
    updated_at: str = ""


class RackSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    public_id: str
    version: int = 1
    site_id: str
    rack_code: str
    rack_name: str
    floor: str = ""
    room: str = ""
    row: str = ""
    total_u: int = 42
    used_u: int = 0
    available_u: int = 42
    status: str = "active"
    description: str = ""
    external_id: str | None = None
    created_at: str = ""
    updated_at: str = ""


class TagSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    category: str
    code: str
    label: str
    label_zh: str = ""
    color: str = ""
    description: str = ""
    source_type: str = "manual"
    is_active: bool = True
    created_at: str = ""
    updated_at: str = ""


class VendorSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    name: str


class PlatformSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    platform_code: str
    name_en: str = ""
    name_zh: str = ""
    vendor: str = ""
    connection_driver: str = ""
    status: str = "ACTIVE"


class AssetTypeSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str
    name: str
    description: str = ""


class CredentialSummary(BaseModel):
    """Strictly redacted bindable credential summary; NEVER includes secret values."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str
    protocol: str
    account_role: str = "unbound"
    created_at: str = ""


def encode_cursor(sort_value: str, resource_id: str) -> str:
    payload = json.dumps([str(sort_value or ""), str(resource_id or "")], separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> tuple[str, str]:
    raw = str(cursor or "").strip()
    if not raw or len(raw) > 512:
        raise ValueError("Invalid cursor")
    padding = "=" * (-len(raw) % 4)
    try:
        decoded = base64.urlsafe_b64decode((raw + padding).encode("ascii"))
        parsed = json.loads(decoded.decode("utf-8"))
    except Exception as exc:
        raise ValueError("Invalid cursor") from exc
    if not isinstance(parsed, list) or len(parsed) != 2 or not all(isinstance(v, str) for v in parsed):
        raise ValueError("Invalid cursor")
    return parsed[0], parsed[1]


def compute_strong_etag(resource_id: str, version: int = 1, updated_at: str = "") -> str:
    """Return a strong HTTP ETag (quoted, never weak W/)."""
    material = f"{resource_id}:{int(version)}:{updated_at}".encode("utf-8")
    digest = hashlib.sha256(material).hexdigest()[:24]
    return f'"v{int(version)}-{digest}"'


def redact_string(value: str) -> str:
    return _API_KEY_TOKEN_RE.sub("nxk_***REDACTED***", value)


def redact_sensitive_data(value: Any) -> Any:
    """Recursively strip/mask secret keys and API key tokens before audit logging."""
    if isinstance(value, Mapping):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_lower = str(k).strip().lower()
            if key_lower in _SENSITIVE_KEY_NAMES or "password" in key_lower or "secret" in key_lower or "private_key" in key_lower or "community" in key_lower:
                sanitized[str(k)] = "***REDACTED***"
            else:
                sanitized[str(k)] = redact_sensitive_data(v)
        return sanitized
    if isinstance(value, list):
        return [redact_sensitive_data(item) for item in value]
    if isinstance(value, tuple):
        return [redact_sensitive_data(item) for item in value]
    if isinstance(value, str):
        return redact_string(value)
    return value


def project_credential_summary(row: Mapping[str, Any]) -> CredentialSummary:
    """Explicitly project only non-secret fields from a credential row."""
    return CredentialSummary(
        id=str(row.get("id") or ""),
        name=str(row.get("credential_name") or row.get("name") or ""),
        protocol=str(row.get("credential_type") or row.get("protocol") or ""),
        account_role=str(row.get("account_role") or "unbound"),
        created_at=str(row.get("created_at") or ""),
    )


def project_asset_summary(row: Mapping[str, Any]) -> AssetSummary:
    raw_id = str(row.get("id") or "")
    public_id = str(row.get("public_id") or raw_id)
    return AssetSummary(
        id=raw_id,
        public_id=public_id,
        version=int(row.get("version") or 1),
        asset_type=str(row.get("asset_type") or "server"),
        asset_tag=str(row.get("asset_tag") or ""),
        serial_number=str(row.get("serial_number") or ""),
        vendor=str(row.get("vendor") or ""),
        model=str(row.get("model") or ""),
        hostname=str(row.get("hostname") or ""),
        management_ip=str(row.get("management_ip") or ""),
        business_ip=str(row.get("business_ip") or ""),
        site_id=str(row.get("site_id") or ""),
        site_name=str(row.get("site_name") or ""),
        rack_id=str(row["rack_id"]) if row.get("rack_id") is not None else None,
        rack=str(row.get("rack") or ""),
        rack_position=str(row["rack_position"]) if row.get("rack_position") is not None else None,
        u_height=int(row.get("u_height") or 1),
        device_role=str(row.get("device_role") or ""),
        platform=str(row.get("platform") or ""),
        status=str(row.get("status") or "active"),
        lifecycle_status=str(row.get("lifecycle_status") or "staging"),
        department=str(row.get("department") or ""),
        notes=str(row.get("notes") or ""),
        external_id=str(row["external_id"]) if row.get("external_id") is not None else None,
        created_at=str(row.get("created_at") or ""),
        updated_at=str(row.get("updated_at") or ""),
    )


def project_asset_detail(row: Mapping[str, Any]) -> AssetDetail:
    summary = project_asset_summary(row)
    raw_tags = row.get("tags") or []
    tags = [str(t) for t in raw_tags] if isinstance(raw_tags, (list, tuple)) else []
    return AssetDetail(
        **summary.model_dump(),
        vlan=str(row.get("vlan") or ""),
        uplink_switch=str(row.get("uplink_switch") or ""),
        uplink_port=str(row.get("uplink_port") or ""),
        purchase_date=str(row.get("purchase_date") or ""),
        warranty_expiry=str(row.get("warranty_expiry") or ""),
        connection_method=str(row.get("connection_method") or ""),
        management_port=int(row["management_port"]) if row.get("management_port") is not None else None,
        snmp_port=int(row["snmp_port"]) if row.get("snmp_port") is not None else None,
        device_category=str(row.get("device_category") or ""),
        function=str(row.get("function") or ""),
        zone=str(row.get("zone") or ""),
        power_watts=int(row.get("power_watts") or 0),
        is_managed=bool(row.get("is_managed")),
        credential_id=str(row.get("credential_id") or ""),
        admin_credential_id=str(row.get("admin_credential_id") or ""),
        snmp_credential_id=str(row.get("snmp_credential_id") or ""),
        tags=tags,
    )


class AssetWritePayloadBase(BaseModel):
    """Common mutable fields for single-asset Open API create/upsert requests."""

    model_config = ConfigDict(extra="forbid")

    asset_type: str | None = None
    asset_tag: str | None = None
    serial_number: str | None = None
    vendor: str | None = None
    model: str | None = None
    hostname: str | None = None
    management_ip: str | None = None
    business_ip: str | None = None
    site_id: str | None = None
    site_name: str | None = None
    rack_id: str | None = None
    rack: str | None = None
    rack_position: str | None = None
    u_height: int | None = None
    device_role: str | None = None
    platform: str | None = None
    status: str | None = None
    lifecycle_status: str | None = None
    department: str | None = None
    notes: str | None = None
    vlan: str | None = None
    uplink_switch: str | None = None
    uplink_port: str | None = None
    purchase_date: str | None = None
    warranty_expiry: str | None = None
    connection_method: str | None = None
    management_port: int | None = None
    snmp_port: int | None = None
    device_category: str | None = None
    function: str | None = None
    zone: str | None = None
    power_watts: int | None = None
    credential_id: str | None = None
    admin_credential_id: str | None = None
    snmp_credential_id: str | None = None
    snmp_credential_name: str | None = None
    tags: list[str] | None = None
    tag_names: list[str] | None = None


class AssetCreateRequest(AssetWritePayloadBase):
    external_id: str | None = Field(default=None, max_length=256)
    source_updated_at: str | None = Field(default=None, max_length=64)
    auto_create_tags: bool = False


class AssetUpsertRequest(AssetWritePayloadBase):
    external_id: str = Field(..., min_length=1, max_length=256)
    on_conflict: str = Field(default="update", pattern="^(update|skip)$")
    source_updated_at: str | None = Field(default=None, max_length=64)
    auto_create_tags: bool = False


class AssetWriteResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: str
    asset: AssetDetail
    changes: dict[str, dict[str, Any]] = Field(default_factory=dict)
