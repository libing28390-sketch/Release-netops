"""core/textfsm.py — TextFSM template catalog and CLI parsing engine."""
from __future__ import annotations
import hashlib
import io
import json
import logging
import os
import re
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any
logger = logging.getLogger(__name__)
_TEMPLATE_ACTION_METADATA_RE = re.compile( r'^\s*#\s*nexora[-_]action[-_]code\s*:\s*([a-z][a-z0-9_]{2,63})\s*$',  re.IGNORECASE,)
_ANSI_ESCAPE_RE = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')
_SEPARATOR_RE = re.compile(r'^[\s\-=_+|]{5,}$')
_PROMPT_PREFIX_RE = re.compile(r'^(?:<[^>\r\n]+>|\[[^\]\r\n]+\]|[A-Za-z0-9][^\s#>]*[>#])\s*')
_BASE_PROMPT_PATTERNS = ( re.compile(r'^\[[A-Za-z0-9_\-\.]+\]\s*$'),  re.compile(r'^[A-Za-z0-9_\-\.]+#\s*$'),  re.compile(r'^[A-Za-z0-9_\-\.]+(?:\(config[^\)]*\))?#\s*$'),)
_ANGLE_PROMPT_PATTERNS = ( re.compile(r'^<[A-Za-z0-9_\-\.]+>\s*$'),  re.compile(r'^<[A-Za-z0-9_\-\.]+\s*$'),  re.compile(r'^[A-Za-z0-9_\-\.]+>\s*$'),)
_BACKEND_DIR = Path(__file__).resolve().parent.parent
_PROJECT_ROOT = _BACKEND_DIR.parent
_CUSTOM_TEMPLATES_DIR = _PROJECT_ROOT / "data" / "textfsm_templates"
_PACKAGED_TEMPLATES_DIR = _PROJECT_ROOT / "release-textfsm-templates"
_TEMPLATE_STORAGE_THREAD_LOCK = threading.RLock()
_TEMPLATE_CATALOG_CACHE_LOCK = threading.RLock()
_TEMPLATE_CATALOG_CACHE_TTL_SECONDS = 1.0
_TEMPLATE_CATALOG_CACHE_FINGERPRINT: tuple[Any, ...] | None = None
_TEMPLATE_CATALOG_CACHE_AT = 0.0
_TEMPLATE_CATALOG_CACHE_ENTRIES: tuple[dict[str, Any], ...] = ()
_HUAWEI_VRP5_FILENAME_PREFIX = 'huawei_vrp5_'
_LEGACY_HUAWEI_VRP_FILENAME_PREFIX = 'huawei_vrp_'
TEMPLATE_DEFAULT_SAMPLES: dict[str, str] = {}

class TemplateConflictError(RuntimeError):
    """Raised when a template write is based on stale or existing state."""

def template_action_code(content: str) -> str:
    for line in str(content or '').splitlines():
        if match := _TEMPLATE_ACTION_METADATA_RE.match(line):
            return match.group(1).lower()
    return ''

def _apply_template_action_metadata(content: str, action_code: str | None) -> str:
    raw = str(content or '')
    if action_code is None:
        return raw
    cleaned = '\n'.join( line for line in raw.splitlines() if not _TEMPLATE_ACTION_METADATA_RE.match(line)).lstrip('\n')
    normalized_action = str(action_code or '').strip().lower()
    if normalized_action:
        if not re.fullmatch(r'[a-z][a-z0-9_]{2,63}', normalized_action):
            raise ValueError('action_code 格式不正确')
        cleaned = f'# nexora-action-code: {normalized_action}\n{cleaned}'
    return f'{cleaned}\n' if cleaned else ''

def template_content_hash(content: str) -> str:
    return hashlib.sha256(str(content).encode('utf-8')).hexdigest()

def _validate_template_filename(filename: str) -> None:
    if not filename.endswith('.textfsm') or '/' in filename or '\\' in filename or '..' in filename:
        raise ValueError(f"非法文件名: {filename}")

@contextmanager
def _template_storage_lock():
    _CUSTOM_TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
    lock_path = _CUSTOM_TEMPLATES_DIR / '.textfsm_templates.lock'
    with _TEMPLATE_STORAGE_THREAD_LOCK:
        with lock_path.open('a+b') as lock_file:
            if os.name == 'nt':
                import msvcrt
                lock_file.seek(0, os.SEEK_END)
                if lock_file.tell() == 0:
                    lock_file.write(b'\0')
                    lock_file.flush()
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

def _atomic_write_template(path: Path, content: str) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_path, path)
    finally:
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass
TEXTFSM_PLATFORM_MAP: dict[str, str] = {
    **dict.fromkeys((
        'huawei_yunshan', 'huawei_yunshan_os', 'yunshan', 'yunshanos', 'yunshan os',
        'yunshan_os', 'huawei yunshan os', '华为云杉', '华为 yunshan os（云杉）', '华为 yunshan os (云杉)',
    ), 'huawei_yunshan'),
    'huawei_vrp5': 'huawei_vrp', 'huawei_vrp8': 'huawei_vrpv8', 'huawei_vrp_unknown': 'huawei_vrp',
    **dict.fromkeys((  'h3c', 'comware', 'h3c_comware', 'h3c_comware_v3', 'h3c_comware_v5',  'h3c_comware_v7', 'h3c_comware_v9', 'h3c_comware_unknown', ), 'h3c_comware'),
    **dict.fromkeys((  'ruijie', 'ruijie_os', 'ruijie_rgos', 'ruijie_rgos_v10',  'ruijie_rgos_v11', 'ruijie_rgos_v12', 'ruijie_rgos_unknown', ), 'ruijie_rgos'),
    **dict.fromkeys((  'dptech', 'dptech_ios', 'dptech_conplat', 'dptech_conplat_fw', 'dptech_conplat_unknown', ), 'dptech_ios'),
    **dict.fromkeys((  'maipu', 'mypower', 'maipu_mypower', 'maipu_mypower_v6',  'maipu_mypower_v8', 'maipu_mypower_v9', 'maipu_mypower_unknown', ), 'maipu'),
    **dict.fromkeys((  'zte', 'zxros', '中兴 zxros', 'zte_zxros', 'zte_rosng', 'zte_os_unknown', ), 'zte_zxros'),
    'raisecom': 'raisecom_ros', 'raisecom_ros': 'raisecom_ros',
}
_PLANNED_TEMPLATE_PLATFORM_CANDIDATES: dict[str, list[str]] = {
    'huawei_vrp5': ['huawei_vrp5', 'huawei_vrp'],
    'huawei_vrp8': ['huawei_vrp8', 'huawei_vrpv8', 'huawei_vrp'],
    'huawei_vrp_unknown': ['huawei_vrp_unknown', 'huawei_vrp'],
    'h3c_comware_v3': ['h3c_comware_v3', 'h3c_comware_v5', 'h3c_comware'],
    'h3c_comware_v5': ['h3c_comware_v5', 'h3c_comware'],
    'h3c_comware_v7': ['h3c_comware_v7', 'h3c_comware'],
    'h3c_comware_v9': ['h3c_comware_v9', 'h3c_comware'],
    'h3c_comware_unknown': ['h3c_comware_unknown', 'h3c_comware'],
    'maipu_mypower': ['maipu_mypower', 'maipu'],
    'maipu_mypower_v6': ['maipu_mypower_v6', 'maipu_mypower', 'maipu'],
    'maipu_mypower_v8': ['maipu_mypower_v8', 'maipu_mypower', 'maipu'],
    'maipu_mypower_v9': ['maipu_mypower_v9', 'maipu_mypower', 'maipu'],
    'maipu_mypower_unknown': ['maipu_mypower_unknown', 'maipu_mypower', 'maipu'],
    'ruijie_rgos_v10': ['ruijie_rgos_v10', 'ruijie_rgos'],
    'ruijie_rgos_v11': ['ruijie_rgos_v11', 'ruijie_rgos'],
    'ruijie_rgos_v12': ['ruijie_rgos_v12', 'ruijie_rgos'],
    'ruijie_rgos_unknown': ['ruijie_rgos_unknown', 'ruijie_rgos'],
    'ruijie_rgos_rsr_v10': ['ruijie_rgos_rsr_v10'],
    'zte_rosng': ['zte_rosng', 'zte_zxros'],
    'zte_os_unknown': ['zte_os_unknown', 'zte_zxros'],
    'dptech_conplat': ['dptech_conplat', 'dptech_ios'],
    'dptech_conplat_unknown': ['dptech_conplat_unknown', 'dptech_conplat', 'dptech_ios'],
}
_PLANNED_TEMPLATE_PLATFORM_BY_SELECTION: dict[tuple[str, str], str] = {
    ('huawei_vrp', 'v5'): 'huawei_vrp5', ('huawei_vrp', 'v8'): 'huawei_vrp8',
    ('huawei_vrp', 'unknown'): 'huawei_vrp_unknown',
    ('h3c_comware', 'v3'): 'h3c_comware_v3', ('h3c_comware', 'v5'): 'h3c_comware_v5',
    ('h3c_comware', 'v7'): 'h3c_comware_v7', ('h3c_comware', 'v9'): 'h3c_comware_v9',
    ('h3c_comware', 'unknown'): 'h3c_comware_unknown',
    ('maipu_mypower', 'v6'): 'maipu_mypower_v6', ('maipu_mypower', 'v8'): 'maipu_mypower_v8',
    ('maipu_mypower', 'v9'): 'maipu_mypower_v9', ('maipu_mypower', 'unknown'): 'maipu_mypower_unknown',
    ('ruijie_rgos', 'v10'): 'ruijie_rgos_v10', ('ruijie_rgos', 'v11'): 'ruijie_rgos_v11',
    ('ruijie_rgos', 'v12'): 'ruijie_rgos_v12', ('ruijie_rgos', 'unknown'): 'ruijie_rgos_unknown',
    ('ruijie_rgos_rsr', 'v10'): 'ruijie_rgos_rsr_v10',
}
_PLANNED_TEMPLATE_PLATFORM_VERSIONS: dict[str, str] = { plat: ver for (_, ver), plat in _PLANNED_TEMPLATE_PLATFORM_BY_SELECTION.items()}

