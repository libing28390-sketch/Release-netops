"""Port identity, physical access confirmation and topology trace evidence."""
from core.interface_utils import normalize_interface_name
from datetime import datetime
from datetime import timezone
from typing import Any
import json as _json
import logging
import re
from services.ip_locator_parsers import ( _parse_vlan_id,)
logger = logging.getLogger(__name__)
_TRACE_AGGREGATION_TYPES = frozenset({  'port_channel', 'port-channel', 'lag', 'aggregation', 'eth_trunk', 'eth-trunk', })
_TRACE_AGGREGATION_NAME_RE = re.compile(r'^(?:bagg|ragg|po|be|eth-trunk)\d*$')
_TRACE_ACCESS_MODES = frozenset({'access', 'edge', 'untagged'})
_TRACE_PHYSICAL_TYPES = frozenset({'physical', 'ethernet', 'ethernet_port', 'port', 'access'})

def _trace_interface_is_aggregation(interface_row: dict[str, Any]) -> bool:
    """Return whether an inventory interface represents a logical bundle."""
    interface_type = str(interface_row.get('interface_type') or '').strip().lower()
    if interface_type in _TRACE_AGGREGATION_TYPES:
        return True
    return bool(_TRACE_AGGREGATION_NAME_RE.fullmatch(  normalize_interface_name(interface_row.get('interface_name') or '').lower() ))

def _trace_aggregation_number(value: Any) -> str:
    """Extract the numeric bundle id from a normalized interface name."""
    match = re.search(r'(\d+)$', normalize_interface_name(str(value or '')).lower())
    return match.group(1) if match else ''

def _trace_access_evidence(interface_row: dict[str, Any]) -> list[str]:
    """Return positive evidence that a physical interface is an access port.

    ``interfaces.switchport_mode`` defaults to ``access`` and several
    collectors use that value as a placeholder until VLAN discovery runs.
    Therefore the mode alone is not enough to terminate a path trace.  A
    configured access VLAN is authoritative; ``edge``/``untagged`` are
    explicit non-default modes and are also safe positive evidence.
    """
    interface_type = str(interface_row.get('interface_type') or '').strip().lower()
    if interface_type not in _TRACE_PHYSICAL_TYPES or _trace_interface_is_aggregation(interface_row):
        return []
    mode = str(interface_row.get('switchport_mode') or '').strip().lower()
    if mode not in _TRACE_ACCESS_MODES:
        return []
    evidence: list[str] = []
    access_vlan = interface_row.get('access_vlan')
    if _parse_vlan_id(access_vlan) is not None:
        evidence.append('access_vlan')
    if mode in {'edge', 'untagged'}:
        evidence.append(f'switchport_mode:{mode}')
    return evidence

def _trace_observation_not_older(candidate: Any, baseline: Any) -> bool:
    """Compare two optional observation timestamps without guessing on parse failure."""
    candidate_text = str(candidate or '').strip()
    baseline_text = str(baseline or '').strip()
    if not candidate_text:
        return False
    if not baseline_text:
        return True
    try:
        candidate_at = datetime.fromisoformat(candidate_text.replace('Z', '+00:00'))
        baseline_at = datetime.fromisoformat(baseline_text.replace('Z', '+00:00'))
        if candidate_at.tzinfo is None:
            candidate_at = candidate_at.replace(tzinfo=timezone.utc)
        if baseline_at.tzinfo is None:
            baseline_at = baseline_at.replace(tzinfo=timezone.utc)
        return candidate_at >= baseline_at
    except (TypeError, ValueError, OverflowError):
        return False

def _trace_observation_age_seconds(value: Any) -> float | None:
    text = str(value or '').strip()
    if not text:
        return None
    try:
        observed_at = datetime.fromisoformat(text.replace('Z', '+00:00'))
        if observed_at.tzinfo is None:
            observed_at = observed_at.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - observed_at.astimezone(timezone.utc)).total_seconds()
    except (TypeError, ValueError, OverflowError):
        return None

def _trace_identity_confirms_access_terminal(identity: dict[str, Any]) -> bool:
    """Return whether an interface identity is safe to use as a terminal port."""
    return bool(
        identity.get('has_interface_record')
        and identity.get('is_physical')
        and identity.get('is_access')
        and not identity.get('is_aggregation')
        and not identity.get('is_trunk')
    )

