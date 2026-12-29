from datetime import datetime
import ipaddress as _ipaddress
import math as _math
import re as _re
from typing import Annotated, List, Literal, Optional
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator
# ─── Shared Constants & Validator Helpers ───────────────
_MAC_RE = _re.compile(r'^([0-9a-fA-F]{2}[:\-]){5}[0-9a-fA-F]{2}$')
_SCOPE_TYPES = {'all', 'site', 'role', 'device', 'devices', 'ip', 'tags'}
_IP_STATUSES = ('active', 'reserved', 'deprecated')
_TAG_CATEGORIES = {'business', 'environment', 'network_zone', 'operations', 'security', 'project', 'lifecycle', 'technology'}
_RACK_POSITIONS = {'front', 'rear', 'full_depth', 'left_side', 'right_side', 'unknown'}
_RACK_MOUNT_KINDS = {'u_mount', 'zero_u', 'side_mount', 'floor', 'unknown'}
_RACK_PLACEMENT_STATUSES = {'confirmed', 'estimated', 'unknown', 'invalid'}
_RACK_PLACEMENT_SOURCES = {'manual', 'asset_import', 'legacy_rack_device', 'legacy_asset', 'discovery', 'migration'}
_RACK_DIMENSION_STATUSES = {'confirmed', 'estimated', 'unknown', 'pending_verification'}
_RACK_DEVICE_ROLES = {'switch', 'router', 'firewall', 'server', 'storage', 'pdu', 'ups', 'patch_panel', 'other'}
_RACK_STATUSES = {'active', 'planned', 'decommissioned'}
_RACK_DEVICE_STATUSES = {'active', 'offline', 'planned', 'maintenance'}
_RACK_MOUNT_POLICIES = {'front_only', 'front_rear', 'full_depth'}
_STACK_MEMBER_ROLES = {'master', 'standby', 'member', 'unknown'}
_STACK_MEMBER_IDENTITY_STATUSES = {'confirmed', 'pending_verification', 'sn_conflict'}
_CREDENTIAL_TYPES = {'ssh_password', 'ssh_key', 'snmpv2', 'snmpv3', 'api_token'}
_CREDENTIAL_ACCOUNT_ROLES = {'normal', 'admin', 'shared', 'unbound'}
_SITE_STATUSES = {'active', 'planned', 'staging', 'decommissioned', 'offline'}
_CONTACT_NAME_RE = _re.compile(r"^[\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z· .'-]{1,49}$")
_CONTACT_PHONE_RE = _re.compile(r"^(?:1[3-9]\d{9}|0\d{2,3}-?\d{7,8}|\+?[1-9]\d{6,14})$")
_CONTACT_PHONE_INTERNATIONAL_RE = _re.compile(r"^\+[1-9]\d{7,14}$")
_CHINA_COUNTRY_VALUES = {'', '中国', 'China', 'CN'}
_CHINA_PHONE_RE = _re.compile(r'^(?:1[3-9]\d{9}|0\d{2,3}-?\d{7,8}|\+861[3-9]\d{9})$')
_CONTACT_EMAIL_RE = _re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]{2,}$")
PrefixNetworkType = Literal[
    'management', 'server', 'user', 'user_access', 'network_service', 'unclassified',
    'wireless', 'voice', 'dmz', 'transit', 'loopback', 'wan', 'vpn', 'storage',
    'vip', 'p2p', 'container',
]

def _normalize_mac(v: Optional[str]) -> Optional[str]:
    if not v:
        return v
    clean = _re.sub(r'[^0-9a-fA-F]', '', v)
    if len(clean) != 12:
        raise ValueError('Invalid MAC address format (expected XX:XX:XX:XX:XX:XX)')
    return ':'.join(clean[i:i + 2].lower() for i in range(0, 12, 2))

def _v_ip(v: Optional[str], *, strip: bool = True, allow_empty: bool = False,
          no_cidr_label: Optional[str] = None, canonical: bool = False, err_msg: Optional[str] = None) -> Optional[str]:
    if v is None:
        return None
    s = v.strip() if strip else v
    if allow_empty and not s:
        return s
    if no_cidr_label and '/' in s:
        raise ValueError(f'{no_cidr_label} must be a host IP without a CIDR prefix length')
    try:
        parsed = _ipaddress.ip_address(s)
    except ValueError:
        raise ValueError(err_msg or f'Invalid IP address: {s}')
    return str(parsed) if canonical else s

def _v_enum(v: Optional[str], allowed, msg: str, *, mode: Optional[str] = None, allow_empty: bool = False) -> Optional[str]:
    if v is None:
        return None
    s = v.strip() if mode else v
    if mode == 'lower':
        s = s.lower()
    elif mode == 'upper':
        s = s.upper()
    if allow_empty and not s:
        return s
    if s not in allowed:
        raise ValueError(msg)
    return s

def _v_str(v: Optional[str], label: str, max_len: int) -> Optional[str]:
    if v is None:
        return None
    s = v.strip()
    if not s or len(s) > max_len:
        raise ValueError(f'{label} must be 1-{max_len} characters')
    return s

def _v_nonempty(v: Optional[str], msg: str) -> Optional[str]:
    if v is None:
        return None
    s = str(v).strip()
    if not s:
        raise ValueError(msg)
    return s

def _v_range(v: Optional[int], lo: Optional[int], hi: Optional[int], msg: str) -> Optional[int]:
    if v is None:
        return None
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        raise ValueError(msg)
    return v

def _v_unique_ids(values: List[str], empty_msg: str, dup_msg: str) -> List[str]:
    normalized = [str(v or '').strip() for v in values]
    if any(not v for v in normalized):
        raise ValueError(empty_msg)
    if len(set(normalized)) != len(normalized):
        raise ValueError(dup_msg)
    return normalized

def _validate_contact(value: Optional[str], field: str, regex, max_len: int, err: str, *, required: bool) -> Optional[str]:
    if value is None:
        if required:
            raise ValueError(f'{field} is required')
        return value
    s = value.strip()
    if not s:
        if required:
            raise ValueError(f'{field} is required')
        return ''
    if len(s) > max_len or not regex.fullmatch(s):
        raise ValueError(err)
    return s

def _contact_name(value: Optional[str], *, required: bool) -> Optional[str]:
    return _validate_contact(value, 'contact_name', _CONTACT_NAME_RE, 50, 'contact_name must be 2-50 Chinese or English letters', required=required)