def resolve_textfsm_platform(platform: str | None) -> str | None:
    raw = str(platform or '').strip().lower()
    return TEXTFSM_PLATFORM_MAP.get(raw, raw or None)

def resolve_textfsm_parser_platform(platform: str | None, version: str | None = None) -> str | None:
    raw = str(platform or '').strip().lower()
    ver = str(version or '').strip().lower()
    if raw in {'ruijie_rgos_v10', 'ruijie_rgos_v11', 'ruijie_rgos_v12'}:
        return raw
    if raw in {'ruijie', 'ruijie_os'}:
        raw = 'ruijie_rgos'
    if raw == 'ruijie_rgos':
        match = re.search(r'(?<!\d)(10|11|12)(?:\.|\b)', ver)
        return f'ruijie_rgos_v{match.group(1)}' if match else 'ruijie_rgos'
    if raw in {'h3c_comware_v3', 'h3c_comware_v5', 'h3c_comware_v7', 'h3c_comware_v9'}:
        return raw
    if raw in {'hp_comware', 'h3c_comware9', 'h3c', 'comware', ''}:
        raw = 'h3c_comware'
    if raw != 'h3c_comware':
        return resolve_textfsm_platform(raw)
    match = re.search(r'(?<!\d)([3579])(?:\.|\b)', ver)
    return f'h3c_comware_v{match.group(1)}' if match else 'h3c_comware'

def _canonical_template_filename(filename: str) -> str:
    lowered = str(filename or '').strip().lower()
    if lowered.startswith(('hp_comware_', 'h3c_comware9_')):
        raise ValueError('H3C TextFSM 模板必须使用 h3c_comware[_v3|_v5|_v7|_v9] 文件名前缀')
    if lowered.startswith(_LEGACY_HUAWEI_VRP_FILENAME_PREFIX) and not lowered.startswith('huawei_vrp_unknown_'):
        return f'{_HUAWEI_VRP5_FILENAME_PREFIX}{str(filename)[len(_LEGACY_HUAWEI_VRP_FILENAME_PREFIX):]}'
    return filename

def canonical_template_filename(filename: str) -> str:
    return _canonical_template_filename(filename)

def _template_filename_aliases(filename: str) -> list[str]:
    canonical = _canonical_template_filename(filename)
    aliases = [canonical]
    if canonical.lower().startswith(_HUAWEI_VRP5_FILENAME_PREFIX):
        legacy = f'{_LEGACY_HUAWEI_VRP_FILENAME_PREFIX}{canonical[len(_HUAWEI_VRP5_FILENAME_PREFIX):]}'
        if legacy not in aliases:
            aliases.append(legacy)
    return aliases

def _template_catalog_file_sort_key(path: Path) -> tuple[int, str]:
    lowered = path.name.lower()
    is_legacy = lowered.startswith(_LEGACY_HUAWEI_VRP_FILENAME_PREFIX) and not lowered.startswith('huawei_vrp_unknown_')
    return (1 if is_legacy else 0, lowered)

def _get_builtin_templates_dir() -> Path | None:
    try:
        import ntc_templates
        d = Path(ntc_templates.__file__).parent / "templates"
        return d if d.is_dir() else None
    except ImportError:
        return None

def _get_packaged_templates_dir() -> Path | None:
    return _PACKAGED_TEMPLATES_DIR if _PACKAGED_TEMPLATES_DIR.is_dir() else None

def configure_ntc_templates() -> str | None:
    _CUSTOM_TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
    os.environ['CUSTOM_TEXTFSM'] = str(_CUSTOM_TEMPLATES_DIR)
    existing = os.environ.get('NET_TEXTFSM', '').strip()
    if existing and os.path.isdir(existing):
        return existing
    if builtin := _get_builtin_templates_dir():
        os.environ['NET_TEXTFSM'] = str(builtin)
        logger.info('TextFSM: builtin=%s, custom=%s', builtin, _CUSTOM_TEMPLATES_DIR)
        return str(builtin)
    logger.warning('ntc-templates not installed; only custom templates will be available')
    return None

def _template_filename(platform: str, command: str) -> str:
    cmd_part = re.sub(r'[^a-zA-Z0-9]+', '_', command.strip().lower()).strip('_')
    return f"{platform}_{cmd_part}.textfsm"

def _legacy_template_filename(platform: str, command: str) -> str:
    cmd_part = re.sub(r'\s+', '_', command.strip().lower())
    return f"{platform}_{cmd_part}.textfsm"

def _legacy_file_fallback_enabled() -> bool:
    return os.environ.get("LEGACY_TEXTFSM_FILE_FALLBACK_ENABLED", "1").strip().lower() in {"1", "true", "yes", "on"}
_VARIANT_FALLBACK_RULES: tuple[tuple[str | None, re.Pattern[str] | str, str], ...] = (
    ('ruijie_rgos_v12', re.compile(r'show lldp neighbors interface [a-z][a-z0-9-]*\s*\d+(?:[/.:]\d+)*'), 'show lldp neighbors'),
    ('ruijie_rgos_v12', re.compile(r'show interfaces [a-z][a-z0-9-]*\s*\d+(?:[/.:]\d+)* status'), 'show interfaces status'),
    ('ruijie_rgos_v12', 'show version detail', 'show version'),
    ('cisco_ios', 'show vlan brief', 'show vlan'),
    ('maipu_mypower_v9', re.compile(r'show vlan \d+'), 'show vlan'),
    ('h3c_comware_v7', re.compile(r'display interface (?:main|(?:bridge-aggregation|route-aggregation|loopback|vlan-interface) \d+)'), 'display interface'),
    ('huawei_yunshan', 'display arp all', 'display arp'),
    (None, 'display interface brief description', 'display interface brief'),
)

def _template_filename_variants(platform: str, command: str) -> list[str]:
    commands = [command]
    cmd_low = str(command or '').strip().lower()
    for target_plat, matcher, fallback in _VARIANT_FALLBACK_RULES:
        if target_plat is not None and platform != target_plat:
            continue
        if (isinstance(matcher, str) and cmd_low == matcher) or ( isinstance(matcher, re.Pattern) and matcher.fullmatch(cmd_low)):
            commands.append(fallback)
    ns = str(platform or '').strip().lower()
    namespaces = ['huawei_vrp5', 'huawei_vrp'] if ns in {'huawei_vrp', 'huawei_vrp5'} else [ns]
    legacy_ok = _legacy_file_fallback_enabled()
    names: list[str] = []
    for namespace in namespaces:
        for cand in commands:
            for fn in (_template_filename(namespace, cand), *([_legacy_template_filename(namespace, cand)] if legacy_ok else [])):
                if fn not in names:
                    names.append(fn)
    return names
