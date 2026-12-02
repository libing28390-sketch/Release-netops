from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator
from typing import Optional, List, Literal
from datetime import datetime
import ipaddress as _ipaddress
import re as _re
import math as _math

class DeviceBase(BaseModel):
    hostname: str
    ip_address: str
    platform: str
    username: str
    ssh_algorithm_profile: str = 'auto'

class DeviceCreate(DeviceBase):
    password: str

class Device(DeviceBase):
    id: int
    created_at: str

    class Config:
        from_attributes = True

class JobBase(BaseModel):
    device_id: int
    task_name: str

class Job(JobBase):
    id: int
    status: str
    created_at: str
    completed_at: Optional[str] = None
    logs: Optional[str] = None

    class Config:
        from_attributes = True


# ──────────────────────────────────────────────
# IPAM Schemas
# ──────────────────────────────────────────────

_MAC_RE = _re.compile(r'^([0-9a-fA-F]{2}[:\-]){5}[0-9a-fA-F]{2}$')

def _normalize_mac(v: Optional[str]) -> Optional[str]:
    if not v:
        return v
    clean = _re.sub(r'[^0-9a-fA-F]', '', v)
    if len(clean) != 12:
        raise ValueError('Invalid MAC address format (expected XX:XX:XX:XX:XX:XX)')
    return ':'.join(clean[i:i+2].lower() for i in range(0, 12, 2))


class SubnetCreate(BaseModel):
    name: str = ''
    network: str
    prefix_len: int
    vlan_id: Optional[int] = None
    vlan_name: str = ''
    gateway: str = ''
    description: str = ''
    site: str = ''

    @field_validator('network')
    @classmethod
    def validate_network(cls, v: str) -> str:
        _ipaddress.ip_address(v)  # raises ValueError if invalid
        return v

    @field_validator('prefix_len')
    @classmethod
    def validate_prefix_len(cls, v: int) -> int:
        if not 1 <= v <= 128:
            raise ValueError('prefix_len must be between 1 and 128')
        return v

    @field_validator('gateway')
    @classmethod
    def validate_gateway(cls, v: str) -> str:
        if v:
            _ipaddress.ip_address(v)
        return v


class SubnetUpdate(BaseModel):
    name: Optional[str] = None
    vlan_id: Optional[int] = None
    vlan_name: Optional[str] = None
    gateway: Optional[str] = None
    description: Optional[str] = None
    site: Optional[str] = None
    status: Optional[str] = None

    @field_validator('gateway')
    @classmethod
    def validate_gateway(cls, v: Optional[str]) -> Optional[str]:
        if v:
            _ipaddress.ip_address(v)
        return v

    @field_validator('status')
    @classmethod
    def validate_status(cls, v: Optional[str]) -> Optional[str]:
        if v and v not in ('active', 'reserved', 'deprecated'):
            raise ValueError("status must be one of: active, reserved, deprecated")
        return v


class IPAddressCreate(BaseModel):
    address: str
    pool_id: Optional[str] = None
    hostname: str = ''
    device_id: str = ''
    interface_id: str = ''
    interface_name: str = ''
    mac_address: str = ''
    device_type: str = ''
    purpose: str = ''
    description: str = ''
    status: str = 'active'
    expires_at: str = ''

    @field_validator('address')
    @classmethod
    def validate_address(cls, v: str) -> str:
        _ipaddress.ip_address(v)
        return v

    @field_validator('mac_address')
    @classmethod
    def validate_mac(cls, v: str) -> str:
        return _normalize_mac(v) or ''

    @field_validator('status')
    @classmethod
    def validate_status(cls, v: str) -> str:
        if v not in ('active', 'reserved', 'deprecated'):
            raise ValueError("status must be one of: active, reserved, deprecated")
        return v


class IPAddressUpdate(BaseModel):
    expected_revision: int = Field(ge=1)
    pool_id: Optional[str] = None
    hostname: Optional[str] = None
    device_id: Optional[str] = None
    interface_id: Optional[str] = None
    interface_name: Optional[str] = None
    mac_address: Optional[str] = None
    device_type: Optional[str] = None
    purpose: Optional[str] = None
    description: Optional[str] = None
    status: Optional[str] = None
    expires_at: Optional[str] = None

    @field_validator('mac_address')
    @classmethod
    def validate_mac(cls, v: Optional[str]) -> Optional[str]:
        return _normalize_mac(v)

    @field_validator('status')
    @classmethod
    def validate_status(cls, v: Optional[str]) -> Optional[str]:
        if v and v not in ('active', 'reserved', 'deprecated'):
            raise ValueError("status must be one of: active, reserved, deprecated")
        return v


class IPAMDiscoveryRegistrationRequest(BaseModel):
    observation_id: str
    subnet_id: str
    expected_observed_at: str
    confirmed_scope: bool = False


class IPAMDiscoveryMACCalibrationRequest(BaseModel):
    observation_id: str
    ipam_address_id: str
    expected_observed_at: str
    expected_mac_address: str = ''
    confirmed: bool = False

    @field_validator('expected_mac_address')
    @classmethod
    def validate_expected_mac_address(cls, value: str) -> str:
        return _normalize_mac(value) or ''


# ──────────────────────────────────────────────
# IP Locator Schemas
# ──────────────────────────────────────────────

class IPLocateRequest(BaseModel):
    ip: str
    force_refresh: bool = False

    @field_validator('ip')
    @classmethod
    def validate_ip(cls, v: str) -> str:
        v = v.strip()
        try:
            _ipaddress.ip_address(v)
        except ValueError:
            raise ValueError(f'Invalid IP address: {v}')
        return v


class IPLocatorRunRequest(BaseModel):
    """Request contract for the bounded four-stage CLI locator."""

    ip: str
    start_device_id: str = ""
    site_id: str = ""
    network_domain_id: str = ""
    vrf: str = "default"
    force_refresh: bool = False

    @field_validator('ip')
    @classmethod
    def validate_ip(cls, v: str) -> str:
        v = v.strip()
        try:
            _ipaddress.ip_address(v)
        except ValueError:
            raise ValueError(f'Invalid IP address: {v}')
        return v

    @field_validator('start_device_id', 'site_id', 'network_domain_id', 'vrf')
    @classmethod
    def normalize_locator_context(cls, v: str) -> str:
        return str(v or '').strip()


class ConnectivityProbeRequest(BaseModel):
    target: str
    tests: list[str] = ['ping', 'tcp', 'traceroute']
    tcp_ports: list[int] = [22, 80, 443]
    source_device_id: int | None = None
    source_interface: str = ''
    ping_count: int = 4

    @field_validator('target')
    @classmethod
    def validate_target(cls, v: str) -> str:
        v = v.strip()
        try:
            _ipaddress.ip_address(v)
        except ValueError:
            raise ValueError(f'Invalid IP address: {v}')
        return v

    @field_validator('tests')
    @classmethod
    def validate_tests(cls, v: list[str]) -> list[str]:
        allowed = {'ping', 'tcp', 'traceroute'}
        return [t for t in v if t in allowed]

    @field_validator('tcp_ports')
    @classmethod
    def validate_ports(cls, v: list[int]) -> list[int]:
        return [p for p in v if 1 <= p <= 65535][:10]

    @field_validator('ping_count')
    @classmethod
    def validate_ping_count(cls, v: int) -> int:
        return max(1, min(v, 10))


# ─── Inspection 巡检 ─────────────────────────

class InspectionRunRequest(BaseModel):
    scope_type: str = 'all'
    scope_filter: str = ''
    use_admin_creds: bool = False

    @field_validator('scope_type')
    @classmethod
    def validate_scope_type(cls, v: str) -> str:
        allowed = {'all', 'site', 'role', 'device', 'devices', 'ip', 'tags'}
        if v not in allowed:
            raise ValueError(f'scope_type must be one of {allowed}')
        return v


class InspectionScheduleCreate(BaseModel):
    name: str
    scheduled_at: str  # ISO datetime — when to execute
    expires_at: str = ''  # ISO datetime — execution window end (optional)
    cron_expr: str = ''  # kept for backward compat, empty for time-range plans
    scope_type: str = 'all'
    scope_filter: str = ''
    description: str = ''
    check_items: list[str] = []
    use_admin_creds: bool = False

    @field_validator('scope_type')
    @classmethod
    def validate_scope_type(cls, v: str) -> str:
        allowed = {'all', 'site', 'role', 'device', 'devices', 'ip', 'tags'}
        if v not in allowed:
            raise ValueError(f'scope_type must be one of {allowed}')
        return v


class InspectionScheduleUpdate(BaseModel):
    name: str | None = None
    scheduled_at: str | None = None
    expires_at: str | None = None
    cron_expr: str | None = None
    scope_type: str | None = None
    scope_filter: str | None = None
    enabled: bool | None = None
    use_admin_creds: bool | None = None
    description: str | None = None
    check_items: list[str] | None = None