def _contact_phone(value: Optional[str], *, required: bool, international_required: bool = False) -> Optional[str]:
    s = _validate_contact(value, 'contact_phone', _CONTACT_PHONE_RE, 32, 'contact_phone must be an 11-digit mobile, valid landline, or international number', required=required)
    if s and international_required and not _CONTACT_PHONE_INTERNATIONAL_RE.fullmatch(s):
        raise ValueError('contact_phone must include an international country calling code, for example +8613800000000')
    return s

def _contact_email(value: Optional[str], *, required: bool) -> Optional[str]:
    return _validate_contact(value, 'contact_email', _CONTACT_EMAIL_RE, 254, 'contact_email must be a valid email address', required=required)

def _v_finite(v: float | None) -> float | None:
    if v is not None and not _math.isfinite(v):
        raise ValueError('threshold must be a finite number')
    return v

def _v_cidr(v: str) -> str:
    try:
        _ipaddress.ip_network(v, strict=False)
    except ValueError:
        raise ValueError('网段格式无效，请输入合法 CIDR（IPv4 如 10.1.1.0/24，IPv6 如 2001:db8::/64）')
    return v

def _v_tag_code(v: str) -> str:
    s = v.strip().lower()
    if not s or len(s) > 96:
        raise ValueError('code must be 1-96 characters')
    if not _re.match(r'^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$', s):
        raise ValueError('code must start with a-z and use lowercase letters, digits, dot, dash or underscore')
    return s