_COMWARE_MEM_STRICT_RE = re.compile(r'^dis(?:play)?\s+mem(?:ory)?\s*$', re.I)
_COMWARE_MEM_RE = re.compile(r'^dis(?:play)?\s+mem(?:ory)?\b', re.I)
_HUAWEI_MEM_RE = re.compile(r'^dis(?:play)?\s+mem(?:ory)?(?:-usage)?\b', re.I)
_COMWARE_BGP_RT_RE = re.compile(r'^dis(?:play)?\s+bgp\s+routing-table\s+ipv4(?:\s+unicast)?(?:\s+vpn-instance\s+\S+)?\s*$', re.I)
_COMWARE_IP_RT_VPN_RE = re.compile(r'^dis(?:play)?\s+ip\s+routing-table\s+vpn-instance\s+\S+\s*$', re.I)
_COMWARE_BGP_VPNV4_RE = re.compile(r'^dis(?:play)?\s+bgp\s+vpnv4\s+vpn-instance\s+\S+\s+routing-table\s*$', re.I)
_COMWARE_BGP_PEER_VPN_RE = re.compile(r'^dis(?:play)?\s+bgp\s+peer\s+ipv4(?:\s+unicast)?\s+vpn-instance(?:-all|\s+\S+)\s*$', re.I)
_HUAWEI_H3C_COMMAND_MAPPING = [
    (re.compile(r'^dis(?:play)?\s+cpu(?:-usage)?\s+history\b', re.I), 'display cpu-usage history'),
    (re.compile(r'^dis(?:play)?\s+cpu(?:-usage)?\b', re.I), 'display cpu-usage'),
    (re.compile(r'^dis(?:play)?\s+mem(?:ory)?(?:-usage)?\b', re.I), 'display memory-usage'),
    (re.compile(r'^dis(?:play)?\s+memory\b', re.I), 'display memory'),
    (re.compile(r'^dis(?:play)?\s+ip\s+routing-table\s+stat(?:istics)?\b', re.I), 'display ip routing-table statistics'),
    (re.compile(r'^dis(?:play)?\s+port\s+vlan\b', re.I), 'display port vlan'),
    (re.compile(r'^dis(?:play)?\s+int(?:erface)?\s+br(?:ief)?\s+description\b', re.I), 'display interface brief description'),
    (re.compile(r'^dis(?:play)?\s+int(?:erface)?\s+br(?:ief)?\b', re.I), 'display interface brief'),
    (re.compile(r'^dis(?:play)?\s+arp(?:\s+all)?\b', re.I), 'display arp all'),
    (re.compile(r'^dis(?:play)?\s+ip\s+routing-table\s*$', re.I), 'display ip routing-table'),
    (re.compile(r'^dis(?:play)?\s+bgp\s+vpnv4\s+vpn-instance\s+\S+\s+routing-table\s*$', re.I), 'display bgp vpnv4 vpn-instance routing-table'),
    (re.compile(r'^dis(?:play)?\s+bgp\s+peer\s*$', re.I), 'display bgp peer'),
    (re.compile(r'^dis(?:play)?\s+bgp\s+routing-table\s*$', re.I), 'display bgp routing-table'),
    (re.compile(r'^dis(?:play)?\s+mac-address\b', re.I), 'display mac-address'),
    (re.compile(r'^dis(?:play)?\s+dev(?:ice)?\s+manuinfo\s*$', re.I), 'display device manuinfo'),
    (re.compile(r'^dis(?:play)?\s+dev(?:ice)?\b', re.I), 'display device'),
    (re.compile(r'^dis(?:play)?\s+temp(?:erature)?\b', re.I), 'display temperature'),
    (re.compile(r'^dis(?:play)?\s+env(?:ironment)?\b', re.I), 'display environment'),
    (re.compile(r'^dis(?:play)?\s+bfd\s+session\b', re.I), 'display bfd session'),
    (re.compile(r'^dis(?:play)?\s+fan\s+verbose\b', re.I), 'display fan verbose'),
    (re.compile(r'^dis(?:play)?\s+fan\b', re.I), 'display fan'),
    (re.compile(r'^dis(?:play)?\s+eth-trunk\b', re.I), 'display eth-trunk'),
    (re.compile(r'^dis(?:play)?\s+lldp\s+neighbor\s+brief\b', re.I), 'display lldp neighbor brief'),
    (re.compile(r'^dis(?:play)?\s+pow(?:er)?\b', re.I), 'display power'),
    (re.compile(r'^dis(?:play)?\s+stack\b', re.I), 'display stack'),
    (re.compile(r'^dis(?:play)?\s+irf\b', re.I), 'display irf'),
    (re.compile(r'^dis(?:play)?\s+trans(?:ceiver)?\s+alarm\b', re.I), 'display transceiver alarm'),
    (re.compile(r'^dis(?:play)?\s+trans(?:ceiver)?\s+diag(?:nosis)?\b', re.I), 'display transceiver diagnosis'),
    (re.compile(r'^dis(?:play)?\s+trans(?:ceiver)?\s+manuinfo\b', re.I), 'display transceiver manuinfo'),
    (re.compile(r'^dis(?:play)?\s+trans(?:ceiver)?(?:\s+(?:diag(?:nosis)?|verbose))?\s+int(?:erface)?\b', re.I), 'display transceiver interface'),
    (re.compile(r'^dis(?:play)?\s+trans(?:ceiver)?\s+(?:diag(?:nosis)?|verbose)\b', re.I), 'display transceiver interface'),
    (re.compile(r'^dis(?:play)?\s+trans(?:ceiver)?\s*$', re.I), 'display transceiver interface'),
    (re.compile(r'^dis(?:play)?\s+job\b', re.I), 'display job'),
    (re.compile(r'^dis(?:play)?\s+reboot-type\b', re.I), 'display reboot-type'),
    (re.compile(r'^dis(?:play)?\s+link-aggregation\s+verbose\b', re.I), 'display link-aggregation verbose'),
]

def _normalize_huawei_h3c_command(platform: str | None, command: str, *, strict_comware_mem: bool = False) -> tuple[str, bool]:
    cmd = str(command or '').strip()
    plat = str(platform or '').lower()
    if not plat or ('huawei' not in plat and 'comware' not in plat):
        return cmd, False
    is_comware = 'comware' in plat
    canonical: str | None = None
    if is_comware and (_COMWARE_MEM_STRICT_RE if strict_comware_mem else _COMWARE_MEM_RE).match(cmd):
        canonical = 'display memory'
    elif is_comware and _COMWARE_BGP_RT_RE.match(cmd):
        canonical = 'display bgp routing-table ipv4'
    elif is_comware and _COMWARE_IP_RT_VPN_RE.match(cmd):
        canonical = 'display ip routing-table'
    elif is_comware and strict_comware_mem and _COMWARE_BGP_VPNV4_RE.match(cmd):
        canonical = 'display bgp vpnv4 vpn-instance routing-table'
    elif plat in {'h3c_comware', 'h3c_comware_v7'} and _COMWARE_BGP_PEER_VPN_RE.match(cmd):
        canonical = 'display bgp peer ipv4 unicast'
    elif not strict_comware_mem and 'huawei' in plat and _HUAWEI_MEM_RE.match(cmd):
        canonical = 'display memory-usage'
    else:
        for regex, target in _HUAWEI_H3C_COMMAND_MAPPING:
            if regex.match(cmd):
                canonical = target
                break
    if canonical is None:
        return cmd, False
    return canonical, cmd.lower() != canonical.lower()

def _iter_template_dirs() -> list[tuple[Path, str]]:
    dirs: list[tuple[Path, str]] = [(_CUSTOM_TEMPLATES_DIR, 'custom')]
    if packaged := _get_packaged_templates_dir():
        dirs.append((packaged, 'builtin'))
    if builtin := _get_builtin_templates_dir():
        dirs.append((builtin, 'builtin'))
    return dirs