# ─── Inspection Items (指标管理) ────────────────
class InspectionItemBase(BaseModel):
    name: str
    name_zh: str
    category: str
    check_key: str
    description: str = ''
    method: str = 'SNMP'
    command: str = ''
    script_id: str = ''
    warning_threshold: float | None = None
    critical_threshold: float | None = None
    parse_type: str = 'numeric'
    expected_value: str = ''
    unit: str = ''
    threshold_direction: str = 'above'
    vendor: str = ''
    oid: str = ''
    use_admin_creds: bool = False

    @field_validator('parse_type')
    @classmethod
    def validate_inspection_item_parse_type(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {'numeric', 'count', 'diff', 'status'}:
            raise ValueError('parse_type must be numeric, count, diff, or status')
        return normalized

    @field_validator('threshold_direction')
    @classmethod
    def validate_inspection_threshold_direction(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {'above', 'below'}:
            raise ValueError('threshold_direction must be above or below')
        return normalized

    @field_validator('warning_threshold', 'critical_threshold')
    @classmethod
    def validate_finite_inspection_threshold(cls, value: float | None) -> float | None:
        if value is not None and not _math.isfinite(value):
            raise ValueError('threshold must be a finite number')
        return value

class InspectionItemCreate(InspectionItemBase):
    pass

class InspectionItemUpdate(BaseModel):
    name: str | None = None
    name_zh: str | None = None
    category: str | None = None
    check_key: str | None = None
    description: str | None = None
    method: str | None = None
    command: str | None = None
    script_id: str | None = None
    warning_threshold: float | None = None
    critical_threshold: float | None = None
    parse_type: str | None = None
    expected_value: str | None = None
    unit: str | None = None
    threshold_direction: str | None = None
    vendor: str | None = None
    oid: str | None = None
    use_admin_creds: bool | None = None

    @field_validator('parse_type')
    @classmethod
    def validate_inspection_item_update_parse_type(cls, value: str | None) -> str | None:
        if value is None:
            return value
        normalized = value.strip().lower()
        if normalized not in {'numeric', 'count', 'diff', 'status'}:
            raise ValueError('parse_type must be numeric, count, diff, or status')
        return normalized

    @field_validator('threshold_direction')
    @classmethod
    def validate_inspection_item_update_threshold_direction(cls, value: str | None) -> str | None:
        if value is None:
            return value
        normalized = value.strip().lower()
        if normalized not in {'above', 'below'}:
            raise ValueError('threshold_direction must be above or below')
        return normalized

    @field_validator('warning_threshold', 'critical_threshold')
    @classmethod
    def validate_finite_inspection_update_threshold(cls, value: float | None) -> float | None:
        if value is not None and not _math.isfinite(value):
            raise ValueError('threshold must be a finite number')
        return value

class InspectionItem(InspectionItemBase):
    id: str
    created_at: str
    updated_at: str


# ─── Tag 标签系统 ─────────────────────────────

_TAG_CATEGORIES = {'business', 'environment', 'network_zone', 'operations', 'security', 'project', 'lifecycle', 'technology'}

class TagDefinitionCreate(BaseModel):
    category: str
    code: str
    label: str
    label_zh: str = ''
    color: str = ''
    icon: str = ''
    description: str = ''
    resource_types: List[str] = ['device']
    exclusive_group: str = ''
    priority: int = 0
    sort_order: int = 0

    @field_validator('category')
    @classmethod
    def validate_category(cls, v: str) -> str:
        if v not in _TAG_CATEGORIES:
            raise ValueError(f'category must be one of {_TAG_CATEGORIES}')
        return v

    @field_validator('code')
    @classmethod
    def validate_code(cls, v: str) -> str:
        v = v.strip().lower()
        if not v or len(v) > 96:
            raise ValueError('code must be 1-96 characters')
        if not _re.match(r'^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$', v):
            raise ValueError('code must start with a-z and use lowercase letters, digits, dot, dash or underscore')
        return v


class TagDefinitionUpdate(BaseModel):
    label: str | None = None
    label_zh: str | None = None
    color: str | None = None
    icon: str | None = None
    description: str | None = None
    sort_order: int | None = None
    exclusive_group: str | None = None
    priority: int | None = None
    is_active: int | None = None

class DeviceTagsUpdate(BaseModel):
    tag_ids: List[str]


class BatchDeviceTagsUpdate(BaseModel):
    device_ids: List[str]
    tag_ids: List[str]


class TagTargetFilter(BaseModel):
    include_groups: List[List[str]] = []
    exclude_tag_ids: List[str] = []
    expression: dict | None = None


# ─── Rack Management 机柜管理 ────────────────────────────

_RACK_POSITIONS = {'front', 'rear', 'full_depth', 'left_side', 'right_side', 'unknown'}
_RACK_MOUNT_KINDS = {'u_mount', 'zero_u', 'side_mount', 'floor', 'unknown'}
_RACK_PLACEMENT_STATUSES = {'confirmed', 'estimated', 'unknown', 'invalid'}
_RACK_PLACEMENT_SOURCES = {'manual', 'asset_import', 'legacy_rack_device', 'legacy_asset', 'discovery', 'migration'}
_RACK_DIMENSION_STATUSES = {'confirmed', 'estimated', 'unknown', 'pending_verification'}
_RACK_DEVICE_ROLES = {'switch', 'router', 'firewall', 'server', 'storage', 'pdu', 'ups', 'patch_panel', 'other'}
_RACK_STATUSES = {'active', 'planned', 'decommissioned'}
_RACK_DEVICE_STATUSES = {'active', 'offline', 'planned', 'maintenance'}
_RACK_MOUNT_POLICIES = {'front_only', 'front_rear', 'full_depth'}


class RackCreate(BaseModel):
    name: str
    # Canonical location relation. ``datacenter`` remains optional only so
    # older import payloads can be resolved during the transition.
    datacenter: str = ''
    floor: str = ''
    room: str = ''
    row: str = ''
    total_u: int = 42
    description: str = ''
    status: str = 'active'
    power_capacity_watts: int = 0
    placement_strategy: str = 'bottom_first'
    rack_type_id: Optional[str] = ''
    width_mm: Optional[int] = 600
    depth_mm: Optional[int] = 1000
    allow_front_rear_mount: Optional[bool] = True
    mount_policy: Optional[str] = None

    site_id: Optional[str] = None
    location_id: Optional[str] = None
    mount_form: Optional[str] = None
    ip_rating: Optional[str] = ''
    rack_code: Optional[str] = ''
    rack_name: Optional[str] = ''
    room_name: Optional[str] = ''
    row_name: Optional[str] = ''
    used_u: Optional[int] = 0
    available_u: Optional[int] = 42
    power_capacity_w: Optional[int] = 5000
    current_power_w: Optional[int] = 0
    power_utilization: Optional[float] = 0.0
    max_weight_kg: Optional[int] = None
    current_weight_kg: Optional[int] = 0
    cooling_zone: Optional[str] = ''
    remarks: Optional[str] = ''

    @field_validator('name')
    @classmethod
    def validate_name(cls, v: str) -> str:
        v = v.strip()
        if not v or len(v) > 64:
            raise ValueError('name must be 1-64 characters')
        return v

    @field_validator('total_u')
    @classmethod
    def validate_total_u(cls, v: int) -> int:
        if v < 1 or v > 60:
            raise ValueError('total_u must be between 1 and 60')
        return v

    @field_validator('status')
    @classmethod
    def validate_status(cls, v: str) -> str:
        if v not in _RACK_STATUSES:
            raise ValueError(f'status must be one of {_RACK_STATUSES}')
        return v

    @field_validator('placement_strategy')
    @classmethod
    def validate_placement_strategy(cls, v: str) -> str:
        if v not in ('bottom_first', 'top_first'):
            raise ValueError("placement_strategy must be either 'bottom_first' or 'top_first'")
        return v

    @field_validator('mount_policy')
    @classmethod
    def validate_mount_policy(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in _RACK_MOUNT_POLICIES:
            raise ValueError(f'mount_policy must be one of {_RACK_MOUNT_POLICIES}')
        return v


class RackUpdate(BaseModel):
    name: Optional[str] = None
    # Legacy compatibility input; new UI/API writes must use site_id.
    datacenter: Optional[str] = None
    floor: Optional[str] = None
    room: Optional[str] = None
    row: Optional[str] = None
    total_u: Optional[int] = None
    description: Optional[str] = None
    status: Optional[str] = None
    power_capacity_watts: Optional[int] = None
    placement_strategy: Optional[str] = None
    rack_type_id: Optional[str] = None
    width_mm: Optional[int] = None
    depth_mm: Optional[int] = None
    allow_front_rear_mount: Optional[bool] = None
    mount_policy: Optional[str] = None

    site_id: Optional[str] = None
    location_id: Optional[str] = None
    mount_form: Optional[str] = None
    ip_rating: Optional[str] = None
    rack_code: Optional[str] = None
    rack_name: Optional[str] = None
    room_name: Optional[str] = None
    row_name: Optional[str] = None
    used_u: Optional[int] = None
    available_u: Optional[int] = None
    power_capacity_w: Optional[int] = None
    current_power_w: Optional[int] = None
    power_utilization: Optional[float] = None
    max_weight_kg: Optional[int] = None
    current_weight_kg: Optional[int] = None
    cooling_zone: Optional[str] = None
    remarks: Optional[str] = None

    @field_validator('placement_strategy')
    @classmethod
    def validate_placement_strategy(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in ('bottom_first', 'top_first'):
            raise ValueError("placement_strategy must be either 'bottom_first' or 'top_first'")
        return v

    @field_validator('mount_policy')
    @classmethod
    def validate_mount_policy(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in _RACK_MOUNT_POLICIES:
            raise ValueError(f'mount_policy must be one of {_RACK_MOUNT_POLICIES}')
        return v


class RackTypeCreate(BaseModel):
    name: str
    vendor: str = ''
    model: str = ''
    total_u: int = 42
    width_mm: int = 600
    depth_mm: int = 1000
    max_weight_kg: int = 0
    power_capacity_watts: int = 0
    allow_front_rear_mount: bool = True
    mount_policy: str = 'front_rear'
    description: str = ''

    @field_validator('name')
    @classmethod
    def validate_name(cls, v: str) -> str:
        v = v.strip()
        if not v or len(v) > 64:
            raise ValueError('name must be 1-64 characters')
        return v

    @field_validator('total_u')
    @classmethod
    def validate_total_u(cls, v: int) -> int:
        if v < 1 or v > 60:
            raise ValueError('total_u must be between 1 and 60')
        return v

    @field_validator('mount_policy')
    @classmethod
    def validate_mount_policy(cls, v: str) -> str:
        if v not in _RACK_MOUNT_POLICIES:
            raise ValueError(f'mount_policy must be one of {_RACK_MOUNT_POLICIES}')
        return v


class RackTypeUpdate(BaseModel):
    name: Optional[str] = None
    vendor: Optional[str] = None
    model: Optional[str] = None
    total_u: Optional[int] = None
    width_mm: Optional[int] = None
    depth_mm: Optional[int] = None
    max_weight_kg: Optional[int] = None
    power_capacity_watts: Optional[int] = None
    allow_front_rear_mount: Optional[bool] = None
    mount_policy: Optional[str] = None
    description: Optional[str] = None

    @field_validator('mount_policy')
    @classmethod
    def validate_mount_policy(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in _RACK_MOUNT_POLICIES:
            raise ValueError(f'mount_policy must be one of {_RACK_MOUNT_POLICIES}')
        return v



class DeviceTypeCreate(BaseModel):
    model: str
    vendor: str = ''
    u_height: int = 1
    device_role: str = 'switch'
    is_full_depth: bool = True
    description: str = ''
    power_watts: int = 0
    depth_class: str = 'unknown'
    width_mm: Optional[int] = None
    depth_mm: Optional[int] = None
    height_mm: Optional[int] = None
    weight_kg: Optional[float] = None
    dimension_status: str = 'unknown'
    default_mount_kind: str = 'u_mount'
    model_family: str = ''
    catalog_key: str = ''

    @field_validator('model')
    @classmethod
    def validate_model(cls, v: str) -> str:
        v = v.strip()
        if not v or len(v) > 128:
            raise ValueError('model must be 1-128 characters')
        return v

    @field_validator('u_height')
    @classmethod
    def validate_u_height(cls, v: int) -> int:
        if v < 0 or v > 20:
            raise ValueError('u_height must be between 0 and 20')
        return v

    @field_validator('device_role')
    @classmethod
    def validate_device_role(cls, v: str) -> str:
        if v not in _RACK_DEVICE_ROLES:
            raise ValueError(f'device_role must be one of {_RACK_DEVICE_ROLES}')
        return v

    @field_validator('depth_class')
    @classmethod
    def validate_depth_class(cls, v: str) -> str:
        if v not in {'half', 'full', 'unknown'}:
            raise ValueError("depth_class must be one of {'half', 'full', 'unknown'}")
        return v

    @field_validator('dimension_status')
    @classmethod
    def validate_dimension_status(cls, v: str) -> str:
        if v not in _RACK_DIMENSION_STATUSES:
            raise ValueError(f'dimension_status must be one of {_RACK_DIMENSION_STATUSES}')
        return v

    @field_validator('default_mount_kind')
    @classmethod
    def validate_default_mount_kind(cls, v: str) -> str:
        if v not in _RACK_MOUNT_KINDS:
            raise ValueError(f'default_mount_kind must be one of {_RACK_MOUNT_KINDS}')
        return v

    @field_validator('width_mm', 'depth_mm', 'height_mm')
    @classmethod
    def validate_dimension(cls, v: Optional[int]) -> Optional[int]:
        if v is not None and v <= 0:
            raise ValueError('dimensions must be positive when provided')
        return v

    @field_validator('weight_kg')
    @classmethod
    def validate_weight(cls, v: Optional[float]) -> Optional[float]:
        if v is not None and v < 0:
            raise ValueError('weight_kg must be non-negative')
        return v


class DeviceTypeUpdate(BaseModel):
    model: Optional[str] = None
    vendor: Optional[str] = None
    u_height: Optional[int] = None
    device_role: Optional[str] = None
    is_full_depth: Optional[bool] = None
    description: Optional[str] = None
    power_watts: Optional[int] = None
    depth_class: Optional[str] = None
    width_mm: Optional[int] = None
    depth_mm: Optional[int] = None
    height_mm: Optional[int] = None
    weight_kg: Optional[float] = None
    dimension_status: Optional[str] = None
    default_mount_kind: Optional[str] = None
    model_family: Optional[str] = None
    catalog_key: Optional[str] = None

    @field_validator('depth_class')
    @classmethod
    def validate_depth_class(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in {'half', 'full', 'unknown'}:
            raise ValueError("depth_class must be one of {'half', 'full', 'unknown'}")
        return v

    @field_validator('dimension_status')
    @classmethod
    def validate_dimension_status(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in _RACK_DIMENSION_STATUSES:
            raise ValueError(f'dimension_status must be one of {_RACK_DIMENSION_STATUSES}')
        return v

    @field_validator('default_mount_kind')
    @classmethod
    def validate_default_mount_kind(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in _RACK_MOUNT_KINDS:
            raise ValueError(f'default_mount_kind must be one of {_RACK_MOUNT_KINDS}')
        return v


class RackDeviceCreate(BaseModel):
    name: str
    rack_id: str
    device_type_id: str
    start_u: Optional[int] = None
    position: str = 'front'
    mount_kind: Optional[str] = None
    height_u: Optional[int] = None
    placement_status: Optional[str] = None
    placement_source: str = 'manual'
    dimension_status: Optional[str] = None
    location_note: str = ''
    model_key: str = ''
    status: str = 'active'
    serial_number: str = ''
    asset_id: str = ''
    stack_member_id: Optional[str] = None

    @field_validator('name')
    @classmethod
    def validate_name(cls, v: str) -> str:
        v = v.strip()
        if not v or len(v) > 128:
            raise ValueError('name must be 1-128 characters')
        return v

    @field_validator('start_u')
    @classmethod
    def validate_start_u(cls, v: Optional[int]) -> Optional[int]:
        if v is not None and v < 1:
            raise ValueError('start_u must be >= 1')
        return v

    @field_validator('position')
    @classmethod
    def validate_position(cls, v: str) -> str:
        if v not in _RACK_POSITIONS:
            raise ValueError(f'position must be one of {_RACK_POSITIONS}')
        return v

    @field_validator('mount_kind')
    @classmethod
    def validate_mount_kind(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in _RACK_MOUNT_KINDS:
            raise ValueError(f'mount_kind must be one of {_RACK_MOUNT_KINDS}')
        return v

    @field_validator('height_u')
    @classmethod
    def validate_height_u(cls, v: Optional[int]) -> Optional[int]:
        if v is not None and v < 1:
            raise ValueError('height_u must be >= 1 when provided')
        return v

    @field_validator('placement_status')
    @classmethod
    def validate_placement_status(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in _RACK_PLACEMENT_STATUSES:
            raise ValueError(f'placement_status must be one of {_RACK_PLACEMENT_STATUSES}')
        return v

    @field_validator('placement_source')
    @classmethod
    def validate_placement_source(cls, v: str) -> str:
        if v not in _RACK_PLACEMENT_SOURCES:
            raise ValueError(f'placement_source must be one of {_RACK_PLACEMENT_SOURCES}')
        return v

    @field_validator('dimension_status')
    @classmethod
    def validate_dimension_status(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in _RACK_DIMENSION_STATUSES:
            raise ValueError(f'dimension_status must be one of {_RACK_DIMENSION_STATUSES}')
        return v


class RackPlacementCreate(RackDeviceCreate):
    """Canonical placement payload.

    ``rack_id`` is supplied by the URL for the v2 placement endpoint.  It is
    retained as an optional compatibility field so clients can reuse a
    serialized rack-device form without accidentally creating a second
    contract.
    """

    rack_id: str = ''


class RackPlacementValidate(BaseModel):
    """Inputs accepted by the side-effect-free placement validator."""

    device_type_id: str
    start_u: Optional[int] = None
    position: str = 'front'
    mount_kind: Optional[str] = None
    height_u: Optional[int] = None
    placement_status: Optional[str] = None
    placement_source: str = 'manual'
    dimension_status: Optional[str] = None
    location_note: str = ''
    model_key: str = ''
    asset_id: str = ''
    stack_member_id: Optional[str] = None
    exclude_placement_id: str = ''

    @field_validator('device_type_id')
    @classmethod
    def validate_device_type_id(cls, v: str) -> str:
        value = v.strip()
        if not value:
            raise ValueError('device_type_id is required')
        return value

    @field_validator('start_u')
    @classmethod
    def validate_start_u(cls, v: Optional[int]) -> Optional[int]:
        if v is not None and v < 1:
            raise ValueError('start_u must be >= 1')
        return v

    @field_validator('position')
    @classmethod
    def validate_position(cls, v: str) -> str:
        if v not in _RACK_POSITIONS:
            raise ValueError(f'position must be one of {_RACK_POSITIONS}')
        return v

    @field_validator('mount_kind')
    @classmethod
    def validate_mount_kind(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in _RACK_MOUNT_KINDS:
            raise ValueError(f'mount_kind must be one of {_RACK_MOUNT_KINDS}')
        return v

    @field_validator('height_u')
    @classmethod
    def validate_height_u(cls, v: Optional[int]) -> Optional[int]:
        if v is not None and v < 1:
            raise ValueError('height_u must be >= 1 when provided')
        return v

    @field_validator('placement_status')
    @classmethod
    def validate_placement_status(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in _RACK_PLACEMENT_STATUSES:
            raise ValueError(f'placement_status must be one of {_RACK_PLACEMENT_STATUSES}')
        return v

    @field_validator('placement_source')
    @classmethod
    def validate_placement_source(cls, v: str) -> str:
        if v not in _RACK_PLACEMENT_SOURCES:
            raise ValueError(f'placement_source must be one of {_RACK_PLACEMENT_SOURCES}')
        return v

    @field_validator('dimension_status')
    @classmethod
    def validate_dimension_status(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in _RACK_DIMENSION_STATUSES:
            raise ValueError(f'dimension_status must be one of {_RACK_DIMENSION_STATUSES}')
        return v


class RackDeviceUpdate(BaseModel):
    name: Optional[str] = None
    rack_id: Optional[str] = None
    device_type_id: Optional[str] = None
    start_u: Optional[int] = None
    position: Optional[str] = None
    mount_kind: Optional[str] = None
    height_u: Optional[int] = None
    placement_status: Optional[str] = None
    placement_source: Optional[str] = None
    dimension_status: Optional[str] = None
    location_note: Optional[str] = None
    model_key: Optional[str] = None
    status: Optional[str] = None
    serial_number: Optional[str] = None
    asset_id: Optional[str] = None
    stack_member_id: Optional[str] = None

    @field_validator('start_u')
    @classmethod
    def validate_start_u(cls, v: Optional[int]) -> Optional[int]:
        if v is not None and v < 1:
            raise ValueError('start_u must be >= 1')
        return v

    @field_validator('position')
    @classmethod
    def validate_position(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in _RACK_POSITIONS:
            raise ValueError(f'position must be one of {_RACK_POSITIONS}')
        return v

    @field_validator('mount_kind')
    @classmethod
    def validate_mount_kind(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in _RACK_MOUNT_KINDS:
            raise ValueError(f'mount_kind must be one of {_RACK_MOUNT_KINDS}')
        return v

    @field_validator('height_u')
    @classmethod
    def validate_height_u(cls, v: Optional[int]) -> Optional[int]:
        if v is not None and v < 1:
            raise ValueError('height_u must be >= 1 when provided')
        return v

    @field_validator('placement_status')
    @classmethod
    def validate_placement_status(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in _RACK_PLACEMENT_STATUSES:
            raise ValueError(f'placement_status must be one of {_RACK_PLACEMENT_STATUSES}')
        return v

    @field_validator('placement_source')
    @classmethod
    def validate_placement_source(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in _RACK_PLACEMENT_SOURCES:
            raise ValueError(f'placement_source must be one of {_RACK_PLACEMENT_SOURCES}')
        return v

    @field_validator('dimension_status')
    @classmethod
    def validate_dimension_status(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in _RACK_DIMENSION_STATUSES:
            raise ValueError(f'dimension_status must be one of {_RACK_DIMENSION_STATUSES}')
        return v


_STACK_MEMBER_ROLES = {'master', 'standby', 'member', 'unknown'}
_STACK_MEMBER_IDENTITY_STATUSES = {'confirmed', 'pending_verification', 'sn_conflict'}


class StackMemberCreate(BaseModel):
    member_number: Optional[int] = Field(default=None, ge=1, le=64)
    serial_number: str = Field(default='', max_length=128)
    physical_asset_tag: str = Field(default='', max_length=128)
    model: str = Field(default='', max_length=128)
    u_height: int = Field(default=1, ge=1, le=48)
    role: str = Field(default='unknown', max_length=32)
    notes: str = Field(default='', max_length=500)

    @field_validator('role')
    @classmethod
    def validate_role(cls, v: str) -> str:
        normalized = (v or 'unknown').strip().lower() or 'unknown'
        if normalized not in _STACK_MEMBER_ROLES:
            raise ValueError(f'role must be one of {sorted(_STACK_MEMBER_ROLES)}')
        return normalized


class StackMemberUpdate(BaseModel):
    member_number: Optional[int] = Field(default=None, ge=1, le=64)
    serial_number: Optional[str] = Field(default=None, max_length=128)
    physical_asset_tag: Optional[str] = Field(default=None, max_length=128)
    model: Optional[str] = Field(default=None, max_length=128)
    u_height: Optional[int] = Field(default=None, ge=1, le=48)
    role: Optional[str] = Field(default=None, max_length=32)
    notes: Optional[str] = Field(default=None, max_length=500)
    identity_status: Optional[str] = Field(default=None, max_length=32)

    @field_validator('role')
    @classmethod
    def validate_role(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        normalized = v.strip().lower()
        if normalized not in _STACK_MEMBER_ROLES:
            raise ValueError(f'role must be one of {sorted(_STACK_MEMBER_ROLES)}')
        return normalized

    @field_validator('identity_status')
    @classmethod
    def validate_identity_status(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        normalized = v.strip().lower()
        if normalized not in _STACK_MEMBER_IDENTITY_STATUSES:
            raise ValueError(f'identity_status must be one of {sorted(_STACK_MEMBER_IDENTITY_STATUSES)}')
        return normalized


class PathDiagnoseRequest(BaseModel):
    source_ip: str
    target_ip: str
    port: int = 443
    protocol: str = 'TCP'
    vrf: Optional[str] = None
    src_vrf: Optional[str] = None

    @field_validator('source_ip', 'target_ip')
    @classmethod
    def validate_ips(cls, v: str) -> str:
        v = v.strip()
        try:
            _ipaddress.ip_address(v)
        except ValueError:
            raise ValueError(f'Invalid IP address: {v}')
        return v

    @field_validator('port')
    @classmethod
    def validate_port(cls, v: int) -> int:
        if not 1 <= v <= 65535:
            raise ValueError('port must be between 1 and 65535')
        return v

    @field_validator('protocol')
    @classmethod
    def validate_protocol(cls, v: str) -> str:
        allowed = {'TCP', 'UDP', 'ICMP'}
        v = v.upper()
        if v not in allowed:
            raise ValueError(f'protocol must be one of {allowed}')
        return v



# ─── Credential Vault ───────────────────────────────────

_CREDENTIAL_TYPES = {
    'ssh_password', 'ssh_key', 'snmpv2', 'snmpv3', 'api_token',
}

_CREDENTIAL_ACCOUNT_ROLES = {'normal', 'admin', 'shared', 'unbound'}


class CredentialCreate(BaseModel):
    credential_name: str
    credential_type: str = 'ssh_password'
    username: str = ''
    account_role: str = 'normal'
    password: str = ''          # plaintext on input; stored encrypted
    enable_password: str = ''   # plaintext on input; stored encrypted
    private_key: str = ''       # plaintext on input; stored encrypted
    snmp_community: str = ''     # plaintext on input; stored encrypted
    snmp_server: str = ''        # optional SNMP target override; blank uses device management IP
    snmp_security_level: str = 'authPriv'
    snmp_auth_protocol: str = 'SHA'
    snmp_auth_password: str = ''
    snmp_priv_protocol: str = 'AES'
    snmp_priv_password: str = ''
    snmp_context_name: str = ''

    @field_validator('credential_name')
    @classmethod
    def validate_name(cls, v: str) -> str:
        v = v.strip()
        if not v or len(v) > 100:
            raise ValueError('credential_name must be 1-100 characters')
        return v

    @field_validator('credential_type')
    @classmethod
    def validate_type(cls, v: str) -> str:
        v = v.strip()
        if v not in _CREDENTIAL_TYPES:
            raise ValueError(f'credential_type must be one of {sorted(_CREDENTIAL_TYPES)}')
        return v

    @field_validator('account_role')
    @classmethod
    def validate_account_role(cls, v: str) -> str:
        v = v.strip().lower()
        if v not in _CREDENTIAL_ACCOUNT_ROLES:
            raise ValueError(f'account_role must be one of {sorted(_CREDENTIAL_ACCOUNT_ROLES)}')
        return v


class CredentialUpdate(BaseModel):
    credential_name: Optional[str] = None
    credential_type: Optional[str] = None
    username: Optional[str] = None
    account_role: Optional[str] = None
    password: Optional[str] = None
    enable_password: Optional[str] = None
    old_password: Optional[str] = None
    old_enable_password: Optional[str] = None
    private_key: Optional[str] = None
    snmp_community: Optional[str] = None
    snmp_server: Optional[str] = None
    snmp_security_level: Optional[str] = None
    snmp_auth_protocol: Optional[str] = None
    snmp_auth_password: Optional[str] = None
    snmp_priv_protocol: Optional[str] = None
    snmp_priv_password: Optional[str] = None
    snmp_context_name: Optional[str] = None

    @field_validator('credential_name')
    @classmethod
    def validate_name(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = v.strip()
        if not v or len(v) > 100:
            raise ValueError('credential_name must be 1-100 characters')
        return v

    @field_validator('credential_type')
    @classmethod
    def validate_type(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = v.strip()
        if v not in _CREDENTIAL_TYPES:
            raise ValueError(f'credential_type must be one of {sorted(_CREDENTIAL_TYPES)}')
        return v

    @field_validator('account_role')
    @classmethod
    def validate_account_role(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = v.strip().lower()
        if v not in _CREDENTIAL_ACCOUNT_ROLES:
            raise ValueError(f'account_role must be one of {sorted(_CREDENTIAL_ACCOUNT_ROLES)}')
        return v

    @model_validator(mode='after')
    def validate_secret_change_confirmation(self):
        if self.password is not None and not self.password:
            raise ValueError('password must be omitted when unchanged; clearing a password is not supported')
        if self.enable_password is not None and not self.enable_password:
            raise ValueError('enable_password must be omitted when unchanged; clearing a password is not supported')
        if self.password is not None and self.old_password is None:
            raise ValueError('old_password is required when changing password')
        if self.enable_password is not None and self.old_enable_password is None:
            raise ValueError('old_enable_password is required when changing enable_password')
        return self


# ─── CMDB Core Entities (tenants / sites / vrfs / vlans) ───

_SITE_STATUSES = {'active', 'planned', 'staging', 'decommissioned', 'offline'}

# Contact information is part of the operational site record.  Keep the
# rules deliberately conservative: names are human names (not arbitrary
# numbers), phone numbers support Chinese mobile/landline and E.164-style
# international values, and email follows the usual mailbox@domain shape.
_CONTACT_NAME_RE = _re.compile(r"^[\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z· .'-]{1,49}$")
_CONTACT_PHONE_RE = _re.compile(r"^(?:1[3-9]\d{9}|0\d{2,3}-?\d{7,8}|\+?[1-9]\d{6,14})$")
_CONTACT_PHONE_INTERNATIONAL_RE = _re.compile(r"^\+[1-9]\d{7,14}$")
_CHINA_COUNTRY_VALUES = {'', '中国', 'China', 'CN'}
_CONTACT_EMAIL_RE = _re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")


def _contact_name(value: Optional[str], *, required: bool) -> Optional[str]:
    if value is None:
        if required:
            raise ValueError('contact_name is required')
        return value
    value = value.strip()
    if not value:
        if required:
            raise ValueError('contact_name is required')
        return ''
    if len(value) > 50 or not _CONTACT_NAME_RE.fullmatch(value):
        raise ValueError('contact_name must be 2-50 Chinese or English letters')
    return value


def _contact_phone(value: Optional[str], *, required: bool, international_required: bool = False) -> Optional[str]:
    if value is None:
        if required:
            raise ValueError('contact_phone is required')
        return value
    value = value.strip()
    if not value:
        if required:
            raise ValueError('contact_phone is required')
        return ''
    if len(value) > 32 or not _CONTACT_PHONE_RE.fullmatch(value):
        raise ValueError('contact_phone must be an 11-digit mobile, valid landline, or international number')
    if international_required and not _CONTACT_PHONE_INTERNATIONAL_RE.fullmatch(value):
        raise ValueError('contact_phone must include an international country calling code, for example +8613800000000')
    return value


def _contact_email(value: Optional[str], *, required: bool) -> Optional[str]:
    if value is None:
        if required:
            raise ValueError('contact_email is required')
        return value
    value = value.strip()
    if not value:
        if required:
            raise ValueError('contact_email is required')
        return ''
    if len(value) > 254 or not _CONTACT_EMAIL_RE.fullmatch(value):
        raise ValueError('contact_email must be a valid email address')
    return value


class TenantCreate(BaseModel):
    name: str
    description: str = ''

    @field_validator('name')
    @classmethod
    def validate_name(cls, v: str) -> str:
        v = v.strip()
        if not v or len(v) > 100:
            raise ValueError('name must be 1-100 characters')
        return v


class TenantUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None

    @field_validator('name')
    @classmethod
    def validate_name(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = v.strip()
        if not v or len(v) > 100:
            raise ValueError('name must be 1-100 characters')
        return v


class SiteCreate(BaseModel):
    # Site codes are generated by the backend.  Keep the field optional for
    # backwards-compatible API clients, but do not require user input.
    site_code: Optional[str] = None
    site_name: str
    country: str = ''
    state_province: str = ''
    city: str = ''
    district: str = ''
    contact_name: str
    contact_phone: str
    contact_email: str
    timezone: str = 'Asia/Shanghai'
    address: str = ''
    status: str = 'active'
    tenant_id: str = 'tenant-default'

    @field_validator('site_name')
    @classmethod
    def validate_required(cls, v: str) -> str:
        v = v.strip()
        if not v or len(v) > 100:
            raise ValueError('value must be 1-100 characters')
        return v

    @field_validator('site_code')
    @classmethod
    def validate_optional_code(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = v.strip()
        if not v:
            return None
        if len(v) > 100:
            raise ValueError('site_code must be empty or 1-100 characters')
        return v

    @field_validator('contact_name')
    @classmethod
    def validate_contact_name(cls, v: str) -> str:
        return _contact_name(v, required=True) or ''

    @field_validator('contact_phone')
    @classmethod
    def validate_contact_phone(cls, v: str) -> str:
        return _contact_phone(v, required=True) or ''

    @field_validator('contact_email')
    @classmethod
    def validate_contact_email(cls, v: str) -> str:
        return _contact_email(v, required=True) or ''

    @model_validator(mode='after')
    def validate_phone_for_country(self):
        # When the site country is China, an international value must contain
        # the complete +86 prefix plus an 11-digit mobile number.  The
        # generic E.164 validator intentionally remains broader for other
        # countries, but must not admit a truncated +86 number here.
        if self.country in _CHINA_COUNTRY_VALUES and not _re.fullmatch(r'^(?:1[3-9]\d{9}|0\d{2,3}-?\d{7,8}|\+861[3-9]\d{9})$', self.contact_phone):
            raise ValueError('contact_phone must be a valid +86 Chinese mobile, landline, or international number')
        return self

    @field_validator('status')
    @classmethod
    def validate_status(cls, v: str) -> str:
        if v not in _SITE_STATUSES:
            raise ValueError(f'status must be one of {sorted(_SITE_STATUSES)}')
        return v


class SiteImportRequest(BaseModel):
    """Validated site rows submitted by the spreadsheet import workflow."""

    rows: List[SiteCreate] = Field(..., min_length=1, max_length=1000)


class SiteUpdate(BaseModel):
    site_code: Optional[str] = None
    site_name: Optional[str] = None
    country: Optional[str] = None
    state_province: Optional[str] = None
    city: Optional[str] = None
    district: Optional[str] = None
    contact_name: Optional[str] = None
    contact_phone: Optional[str] = None
    contact_email: Optional[str] = None
    timezone: Optional[str] = None
    address: Optional[str] = None
    status: Optional[str] = None
    tenant_id: Optional[str] = None

    @field_validator('status')
    @classmethod
    def validate_status(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        if v not in _SITE_STATUSES:
            raise ValueError(f'status must be one of {sorted(_SITE_STATUSES)}')
        return v

    @field_validator('contact_name')
    @classmethod
    def validate_contact_name(cls, v: Optional[str]) -> Optional[str]:
        return _contact_name(v, required=False)

    @field_validator('contact_phone')
    @classmethod
    def validate_contact_phone(cls, v: Optional[str]) -> Optional[str]:
        return _contact_phone(v, required=False)

    @field_validator('contact_email')
    @classmethod
    def validate_contact_email(cls, v: Optional[str]) -> Optional[str]:
        return _contact_email(v, required=False)


class VrfCreate(BaseModel):
    vrf_name: str
    rd: str = ''
    description: str = ''
    tenant_id: str = 'tenant-default'

    @field_validator('vrf_name')
    @classmethod
    def validate_name(cls, v: str) -> str:
        v = v.strip()
        if not v or len(v) > 100:
            raise ValueError('vrf_name must be 1-100 characters')
        return v


class VrfUpdate(BaseModel):
    vrf_name: Optional[str] = None
    rd: Optional[str] = None
    description: Optional[str] = None
    tenant_id: Optional[str] = None

    @field_validator('vrf_name')
    @classmethod
    def validate_name(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        v = v.strip()
        if not v or len(v) > 100:
            raise ValueError('vrf_name must be 1-100 characters')
        return v


class VlanCreate(BaseModel):
    vlan_id: int
    name: str
    site_id: Optional[str] = None
    status: str = 'active'
    tenant_id: str = 'tenant-default'

    @field_validator('vlan_id')
    @classmethod
    def validate_vlan_id(cls, v: int) -> int:
        if not (1 <= v <= 4094):
            raise ValueError('vlan_id must be between 1 and 4094')
        return v

    @field_validator('name')
    @classmethod
    def validate_name(cls, v: str) -> str:
        v = v.strip()
        if not v or len(v) > 100:
            raise ValueError('name must be 1-100 characters')
        return v


class VlanUpdate(BaseModel):
    vlan_id: Optional[int] = None
    name: Optional[str] = None
    site_id: Optional[str] = None
    status: Optional[str] = None
    tenant_id: Optional[str] = None

    @field_validator('vlan_id')
    @classmethod
    def validate_vlan_id(cls, v: Optional[int]) -> Optional[int]:
        if v is None:
            return v
        if not (1 <= v <= 4094):
            raise ValueError('vlan_id must be between 1 and 4094')
        return v


class VlanBusinessBindingCreate(BaseModel):
    site_id: str = ''
    vrf_id: str = ''
    vlan_id: int
    business_system: str
    department: str = ''
    owner: str = ''
    business_level: str = 'P3'
    status: str = 'active'
    description: str = ''

    @field_validator('vlan_id')
    @classmethod
    def validate_binding_vlan_id(cls, v: int) -> int:
        if not (1 <= v <= 4094):
            raise ValueError('vlan_id must be between 1 and 4094')
        return v

    @field_validator('business_system', 'department', 'owner', 'description')
    @classmethod
    def normalize_binding_text(cls, v: str) -> str:
        return str(v or '').strip()

    @field_validator('business_system')
    @classmethod
    def validate_business_system(cls, v: str) -> str:
        if not v or len(v) > 160:
            raise ValueError('business_system must be 1-160 characters')
        return v

    @field_validator('business_level')
    @classmethod
    def validate_business_level(cls, v: str) -> str:
        value = str(v or '').strip().upper()
        if value not in {'P1', 'P2', 'P3', 'P4'}:
            raise ValueError('business_level must be P1, P2, P3 or P4')
        return value

    @field_validator('status')
    @classmethod
    def validate_business_status(cls, v: str) -> str:
        value = str(v or '').strip().lower()
        if value not in {'active', 'planned', 'retired'}:
            raise ValueError('status must be active, planned or retired')
        return value


class VlanBusinessBindingUpdate(BaseModel):
    site_id: Optional[str] = None
    vrf_id: Optional[str] = None
    vlan_id: Optional[int] = None
    business_system: Optional[str] = None
    department: Optional[str] = None
    owner: Optional[str] = None
    business_level: Optional[str] = None
    status: Optional[str] = None
    description: Optional[str] = None

    @field_validator('vlan_id')
    @classmethod
    def validate_binding_vlan_id(cls, v: Optional[int]) -> Optional[int]:
        if v is not None and not (1 <= v <= 4094):
            raise ValueError('vlan_id must be between 1 and 4094')
        return v

    @field_validator('business_system', 'department', 'owner', 'description')
    @classmethod
    def normalize_binding_text(cls, v: Optional[str]) -> Optional[str]:
        return None if v is None else str(v).strip()

    @field_validator('business_system')
    @classmethod
    def validate_business_system(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and (not v or len(v) > 160):
            raise ValueError('business_system must be 1-160 characters')
        return v

    @field_validator('business_level')
    @classmethod
    def validate_business_level(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        value = v.strip().upper()
        if value not in {'P1', 'P2', 'P3', 'P4'}:
            raise ValueError('business_level must be P1, P2, P3 or P4')
        return value

    @field_validator('status')
    @classmethod
    def validate_business_status(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        value = v.strip().lower()
        if value not in {'active', 'planned', 'retired'}:
            raise ValueError('status must be active, planned or retired')
        return value


# ─── New IPAM Schemas (Prefix, Pool, VIP, Lease) ───────────────────

class AddressSpaceCreate(BaseModel):
    """Create an explicit Global address space or a mapping for an existing VRF."""

    model_config = ConfigDict(extra='forbid')

    name: str = Field(min_length=1, max_length=200)
    kind: Literal['global', 'vrf']
    vrf_id: Optional[str] = None

    @field_validator('name')
    @classmethod
    def normalize_address_space_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError('Address-space name is required')
        return normalized

    @field_validator('vrf_id')
    @classmethod
    def normalize_address_space_vrf(cls, value: Optional[str]) -> Optional[str]:
        normalized = (value or '').strip()
        return normalized or None

    @model_validator(mode='after')
    def validate_address_space_kind(self):
        if self.kind == 'global' and self.vrf_id:
            raise ValueError('Global address spaces must not reference a VRF')
        if self.kind == 'vrf' and not self.vrf_id:
            raise ValueError('VRF address spaces require a VRF')
        return self


class ResolvePrefixAddressSpaceRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    address_space_id: str = Field(min_length=1, max_length=200)
    expected_updated_at: str = Field(min_length=1, max_length=100)
    expected_revision: int = Field(ge=1)
    confirmed: bool = False

    @field_validator('address_space_id', 'expected_updated_at')
    @classmethod
    def normalize_resolution_fields(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError('Address-space resolution fields are required')
        return normalized


class MovePrefixAddressSpaceRequest(ResolvePrefixAddressSpaceRequest):
    """Confirm moving a mapped Prefix and its registered IPs to another space."""

    model_config = ConfigDict(extra='forbid')


class PrefixAddressSpaceBatchPreviewRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    ids: List[str] = Field(min_length=1, max_length=100)
    address_space_id: str = Field(min_length=1, max_length=200)

    @field_validator('ids')
    @classmethod
    def normalize_prefix_ids(cls, values: List[str]) -> List[str]:
        normalized = [str(value or '').strip() for value in values]
        if any(not value for value in normalized):
            raise ValueError('Prefix IDs must not be empty')
        if len(set(normalized)) != len(normalized):
            raise ValueError('Prefix IDs must not contain duplicates')
        return normalized

    @field_validator('address_space_id')
    @classmethod
    def normalize_batch_address_space_id(cls, value: str) -> str:
        normalized = str(value or '').strip()
        if not normalized:
            raise ValueError('Address-space ID is required')
        return normalized


class PrefixAddressSpaceBatchItem(BaseModel):
    model_config = ConfigDict(extra='forbid')

    prefix_id: str = Field(min_length=1, max_length=200)
    expected_updated_at: str = Field(min_length=1, max_length=100)
    expected_revision: StrictInt = Field(ge=1)

    @field_validator('prefix_id', 'expected_updated_at')
    @classmethod
    def normalize_batch_revision_fields(cls, value: str) -> str:
        normalized = str(value or '').strip()
        if not normalized:
            raise ValueError('Prefix revision fields are required')
        return normalized


class ResolvePrefixAddressSpaceBatchRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    address_space_id: str = Field(min_length=1, max_length=200)
    expected_target_revision: StrictInt = Field(ge=1)
    items: List[PrefixAddressSpaceBatchItem] = Field(min_length=1, max_length=100)
    confirmed: bool = False

    @field_validator('address_space_id')
    @classmethod
    def normalize_batch_target_id(cls, value: str) -> str:
        normalized = str(value or '').strip()
        if not normalized:
            raise ValueError('Address-space ID is required')
        return normalized

    @model_validator(mode='after')
    def require_unique_prefix_items(self):
        ids = [item.prefix_id for item in self.items]
        if len(set(ids)) != len(ids):
            raise ValueError('Prefix items must not contain duplicates')
        return self

class PrefixCreate(BaseModel):
    prefix: str
    address_space_id: Optional[str] = None
    vrf_id: Optional[str] = None
    vlan_id: Optional[str] = None
    site_id: Optional[str] = None
    tenant_id: Optional[str] = 'tenant-default'
    status: str = 'active'
    name: str = ''
    gateway: str = ''
    description: str = ''
    network_type: str = 'unclassified'
    gateway_device_id: Optional[str] = None
    gateway_interface_id: Optional[str] = None
    traceable: int = 1

    @field_validator('prefix')
    @classmethod
    def validate_prefix(cls, v: str) -> str:
        try:
            _ipaddress.ip_network(v, strict=False)
        except ValueError:
            raise ValueError('网段格式无效，请输入合法 CIDR（IPv4 如 10.1.1.0/24，IPv6 如 2001:db8::/64）')
        return v

    @field_validator('gateway')
    @classmethod
    def validate_gateway(cls, v: str) -> str:
        if v:
            try:
                _ipaddress.ip_address(v)
            except ValueError:
                raise ValueError('网关地址无效，请输入合法的 IP 地址（如 10.1.1.1 或 2001:db8::1）')
        return v


class PrefixUpdate(BaseModel):
    expected_revision: int = Field(ge=1)
    prefix: Optional[str] = None
    vrf_id: Optional[str] = None
    vlan_id: Optional[str] = None
    site_id: Optional[str] = None
    tenant_id: Optional[str] = None
    status: Optional[str] = None
    name: Optional[str] = None
    gateway: Optional[str] = None
    description: Optional[str] = None
    network_type: Optional[str] = None
    gateway_device_id: Optional[str] = None
    gateway_interface_id: Optional[str] = None
    traceable: Optional[int] = None


PrefixNetworkType = Literal[
    'management', 'server', 'user', 'user_access', 'network_service', 'unclassified',
    'wireless', 'voice', 'dmz', 'transit', 'loopback', 'wan', 'vpn', 'storage',
    'vip', 'p2p', 'container',
]


class BatchPrefixNetworkTypeUpdate(BaseModel):
    ids: List[str] = Field(min_length=1, max_length=500)
    network_type: PrefixNetworkType
    expected_revisions: dict[str, StrictInt]

    @field_validator('ids')
    @classmethod
    def validate_ids(cls, values: List[str]) -> List[str]:
        normalized = [value.strip() for value in values]
        if any(not value for value in normalized):
            raise ValueError('ids must contain non-empty prefix IDs')
        if len(set(normalized)) != len(normalized):
            raise ValueError('ids must not contain duplicates')
        return normalized

    @field_validator('expected_revisions')
    @classmethod
    def normalize_expected_revisions(cls, values: dict[str, int]) -> dict[str, int]:
        normalized: dict[str, int] = {}
        for prefix_id, revision in values.items():
            normalized_id = str(prefix_id or '').strip()
            if not normalized_id:
                raise ValueError('expected_revisions must use non-empty Prefix IDs')
            if normalized_id in normalized:
                raise ValueError('expected_revisions must not contain duplicate Prefix IDs')
            if revision < 1:
                raise ValueError('Prefix revisions must be positive integers')
            normalized[normalized_id] = revision
        return normalized

    @model_validator(mode='after')
    def require_revision_for_every_id(self):
        if set(self.expected_revisions) != set(self.ids):
            raise ValueError('expected_revisions must include every selected Prefix')
        return self


class BatchPrefixDeleteRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')

    ids: List[str] = Field(min_length=1, max_length=500)
    expected_revisions: dict[str, StrictInt]

    @field_validator('ids')
    @classmethod
    def validate_ids(cls, values: List[str]) -> List[str]:
        normalized = [value.strip() for value in values]
        if any(not value for value in normalized):
            raise ValueError('ids must contain non-empty prefix IDs')
        if len(set(normalized)) != len(normalized):
            raise ValueError('ids must not contain duplicates')
        return normalized

    @field_validator('expected_revisions')
    @classmethod
    def normalize_expected_revisions(cls, values: dict[str, int]) -> dict[str, int]:
        normalized: dict[str, int] = {}
        for prefix_id, revision in values.items():
            normalized_id = str(prefix_id or '').strip()
            if not normalized_id:
                raise ValueError('expected_revisions must use non-empty Prefix IDs')
            if normalized_id in normalized:
                raise ValueError('expected_revisions must not contain duplicate Prefix IDs')
            if revision < 1:
                raise ValueError('Prefix revisions must be positive integers')
            normalized[normalized_id] = revision
        return normalized

    @model_validator(mode='after')
    def require_revision_for_every_id(self):
        if set(self.expected_revisions) != set(self.ids):
            raise ValueError('expected_revisions must include every selected Prefix')
        return self


class IPPoolCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    name: str
    prefix_id: str
    start_ip: str
    end_ip: str
    management_mode: Literal['local_static', 'reserved', 'external_dhcp', 'external_other']
    allocation_allowed: bool
    description: str = ''
    status: str = 'active'
    mark_populated: bool = False
    mark_utilized: bool = False

    @field_validator('start_ip', 'end_ip')
    @classmethod
    def validate_ips(cls, v: str) -> str:
        return str(_ipaddress.ip_address(str(v or '').strip()))

    @model_validator(mode='after')
    def validate_management_policy(self):
        if self.management_mode != 'local_static' and self.allocation_allowed:
            raise ValueError('reserved and external pools must not allow local allocation')
        return self


class IPPoolUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    expected_revision: int = Field(ge=1)
    name: Optional[str] = None
    prefix_id: Optional[str] = None
    start_ip: Optional[str] = None
    end_ip: Optional[str] = None
    management_mode: Optional[Literal['local_static', 'reserved', 'external_dhcp', 'external_other']] = None
    allocation_allowed: Optional[bool] = None
    mark_populated: Optional[bool] = None
    mark_utilized: Optional[bool] = None
    description: Optional[str] = None
    status: Optional[str] = None

    @field_validator('start_ip', 'end_ip')
    @classmethod
    def validate_optional_ips(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return str(_ipaddress.ip_address(str(v).strip()))

    @model_validator(mode='after')
    def validate_management_policy(self):
        if (
            self.management_mode is not None
            and self.management_mode != 'local_static'
            and self.allocation_allowed is True
        ):
            raise ValueError('reserved and external pools must not allow local allocation')
        return self


class VIPCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    address: str
    vip_type: str
    prefix_id: str
    device_id: Optional[str] = None
    backup_device_id: Optional[str] = None
    interface_name: str = ''
    description: str = ''
    real_servers: str = ''
    status: str = 'active'

    @field_validator('address')
    @classmethod
    def validate_address(cls, v: str) -> str:
        value = str(v or '').strip()
        if '/' in value:
            raise ValueError('VIP address must be a host IP without a CIDR prefix length')
        return str(_ipaddress.ip_address(value))


class VIPUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    expected_revision: int = Field(ge=1)
    address: Optional[str] = None
    vip_type: Optional[str] = None
    prefix_id: Optional[str] = None
    device_id: Optional[str] = None
    backup_device_id: Optional[str] = None
    interface_name: Optional[str] = None
    description: Optional[str] = None
    real_servers: Optional[str] = None
    status: Optional[str] = None

    @field_validator('address')
    @classmethod
    def validate_optional_address(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        value = str(v).strip()
        if '/' in value:
            raise ValueError('VIP address must be a host IP without a CIDR prefix length')
        return str(_ipaddress.ip_address(value))


class DHCPLeaseCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    address: str
    mac_address: str
    pool_id: Optional[str] = None
    external_id: Optional[str] = None
    hostname: str = ''
    dhcp_server: str = ''
    lease_state: str = 'active'
    lease_start: str = ''
    lease_end: str = ''

    @field_validator('address')
    @classmethod
    def validate_address(cls, v: str) -> str:
        value = str(v or '').strip()
        if '/' in value:
            raise ValueError('Lease address must be a host IP without a CIDR prefix length')
        return str(_ipaddress.ip_address(value))

    @field_validator('mac_address')
    @classmethod
    def validate_mac(cls, v: str) -> str:
        return _normalize_mac(v) or ''


class DHCPLeaseUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    expected_revision: int = Field(ge=1)
    address: Optional[str] = None
    mac_address: Optional[str] = None
    pool_id: Optional[str] = None
    external_id: Optional[str] = None
    hostname: Optional[str] = None
    dhcp_server: Optional[str] = None
    lease_state: Optional[str] = None
    lease_start: Optional[str] = None
    lease_end: Optional[str] = None

    @field_validator('mac_address')
    @classmethod
    def validate_mac(cls, v: Optional[str]) -> Optional[str]:
        return _normalize_mac(v)

    @field_validator('address')
    @classmethod
    def validate_optional_address(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        value = str(v).strip()
        if '/' in value:
            raise ValueError('Lease address must be a host IP without a CIDR prefix length')
        return str(_ipaddress.ip_address(value))


class IPAMRoutingContextCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    device_id: str = Field(min_length=1)
    context_source: Literal['cli', 'snmp']
    context_type: Literal['vrf', 'global']
    local_context_key: str = Field(min_length=1)
    local_context_name: str = ''
    address_space_id: str = Field(min_length=1)

    @field_validator('device_id', 'local_context_key', 'address_space_id')
    @classmethod
    def trim_required_routing_context_values(cls, value: str) -> str:
        normalized = str(value or '').strip()
        if not normalized:
            raise ValueError('Routing-context identifiers must not be empty')
        return normalized

    @field_validator('local_context_name')
    @classmethod
    def trim_routing_context_name(cls, value: str) -> str:
        return str(value or '').strip()


class IPAMRoutingContextUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    expected_revision: StrictInt = Field(ge=1)
    address_space_id: Optional[str] = None
    local_context_name: Optional[str] = None
    status: Optional[Literal['active', 'disabled']] = None

    @field_validator('address_space_id')
    @classmethod
    def trim_optional_address_space_id(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError('address_space_id must not be empty')
        return normalized

    @field_validator('local_context_name')
    @classmethod
    def trim_optional_routing_context_name(cls, value: Optional[str]) -> Optional[str]:
        return None if value is None else value.strip()

    @model_validator(mode='after')
    def require_an_update_field(self):
        if not self.model_fields_set.intersection({'address_space_id', 'local_context_name', 'status'}):
            raise ValueError('At least one routing-context field must be updated')
        return self


class IPAMFHRPGroupCreate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    address_space_id: str = Field(min_length=1)
    group_type: Literal['fhrp', 'anycast']
    protocol: Literal['hsrp', 'vrrp', 'anycast']
    group_id: str = Field(min_length=1, max_length=100)
    address_family: Literal[4, 6]
    display_name: str = Field(default='', max_length=200)
    status: Literal['active', 'disabled'] = 'active'

    @field_validator('address_space_id', 'group_id')
    @classmethod
    def trim_required_fhrp_values(cls, value: str) -> str:
        normalized = str(value or '').strip()
        if not normalized:
            raise ValueError('FHRP group identifiers must not be empty')
        return normalized

    @field_validator('display_name')
    @classmethod
    def trim_fhrp_display_name(cls, value: str) -> str:
        return str(value or '').strip()

    @model_validator(mode='after')
    def validate_group_protocol(self):
        if self.group_type == 'fhrp' and self.protocol not in {'hsrp', 'vrrp'}:
            raise ValueError('FHRP groups require the HSRP or VRRP protocol')
        if self.group_type == 'anycast' and self.protocol != 'anycast':
            raise ValueError('Anycast groups require protocol=anycast')
        return self


class IPAMFHRPGroupUpdate(BaseModel):
    model_config = ConfigDict(extra='forbid')

    expected_revision: StrictInt = Field(ge=1)
    group_type: Optional[Literal['fhrp', 'anycast']] = None
    protocol: Optional[Literal['hsrp', 'vrrp', 'anycast']] = None
    group_id: Optional[str] = Field(default=None, min_length=1, max_length=100)
    address_family: Optional[Literal[4, 6]] = None
    display_name: Optional[str] = Field(default=None, max_length=200)
    status: Optional[Literal['active', 'disabled']] = None

    @field_validator('group_id')
    @classmethod
    def trim_optional_fhrp_group_id(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError('FHRP group id must not be empty')
        return normalized

    @field_validator('display_name')
    @classmethod
    def trim_optional_fhrp_display_name(cls, value: Optional[str]) -> Optional[str]:
        return value.strip() if value is not None else None

    @model_validator(mode='after')
    def validate_update_fields(self):
        update_fields = self.model_fields_set - {'expected_revision'}
        if not update_fields or all(getattr(self, field_name) is None for field_name in update_fields):
            raise ValueError('At least one FHRP group field must be updated')
        if any(getattr(self, field_name) is None for field_name in update_fields):
            raise ValueError('FHRP group update fields must not be null')
        if self.group_type == 'fhrp' and self.protocol == 'anycast':
            raise ValueError('FHRP groups require the HSRP or VRRP protocol')
        if self.group_type == 'anycast' and self.protocol not in {None, 'anycast'}:
            raise ValueError('Anycast groups require protocol=anycast')
        if self.protocol == 'anycast' and self.group_type not in {None, 'anycast'}:
            raise ValueError('Anycast protocol requires group_type=anycast')
        if self.protocol in {'hsrp', 'vrrp'} and self.group_type == 'anycast':
            raise ValueError('Anycast groups require protocol=anycast')
        return self


class IPAMFHRPGroupMemberAdd(BaseModel):
    model_config = ConfigDict(extra='forbid')

    expected_revision: StrictInt = Field(ge=1)
    device_id: str = Field(min_length=1)
    interface_name: str = Field(min_length=1, max_length=200)
    interface_id: Optional[str] = Field(default=None, min_length=1)
    role: Optional[str] = Field(default=None, max_length=80)
    priority: Optional[StrictInt] = Field(default=None, ge=0, le=255)
    status: Literal['active', 'disabled'] = 'active'

    @field_validator('device_id', 'interface_name', 'interface_id')
    @classmethod
    def trim_required_member_identity(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError('FHRP member device and interface identifiers must not be empty')
        return normalized

    @field_validator('role')
    @classmethod
    def trim_member_role(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None


class IPAMFHRPVIPAttach(BaseModel):
    model_config = ConfigDict(extra='forbid')

    expected_revision: StrictInt = Field(ge=1)
    vip_id: str = Field(min_length=1)

    @field_validator('vip_id')
    @classmethod
    def trim_vip_id(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError('VIP id must not be empty')
        return normalized


class IPAMFHRPGroupMemberResponse(BaseModel):
    id: str
    group_id: str
    device_id: str
    device_name: str
    interface_id: Optional[str] = None
    interface_name: str
    normalized_interface_name: str
    role: Optional[str] = None
    priority: Optional[int] = None
    status: str
    revision: int
    created_at: str
    updated_at: str


class IPAMFHRPGroupMemberAddResponse(IPAMFHRPGroupMemberResponse):
    group_revision: int


class IPAMFHRPVIPResponse(BaseModel):
    vip_id: str
    address: str
    vip_type: str
    status: str
    address_space_id: str
    tenant_id: str
    prefix_id: str
    revision: int
    linked_at: str


class IPAMFHRPVIPAttachResponse(BaseModel):
    id: str
    group_id: str
    vip_id: str
    address: str
    vip_type: str
    group_revision: int


class IPAMFHRPRelationMutationResponse(BaseModel):
    ok: bool
    id: Optional[str] = None
    group_id: Optional[str] = None
    vip_id: Optional[str] = None
    group_revision: int


class IPAMFHRPGroupResponse(BaseModel):
    id: str
    security_tenant_id: str
    address_space_id: str
    address_space_name: str
    group_type: str
    protocol: str
    group_id: str
    address_family: int
    display_name: str
    status: str
    revision: int
    created_at: str
    updated_at: str
    members: list[IPAMFHRPGroupMemberResponse] = Field(default_factory=list)
    vips: list[IPAMFHRPVIPResponse] = Field(default_factory=list)


class IPAMFHRPGroupListItem(BaseModel):
    id: str
    security_tenant_id: str
    address_space_id: str
    address_space_name: str
    group_type: str
    protocol: str
    group_id: str
    address_family: int
    display_name: str
    status: str
    revision: int
    created_at: str
    updated_at: str


class IPAMFHRPGroupListResponse(BaseModel):
    items: list[IPAMFHRPGroupListItem] = Field(default_factory=list)
    total: int
    page: int
    page_size: int
    total_pages: int