def _v_opt_site_code(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    s = v.strip()
    if not s:
        return None
    if len(s) > 100:
        raise ValueError('site_code must be empty or 1-100 characters')
    return s
# Reusable Annotated types
_RawIp = Annotated[str, AfterValidator(lambda v: (_ipaddress.ip_address(v), v)[1])]
_OptRawIp = Annotated[Optional[str], AfterValidator(lambda v: (_ipaddress.ip_address(v), v)[1] if v else v)]
_EmptyRawIp = Annotated[str, AfterValidator(lambda v: (_ipaddress.ip_address(v), v)[1] if v else v)]
_IpStr = Annotated[str, AfterValidator(lambda v: _v_ip(v))]
_CanonIp = Annotated[str, AfterValidator(lambda v: _v_ip(str(v or ''), canonical=True))]
_OptCanonIp = Annotated[Optional[str], AfterValidator(lambda v: _v_ip(v, canonical=True))]
_VipIp = Annotated[str, AfterValidator(lambda v: _v_ip(str(v or ''), no_cidr_label='VIP address', canonical=True))]
_OptVipIp = Annotated[Optional[str], AfterValidator(lambda v: _v_ip(v, no_cidr_label='VIP address', canonical=True))]
_LeaseIp = Annotated[str, AfterValidator(lambda v: _v_ip(str(v or ''), no_cidr_label='Lease address', canonical=True))]
_OptLeaseIp = Annotated[Optional[str], AfterValidator(lambda v: _v_ip(v, no_cidr_label='Lease address', canonical=True))]
_MacStr = Annotated[str, AfterValidator(lambda v: _normalize_mac(v) or '')]
_OptMacStr = Annotated[Optional[str], AfterValidator(_normalize_mac)]
_IpStatus = Annotated[str, AfterValidator(lambda v: _v_enum(v, _IP_STATUSES, 'status must be one of: active, reserved, deprecated'))]
_OptIpStatus = Annotated[Optional[str], AfterValidator(lambda v: _v_enum(v, _IP_STATUSES, 'status must be one of: active, reserved, deprecated', allow_empty=True))]
_ScopeType = Annotated[str, AfterValidator(lambda v: _v_enum(v, _SCOPE_TYPES, f'scope_type must be one of {_SCOPE_TYPES}'))]
_TrimStr = Annotated[str, AfterValidator(lambda v: str(v or '').strip())]
_OptTrimStr = Annotated[Optional[str], AfterValidator(lambda v: None if v is None else str(v).strip())]
_VlanId = Annotated[int, AfterValidator(lambda v: _v_range(v, 1, 4094, 'vlan_id must be between 1 and 4094'))]
_OptVlanId = Annotated[Optional[int], AfterValidator(lambda v: _v_range(v, 1, 4094, 'vlan_id must be between 1 and 4094'))]
_Name64 = Annotated[str, AfterValidator(lambda v: _v_str(v, 'name', 64))]
_Name100 = Annotated[str, AfterValidator(lambda v: _v_str(v, 'name', 100))]
_OptName100 = Annotated[Optional[str], AfterValidator(lambda v: _v_str(v, 'name', 100))]
_Name128 = Annotated[str, AfterValidator(lambda v: _v_str(v, 'name', 128))]
_TotalU = Annotated[int, AfterValidator(lambda v: _v_range(v, 1, 60, 'total_u must be between 1 and 60'))]
_MountPolicy = Annotated[str, AfterValidator(lambda v: _v_enum(v, _RACK_MOUNT_POLICIES, f'mount_policy must be one of {_RACK_MOUNT_POLICIES}'))]
_OptMountPolicy = Annotated[Optional[str], AfterValidator(lambda v: _v_enum(v, _RACK_MOUNT_POLICIES, f'mount_policy must be one of {_RACK_MOUNT_POLICIES}'))]
_PlacementStrategy = Annotated[str, AfterValidator(lambda v: _v_enum(v, ('bottom_first', 'top_first'), "placement_strategy must be either 'bottom_first' or 'top_first'"))]
_OptPlacementStrategy = Annotated[Optional[str], AfterValidator(lambda v: _v_enum(v, ('bottom_first', 'top_first'), "placement_strategy must be either 'bottom_first' or 'top_first'"))]
_DepthClass = Annotated[str, AfterValidator(lambda v: _v_enum(v, {'half', 'full', 'unknown'}, "depth_class must be one of {'half', 'full', 'unknown'}"))]
_OptDepthClass = Annotated[Optional[str], AfterValidator(lambda v: _v_enum(v, {'half', 'full', 'unknown'}, "depth_class must be one of {'half', 'full', 'unknown'}"))]
_DimStatus = Annotated[str, AfterValidator(lambda v: _v_enum(v, _RACK_DIMENSION_STATUSES, f'dimension_status must be one of {_RACK_DIMENSION_STATUSES}'))]
_OptDimStatus = Annotated[Optional[str], AfterValidator(lambda v: _v_enum(v, _RACK_DIMENSION_STATUSES, f'dimension_status must be one of {_RACK_DIMENSION_STATUSES}'))]
_MountKind = Annotated[str, AfterValidator(lambda v: _v_enum(v, _RACK_MOUNT_KINDS, f'default_mount_kind must be one of {_RACK_MOUNT_KINDS}'))]
_OptDefaultMountKind = Annotated[Optional[str], AfterValidator(lambda v: _v_enum(v, _RACK_MOUNT_KINDS, f'default_mount_kind must be one of {_RACK_MOUNT_KINDS}'))]
_OptMountKind = Annotated[Optional[str], AfterValidator(lambda v: _v_enum(v, _RACK_MOUNT_KINDS, f'mount_kind must be one of {_RACK_MOUNT_KINDS}'))]
_PosStr = Annotated[str, AfterValidator(lambda v: _v_enum(v, _RACK_POSITIONS, f'position must be one of {_RACK_POSITIONS}'))]
_OptPosStr = Annotated[Optional[str], AfterValidator(lambda v: _v_enum(v, _RACK_POSITIONS, f'position must be one of {_RACK_POSITIONS}'))]
_OptPlacementStatus = Annotated[Optional[str], AfterValidator(lambda v: _v_enum(v, _RACK_PLACEMENT_STATUSES, f'placement_status must be one of {_RACK_PLACEMENT_STATUSES}'))]
_PlacementSource = Annotated[str, AfterValidator(lambda v: _v_enum(v, _RACK_PLACEMENT_SOURCES, f'placement_source must be one of {_RACK_PLACEMENT_SOURCES}'))]
_OptPlacementSource = Annotated[Optional[str], AfterValidator(lambda v: _v_enum(v, _RACK_PLACEMENT_SOURCES, f'placement_source must be one of {_RACK_PLACEMENT_SOURCES}'))]
_OptStartU = Annotated[Optional[int], AfterValidator(lambda v: _v_range(v, 1, None, 'start_u must be >= 1'))]
_OptHeightU = Annotated[Optional[int], AfterValidator(lambda v: _v_range(v, 1, None, 'height_u must be >= 1 when provided'))]
_OptPosDim = Annotated[Optional[int], AfterValidator(lambda v: _v_range(v, 1, None, 'dimensions must be positive when provided'))]
_ParseType = Annotated[str, AfterValidator(lambda v: _v_enum(v, {'numeric', 'count', 'diff', 'status'}, 'parse_type must be numeric, count, diff, or status', mode='lower'))]
_OptParseType = Annotated[str | None, AfterValidator(lambda v: _v_enum(v, {'numeric', 'count', 'diff', 'status'}, 'parse_type must be numeric, count, diff, or status', mode='lower'))]
_ThreshDir = Annotated[str, AfterValidator(lambda v: _v_enum(v, {'above', 'below'}, 'threshold_direction must be above or below', mode='lower'))]
_OptThreshDir = Annotated[str | None, AfterValidator(lambda v: _v_enum(v, {'above', 'below'}, 'threshold_direction must be above or below', mode='lower'))]
_OptFinite = Annotated[float | None, AfterValidator(_v_finite)]
_CredName = Annotated[str, AfterValidator(lambda v: _v_str(v, 'credential_name', 100))]
_OptCredName = Annotated[Optional[str], AfterValidator(lambda v: _v_str(v, 'credential_name', 100))]
_CredType = Annotated[str, AfterValidator(lambda v: _v_enum(v, _CREDENTIAL_TYPES, f'credential_type must be one of {sorted(_CREDENTIAL_TYPES)}', mode='strip'))]
_OptCredType = Annotated[Optional[str], AfterValidator(lambda v: _v_enum(v, _CREDENTIAL_TYPES, f'credential_type must be one of {sorted(_CREDENTIAL_TYPES)}', mode='strip'))]
_CredRole = Annotated[str, AfterValidator(lambda v: _v_enum(v, _CREDENTIAL_ACCOUNT_ROLES, f'account_role must be one of {sorted(_CREDENTIAL_ACCOUNT_ROLES)}', mode='lower'))]
_OptCredRole = Annotated[Optional[str], AfterValidator(lambda v: _v_enum(v, _CREDENTIAL_ACCOUNT_ROLES, f'account_role must be one of {sorted(_CREDENTIAL_ACCOUNT_ROLES)}', mode='lower'))]
_SiteStatus = Annotated[str, AfterValidator(lambda v: _v_enum(v, _SITE_STATUSES, f'status must be one of {sorted(_SITE_STATUSES)}'))]
_OptSiteStatus = Annotated[Optional[str], AfterValidator(lambda v: _v_enum(v, _SITE_STATUSES, f'status must be one of {sorted(_SITE_STATUSES)}'))]
_VrfName = Annotated[str, AfterValidator(lambda v: _v_str(v, 'vrf_name', 100))]
_OptVrfName = Annotated[Optional[str], AfterValidator(lambda v: _v_str(v, 'vrf_name', 100))]
_BizSys = Annotated[str, AfterValidator(lambda v: _v_str(v, 'business_system', 160))]
_OptBizSys = Annotated[Optional[str], AfterValidator(lambda v: _v_str(v, 'business_system', 160))]
_BizLevel = Annotated[str, AfterValidator(lambda v: _v_enum(v, {'P1', 'P2', 'P3', 'P4'}, 'business_level must be P1, P2, P3 or P4', mode='upper'))]
_OptBizLevel = Annotated[Optional[str], AfterValidator(lambda v: _v_enum(v, {'P1', 'P2', 'P3', 'P4'}, 'business_level must be P1, P2, P3 or P4', mode='upper'))]
_BizStatus = Annotated[str, AfterValidator(lambda v: _v_enum(v, {'active', 'planned', 'retired'}, 'status must be active, planned or retired', mode='lower'))]
_OptBizStatus = Annotated[Optional[str], AfterValidator(lambda v: _v_enum(v, {'active', 'planned', 'retired'}, 'status must be active, planned or retired', mode='lower'))]

class _StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid')
# ─── Core Device / Job Schemas ──────────────────────────

class DeviceBase(BaseModel):
    hostname: str
    ip_address: str
    platform: str
    username: str
    ssh_algorithm_profile: str = 'auto'

class DeviceCreate(DeviceBase):
    password: str

class Device(DeviceBase):
    model_config = ConfigDict(from_attributes=True)
    id: int
    created_at: str

class JobBase(BaseModel):
    device_id: int
    task_name: str

class Job(JobBase):
    model_config = ConfigDict(from_attributes=True)
    id: int
    status: str
    created_at: str
    completed_at: Optional[str] = None
    logs: Optional[str] = None
# ─── IPAM Schemas ───────────────────────────────────────

class SubnetCreate(BaseModel):
    name: str = ''
    network: _RawIp
    prefix_len: Annotated[int, AfterValidator(lambda v: _v_range(v, 1, 128, 'prefix_len must be between 1 and 128'))]
    vlan_id: Optional[int] = None
    vlan_name: str = ''
    gateway: _EmptyRawIp = ''
    description: str = ''
    site: str = ''

class SubnetUpdate(BaseModel):
    name: Optional[str] = None
    vlan_id: Optional[int] = None
    vlan_name: Optional[str] = None
    gateway: _OptRawIp = None
    description: Optional[str] = None
    site: Optional[str] = None
    status: _OptIpStatus = None

class IPAddressCreate(BaseModel):
    address: _RawIp
    pool_id: Optional[str] = None
    hostname: str = ''
    device_id: str = ''
    interface_id: str = ''
    interface_name: str = ''
    mac_address: _MacStr = ''
    device_type: str = ''
    purpose: str = ''
    description: str = ''
    info_point: str = Field(default='', max_length=128)
    department: str = Field(default='', max_length=128)
    owner: str = Field(default='', max_length=128)
    status: _IpStatus = 'active'
    expires_at: str = ''

class IPAddressUpdate(BaseModel):
    expected_revision: int = Field(ge=1)
    pool_id: Optional[str] = None
    hostname: Optional[str] = None
    device_id: Optional[str] = None
    interface_id: Optional[str] = None
    interface_name: Optional[str] = None
    mac_address: _OptMacStr = None
    device_type: Optional[str] = None
    purpose: Optional[str] = None
    description: Optional[str] = None
    info_point: Optional[str] = Field(default=None, max_length=128)
    department: Optional[str] = Field(default=None, max_length=128)
    owner: Optional[str] = Field(default=None, max_length=128)
    status: _OptIpStatus = None
    expires_at: Optional[str] = None

class IPAddressBatchImportRow(BaseModel):
    row_number: Optional[int] = Field(default=None, ge=1)
    address: str = ''
    info_point: Optional[str] = None
    department: Optional[str] = None
    owner: Optional[str] = None
    hostname: Optional[str] = None
    interface_name: Optional[str] = None
    mac_address: Optional[str] = None
    description: Optional[str] = None

class IPAddressBatchImportRequest(BaseModel):
    prefix_id: str = ''
    create_missing: bool = False
    dry_run: bool = True
    rows: list[IPAddressBatchImportRow] = Field(min_length=1, max_length=2000)

class IPAMDiscoveryRegistrationRequest(BaseModel):
    observation_id: str
    subnet_id: str
    expected_observed_at: str
    confirmed_scope: bool = False

class IPAMDiscoveryMACCalibrationRequest(BaseModel):
    observation_id: str
    ipam_address_id: str
    expected_observed_at: str
    expected_mac_address: _MacStr = ''
    confirmed: bool = False
# ─── IP Locator & Connectivity Schemas ──────────────────

class IPLocateRequest(BaseModel):
    ip: _IpStr
    force_refresh: bool = False

class IPLocatorRunRequest(BaseModel):
    """Request contract for the bounded four-stage CLI locator."""
    ip: _IpStr
    start_device_id: _TrimStr = ''
    site_id: _TrimStr = ''
    network_domain_id: _TrimStr = ''
    vrf: _TrimStr = 'default'
    force_refresh: bool = False

class ConnectivityProbeRequest(BaseModel):
    target: _IpStr
    tests: Annotated[list[str], AfterValidator(lambda v: [t for t in v if t in {'ping', 'tcp', 'traceroute'}])] = ['ping', 'tcp', 'traceroute']
    tcp_ports: Annotated[list[int], AfterValidator(lambda v: [p for p in v if 1 <= p <= 65535][:10])] = [22, 80, 443]
    source_device_id: int | None = None
    source_interface: str = ''
    ping_count: Annotated[int, AfterValidator(lambda v: max(1, min(v, 10)))] = 4
# ─── Inspection 巡检 ────────────────────────────────────

class InspectionRunRequest(BaseModel):
    scope_type: _ScopeType = 'all'
    scope_filter: str = ''
    use_admin_creds: bool = False

class InspectionScheduleCreate(BaseModel):
    name: str
    scheduled_at: str
    expires_at: str = ''
    cron_expr: str = ''
    scope_type: _ScopeType = 'all'
    scope_filter: str = ''
    description: str = ''
    check_items: list[str] = []
    use_admin_creds: bool = False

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

class InspectionItemBase(BaseModel):
    name: str
    name_zh: str
    category: str
    check_key: str
    description: str = ''
    method: str = 'SNMP'
    command: str = ''
    script_id: str = ''
    warning_threshold: _OptFinite = None
    critical_threshold: _OptFinite = None
    parse_type: _ParseType = 'numeric'
    expected_value: str = ''
    unit: str = ''
    threshold_direction: _ThreshDir = 'above'
    vendor: str = ''
    oid: str = ''
    use_admin_creds: bool = False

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
    warning_threshold: _OptFinite = None
    critical_threshold: _OptFinite = None
    parse_type: _OptParseType = None
    expected_value: str | None = None
    unit: str | None = None
    threshold_direction: _OptThreshDir = None
    vendor: str | None = None
    oid: str | None = None
    use_admin_creds: bool | None = None

class InspectionItem(InspectionItemBase):
    id: str
    created_at: str
    updated_at: str
# ─── Tag 标签系统 ───────────────────────────────────────

class TagDefinitionCreate(BaseModel):
    category: Annotated[str, AfterValidator(lambda v: _v_enum(v, _TAG_CATEGORIES, f'category must be one of {_TAG_CATEGORIES}'))]
    code: Annotated[str, AfterValidator(_v_tag_code)]
    label: str
    label_zh: str = ''
    color: str = ''
    icon: str = ''
    description: str = ''
    resource_types: List[str] = ['device']
    exclusive_group: str = ''
    priority: int = 0
    sort_order: int = 0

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
# ─── Rack Management 机柜管理 ───────────────────────────

class RackCreate(BaseModel):
    name: _Name64
    datacenter: str = ''
    floor: str = ''
    room: str = ''
    row: str = ''
    total_u: _TotalU = 42
    description: str = ''
    status: Annotated[str, AfterValidator(lambda v: _v_enum(v, _RACK_STATUSES, f'status must be one of {_RACK_STATUSES}'))] = 'active'
    power_capacity_watts: int = Field(default=0, ge=0, le=1000000)
    placement_strategy: _PlacementStrategy = 'bottom_first'
    rack_type_id: Optional[str] = ''
    width_mm: Optional[int] = Field(default=600, gt=0, le=5000)
    depth_mm: Optional[int] = Field(default=1000, gt=0, le=5000)
    allow_front_rear_mount: Optional[bool] = True
    mount_policy: _OptMountPolicy = None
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
    power_capacity_w: Optional[int] = Field(default=5000, ge=0, le=1000000)
    current_power_w: Optional[int] = 0
    power_utilization: Optional[float] = 0.0
    max_weight_kg: Optional[int] = Field(default=None, ge=0, le=100000)
    current_weight_kg: Optional[int] = 0
    cooling_zone: Optional[str] = ''
    remarks: Optional[str] = ''

class RackUpdate(BaseModel):
    name: Optional[str] = None
    datacenter: Optional[str] = None
    floor: Optional[str] = None
    room: Optional[str] = None
    row: Optional[str] = None
    total_u: Optional[int] = None
    description: Optional[str] = None
    status: Optional[str] = None
    power_capacity_watts: Optional[int] = None
    placement_strategy: _OptPlacementStrategy = None
    rack_type_id: Optional[str] = None
    width_mm: Optional[int] = None
    depth_mm: Optional[int] = None
    allow_front_rear_mount: Optional[bool] = None
    mount_policy: _OptMountPolicy = None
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

class RackTypeCreate(BaseModel):
    name: _Name64
    vendor: str = ''
    model: str = ''
    total_u: _TotalU = 42
    width_mm: int = 600
    depth_mm: int = 1000
    max_weight_kg: int = 0
    power_capacity_watts: int = 0
    allow_front_rear_mount: bool = True
    mount_policy: _MountPolicy = 'front_rear'
    description: str = ''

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
    mount_policy: _OptMountPolicy = None
    description: Optional[str] = None

class DeviceTypeCreate(BaseModel):
    model: Annotated[str, AfterValidator(lambda v: _v_str(v, 'model', 128))]
    vendor: str = ''
    u_height: Annotated[int, AfterValidator(lambda v: _v_range(v, 0, 20, 'u_height must be between 0 and 20'))] = 1
    device_role: Annotated[str, AfterValidator(lambda v: _v_enum(v, _RACK_DEVICE_ROLES, f'device_role must be one of {_RACK_DEVICE_ROLES}'))] = 'switch'
    is_full_depth: bool = True
    description: str = ''
    power_watts: int = 0
    depth_class: _DepthClass = 'unknown'
    width_mm: _OptPosDim = None
    depth_mm: _OptPosDim = None
    height_mm: _OptPosDim = None
    weight_kg: Annotated[Optional[float], AfterValidator(lambda v: (_ for _ in ()).throw(ValueError('weight_kg must be non-negative')) if v is not None and v < 0 else v)] = None
    dimension_status: _DimStatus = 'unknown'
    default_mount_kind: _MountKind = 'u_mount'
    model_family: str = ''
    catalog_key: str = ''

class DeviceTypeUpdate(BaseModel):
    model: Optional[str] = None
    vendor: Optional[str] = None
    u_height: Optional[int] = None
    device_role: Optional[str] = None
    is_full_depth: Optional[bool] = None
    description: Optional[str] = None
    power_watts: Optional[int] = None
    depth_class: _OptDepthClass = None
    width_mm: Optional[int] = None
    depth_mm: Optional[int] = None
    height_mm: Optional[int] = None
    weight_kg: Optional[float] = None
    dimension_status: _OptDimStatus = None
    default_mount_kind: _OptDefaultMountKind = None
    model_family: Optional[str] = None
    catalog_key: Optional[str] = None

class RackDeviceCreate(BaseModel):
    name: _Name128
    rack_id: str
    device_type_id: str
    start_u: _OptStartU = None
    position: _PosStr = 'front'
    mount_kind: _OptMountKind = None
    height_u: _OptHeightU = None
    placement_status: _OptPlacementStatus = None
    placement_source: _PlacementSource = 'manual'
    dimension_status: _OptDimStatus = None
    location_note: str = ''
    model_key: str = ''
    status: str = 'active'
    serial_number: str = ''
    asset_id: str = ''
    stack_member_id: Optional[str] = None

class RackPlacementCreate(RackDeviceCreate):
    """Canonical placement payload."""
    rack_id: str = ''

class RackPlacementValidate(BaseModel):
    """Inputs accepted by the side-effect-free placement validator."""
    device_type_id: Annotated[str, AfterValidator(lambda v: _v_nonempty(v, 'device_type_id is required'))]
    start_u: _OptStartU = None
    position: _PosStr = 'front'
    mount_kind: _OptMountKind = None
    height_u: _OptHeightU = None
    placement_status: _OptPlacementStatus = None
    placement_source: _PlacementSource = 'manual'
    dimension_status: _OptDimStatus = None
    location_note: str = ''
    model_key: str = ''
    asset_id: str = ''
    stack_member_id: Optional[str] = None
    exclude_placement_id: str = ''

class RackDeviceUpdate(BaseModel):
    name: Optional[str] = None
    rack_id: Optional[str] = None
    device_type_id: Optional[str] = None
    start_u: _OptStartU = None
    position: _OptPosStr = None
    mount_kind: _OptMountKind = None
    height_u: _OptHeightU = None
    placement_status: _OptPlacementStatus = None
    placement_source: _OptPlacementSource = None
    dimension_status: _OptDimStatus = None
    location_note: Optional[str] = None
    model_key: Optional[str] = None
    status: Optional[str] = None
    serial_number: Optional[str] = None
    asset_id: Optional[str] = None
    stack_member_id: Optional[str] = None

class StackMemberCreate(BaseModel):
    member_number: Optional[int] = Field(default=None, ge=1, le=64)
    serial_number: str = Field(default='', max_length=128)
    physical_asset_tag: str = Field(default='', max_length=128)
    model: str = Field(default='', max_length=128)
    u_height: int = Field(default=1, ge=1, le=48)
    role: Annotated[str, AfterValidator(lambda v: _v_enum((v or 'unknown').strip().lower() or 'unknown', _STACK_MEMBER_ROLES, f'role must be one of {sorted(_STACK_MEMBER_ROLES)}'))] = Field(default='unknown', max_length=32)
    notes: str = Field(default='', max_length=500)

class StackMemberUpdate(BaseModel):
    member_number: Optional[int] = Field(default=None, ge=1, le=64)
    serial_number: Optional[str] = Field(default=None, max_length=128)
    physical_asset_tag: Optional[str] = Field(default=None, max_length=128)
    model: Optional[str] = Field(default=None, max_length=128)
    u_height: Optional[int] = Field(default=None, ge=1, le=48)
    role: Annotated[Optional[str], AfterValidator(lambda v: _v_enum(v, _STACK_MEMBER_ROLES, f'role must be one of {sorted(_STACK_MEMBER_ROLES)}', mode='lower'))] = Field(default=None, max_length=32)
    notes: Optional[str] = Field(default=None, max_length=500)
    identity_status: Annotated[Optional[str], AfterValidator(lambda v: _v_enum(v, _STACK_MEMBER_IDENTITY_STATUSES, f'identity_status must be one of {sorted(_STACK_MEMBER_IDENTITY_STATUSES)}', mode='lower'))] = Field(default=None, max_length=32)

class PathDiagnoseRequest(BaseModel):
    source_ip: _IpStr
    target_ip: _IpStr
    port: Annotated[int, AfterValidator(lambda v: _v_range(v, 1, 65535, 'port must be between 1 and 65535'))] = 443
    protocol: Annotated[str, AfterValidator(lambda v: _v_enum(v, {'TCP', 'UDP', 'ICMP'}, "protocol must be one of {'TCP', 'UDP', 'ICMP'}", mode='upper'))] = 'TCP'
    vrf: Optional[str] = Field(default=None, max_length=100, pattern=r"^[a-zA-Z0-9_.:-]+$")
    src_vrf: Optional[str] = Field(default=None, max_length=100, pattern=r"^[a-zA-Z0-9_.:-]+$")
# ─── Credential Vault ───────────────────────────────────

class CredentialCreate(BaseModel):
    credential_name: _CredName
    credential_type: _CredType = 'ssh_password'
    username: str = ''
    account_role: _CredRole = 'normal'
    password: str = ''
    enable_password: str = ''
    private_key: str = ''
    snmp_community: str = ''
    snmp_server: str = ''
    snmp_security_level: str = 'authPriv'
    snmp_auth_protocol: str = 'SHA'
    snmp_auth_password: str = ''
    snmp_priv_protocol: str = 'AES'
    snmp_priv_password: str = ''
    snmp_context_name: str = ''

class CredentialUpdate(BaseModel):
    credential_name: _OptCredName = None
    credential_type: _OptCredType = None
    username: Optional[str] = None
    account_role: _OptCredRole = None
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
    @model_validator(mode='after')
    def validate_secret_change_confirmation(self):
        for field, old_field in (('password', 'old_password'), ('enable_password', 'old_enable_password')):
            val = getattr(self, field)
            if val is not None and not val:
                raise ValueError(f'{field} must be omitted when unchanged; clearing a password is not supported')
            if val is not None and getattr(self, old_field) is None:
                raise ValueError(f'{old_field} is required when changing {field}')
        return self
# ─── CMDB Core Entities (tenants / sites / vrfs / vlans) ─

class TenantCreate(BaseModel):
    name: _Name100
    description: str = ''

class TenantUpdate(BaseModel):
    name: _OptName100 = None
    description: Optional[str] = None

class SiteCreate(BaseModel):
    site_code: Annotated[Optional[str], AfterValidator(_v_opt_site_code)] = None
    site_name: Annotated[str, AfterValidator(lambda v: _v_str(v, 'value', 100))]
    country: str = ''
    state_province: str = ''
    city: str = ''
    district: str = ''
    contact_name: Annotated[str, AfterValidator(lambda v: _contact_name(v, required=False) or '')] = ''
    contact_phone: Annotated[str, AfterValidator(lambda v: _contact_phone(v, required=False) or '')] = ''
    contact_email: Annotated[str, AfterValidator(lambda v: _contact_email(v, required=False) or '')] = ''
    timezone: str = 'Asia/Shanghai'
    address: str = ''
    status: _SiteStatus = 'active'
    tenant_id: str = 'tenant-default'
    @model_validator(mode='after')
    def validate_phone_for_country(self):
        if self.contact_phone and self.country in _CHINA_COUNTRY_VALUES and not _CHINA_PHONE_RE.fullmatch(self.contact_phone):
            raise ValueError('contact_phone must be a valid +86 Chinese mobile, landline, or international number')
        return self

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
    contact_name: Annotated[Optional[str], AfterValidator(lambda v: _contact_name(v, required=False))] = None
    contact_phone: Annotated[Optional[str], AfterValidator(lambda v: _contact_phone(v, required=False))] = None
    contact_email: Annotated[Optional[str], AfterValidator(lambda v: _contact_email(v, required=False))] = None
    timezone: Optional[str] = None
    address: Optional[str] = None
    status: _OptSiteStatus = None
    tenant_id: Optional[str] = None

class VrfCreate(BaseModel):
    vrf_name: _VrfName
    rd: str = ''
    description: str = ''
    tenant_id: str = 'tenant-default'

class VrfUpdate(BaseModel):
    vrf_name: _OptVrfName = None
    rd: Optional[str] = None
    description: Optional[str] = None
    tenant_id: Optional[str] = None

class VlanCreate(BaseModel):
    vlan_id: _VlanId
    name: _Name100
    site_id: Optional[str] = None
    status: str = 'active'
    tenant_id: str = 'tenant-default'

class VlanUpdate(BaseModel):
    vlan_id: _OptVlanId = None
    name: Optional[str] = None
    site_id: Optional[str] = None
    status: Optional[str] = None
    tenant_id: Optional[str] = None

class VlanBusinessBindingCreate(BaseModel):
    site_id: str = ''
    vrf_id: str = ''
    vlan_id: _VlanId
    business_system: _BizSys
    department: _TrimStr = ''
    owner: _TrimStr = ''
    business_level: _BizLevel = 'P3'
    status: _BizStatus = 'active'
    description: _TrimStr = ''

class VlanBusinessBindingUpdate(BaseModel):
    site_id: Optional[str] = None
    vrf_id: Optional[str] = None
    vlan_id: _OptVlanId = None
    business_system: _OptBizSys = None
    department: _OptTrimStr = None
    owner: _OptTrimStr = None
    business_level: _OptBizLevel = None
    status: _OptBizStatus = None
    description: _OptTrimStr = None
# ─── New IPAM Schemas (Prefix, Pool, VIP, Lease) ────────

class AddressSpaceCreate(_StrictModel):
    """Create an explicit Global address space or a mapping for an existing VRF."""
    name: Annotated[str, AfterValidator(lambda v: _v_nonempty(v, 'Address-space name is required'))] = Field(min_length=1, max_length=200)
    kind: Literal['global', 'vrf']
    vrf_id: Annotated[Optional[str], AfterValidator(lambda v: (v or '').strip() or None)] = None
    @model_validator(mode='after')
    def validate_address_space_kind(self):
        if self.kind == 'global' and self.vrf_id:
            raise ValueError('Global address spaces must not reference a VRF')
        if self.kind == 'vrf' and not self.vrf_id:
            raise ValueError('VRF address spaces require a VRF')
        return self

class ResolvePrefixAddressSpaceRequest(_StrictModel):
    address_space_id: Annotated[str, AfterValidator(lambda v: _v_nonempty(v, 'Address-space resolution fields are required'))] = Field(min_length=1, max_length=200)
    expected_updated_at: Annotated[str, AfterValidator(lambda v: _v_nonempty(v, 'Address-space resolution fields are required'))] = Field(min_length=1, max_length=100)
    expected_revision: int = Field(ge=1)
    confirmed: bool = False

class MovePrefixAddressSpaceRequest(ResolvePrefixAddressSpaceRequest):
    """Confirm moving a mapped Prefix and its registered IPs to another space."""
    pass

class PrefixAddressSpaceBatchPreviewRequest(_StrictModel):
    ids: Annotated[List[str], AfterValidator(lambda v: _v_unique_ids(v, 'Prefix IDs must not be empty', 'Prefix IDs must not contain duplicates'))] = Field(min_length=1, max_length=100)
    address_space_id: Annotated[str, AfterValidator(lambda v: _v_nonempty(v, 'Address-space ID is required'))] = Field(min_length=1, max_length=200)

class PrefixAddressSpaceBatchItem(_StrictModel):
    prefix_id: Annotated[str, AfterValidator(lambda v: _v_nonempty(v, 'Prefix revision fields are required'))] = Field(min_length=1, max_length=200)
    expected_updated_at: Annotated[str, AfterValidator(lambda v: _v_nonempty(v, 'Prefix revision fields are required'))] = Field(min_length=1, max_length=100)
    expected_revision: StrictInt = Field(ge=1)

class ResolvePrefixAddressSpaceBatchRequest(_StrictModel):
    address_space_id: Annotated[str, AfterValidator(lambda v: _v_nonempty(v, 'Address-space ID is required'))] = Field(min_length=1, max_length=200)
    expected_target_revision: StrictInt = Field(ge=1)
    items: List[PrefixAddressSpaceBatchItem] = Field(min_length=1, max_length=100)
    confirmed: bool = False
    @model_validator(mode='after')
    def require_unique_prefix_items(self):
        ids = [item.prefix_id for item in self.items]
        if len(set(ids)) != len(ids):
            raise ValueError('Prefix items must not contain duplicates')
        return self

class PrefixCreate(BaseModel):
    prefix: Annotated[str, AfterValidator(_v_cidr)]
    address_space_id: Optional[str] = None
    vrf_id: Optional[str] = None
    vlan_id: Optional[str] = None
    site_id: Optional[str] = None
    tenant_id: Optional[str] = 'tenant-default'
    status: str = 'active'
    name: str = ''
    gateway: Annotated[str, AfterValidator(lambda v: _v_ip(v, strip=False, allow_empty=True, err_msg='网关地址无效，请输入合法的 IP 地址（如 10.1.1.1 或 2001:db8::1）'))] = ''
    description: str = ''
    network_type: str = 'unclassified'
    gateway_device_id: Optional[str] = None
    gateway_interface_id: Optional[str] = None
    traceable: int = 1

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

class _BatchPrefixRevisionsBase(BaseModel):
    ids: Annotated[List[str], AfterValidator(lambda v: _v_unique_ids(v, 'ids must contain non-empty prefix IDs', 'ids must not contain duplicates'))] = Field(min_length=1, max_length=500)
    expected_revisions: dict[str, StrictInt]
    @field_validator('expected_revisions')
    @classmethod
    def normalize_expected_revisions(cls, values: dict[str, int]) -> dict[str, int]:
        normalized: dict[str, int] = {}
        for prefix_id, revision in values.items():
            nid = str(prefix_id or '').strip()
            if not nid:
                raise ValueError('expected_revisions must use non-empty Prefix IDs')
            if nid in normalized:
                raise ValueError('expected_revisions must not contain duplicate Prefix IDs')
            if revision < 1:
                raise ValueError('Prefix revisions must be positive integers')
            normalized[nid] = revision
        return normalized
    @model_validator(mode='after')
    def require_revision_for_every_id(self):
        if set(self.expected_revisions) != set(self.ids):
            raise ValueError('expected_revisions must include every selected Prefix')
        return self

class BatchPrefixNetworkTypeUpdate(_BatchPrefixRevisionsBase):
    network_type: PrefixNetworkType

class BatchPrefixDeleteRequest(_BatchPrefixRevisionsBase):
    model_config = ConfigDict(extra='forbid')
    force_delete_active_ips: bool = False

class BatchPrefixDeletePreviewRequest(_StrictModel):
    ids: list[str] = Field(min_length=1, max_length=100)
    @field_validator('ids')
    @classmethod
    def validate_preview_ids(cls, values: list[str]) -> list[str]:
        normalized = [str(v or '').strip() for v in values]
        if any(not v for v in normalized):
            raise ValueError('ids must not contain empty values')
        if len(set(normalized)) != len(normalized):
            raise ValueError('ids must not contain duplicate Prefix IDs')
        return normalized

class IPPoolCreate(_StrictModel):
    name: str
    prefix_id: str
    start_ip: _CanonIp
    end_ip: _CanonIp
    management_mode: Literal['local_static', 'reserved', 'external_dhcp', 'external_other']
    allocation_allowed: bool
    description: str = ''
    status: str = 'active'
    mark_populated: bool = False
    mark_utilized: bool = False
    @model_validator(mode='after')
    def validate_management_policy(self):
        if self.management_mode != 'local_static' and self.allocation_allowed:
            raise ValueError('reserved and external pools must not allow local allocation')
        return self

class IPPoolUpdate(_StrictModel):
    expected_revision: int = Field(ge=1)
    name: Optional[str] = None
    prefix_id: Optional[str] = None
    start_ip: _OptCanonIp = None
    end_ip: _OptCanonIp = None
    management_mode: Optional[Literal['local_static', 'reserved', 'external_dhcp', 'external_other']] = None
    allocation_allowed: Optional[bool] = None
    mark_populated: Optional[bool] = None
    mark_utilized: Optional[bool] = None
    description: Optional[str] = None
    status: Optional[str] = None
    @model_validator(mode='after')
    def validate_management_policy(self):
        if self.management_mode is not None and self.management_mode != 'local_static' and self.allocation_allowed is True:
            raise ValueError('reserved and external pools must not allow local allocation')
        return self

class VIPCreate(_StrictModel):
    address: _VipIp
    vip_type: str
    prefix_id: str
    device_id: Optional[str] = None
    backup_device_id: Optional[str] = None
    interface_name: str = ''
    description: str = ''
    real_servers: str = ''
    status: str = 'active'

class VIPUpdate(_StrictModel):
    expected_revision: int = Field(ge=1)
    address: _OptVipIp = None
    vip_type: Optional[str] = None
    prefix_id: Optional[str] = None
    device_id: Optional[str] = None
    backup_device_id: Optional[str] = None
    interface_name: Optional[str] = None
    description: Optional[str] = None
    real_servers: Optional[str] = None
    status: Optional[str] = None

class DHCPLeaseCreate(_StrictModel):
    address: _LeaseIp
    mac_address: _MacStr
    pool_id: Optional[str] = None
    external_id: Optional[str] = None
    hostname: str = ''
    dhcp_server: str = ''
    lease_state: str = 'active'
    lease_start: str = ''
    lease_end: str = ''

class DHCPLeaseUpdate(_StrictModel):
    expected_revision: int = Field(ge=1)
    address: _OptLeaseIp = None
    mac_address: _OptMacStr = None
    pool_id: Optional[str] = None
    external_id: Optional[str] = None
    hostname: Optional[str] = None
    dhcp_server: Optional[str] = None
    lease_state: Optional[str] = None
    lease_start: Optional[str] = None
    lease_end: Optional[str] = None

class IPAMRoutingContextCreate(_StrictModel):
    device_id: Annotated[str, AfterValidator(lambda v: _v_nonempty(v, 'Routing-context identifiers must not be empty'))] = Field(min_length=1)
    context_source: Literal['cli', 'snmp']
    context_type: Literal['vrf', 'global']
    local_context_key: Annotated[str, AfterValidator(lambda v: _v_nonempty(v, 'Routing-context identifiers must not be empty'))] = Field(min_length=1)
    local_context_name: _TrimStr = ''
    address_space_id: Annotated[str, AfterValidator(lambda v: _v_nonempty(v, 'Routing-context identifiers must not be empty'))] = Field(min_length=1)

class IPAMRoutingContextUpdate(_StrictModel):
    expected_revision: StrictInt = Field(ge=1)
    address_space_id: Annotated[Optional[str], AfterValidator(lambda v: _v_nonempty(v, 'address_space_id must not be empty'))] = None
    local_context_name: _OptTrimStr = None
    status: Optional[Literal['active', 'disabled']] = None
    @model_validator(mode='after')
    def require_an_update_field(self):
        if not self.model_fields_set.intersection({'address_space_id', 'local_context_name', 'status'}):
            raise ValueError('At least one routing-context field must be updated')
        return self

class IPAMFHRPGroupCreate(_StrictModel):
    address_space_id: Annotated[str, AfterValidator(lambda v: _v_nonempty(v, 'FHRP group identifiers must not be empty'))] = Field(min_length=1)
    group_type: Literal['fhrp', 'anycast']
    protocol: Literal['hsrp', 'vrrp', 'anycast']
    group_id: Annotated[str, AfterValidator(lambda v: _v_nonempty(v, 'FHRP group identifiers must not be empty'))] = Field(min_length=1, max_length=100)
    address_family: Literal[4, 6]
    display_name: _TrimStr = Field(default='', max_length=200)
    status: Literal['active', 'disabled'] = 'active'
    @model_validator(mode='after')
    def validate_group_protocol(self):
        if self.group_type == 'fhrp' and self.protocol not in {'hsrp', 'vrrp'}:
            raise ValueError('FHRP groups require the HSRP or VRRP protocol')
        if self.group_type == 'anycast' and self.protocol != 'anycast':
            raise ValueError('Anycast groups require protocol=anycast')
        return self

class IPAMFHRPGroupUpdate(_StrictModel):
    expected_revision: StrictInt = Field(ge=1)
    group_type: Optional[Literal['fhrp', 'anycast']] = None
    protocol: Optional[Literal['hsrp', 'vrrp', 'anycast']] = None
    group_id: Annotated[Optional[str], AfterValidator(lambda v: _v_nonempty(v, 'FHRP group id must not be empty'))] = Field(default=None, min_length=1, max_length=100)
    address_family: Optional[Literal[4, 6]] = None
    display_name: _OptTrimStr = Field(default=None, max_length=200)
    status: Optional[Literal['active', 'disabled']] = None
    @model_validator(mode='after')
    def validate_update_fields(self):
        update_fields = self.model_fields_set - {'expected_revision'}
        if not update_fields or all(getattr(self, f) is None for f in update_fields):
            raise ValueError('At least one FHRP group field must be updated')
        if any(getattr(self, f) is None for f in update_fields):
            raise ValueError('FHRP group update fields must not be null')
        if self.group_type == 'fhrp' and self.protocol == 'anycast':
            raise ValueError('FHRP groups require the HSRP or VRRP protocol')
        if self.group_type == 'anycast' and self.protocol not in {None, 'anycast'}:
            raise ValueError('Anycast groups require protocol=anycast')
        if self.protocol == 'anycast' and self.group_type not in {None, 'anycast'}:
            raise ValueError('Anycast protocol requires group_type=anycast')
        return self

class IPAMFHRPGroupMemberAdd(_StrictModel):
    expected_revision: StrictInt = Field(ge=1)
    device_id: Annotated[str, AfterValidator(lambda v: _v_nonempty(v, 'FHRP member device and interface identifiers must not be empty'))] = Field(min_length=1)
    interface_name: Annotated[str, AfterValidator(lambda v: _v_nonempty(v, 'FHRP member device and interface identifiers must not be empty'))] = Field(min_length=1, max_length=200)
    interface_id: Annotated[Optional[str], AfterValidator(lambda v: _v_nonempty(v, 'FHRP member device and interface identifiers must not be empty'))] = Field(default=None, min_length=1)
    role: Annotated[Optional[str], AfterValidator(lambda v: None if v is None else (v.strip() or None))] = Field(default=None, max_length=80)
    priority: Optional[StrictInt] = Field(default=None, ge=0, le=255)
    status: Literal['active', 'disabled'] = 'active'

class IPAMFHRPVIPAttach(_StrictModel):
    expected_revision: StrictInt = Field(ge=1)
    vip_id: Annotated[str, AfterValidator(lambda v: _v_nonempty(v, 'VIP id must not be empty'))] = Field(min_length=1)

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

class IPAMFHRPGroupResponse(IPAMFHRPGroupListItem):
    members: list[IPAMFHRPGroupMemberResponse] = Field(default_factory=list)
    vips: list[IPAMFHRPVIPResponse] = Field(default_factory=list)

class IPAMFHRPGroupListResponse(BaseModel):
    items: list[IPAMFHRPGroupListItem] = Field(default_factory=list)
    total: int
    page: int
    page_size: int
    total_pages: int