def _find_template(platform: str, command: str) -> Path | None:
    lookup_command, _ = _normalize_huawei_h3c_command(platform, command, strict_comware_mem=True)
    dirs = _iter_template_dirs()
    for parser_platform in _template_platform_candidates(platform):
        for filename in _template_filename_variants(parser_platform, lookup_command):
            for directory, _ in dirs:
                candidate = directory / filename
                if candidate.exists():
                    return candidate
    return None
_DEVICE_ERROR_KEYWORDS = (
    'invalid input', 'incomplete command', 'ambiguous command', 'unrecognized command',
    'unknown command', 'not enabled', 'syntax error', 'command not found',
    'permission denied', 'authorization failed', 'wrong parameter', 'too many parameters',
    'no such', 'is not supported', 'unsupported command',
)

def _looks_like_device_error(output: str) -> str | None:
    lines = [ln.strip() for ln in output.splitlines() if ln.strip()]
    if not lines or len(lines) > 5:
        return None
    for ln in lines:
        low = ln.lower()
        if ln.startswith('%') or low.startswith('error:') or any(kw in low for kw in _DEVICE_ERROR_KEYWORDS):
            return ln
    return None

def _parse_huawei_lldp_brief_table(output: str) -> list[dict[str, str]]:
    records: list[dict[str, str]] = []
    layout: str | None = None
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line or set(line) <= {'-', '=', ' ', '\t'}:
            continue
        low = line.lower()
        if 'local intf' in low and 'neighbor dev' in low:
            layout = 'compact'
            continue
        if 'local interface' in low and 'neighbor interface' in low:
            layout = 'expanded'
            continue
        if layout is None:
            continue
        parts = line.split()
        if len(parts) < 4:
            continue
        if layout == 'expanded':
            if not parts[1].isdigit():
                continue
            local_if, remote_if, neighbor, exp = parts[0], parts[2], ' '.join(parts[3:]), parts[1]
        else:
            if not parts[-1].isdigit():
                continue
            local_if, remote_if, neighbor, exp = parts[0], parts[-2], ' '.join(parts[1:-2]), parts[-1]
        if neighbor and any(c.isdigit() for c in local_if) and any(c.isdigit() for c in remote_if):
            records.append({  'INTERFACE': local_if, 'NEIGHBOR_NAME': neighbor,  'NEIGHBOR_INTERFACE': remote_if, 'EXPIRED_TIME': exp, })
    return records
_COMPATIBLE_PLATFORMS = {
    'cisco_xe': ['cisco_ios'],
    'huawei_vrp': ['huawei_vrpv8'],
    'huawei_vrpv8': ['huawei_vrp'],
    'huawei_smartax': ['huawei_vrp'],
    'huawei_ont': ['huawei_vrp'],
    'huawei_usg': ['huawei_vrp'],
    'h3c_comware': ['h3c_comware_v9', 'h3c_comware_v5'],
    'ruijie_os': ['ruijie_rgos'],
    'dptech': ['dptech_ios', 'dptech_conplat', 'dptech_conplat_fw'],
    'dptech_conplat': ['dptech_ios', 'dptech_conplat_fw'],
    'dptech_conplat_fw': ['dptech_ios', 'dptech_conplat'],
    'dptech_ios': ['dptech_ios', 'dptech_conplat', 'dptech_conplat_fw'],
    'maipu_mypower': ['maipu'],
}
_STANDARD_FIELDS_MAPPING = {
    'INTF': 'INTERFACE', 'PORT': 'INTERFACE', 'LOCAL_INTERFACE': 'INTERFACE', 'IFNAME': 'INTERFACE',
    'IP': 'IP_ADDRESS', 'IPADDR': 'IP_ADDRESS', 'IP_ADDR': 'IP_ADDRESS', 'ADDRESS': 'IP_ADDRESS',
    'MAC': 'MAC_ADDRESS', 'MACADDR': 'MAC_ADDRESS', 'HARDWARE_ADDRESS': 'MAC_ADDRESS',
    'STATE': 'STATUS', 'LINK_STATUS': 'STATUS', 'OPER_STATUS': 'STATUS',
}

def _parse_xml_to_dicts(xml_str: str) -> list[dict[str, Any]]:
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(xml_str)
        records: list[dict[str, Any]] = []
        def traverse(node):
            children = list(node)
            if not children:
                return
            row_data, has_sub = {}, False
            for child in children:
                if len(child) > 0:
                    has_sub = True
                elif child.text and child.text.strip():
                    row_data[child.tag] = child.text.strip()
            if row_data and not has_sub:
                records.append(row_data)
            for child in children:
                traverse(child)
        traverse(root)
        return records
    except Exception:
        return []