def _load_trace_port_identity(
    conn,
    device_id: str,
    port: str,
    vlan_id: Any = None,
    *,
    preloaded_interfaces: list[dict[str, Any]] | None = None,
    preloaded_vlan_port_obs: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Expand a MAC-table port into its logical bundle and physical members.

    The MAC table may report ``BAGG15`` while topology discovery persists the
    link with the aggregation interface id, the raw ``Bridge-Aggregation15``
    name, or only the physical member in ``members_json``.  A trace must use
    all of those identities when joining the two evidence sources.
    """
    requested_name = str(port or '').strip()
    requested_norm = normalize_interface_name(requested_name).lower()
    identity: dict[str, Any] = {
        'requested_port': requested_name,
        'requested_norm': requested_norm,
        'port_norms': {requested_norm} if requested_norm else set(),
        'port_names': {requested_name.lower()} if requested_name else set(),
        'interface_ids': set(),
        'has_interface_record': False,
        'is_aggregation': bool(_TRACE_AGGREGATION_NAME_RE.fullmatch(requested_norm)),
        'is_trunk': False,
        'is_physical': False,
        'is_access': False,
        'access_evidence': [],
        'logical_interface_ids': set(),
        'member_interface_ids': set(),
        'vlan_port_observation': None,
    }
    if preloaded_interfaces is not None:
        rows = preloaded_interfaces
    else:
        try:
            rows = [dict(row) for row in conn.execute(
                '''SELECT id, device_id, interface_name, interface_type,
                          parent_interface_id, channel_group, switchport_mode,
                          access_vlan, last_seen
                   FROM interfaces WHERE device_id = ?''',
                (device_id,),
            ).fetchall()]
        except Exception as exc:
            logger.debug('[IPLocator] trace interface inventory lookup failed for %s/%s: %s', device_id, port, exc)
            return identity
    by_id = {str(row.get('id')): row for row in rows if row.get('id')}
    direct_rows = [ row for row in rows  if requested_norm and normalize_interface_name(row.get('interface_name') or '').lower() == requested_norm]
    identity['has_interface_record'] = bool(direct_rows)
    current_vlan_port = None
    current_interface_observation = None
    parsed_vlan_id = _parse_vlan_id(vlan_id)
    if requested_norm and parsed_vlan_id is not None:
        observation = None
        if preloaded_vlan_port_obs is not None:
            observation = preloaded_vlan_port_obs.get(requested_norm)
        else:
            sp_name = '_nexora_port_id_sp'
            sp_created = False
            try:
                try:
                    conn.execute(f'SAVEPOINT {sp_name}')
                    sp_created = True
                except Exception:
                    sp_created = False
                observation = conn.execute(
                    '''SELECT p.vlan_id, p.interface_name, p.port_mode, p.tagging,
                              p.observed_at AS vlan_observed_at,
                              i.interface_name AS observed_interface_name,
                              i.interface_type AS observed_interface_type,
                              i.description AS observed_description,
                              i.admin_status AS observed_admin_status,
                              i.oper_status AS observed_oper_status,
                              i.observed_at AS interface_observed_at
                       FROM cmdb_device_vlan_port_observations p
                       JOIN cmdb_collection_snapshots vlan_snapshot
                         ON vlan_snapshot.device_id = p.device_id
                        AND vlan_snapshot.domain = 'vlan_inventory'
                        AND vlan_snapshot.successful_generation = p.generation
                       LEFT JOIN cmdb_device_interface_observations i
                         ON i.device_id = p.device_id
                        AND LOWER(i.normalized_interface_name) = LOWER(p.normalized_interface_name)
                       LEFT JOIN cmdb_collection_snapshots interface_snapshot
                         ON interface_snapshot.device_id = i.device_id
                        AND interface_snapshot.domain = 'interface_inventory'
                        AND interface_snapshot.successful_generation = i.generation
                       WHERE p.device_id = ?
                         AND p.vlan_id = ?
                         AND LOWER(p.normalized_interface_name) = ?
                         AND (i.device_id IS NULL OR interface_snapshot.successful_generation IS NOT NULL)
                       ORDER BY p.observed_at DESC
                       LIMIT 1''',
                    (device_id, parsed_vlan_id, requested_norm),
                ).fetchone()
                if sp_created:
                    conn.execute(f'RELEASE SAVEPOINT {sp_name}')
            except Exception as exc:
                if sp_created:
                    try:
                        conn.execute(f'ROLLBACK TO SAVEPOINT {sp_name}')
                        conn.execute(f'RELEASE SAVEPOINT {sp_name}')
                    except Exception:
                        pass
                # Older catalogs or incomplete snapshot migrations must fail closed.
                logger.debug( '[IPLocator] current VLAN port identity unavailable for %s/%s/%s: %s',  device_id,  parsed_vlan_id,  port,  exc,)
        if observation:
            current_vlan_port = dict(observation)
            identity['vlan_port_observation'] = {
                'vlan_id': int(current_vlan_port.get('vlan_id') or 0),
                'port_mode': str(current_vlan_port.get('port_mode') or 'unknown'),
                'tagging': str(current_vlan_port.get('tagging') or 'unknown'),
                'observed_at': current_vlan_port.get('vlan_observed_at'),
            }
            if current_vlan_port.get('observed_interface_type'):
                current_interface_observation = {
                    'interface_name': current_vlan_port.get('observed_interface_name') or port,
                    'interface_type': current_vlan_port.get('observed_interface_type'),
                    'description': current_vlan_port.get('observed_description') or '',
                    'admin_status': current_vlan_port.get('observed_admin_status') or 'unknown',
                    'oper_status': current_vlan_port.get('observed_oper_status') or 'unknown',
                    'switchport_mode': current_vlan_port.get('port_mode') or 'unknown',
                    'access_vlan': parsed_vlan_id if current_vlan_port.get('port_mode') == 'access' else None,
                    'native_vlan': None,
                    'allowed_vlans': '',
                    '_current_cmdb_snapshot': True,
                }
                direct_rows.append(current_interface_observation)
                identity['has_interface_record'] = True
    logical_ids: set[str] = set()
    parent_ids: set[str] = set()
    for row in direct_rows:
        row_id = str(row.get('id') or '')
        if row_id and _trace_interface_is_aggregation(row):
            logical_ids.add(row_id)
        parent_id = str(row.get('parent_interface_id') or '')
        if parent_id:
            parent_ids.add(parent_id)
        # Some older inventories retained channel_group on the member but did
        # not backfill parent_interface_id.  Recover the logical interface by
        # its bundle number when the parent row is present.
        channel_group = str(row.get('channel_group') or '').strip()
        if channel_group and not parent_id:
            for candidate in rows:
                if not _trace_interface_is_aggregation(candidate):
                    continue
                if _trace_aggregation_number(candidate.get('interface_name')) == channel_group:
                    candidate_id = str(candidate.get('id') or '')
                    if candidate_id:
                        parent_ids.add(candidate_id)
    logical_ids.update(parent_ids)
    for logical_id in list(logical_ids):
        parent_row = by_id.get(logical_id)
        if parent_row and _trace_interface_is_aggregation(parent_row):
            identity['is_aggregation'] = True
    member_rows = [ row for row in rows  if str(row.get('parent_interface_id') or '') in logical_ids]
    candidate_rows = direct_rows + [ by_id[parent_id] for parent_id in logical_ids  if parent_id in by_id and by_id[parent_id] not in direct_rows] + member_rows
    for row in candidate_rows:
        row_id = str(row.get('id') or '')
        if row_id:
            identity['interface_ids'].add(row_id)
        if row_id in logical_ids:
            identity['logical_interface_ids'].add(row_id)
        elif str(row.get('parent_interface_id') or '') in logical_ids:
            identity['member_interface_ids'].add(row_id)
        raw_name = str(row.get('interface_name') or '').strip()
        normalized = normalize_interface_name(raw_name).lower()
        if raw_name:
            identity['port_names'].add(raw_name.lower())
        if normalized:
            identity['port_norms'].add(normalized)
        if _trace_interface_is_aggregation(row):
            identity['is_aggregation'] = True
        if str(row.get('switchport_mode') or '').strip().lower() in {'trunk', 'hybrid', 'tagged'}:
            identity['is_trunk'] = True
    # Only a directly matched physical row can prove that the MAC-table port
    # is a host-facing access port.  Do not infer this from the absence of
    # LLDP/topology: synthetic topology rows and the schema default both use
    # ``access`` without carrying a VLAN fact.
    access_evidence: set[str] = set()
    current_vlan_mode = str((current_vlan_port or {}).get('port_mode') or '').strip().lower()
    current_vlan_tagging = str((current_vlan_port or {}).get('tagging') or '').strip().lower()
    if current_vlan_port:
        is_hybrid_untagged = (current_vlan_mode == 'hybrid' and current_vlan_tagging == 'untagged')
        if current_vlan_mode == 'access' or is_hybrid_untagged:
            identity['is_trunk'] = False
        elif current_vlan_mode == 'trunk' or current_vlan_tagging == 'tagged':
            identity['is_trunk'] = True
        if current_interface_observation:
            identity['is_physical'] = ( str(current_interface_observation.get('interface_type') or '').strip().lower()  in _TRACE_PHYSICAL_TYPES)
            if is_hybrid_untagged and identity['is_physical'] and not identity['is_aggregation']:
                identity['is_access'] = True
                access_evidence.add('cmdb_vlan_hybrid_untagged')
        elif (current_vlan_mode == 'access' or is_hybrid_untagged) and any(
            str(r.get('interface_type') or '').strip().lower() in _TRACE_PHYSICAL_TYPES
            and not _trace_interface_is_aggregation(r)
            for r in direct_rows
        ):
            identity['is_physical'] = True
            identity['is_access'] = True
            access_evidence.add('cmdb_vlan_hybrid_untagged' if is_hybrid_untagged else 'cmdb_vlan_access')
    for row in direct_rows:
        interface_type = str(row.get('interface_type') or '').strip().lower()
        if interface_type not in _TRACE_PHYSICAL_TYPES or _trace_interface_is_aggregation(row):
            continue
        if (
            current_vlan_port
            and current_interface_observation
            and str(current_interface_observation.get('interface_type') or '').strip().lower()
            not in _TRACE_PHYSICAL_TYPES
        ):
            continue
        if current_vlan_port and current_interface_observation and not row.get('_current_cmdb_snapshot'):
            if current_vlan_mode == 'trunk' or current_vlan_tagging == 'tagged':
                continue
            if current_vlan_mode != 'access' and not (
                _trace_observation_not_older( row.get('last_seen'), current_vlan_port.get('vlan_observed_at'),)
                and _trace_observation_not_older( row.get('last_seen'), current_vlan_port.get('interface_observed_at'),)
            ):
                continue
        identity['is_physical'] = True
        row_is_current_snapshot = bool(row.get('_current_cmdb_snapshot'))
        if current_vlan_port and not row_is_current_snapshot:
            # A current VLAN snapshot with an explicit trunk/tagged member
            # overrides older shared interface policy. For unknown VLAN mode,
            # only a newer shared interface row may provide access evidence.
            if current_vlan_mode in {'trunk'} or current_vlan_tagging == 'tagged':
                continue
            if current_vlan_mode == 'access':
                access_evidence.add('current_vlan_snapshot:access')
                continue
            if not _trace_observation_not_older(row.get('last_seen'), current_vlan_port.get('vlan_observed_at')):
                continue
        if current_vlan_port and row_is_current_snapshot and current_vlan_mode == 'access':
            access_evidence.add('current_vlan_snapshot:access')
            continue
        access_evidence.update(_trace_access_evidence(row))
    identity['access_evidence'] = sorted(access_evidence)
    identity['is_access'] = bool(identity['is_physical'] and access_evidence)
    # A direct MAC-table bundle name is authoritative enough to prevent a
    # false terminal classification even if interface inventory is incomplete.
    if requested_norm and _TRACE_AGGREGATION_NAME_RE.fullmatch(requested_norm):
        identity['is_aggregation'] = True
    return identity

def _decode_trace_members(row: dict[str, Any]) -> list[dict[str, Any]]:
    """Read aggregation members from the dedicated column or legacy metadata."""
    raw = row.get('members_json')
    if not raw:
        try:
            metadata = _json.loads(row.get('metadata_json') or '{}')
            raw = metadata.get('members') if isinstance(metadata, dict) else None
        except (TypeError, ValueError):
            raw = None
    if isinstance(raw, str):
        try:
            raw = _json.loads(raw)
        except (TypeError, ValueError):
            return []
    return [item for item in (raw or []) if isinstance(item, dict)]

def _find_topology_trace_neighbor( conn,  device_id: str,  port: str,  identity: dict[str, Any] | None = None,) -> dict[str, Any] | None:
    """Find a downstream neighbor using physical, logical, and member evidence."""
    identity = identity or _load_trace_port_identity(conn, device_id, port)
    try:
        rows = [dict(row) for row in conn.execute(
            '''SELECT * FROM topology_links
               WHERE source_device_id = ? OR target_device_id = ?''',
            (device_id, device_id),
        ).fetchall()]
    except Exception as exc:
        logger.debug('[IPLocator] topology trace lookup failed for %s/%s: %s', device_id, port, exc)
        return None
    matches: list[dict[str, Any]] = []
    interface_ids = {str(item) for item in identity.get('interface_ids') or set()}
    port_norms = {str(item).lower() for item in identity.get('port_norms') or set() if item}
    port_names = {str(item).lower() for item in identity.get('port_names') or set() if item}
    for row in rows:
        status = str(row.get('status') or '').strip().lower()
        if status in {'down', 'stale', 'inactive', 'deleted'}:
            continue
        for side, other_side in (('source', 'target'), ('target', 'source')):
            if str(row.get(f'{side}_device_id') or '') != str(device_id):
                continue
            neighbor_id = str(row.get(f'{other_side}_device_id') or '')
            if not neighbor_id or neighbor_id == str(device_id):
                continue
            score = 0
            match_kind = ''
            current_interface_id = str(row.get(f'{side}_interface_id') or '')
            if current_interface_id and current_interface_id in interface_ids:
                score = max(score, 100)
                match_kind = 'interface_id'
            current_raw = str(row.get(f'{side}_port') or '').strip()
            current_normalized = str(row.get(f'{side}_port_normalized') or '').strip().lower()
            for candidate in (current_normalized, normalize_interface_name(current_raw).lower()):
                if candidate and candidate in port_norms:
                    score = max(score, 90)
                    match_kind = match_kind or 'port_normalized'
            aggregation_name = str(row.get(f'{side}_aggregation_name') or '').strip()
            if aggregation_name and ( aggregation_name.lower() in port_names  or normalize_interface_name(aggregation_name).lower() in port_norms):
                score = max(score, 90)
                match_kind = match_kind or 'aggregation_name'
            # Logical aggregation links can intentionally leave the
            # normalized endpoint blank.  Their member records still carry
            # the physical interface identities, so match those as well.
            for member in _decode_trace_members(row):
                for endpoint_key in ('source', 'target'):
                    endpoint = member.get(endpoint_key)
                    if not isinstance(endpoint, dict):
                        continue
                    if str(endpoint.get('device_id') or '') != str(device_id):
                        continue
                    member_values = { str(endpoint.get('name') or '').strip().lower(),  str(endpoint.get('normalized') or '').strip().lower(),}
                    member_norms = { normalize_interface_name(value).lower()  for value in member_values if value}
                    if member_values & port_names or member_norms & port_norms:
                        score = max(score, 85)
                        match_kind = match_kind or 'aggregation_member'
            if score <= 0:
                continue
            matches.append({
                'neighbor_id': neighbor_id,
                'neighbor_name': str(row.get(f'{other_side}_hostname') or '').strip(),
                'neighbor_port': str( row.get(f'{other_side}_port')  or row.get(f'{other_side}_port_normalized')  or '').strip(),
                'match_kind': match_kind or 'topology',
                'link_kind': str(row.get('link_kind') or '').strip().lower(),
                'score': score,
                'confidence': float(row.get('confidence') or 0),
                'last_seen': str(row.get('last_seen') or ''),
                'updated_at': str(row.get('updated_at') or ''),
            })
    if not matches:
        return None
    # Stable multi-pass ordering keeps the highest-quality evidence first,
    # then prefers recent observations and finally a stable neighbour id.
    matches.sort(key=lambda item: item['neighbor_id'])
    matches.sort(key=lambda item: (item['last_seen'], item['updated_at']), reverse=True)
    matches.sort(key=lambda item: float(item['confidence']), reverse=True)
    matches.sort(key=lambda item: int(item['score']), reverse=True)
    return matches[0]