def _parse_result(
    success: bool,
    platform: str | None,
    command: str,
    message: str,
    *,
    template: str | None = None,
    template_source: str | None = None,
    confidence: float = 0.0,
    candidate_rows: int | None = None,
    data: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    rows = data if data is not None else []
    return {
        'success': success,
        'platform': platform,
        'command': command,
        'template': template,
        'template_source': template_source,
        'confidence': confidence,
        'candidate_rows': len(rows) if candidate_rows is None else candidate_rows,
        'matched_rows': len(rows),
        'data': rows,
        'message': message,
    }

def _clean_cli_output(output: str, command: str, platform: str | None) -> tuple[str, tuple[re.Pattern[str], ...]]:
    plat_low = str(platform or '').lower()
    prompt_patterns = _BASE_PROMPT_PATTERNS + ( _ANGLE_PROMPT_PATTERNS if any(k in plat_low for k in ('huawei', 'comware', 'ruijie')) else ())
    strip_prefix = any(k in plat_low for k in ('huawei', 'comware', 'cisco'))
    is_huawei = 'huawei' in plat_low
    cmd_low = command.lower()
    command_tokens = _command_tokens(command)
    cleaned_lines: list[str] = []
    for line in _ANSI_ESCAPE_RE.sub('', output).splitlines():
        trimmed = line.strip()
        if strip_prefix and (m := _PROMPT_PREFIX_RE.match(trimmed)):
            trimmed = trimmed[m.end():].strip()
            line = trimmed
        if (
            trimmed.startswith('#')
            or re.match(r'^---\s+.+\s+---$', trimmed)
            or re.match(r'^\[(?:dis|display)\s+.+\]$', trimmed, re.I)
            or (is_huawei and re.match(r'^huawei\s+versatile\s+routing\s+platform\s+software\s*$', trimmed, re.I))
            or '--more--' in trimmed.lower()
            or (cmd_low in trimmed.lower() and len(trimmed) < len(command) + 5)
        ):
            continue
        echo_tokens = _command_tokens(trimmed)
        if ( 2 <= len(echo_tokens) <= len(command_tokens)  and all(command_tokens[i].startswith(tok) for i, tok in enumerate(echo_tokens))):
            continue
        if any(pat.match(trimmed) for pat in prompt_patterns):
            continue
        cleaned_lines.append(line)
    clean_output = '\n'.join(cleaned_lines).strip('\r\n') or output.strip()
    if platform == 'zte_zxros' and command and 'show lldp neighbor' in cmd_low:
        merged: list[str] = []
        for line in clean_output.splitlines():
            m = re.match(r'^(\s{38,44})(\S+)\s*$', line)
            if m and merged:
                parts = merged[-1].split()
                if len(parts) >= 5:
                    parts[3] += m.group(2)
                    sys_name = " ".join(parts[5:]) if len(parts) > 5 else ""
                    merged[-1] = f"{parts[0]:<17} {parts[1]:<5} {parts[2]:<17} {parts[3]:<30} {parts[4]:<8} {sys_name}".strip()
                    continue
            merged.append(line)
        clean_output = '\n'.join(merged)
    return clean_output, prompt_patterns

def _apply_template_specific_fixes(template_name: str, records: list[dict[str, Any]]) -> None:
    if template_name == 'ruijie_rgos_v12_show_vlan.textfsm':
        for rec in records:
            ports = rec.get('PORTS')
            if isinstance(ports, list) and all(isinstance(ln, str) for ln in ports):
                rec['PORTS'] = ', '.join(ln.rstrip(',') for ln in ports)
    elif template_name == 'h3c_comware_v7_display_vlan_brief.textfsm':
        for rec in records:
            ports = rec.get('PORTS')
            if isinstance(ports, list):
                rec['PORTS'] = ' '.join(' '.join(str(ln).split()) for ln in ports if str(ln).strip())
    elif template_name == 'h3c_comware_v5_display_device_manuinfo.textfsm':
        active_slot = ''
        for rec in records:
            if rec.get('SLOT'):
                active_slot = str(rec['SLOT'])
            elif rec.get('SUBSLOT') and active_slot:
                rec['SLOT'] = active_slot

def smart_parse_cli( output: str,  command: str,  platform: str | None = None,  version: str | None = None,  model: str | None = None,  *,  allow_auto_table: bool = False,) -> dict[str, Any]:
    parser_platform = resolve_textfsm_platform(platform)
    clean_output, prompt_patterns = _clean_cli_output(output, command, platform)
    if err_line := _looks_like_device_error(clean_output):
        logger.info('Device returned error/disabled for %s/%s: %s', platform, command, err_line)
        return _parse_result(False, platform, command, f"设备返回错误回显: {err_line}", candidate_rows=0)
    normalized_command, is_normalized = _normalize_huawei_h3c_command(platform, command)
    if platform == 'juniper_junos' and (clean_output.startswith('<') or clean_output.startswith('<?xml')):
        if records := _parse_xml_to_dicts(clean_output):
            return _parse_result( True, platform, normalized_command, '解析成功 (XML 原生解析)',  template='native_xml_parser', template_source='junos_xml', confidence=1.0, data=records,)
    if platform in ('cisco_nxos', 'arista_eos') and clean_output[:1] in ('{', '['):
        try:
            parsed_json = json.loads(clean_output)
            records = parsed_json if isinstance(parsed_json, list) else [parsed_json]
            return _parse_result(
                True, platform, normalized_command, '解析成功 (JSON 原生解析)',
                template='native_json_parser', template_source='cisco_json', confidence=1.0, data=records,
            )
        except Exception:
            pass
    candidates: list[tuple[Path, str, str]] = []
    if parser_platform:
        dirs = _iter_template_dirs()
        for tpl_plat in _template_platform_candidates(platform or parser_platform):
            for filename in _template_filename_variants(tpl_plat, normalized_command):
                for directory, source in dirs:
                    path = directory / filename
                    if path.exists():
                        candidates.append((path, tpl_plat, source))
                        break
    for template_path, matched_platform, template_source in candidates:
        try:
            from services.textfsm_sandbox_service import parse_template_in_sandbox
            result = parse_template_in_sandbox( template_path.read_text(encoding='utf-8'), clean_output,  max_records=100_000, normalize_records=False,)
            matched_rows = len(result)
            if matched_rows == 0:
                continue
            from services.textfsm_builder_service import find_header_index
            lines = clean_output.splitlines()
            header_idx = find_header_index(lines)
            candidate_rows = sum(
                1 for idx, ln in enumerate(lines)
                if (s := ln.strip())
                and not _SEPARATOR_RE.match(s)
                and not any(pat.match(s) for pat in prompt_patterns)
                and (header_idx is None or idx > header_idx)
            )
            confidence = min(1.0, matched_rows / candidate_rows) if candidate_rows > 0 else 1.0
            if matched_platform != platform:
                confidence *= 0.9
            if is_normalized:
                confidence *= 0.95
            confidence = round(max(0.0, min(1.0, confidence)), 2)
            normalized_records = post_process_parsed_records([  {_STANDARD_FIELDS_MAPPING.get(k.upper(), k.upper()): v for k, v in rec.items()}  for rec in result ])
            _apply_template_specific_fixes(template_path.name, normalized_records)
            return _parse_result(
                True, platform, normalized_command, '解析成功',
                template=template_path.name, template_source=template_source,
                confidence=confidence, candidate_rows=candidate_rows, data=normalized_records,
            )
        except Exception as e:
            logger.warning('TextFSM parse failed for candidate %s (%s): %s', template_path.name, template_source, e)
    if (
        parser_platform
        and any(k in parser_platform.lower() for k in ('huawei', 'comware'))
        and 'lldp neighbor' in normalized_command.lower()
        and 'brief' in normalized_command.lower()
    ):
        if fallback_records := _parse_huawei_lldp_brief_table(clean_output):
            normalized_records = post_process_parsed_records(fallback_records)
            return _parse_result(
                True, platform, normalized_command, '解析成功 (Huawei LLDP brief 兼容解析)',
                template='huawei_lldp_neighbor_brief_fallback', template_source='builtin',
                confidence=0.8, data=normalized_records,
            )
    try:
        from services.textfsm_sandbox_service import parse_ntc_output_in_sandbox
        ntc_platform = 'hp_comware' if parser_platform == 'h3c_comware' else parser_platform
        parsed = parse_ntc_output_in_sandbox( platform=ntc_platform, command=normalized_command, output=clean_output, max_records=100_000,)
        if isinstance(parsed, list) and parsed:
            return _parse_result(
                True, platform, normalized_command, '解析成功 (NTC 原生解析)',
                template='ntc_templates_parse_output', template_source='builtin', confidence=0.9, data=parsed,
            )
    except Exception as exc:
        logger.info('NTC parser fallback failed for %s/%s (%s)', parser_platform, normalized_command, getattr(exc, 'code', 'PARSER_FAILURE'))
    if allow_auto_table:
        try:
            from services.textfsm_builder_service import parse_generic_cli_table_or_kv
            auto_parsed = parse_generic_cli_table_or_kv(clean_output)
            if auto_parsed and auto_parsed.get('records'):
                return _parse_result(
                    True, platform, normalized_command, '解析成功 (通用表格自动解析 · 仅限展示)',
                    template=auto_parsed.get('template') or 'auto_generic_table',
                    template_source='auto-table',
                    confidence=float(auto_parsed.get('confidence') or 0.65),
                    candidate_rows=int(auto_parsed.get('candidate_rows') or len(auto_parsed['records'])),
                    data=auto_parsed['records'],
                )
        except Exception as exc:
            logger.debug('Auto-table display fallback skipped for %s/%s: %s', parser_platform, normalized_command, exc)
    return _parse_result(False, platform, command, '未找到匹配的解析模板，且未匹配到任何原生解析通道', candidate_rows=0)

def parse_with_textfsm(platform: str, command: str, output: str) -> list[dict[str, Any]]:
    return smart_parse_cli(output=output, command=command, platform=platform).get('data') or []
_H3C_MEMORY_FIELDS = (
    ('TOTAL_BYTES', 'TOTAL_MEMORY_MB', 1024 * 1024),
    ('USED_BYTES', 'USED_MEMORY_MB', 1024 * 1024),
    ('TOTAL_KB', 'TOTAL_MEMORY_MB', 1024),
    ('USED_KB', 'USED_MEMORY_MB', 1024),
    ('FREE_KB', 'FREE_MEMORY_MB', 1024),
    ('SHARED_KB', 'SHARED_MEMORY_MB', 1024),
    ('BUFFERS_KB', 'BUFFERS_MEMORY_MB', 1024),
    ('CACHED_KB', 'CACHED_MEMORY_MB', 1024),
    ('USER_FREE_KB', 'USER_FREE_MEMORY_MB', 1024),
)

def post_process_parsed_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for record in records:
        if (cont := record.get('PATH_CONTINUATION')) and record.get('NETWORK') and record.get('NEXT_HOP'):
            cols = re.split(r'\s{2,}', str(record.get('ATTRIBUTES') or '').strip())
            if len(cols) in (3, 4) and all(p.isdigit() for p in cols[:-1]):
                record['AS_PATH'] = ' '.join([cols[-1], *cont])
        for src_k, dst_k, divisor in _H3C_MEMORY_FIELDS:
            if src_k not in record:
                continue
            raw = str(record.pop(src_k) or '').strip()
            if raw and raw != '--':
                try:
                    raw = f'{float(raw) / divisor:.2f} MB'
                except (TypeError, ValueError):
                    pass
            record[dst_k] = raw
        for pct_k in ('USED_RATE', 'FREE_RATIO'):
            if pct_k in record:
                val = str(record.get(pct_k) or '').strip()
                if val and val != '--' and not val.endswith('%'):
                    record[pct_k] = f'{val}%'
        if record.get('SYSTEM_TOTAL_MEMORY') and not record.get('TOTAL_MEMORY_MB'):
            try:
                record['TOTAL_MEMORY_MB'] = str(round(float(record['SYSTEM_TOTAL_MEMORY']) / (1024 * 1024)))
            except Exception:
                pass
        elif record.get('TOTAL_MEMORY_MB') and not record.get('SYSTEM_TOTAL_MEMORY'):
            try:
                record['SYSTEM_TOTAL_MEMORY'] = str(round(float(record['TOTAL_MEMORY_MB']) * 1024 * 1024))
            except Exception:
                pass
        if record.get('MEMORY_USING_PERCENTAGE') and not record.get('MEMORY_USING_PCT'):
            record['MEMORY_USING_PCT'] = record['MEMORY_USING_PERCENTAGE']
        elif record.get('MEMORY_USING_PCT') and not record.get('MEMORY_USING_PERCENTAGE'):
            record['MEMORY_USING_PERCENTAGE'] = record['MEMORY_USING_PCT']
    return records

def parse_with_template_content(template_content: str, output: str) -> list[dict[str, Any]]:
    import textfsm
    try:
        result = textfsm.TextFSM(io.StringIO(template_content)).ParseTextToDicts(output)
        return post_process_parsed_records(result) if isinstance(result, list) else []
    except textfsm.TextFSMTemplateError as e:
        raise ValueError(f"模板语法错误: {e}") from e
    except MemoryError:
        raise
    except Exception as e:
        raise ValueError(f"解析失败: {e}") from e

def _template_catalog_entries(directory: Path | None, source: str) -> dict[str, dict[str, Any]]:
    entries: dict[str, dict[str, Any]] = {}
    if directory is None:
        return entries
    for path in sorted(directory.glob('*.textfsm'), key=_template_catalog_file_sort_key):
        if not (info := _parse_template_filename(path.name)):
            continue
        catalog_fn = _canonical_template_filename(path.name)
        try:
            action_code = template_action_code(path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            continue
        entries.setdefault(catalog_fn, {  **_template_catalog_metadata(info),  'source': source, 'filename': catalog_fn, 'action_code': action_code, })
    return entries

def _template_catalog_directory_fingerprint(directory: Path | None) -> tuple[Any, ...] | None:
    if directory is None:
        return None
    try:
        st = directory.stat()
        return (str(directory.resolve()), st.st_mtime_ns, st.st_ctime_ns, st.st_size)
    except FileNotFoundError:
        return (str(directory), None)

def _invalidate_template_catalog_cache() -> None:
    global _TEMPLATE_CATALOG_CACHE_FINGERPRINT, _TEMPLATE_CATALOG_CACHE_AT, _TEMPLATE_CATALOG_CACHE_ENTRIES
    with _TEMPLATE_CATALOG_CACHE_LOCK:
        _TEMPLATE_CATALOG_CACHE_FINGERPRINT = None
        _TEMPLATE_CATALOG_CACHE_AT = 0.0
        _TEMPLATE_CATALOG_CACHE_ENTRIES = ()

def _template_catalog_snapshot() -> list[dict[str, Any]]:
    global _TEMPLATE_CATALOG_CACHE_FINGERPRINT, _TEMPLATE_CATALOG_CACHE_AT, _TEMPLATE_CATALOG_CACHE_ENTRIES
    builtin, packaged, custom = _get_builtin_templates_dir(), _get_packaged_templates_dir(), _CUSTOM_TEMPLATES_DIR
    custom.mkdir(parents=True, exist_ok=True)
    directories = (builtin, packaged, custom)
    fp = tuple(_template_catalog_directory_fingerprint(p) for p in directories)
    now = time.monotonic()
    with _TEMPLATE_CATALOG_CACHE_LOCK:
        if fp == _TEMPLATE_CATALOG_CACHE_FINGERPRINT and now - _TEMPLATE_CATALOG_CACHE_AT < _TEMPLATE_CATALOG_CACHE_TTL_SECONDS:
            return [dict(item) for item in _TEMPLATE_CATALOG_CACHE_ENTRIES]
        templates: dict[str, dict[str, Any]] = {}
        for d, src in ((builtin, 'builtin'), (packaged, 'builtin'), (custom, 'custom')):
            templates.update(_template_catalog_entries(d, src))
        result = sorted(templates.values(), key=lambda item: item.get('filename', '').lower())
        if fp == tuple(_template_catalog_directory_fingerprint(p) for p in directories):
            _TEMPLATE_CATALOG_CACHE_FINGERPRINT = fp
            _TEMPLATE_CATALOG_CACHE_AT = time.monotonic()
            _TEMPLATE_CATALOG_CACHE_ENTRIES = tuple(dict(item) for item in result)
        else:
            _TEMPLATE_CATALOG_CACHE_FINGERPRINT = None
            _TEMPLATE_CATALOG_CACHE_AT = 0.0
            _TEMPLATE_CATALOG_CACHE_ENTRIES = ()
        return [dict(item) for item in result]

def list_templates(
    platform_filter: str = '',
    search: str = '',
    *,
    exact_platform: bool = False,
    vendor_filter: str = '',
    platform_family_filter: str = '',
    version_filter: str = '',
) -> list[dict[str, Any]]:
    result = _template_catalog_snapshot()
    if platform_filter:
        req_raw = platform_filter.strip().lower()
        if exact_platform:
            result = [t for t in result if str(t.get('platform', '')).strip().lower() == req_raw]
        else:
            req_plat = resolve_textfsm_platform(platform_filter) or req_raw
            result = [t for t in result if (resolve_textfsm_platform(t.get('platform', '')) or t.get('platform', '').lower()) == req_plat]
    if vendor_filter:
        req = _normalize_template_vendor(vendor_filter)
        result = [t for t in result if str(t.get('vendor', '')).strip().lower() == req]
    if platform_family_filter:
        req = _normalize_template_platform_family(platform_family_filter)
        result = [t for t in result if str(t.get('platform_family', '')).strip().lower() == req]
    if version_filter:
        req = _normalize_template_version(version_filter)
        result = [t for t in result if str(t.get('version', '')).strip().lower() == req]
    if search:
        s = search.lower()
        result = [t for t in result if s in t.get('filename', '').lower() or s in t.get('command', '').lower()]
    return result
_VENDOR_ALIASES = { '华为': 'huawei', 'huawei': 'huawei', '华三': 'h3c', 'h3c': 'h3c',  '思科': 'cisco', 'cisco': 'cisco', '锐捷': 'ruijie', 'ruijie': 'ruijie',}

def _normalize_template_vendor(value: str | None) -> str:
    raw = str(value or '').strip().lower()
    return _VENDOR_ALIASES.get(raw, raw)

def _normalize_template_platform_family(value: str | None) -> str:
    raw = str(value or '').strip().lower()
    if raw in {'huawei_vrp5', 'huawei_vrp8', 'huawei_vrp_unknown', 'huawei_vrpv8', 'huawei_vrp'}:
        return 'huawei_vrp'
    if raw.startswith('h3c_comware'):
        return 'h3c_comware'
    if raw == 'maipu' or raw.startswith('maipu_mypower'):
        return 'maipu_mypower'
    if raw == 'ruijie_rgos_rsr' or raw.startswith('ruijie_rgos_rsr_'):
        return 'ruijie_rgos_rsr'
    if raw in {'ruijie', 'ruijie_os'} or raw.startswith('ruijie_rgos'):
        return 'ruijie_rgos'
    if raw in {'zte_zxros', 'zte_rosng', 'zte_os_unknown', 'dptech_conplat_unknown'}:
        return raw
    if raw in {'dptech', 'dptech_ios', 'dptech_conplat', 'dptech_conplat_fw'}:
        return 'dptech_conplat'
    return resolve_textfsm_platform(raw) or raw

def _normalize_template_version(value: str | None) -> str:
    raw = str(value or '').strip().lower()
    if raw in {'generic', 'default', 'common', '通用'}:
        return 'common'
    return f'v{raw}' if raw and not raw.startswith('v') and raw.isdigit() else raw

def resolve_textfsm_template_namespace( platform: str | None, *, platform_family: str | None = None, version: str | None = None,) -> str:
    candidate = str(platform or '').strip().lower()
    family = _normalize_template_platform_family(platform_family or candidate)
    ver = _normalize_template_version(version)
    if family and ver:
        if concrete := _PLANNED_TEMPLATE_PLATFORM_BY_SELECTION.get((family, ver)):
            return concrete
        if family == 'maipu_mypower' and ver == 'common':
            return 'maipu'
    return candidate or family

def _template_catalog_metadata(info: dict[str, Any]) -> dict[str, Any]:
    plat = str(info.get('platform') or '').strip().lower()
    if plat.startswith('h3c_comware'):
        vendor, family = 'h3c', 'h3c_comware'
    elif plat.startswith('huawei_'):
        vendor = 'huawei'
        family = 'huawei_vrp' if plat in {'huawei_vrp', 'huawei_vrpv8', 'huawei_vrp5', 'huawei_vrp8', 'huawei_vrp_unknown'} else plat
    elif plat == 'maipu' or plat.startswith('maipu_mypower'):
        vendor, family = 'maipu', 'maipu_mypower'
    elif plat.startswith('ruijie_rgos_rsr_'):
        vendor, family = 'ruijie', 'ruijie_rgos_rsr'
    elif plat in {'ruijie', 'ruijie_os', 'ruijie_rgos'} or plat.startswith('ruijie_rgos_'):
        vendor, family = 'ruijie', 'ruijie_rgos'
    elif plat in {'dptech', 'dptech_ios', 'dptech_conplat', 'dptech_conplat_fw'}:
        vendor, family = 'dptech', 'dptech_conplat'
    elif plat == 'dptech_conplat_unknown':
        vendor, family = 'dptech', 'dptech_conplat_unknown'
    elif plat in {'zte_zxros', 'zte_rosng', 'zte_os_unknown'}:
        vendor, family = 'zte', plat
    elif plat.startswith('cisco_'):
        vendor, family = 'cisco', plat
    else:
        vendor, family = (plat.split('_', 1)[0] if plat else ''), plat
    version = str(info.get('template_variant') or '').strip().lower() or (
        {'huawei_vrp': 'v5', 'huawei_vrpv8': 'v8'}.get(plat)
        or _PLANNED_TEMPLATE_PLATFORM_VERSIONS.get(plat, 'common')
    )
    return {**info, 'vendor': vendor, 'platform_family': family, 'version': version}
_HUAWEI_COMMON_CANONICAL = {
    'display cpu usage': 'display cpu-usage',
    'display memory usage': 'display memory-usage',
    'display ip routing table statistics': 'display ip routing-table statistics',
    'display ntp service status': 'display ntp-service status',
    'display eth trunk': 'display eth-trunk',
    'display mac address': 'display mac-address',
}
_TEMPLATE_COMMAND_CANONICAL: dict[str, dict[str, str]] = {
    'huawei_yunshan': {
        'display cpu usage': 'display cpu-usage', 'display memory usage': 'display memory-usage',
        'display ip routing table': 'display ip routing-table',
        'display ip routing table statistics': 'display ip routing-table statistics',
        'display eth trunk': 'display eth-trunk', 'display mac address': 'display mac-address',
    },
    'huawei_vrp': _HUAWEI_COMMON_CANONICAL,
    'huawei_vrpv8': _HUAWEI_COMMON_CANONICAL,
    'h3c_comware': {
        'display cpu usage': 'display cpu-usage', 'display cpu usage history': 'display cpu-usage history',
        'display bgp routing table': 'display bgp routing-table',
        'display bgp routing table ipv4': 'display bgp routing-table ipv4',
        'display diagnostic information': 'display diagnostic-information',
        'display ip routing table': 'display ip routing-table',
        'display ip routing table statistics': 'display ip routing-table statistics',
        'display ntp service status': 'display ntp-service status',
        'display link aggregation verbose': 'display link-aggregation verbose',
        'display mac address': 'display mac-address',
        'display lldp neighbor information list': 'display lldp neighbor-information list',
        'display reboot type': 'display reboot-type', 'display system failure': 'display system-failure',
    },
    'cisco_ios': {'show interface transceiver': 'show interfaces transceiver', 'show mac address table': 'show mac address-table'},
    'cisco_nxos': {'show ntp peer status': 'show ntp peer-status'},
    'ruijie_rgos_v12': {'show spanning tree summary': 'show spanning-tree summary'},
    'ruijie_rgos_v11': {'show spanning tree summary': 'show spanning-tree summary'},
}

def _canonical_template_command(platform: str, command: str) -> str:
    comp_key = re.sub(r'\s+', ' ', str(command or '').strip().lower()).replace('-', ' ')
    pk = str(platform or '').lower()
    if pk in {'huawei_vrp5', 'huawei_vrp8', 'huawei_vrp_unknown'}:
        pk = 'huawei_vrp'
    elif pk.startswith('h3c_comware_'):
        pk = 'h3c_comware'
    return _TEMPLATE_COMMAND_CANONICAL.get(pk, {}).get(comp_key, command)
_PLATFORM_CANDIDATE_ALIASES = {
    'huawei': 'huawei_vrp', 'vrp': 'huawei_vrp', 'vrp5': 'huawei_vrp', 'vrp8': 'huawei_vrpv8',
    'h3c': 'h3c_comware', 'comware': 'h3c_comware', 'hp_comware': 'h3c_comware_v5',
    'h3c_comware9': 'h3c_comware_v9', 'h3c_comware_v5': 'h3c_comware_v5',
    'h3c_comware_v7': 'h3c_comware_v7', 'h3c_comware_v9': 'h3c_comware_v9',
    'cisco': 'cisco_ios', 'ios': 'cisco_ios', 'iosxe': 'cisco_xe',
    'dptech': 'dptech_ios', 'dptech_conplat': 'dptech_ios', 'dptech_conplat_fw': 'dptech_ios',
}

def _template_platform_candidates(platform: str) -> list[str]:
    raw = str(platform or '').strip().lower()
    if raw in _PLANNED_TEMPLATE_PLATFORM_CANDIDATES:
        return list(_PLANNED_TEMPLATE_PLATFORM_CANDIDATES[raw])
    normalized = resolve_textfsm_platform(_PLATFORM_CANDIDATE_ALIASES.get(raw, raw)) or ''
    selected = _PLATFORM_CANDIDATE_ALIASES.get(raw, normalized)
    if selected == 'huawei_vrp5':
        return ['huawei_vrp5', 'huawei_vrp']
    if selected == 'huawei_vrp':
        return ['huawei_vrp5', 'huawei_vrp', 'huawei_vrpv8']
    for prefix, cands in (
        ('h3c_comware_v3', ['h3c_comware_v3', 'h3c_comware_v5', 'h3c_comware']),
        ('h3c_comware_v5', ['h3c_comware_v5', 'h3c_comware']),
        ('h3c_comware_v9', ['h3c_comware_v9', 'h3c_comware']),
        ('h3c_comware_v7', ['h3c_comware_v7', 'h3c_comware']),
    ):
        if selected.startswith(prefix):
            return cands
    if selected == 'h3c_comware':
        return ['h3c_comware_v7', 'h3c_comware']
    if selected == 'ruijie_rgos':
        return ['ruijie_rgos']
    candidates = ([normalized] if normalized else []) + _COMPATIBLE_PLATFORMS.get(normalized, [])
    return list(dict.fromkeys(candidates))

def _command_tokens(value: str) -> list[str]:
    return [part for part in re.split(r'[^a-z0-9]+', str(value or '').lower()) if part]

def _fuzzy_command_score(query: str, command: str) -> int:
    q_toks, c_toks = _command_tokens(query), _command_tokens(command)
    if not q_toks or not c_toks or len(q_toks) > len(c_toks) or not c_toks[0].startswith(q_toks[0]):
        return 0
    exact = 0
    for q, c in zip(q_toks, c_toks):
        if c == q:
            exact += 1
        elif not c.startswith(q):
            return 0
    return 1000 + exact * 40 + len(q_toks) * 10 - len(c_toks)

def list_template_suggestions(platform: str, query: str, limit: int = 8) -> list[dict[str, Any]]:
    norm_q = str(query or '').strip()
    if len(norm_q) < 2:
        return []
    norm_plat = str(platform or '').strip().lower()
    req_h3c_ver = norm_plat.rsplit('_', 1)[-1] if norm_plat in {'h3c_comware_v3', 'h3c_comware_v5', 'h3c_comware_v7', 'h3c_comware_v9'} else ''
    platform_candidates = _template_platform_candidates(platform)
    if not platform_candidates:
        return []
    platform_rank = {item: idx for idx, item in enumerate(platform_candidates)}
    templates = [it for it in list_templates() if str(it.get('platform') or '').lower() in platform_rank]
    if req_h3c_ver:
        allowed = {req_h3c_ver, 'common', *(['v5'] if req_h3c_ver == 'v3' else [])}
        templates = [ it for it in templates  if str(it.get('platform') or '').lower() != 'h3c_comware'  or str(it.get('version') or '').strip().lower() in allowed]
    best_by_cmd: dict[str, tuple[int, int, dict[str, Any]]] = {}
    for item in templates:
        cmd = str(item.get('command') or '').strip()
        if not (score := _fuzzy_command_score(norm_q, cmd)):
            continue
        item_plat = str(item.get('platform') or '').lower()
        t_rank = (
            (0 if str(item.get('version') or '').strip().lower() == req_h3c_ver else 1)
            if (req_h3c_ver and item_plat == 'h3c_comware')
            else platform_rank.get(item_plat, 99)
        )
        entry = (score, t_rank, item)
        pref = lambda e: (e[1], -e[0], 0 if e[2].get('source') == 'custom' else 1)
        prev = best_by_cmd.get(cmd.lower())
        if prev is None or pref(entry) < pref(prev):
            best_by_cmd[cmd.lower()] = entry
    ranked = sorted( best_by_cmd.values(),  key=lambda e: (-e[0], e[1], len(str(e[2].get('command') or ''))),)[:max(1, min(int(limit or 8), 20))]
    return [
        {
            'platform': it.get('platform', ''), 'command': it.get('command', ''),
            'filename': it.get('filename', ''), 'source': it.get('source', ''),
            'version': it.get('version', ''), 'score': score,
        }
        for score, _, it in ranked
    ]
_KNOWN_PLATFORMS: tuple[str, ...] = tuple(sorted((
    'cisco_ios', 'cisco_xe', 'cisco_nxos', 'cisco_xr', 'cisco_asa', 'cisco_ftd', 'cisco_fxos',
    'cisco_wlc', 'cisco_viptela', 'cisco_s300', 'cisco_s200', 'cisco_apic',
    'huawei_yunshan', 'huawei_vrp_unknown', 'huawei_vrp5', 'huawei_vrp8', 'huawei_vrpv8', 'huawei_vrp',
    'huawei_smartax', 'huawei_ont',
    'h3c_comware_unknown', 'h3c_comware_v3', 'h3c_comware_v5', 'h3c_comware_v7', 'h3c_comware_v9', 'h3c_comware',
    'juniper_junos', 'juniper_screenos', 'arista_eos', 'paloalto_panos', 'fortinet',
    'checkpoint_gaia', 'hillstone_stoneos',
    'ruijie_rgos_rsr_v10', 'ruijie_rgos_unknown', 'ruijie_rgos_v10', 'ruijie_rgos_v11', 'ruijie_rgos_v12',
    'ruijie_rgos', 'ruijie_os', 'zte_os_unknown', 'zte_rosng', 'zte_zxros', 'raisecom_ros',
    'maipu_mypower_unknown', 'maipu_mypower_v6', 'maipu_mypower_v8', 'maipu_mypower_v9', 'maipu_mypower', 'maipu',
    'dcn_dcnos', 'dptech_conplat_unknown', 'dptech_conplat_fw', 'dptech_conplat', 'dptech_ios', 'dptech',
    'fiberhome_fengine', 'linux', 'alcatel_aos', 'alcatel_sros', 'aruba_aoscx', 'aruba_os',
    'brocade_fastiron', 'brocade_netiron', 'dell_force10', 'dell_os10', 'extreme_exos',
    'f5_ltm', 'f5_tmsh', 'mikrotik_routeros', 'nokia_sros', 'vyatta_vyos',
), key=len, reverse=True))

def _parse_template_filename(filename: str) -> dict[str, Any] | None:
    if not filename.endswith('.textfsm'):
        return None
    stem = filename[:-len('.textfsm')]
    if stem.lower().startswith(('hp_comware_', 'h3c_comware9_')):
        return None
    for platform in _KNOWN_PLATFORMS:
        if stem.startswith(platform + '_'):
            cmd = stem[len(platform) + 1:].replace('_', ' ')
            public_plat = 'h3c_comware' if platform.startswith('h3c_comware') else platform
            variant = (
                platform.rsplit('_', 1)[-1]
                if (platform.startswith('h3c_comware_v') or platform == 'h3c_comware_unknown')
                else _PLANNED_TEMPLATE_PLATFORM_VERSIONS.get(platform)
            )
            return { 'platform': public_plat,  'command': _canonical_template_command(platform, cmd),  'stem': stem,  **({'template_variant': variant} if variant else {}),}
    parts = stem.split('_', 1)
    if len(parts) == 2:
        return {'platform': parts[0], 'command': _canonical_template_command(parts[0], parts[1].replace('_', ' ')), 'stem': stem}
    return {'platform': stem, 'command': '', 'stem': stem}

def get_template_content(filename: str) -> tuple[str, str]:
    _validate_template_filename(filename)
    filename = _canonical_template_filename(filename)
    aliases = _template_filename_aliases(filename)
    for directory, source in _iter_template_dirs():
        for candidate in aliases:
            path = directory / candidate
            if path.exists():
                try:
                    return path.read_text(encoding='utf-8'), source
                except FileNotFoundError:
                    continue
    raise FileNotFoundError(f"模板不存在: {filename}")

def save_custom_template(
    filename: str,
    content: str,
    *,
    action_code: str | None = None,
    create_only: bool = False,
    expected_hash: str | None = None,
    expected_source: str | None = None,
) -> dict[str, Any]:
    import textfsm
    filename = _canonical_template_filename(filename)
    _validate_template_filename(filename)
    if expected_hash is not None and not re.fullmatch(r'[0-9a-fA-F]{64}', str(expected_hash)):
        raise ValueError('expected_hash 必须是 SHA-256 十六进制值')
    if expected_source is not None and expected_source not in {'custom', 'builtin'}:
        raise ValueError('expected_source 必须为 custom 或 builtin')
    if expected_source is not None and expected_hash is None:
        raise ValueError('expected_source 需要与 expected_hash 一起传入')
    content = _apply_template_action_metadata(content, action_code)
    try:
        textfsm.TextFSM(io.StringIO(content))
    except textfsm.TextFSMTemplateError as e:
        raise ValueError(f"模板语法错误: {e}") from e
    path = _CUSTOM_TEMPLATES_DIR / filename
    aliases = _template_filename_aliases(filename)
    with _template_storage_lock():
        if create_only and any((_CUSTOM_TEMPLATES_DIR / cand).exists() for cand in aliases):
            raise TemplateConflictError('同名自定义模板已存在，请刷新后再编辑')
        if expected_hash is not None:
            try:
                cur_content, cur_source = get_template_content(filename)
            except FileNotFoundError as exc:
                raise TemplateConflictError('模板已被删除，请刷新后重试') from exc
            if template_content_hash(cur_content) != str(expected_hash).lower():
                raise TemplateConflictError('模板内容已被其他操作修改，请刷新后重试')
            if expected_source is not None and cur_source != expected_source:
                raise TemplateConflictError('模板来源已发生变化，请刷新后重试')
        _atomic_write_template(path, content)
        for cand in aliases:
            alias_path = _CUSTOM_TEMPLATES_DIR / cand
            if alias_path != path and alias_path.exists():
                alias_path.unlink()
        _invalidate_template_catalog_cache()
    meta = _template_catalog_metadata(_parse_template_filename(filename) or {})
    return {
        'filename': filename,
        'platform': meta.get('platform', ''),
        'platform_family': meta.get('platform_family', ''),
        'vendor': meta.get('vendor', ''),
        'version': meta.get('version', ''),
        'template_variant': meta.get('template_variant', ''),
        'command': meta.get('command', ''),
        'action_code': template_action_code(content),
        'source': 'custom',
        'size': len(content),
    }

def delete_custom_template(filename: str) -> bool:
    _validate_template_filename(filename)
    deleted = False
    with _template_storage_lock():
        for cand in _template_filename_aliases(filename):
            path = _CUSTOM_TEMPLATES_DIR / cand
            if path.exists():
                path.unlink()
                deleted = True
        if deleted:
            _invalidate_template_catalog_cache()
    return deleted

def get_supported_platforms() -> list[str]:
    return sorted({t.get('platform', '') for t in list_templates() if t.get('platform', '')})
