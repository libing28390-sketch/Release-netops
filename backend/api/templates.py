from fastapi import APIRouter, HTTPException, Body
from pydantic import BaseModel, Field
import logging
import os
import re
import uuid
import json
import threading
import time
from datetime import datetime, timezone
from urllib.request import urlopen
from urllib.error import URLError
from database import get_db_connection
from services.audit_service import log_audit_event
from services.config_template_validation_service import validate_template
from services.config_template_center_service import checksum, json_value, normalize_template_definition, template_quality_score
from services.config_vendor_platform_service import validate_vendor_platform
from core.config import settings
from core.rbac import require_permission
router = APIRouter()
logger = logging.getLogger(__name__)
_TEMPLATES_CACHE_TTL_SECONDS = max(0.0, float(os.environ.get('TEMPLATES_CACHE_TTL_SECONDS', '2')))
_templates_cache_lock = threading.Lock()
_templates_cache: tuple[float, list[dict]] | None = None
_TEMPLATE_BASE_COLS = 'id, name, type, category, vendor, content, rollback, description, platform_family, software_version, official_reference, validation_status, last_used'
_TEMPLATE_CENTER_COLS = 'code, source_type, risk_level, status, current_version, is_official, created_by, created_at, updated_at, variable_schema_json, example_values_json, usage_notes, risk_notes, tags_json, favorite_count, use_count, quality_score'

def _template_select_cols(supports_center: bool, *, alias_last_used: bool = False) -> str:
    base = _TEMPLATE_BASE_COLS.replace('last_used', 'last_used as lastUsed') if alias_last_used else _TEMPLATE_BASE_COLS
    return f'{base}, {_TEMPLATE_CENTER_COLS}' if supports_center else base

def _read_local_templates() -> list[dict]:
    conn = get_db_connection()
    try:
        supports = _supports_template_center_columns(conn)
        cols = _template_select_cols(supports, alias_last_used=True)
        where = " WHERE COALESCE(status, 'draft') <> 'archived'" if supports else ''
        templates = conn.execute(f'SELECT {cols} FROM templates{where}').fetchall()
        return [dict(template) for template in templates]
    finally:
        conn.close()

def _read_local_templates_cached() -> list[dict]:
    global _templates_cache
    if _TEMPLATES_CACHE_TTL_SECONDS <= 0:
        return _read_local_templates()
    now = time.monotonic()
    with _templates_cache_lock:
        if _templates_cache and now - _templates_cache[0] < _TEMPLATES_CACHE_TTL_SECONDS:
            return [dict(template) for template in _templates_cache[1]]
        templates = _read_local_templates()
        _templates_cache = (time.monotonic(), templates)
        return [dict(template) for template in templates]

def _invalidate_templates_cache() -> None:
    global _templates_cache
    with _templates_cache_lock:
        _templates_cache = None

def _supports_template_center_columns(conn) -> bool:
    try:
        conn.execute('SELECT variable_schema_json, source_type, status FROM templates LIMIT 0')
        return True
    except Exception:
        conn.rollback()
        return False

def _definition_payload(template: dict, *, existing: dict | None=None) -> dict:
    content = str(template.get('content') if 'content' in template else (existing or {}).get('content') or '')
    schema, examples = normalize_template_definition(content, variable_schema=template.get('variable_schema'), example_values=template.get('example_values'))
    metadata = dict(existing or {})
    metadata.update(template)
    metadata['content'] = content
    metadata['variable_schema_json'] = json.dumps(schema, ensure_ascii=False)
    metadata['example_values_json'] = json.dumps(examples, ensure_ascii=False)
    metadata['usage_notes'] = str(template.get('usage_notes', metadata.get('usage_notes', '')) or '')
    metadata['risk_notes'] = str(template.get('risk_notes', metadata.get('risk_notes', '')) or '')
    tags = template.get('tags', template.get('tags_json', metadata.get('tags_json', [])))
    if isinstance(tags, str):
        tags = json_value(tags, [])
    metadata['tags_json'] = json.dumps(tags if isinstance(tags, list) else [], ensure_ascii=False)
    metadata['schema'] = schema
    metadata['examples'] = examples
    return metadata

def _next_template_version(conn, template_id: str, current_version: str) -> str:
    normalized = str(current_version or '1.0').strip().removeprefix('v')
    match = re.fullmatch('(\\d+)\\.(\\d+)(?:\\.(\\d+))?', normalized)
    if match:
        major, minor, patch = match.groups()
        candidate = f'{major}.{minor}.{int(patch) + 1}' if patch is not None else f'{major}.{int(minor) + 1}'
    else:
        candidate = '1.1'
    while conn.execute('SELECT 1 FROM config_template_versions WHERE template_id = ? AND version = ?', (template_id, candidate)).fetchone():
        candidate_match = re.fullmatch('(\\d+)\\.(\\d+)(?:\\.(\\d+))?', candidate)
        if candidate_match and candidate_match.group(3) is not None:
            candidate = f'{candidate_match.group(1)}.{candidate_match.group(2)}.{int(candidate_match.group(3)) + 1}'
        elif candidate_match:
            candidate = f'{candidate_match.group(1)}.{int(candidate_match.group(2)) + 1}'
        else:
            candidate = '1.1'
    return candidate

def _insert_template_version(conn, template: dict, *, actor: str, now: str, change_summary: str) -> None:
    version = str(template.get('current_version') or '1.0')
    conn.execute('\n        INSERT INTO config_template_versions (\n            id, template_id, version, source, rollback_source,\n            variable_schema_json, example_values_json, render_options_json,\n            change_summary, checksum, status, created_by, created_at, published_at\n        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)\n        ', (str(uuid.uuid4()), template['id'], version, template['content'], str(template.get('rollback') or ''), template['variable_schema_json'], template['example_values_json'], '{}', change_summary, checksum(template['content']), template.get('status') or 'draft', actor, now, ''))

def _prepare_and_validate(template: dict):
    normalized_vendor, normalized_platform = validate_vendor_platform(template.get('vendor') or '', template.get('platform_family') or '')
    validation = validate_template(template.get('content') or '', variables=template.get('examples') or {}, vendor=normalized_vendor, platform=normalized_platform, rollback=template.get('rollback') or '')
    if not validation['syntax_valid']:
        raise HTTPException(status_code=422, detail=validation['issues'])
    return (normalized_vendor, normalized_platform, validation)

class TemplateValidationRequest(BaseModel):
    content: str = Field(max_length=200000)
    variables: dict = Field(default_factory=dict)
    vendor: str = Field(default='', max_length=80)
    platform: str = Field(default='', max_length=120)
    software_version: str = Field(default='', max_length=120)
    rollback: str = Field(default='', max_length=200000)

@router.post('/templates/validate')
@router.post('/config-templates/validate')
def validate_configuration_template(payload: TemplateValidationRequest, _user=require_permission('configuration', 'read')):
    return {'success': True, 'data': validate_template(payload.content, variables=payload.variables, vendor=payload.vendor, platform=payload.platform, software_version=payload.software_version, rollback=payload.rollback)}

@router.get('/templates')
def read_templates():
    external_url = settings.CONFIG_MANAGEMENT_URL.strip()
    if not external_url:
        return _read_local_templates_cached()
    timeout = max(0.1, float(settings.CONFIG_MANAGEMENT_TIMEOUT_SECONDS))
    try:
        with urlopen(external_url, timeout=timeout) as response:
            if response.status == 200:
                templates = json.loads(response.read().decode('utf-8'))
                if isinstance(templates, list):
                    return templates
                if isinstance(templates, dict) and 'data' in templates:
                    return templates.get('data', [])
                return templates
            logger.warning('External configuration API returned HTTP %s', response.status)
            raise HTTPException(status_code=502, detail=f'External configuration API returned HTTP {response.status}')
    except HTTPException:
        raise
    except (URLError, TimeoutError, OSError) as exc:
        logger.warning('External configuration API unavailable: %s', exc)
        raise HTTPException(status_code=503, detail='External configuration API unavailable') from exc
    except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
        logger.warning('External configuration API returned invalid payload: %s', exc)
        raise HTTPException(status_code=502, detail='External configuration API returned invalid response') from exc

@router.post('/templates')
@router.post('/config-templates')
def create_template(template: dict=Body(...), user=require_permission('configuration', 'update')):
    try:
        definition = _definition_payload(template)
        normalized_vendor, normalized_platform, validation = _prepare_and_validate(definition)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    actor_username = str(user.get('username') or 'system')
    actor_role = str(user.get('role') or 'Operator')
    conn = get_db_connection()
    template_id = template.get('id') or str(uuid.uuid4())
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    try:
        definition['id'] = template_id
        definition['risk_level'] = validation.get('risk_level') or 'low'
        definition['status'] = 'draft'
        definition['current_version'] = '1.0'
        definition['is_official'] = 0
        definition['source_type'] = 'custom'
        definition['created_by'] = actor_username
        definition['created_at'] = now
        definition['updated_at'] = now
        definition['quality_score'] = template_quality_score(definition, definition['schema'])['score']
        if _supports_template_center_columns(conn):
            conn.execute('\n                INSERT INTO templates\n                (id, name, type, category, vendor, content, rollback, last_used,\n                 description, platform_family, software_version, official_reference,\n                 validation_status, code, source_type, risk_level, status,\n                 current_version, is_official, created_by, created_at, updated_at,\n                 variable_schema_json, example_values_json, usage_notes, risk_notes,\n                 tags_json, favorite_count, use_count, quality_score)\n                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)\n            ', (template_id, template.get('name'), template.get('type') or 'Jinja2', template.get('category', 'custom'), normalized_vendor, definition['content'], template.get('rollback') or '', template.get('lastUsed'), template.get('description', ''), normalized_platform, template.get('software_version', ''), '', 'draft', template.get('code') or f'custom-{template_id[:8]}', definition['source_type'], definition['risk_level'], definition['status'], definition['current_version'], definition['is_official'], definition['created_by'], definition['created_at'], definition['updated_at'], definition['variable_schema_json'], definition['example_values_json'], definition['usage_notes'], definition['risk_notes'], definition['tags_json'], 0, 0, definition['quality_score']))
            _insert_template_version(conn, definition, actor=actor_username, now=now, change_summary='Initial custom template version')
        else:
            conn.execute('\n                INSERT INTO templates\n                (id, name, type, category, vendor, content, rollback, last_used,\n                 description, platform_family, software_version, official_reference,\n                 validation_status)\n                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)\n            ', (template_id, template.get('name'), template.get('type') or 'Jinja2', template.get('category', 'custom'), normalized_vendor, definition['content'], template.get('rollback') or '', template.get('lastUsed'), template.get('description', ''), normalized_platform, template.get('software_version', ''), '', 'draft'))
        conn.commit()
        _invalidate_templates_cache()
        log_audit_event(event_type='TEMPLATE_CREATE', category='configuration', severity='medium', status='success', summary=f"Created template {template.get('name')}", actor_username=actor_username, actor_role=actor_role, target_type='template', target_id=template_id, target_name=template.get('name'), details={'vendor': template.get('vendor'), 'type': template.get('type')})
        return {'success': True, 'id': template_id, 'version': definition['current_version']}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()

@router.put('/templates/{template_id}')
@router.put('/config-templates/{template_id}')
def update_template(template_id: str, template: dict=Body(...), user=require_permission('configuration', 'update')):
    conn = get_db_connection()
    try:
        supports_template_center_columns = _supports_template_center_columns(conn)
        existing_row = conn.execute(f'SELECT {_template_select_cols(supports_template_center_columns)} FROM templates WHERE id = ?', (template_id,)).fetchone()
        if not existing_row:
            raise HTTPException(status_code=404, detail='Template not found')
        existing = dict(existing_row)
        if bool(existing.get('is_official')) or existing.get('source_type') == 'official':
            raise HTTPException(status_code=403, detail='Official templates are read-only; copy it before editing')
        definition = _definition_payload(template, existing=existing)
        try:
            normalized_vendor, normalized_platform, validation = _prepare_and_validate(definition)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
    except Exception:
        conn.close()
        raise
    try:
        reviewed_fields = ('name', 'type', 'category', 'vendor', 'content', 'rollback', 'description', 'platform_family', 'software_version')
        comparison_payload = {**template, 'vendor': normalized_vendor, 'platform_family': normalized_platform}
        changed_fields = [field for field in reviewed_fields if str(comparison_payload.get(field, existing.get(field, '')) or '') != str(existing.get(field) or '')]
        version_definition_changed = json_value(definition['variable_schema_json'], []) != json_value(existing.get('variable_schema_json'), []) or json_value(definition['example_values_json'], {}) != json_value(existing.get('example_values_json'), {})
        if version_definition_changed:
            changed_fields.extend(['variable_schema', 'example_values'])
        reviewed_content_changed = bool(changed_fields)
        validation_status = str(existing.get('validation_status') or 'draft')
        official_reference = str(existing.get('official_reference') or '')
        if reviewed_content_changed:
            validation_status = 'draft'
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        definition['id'] = template_id
        definition['risk_level'] = validation.get('risk_level') or existing.get('risk_level') or 'low'
        definition['status'] = 'draft' if reviewed_content_changed else existing.get('status') or 'draft'
        previous_version = str(existing.get('current_version') or '1.0')
        definition['current_version'] = _next_template_version(conn, template_id, previous_version) if reviewed_content_changed and supports_template_center_columns else previous_version
        definition['variable_schema_json'] = definition['variable_schema_json']
        definition['example_values_json'] = definition['example_values_json']
        definition['quality_score'] = template_quality_score({**existing, **definition, 'validation_status': validation_status}, definition['schema'])['score']
        if supports_template_center_columns:
            conn.execute("\n                UPDATE templates\n                SET name = ?, type = ?, category = ?, vendor = ?, content = ?,\n                    rollback = ?, last_used = ?, description = ?, platform_family = ?,\n                    software_version = ?, official_reference = ?, validation_status = ?,\n                    code = ?, source_type = 'custom', risk_level = ?, status = ?,\n                    current_version = ?, updated_at = ?, variable_schema_json = ?,\n                    example_values_json = ?, usage_notes = ?, risk_notes = ?,\n                    tags_json = ?, quality_score = ?\n                WHERE id = ?\n            ", (template.get('name', existing.get('name')), template.get('type', existing.get('type') or 'Jinja2'), template.get('category', existing.get('category') or 'custom'), normalized_vendor, definition['content'], template.get('rollback', existing.get('rollback') or ''), template.get('lastUsed', existing.get('last_used')), template.get('description', existing.get('description') or ''), normalized_platform, template.get('software_version', existing.get('software_version') or ''), official_reference, validation_status, existing.get('code') or f'custom-{template_id[:8]}', definition['risk_level'], definition['status'], definition['current_version'], now, definition['variable_schema_json'], definition['example_values_json'], definition['usage_notes'], definition['risk_notes'], definition['tags_json'], definition['quality_score'], template_id))
        else:
            conn.execute('\n                UPDATE templates\n                SET name = ?, type = ?, category = ?, vendor = ?, content = ?,\n                    rollback = ?, last_used = ?, description = ?, platform_family = ?,\n                    software_version = ?, official_reference = ?, validation_status = ?\n                WHERE id = ?\n            ', (template.get('name', existing.get('name')), template.get('type', existing.get('type') or 'Jinja2'), template.get('category', existing.get('category') or 'custom'), normalized_vendor, definition['content'], template.get('rollback', existing.get('rollback') or ''), template.get('lastUsed', existing.get('last_used')), template.get('description', existing.get('description') or ''), normalized_platform, template.get('software_version', existing.get('software_version') or ''), official_reference, validation_status, template_id))
        definition.update({'name': template.get('name', existing.get('name')), 'type': template.get('type', existing.get('type') or 'Jinja2'), 'rollback': template.get('rollback', existing.get('rollback') or ''), 'status': definition['status']})
        if supports_template_center_columns:
            current_version_row = conn.execute('SELECT 1 FROM config_template_versions WHERE template_id = ? AND version = ?', (template_id, definition['current_version'])).fetchone()
            if reviewed_content_changed or not current_version_row:
                summary_fields = ', '.join(dict.fromkeys(changed_fields)) or 'legacy synchronization'
                _insert_template_version(conn, definition, actor=str(user.get('username') or 'system'), now=now, change_summary=f'Updated fields: {summary_fields}')
        conn.commit()
        _invalidate_templates_cache()
        log_audit_event(event_type='TEMPLATE_UPDATE', category='configuration', severity='medium', status='success', summary=f"Updated template {template.get('name')}", actor_username=str(user.get('username') or 'system'), actor_role=str(user.get('role') or 'Operator'), target_type='template', target_id=template_id, target_name=template.get('name'), details={'type': template.get('type'), 'vendor': normalized_vendor, 'previous_version': previous_version, 'version': definition['current_version'], 'changed_fields': list(dict.fromkeys(changed_fields))})
        return {'success': True, 'id': template_id, 'version': definition['current_version']}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()

@router.delete('/templates/{template_id}')
@router.delete('/config-templates/{template_id}')
def delete_template(template_id: str, user=require_permission('configuration', 'update')):
    conn = get_db_connection()
    try:
        supports_template_center_columns = _supports_template_center_columns(conn)
        row = conn.execute(f'SELECT {_template_select_cols(supports_template_center_columns)} FROM templates WHERE id = ?', (template_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Template not found')
        template = dict(row)
        if bool(template.get('is_official')) or template.get('source_type') == 'official':
            raise HTTPException(status_code=403, detail='Official templates are read-only; archive a custom copy instead')
        if str(template.get('status') or '').lower() == 'archived':
            return {'success': True, 'archived': True, 'already_archived': True, 'id': template_id}
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        conn.execute("UPDATE templates SET status = 'archived', updated_at = ?, validation_status = 'draft' WHERE id = ?", (now, template_id))
        conn.commit()
        _invalidate_templates_cache()
        log_audit_event(event_type='TEMPLATE_DELETE', category='configuration', severity='medium', status='success', summary=f"Archived custom template {template.get('name') or template_id}", actor_username=user.get('username') or 'admin', actor_role=user.get('role') or 'Operator', target_type='template', target_id=template_id, target_name=template.get('name') or template_id, details={'mode': 'soft_delete', 'status': 'archived'})
        return {'success': True, 'archived': True, 'already_archived': False, 'id': template_id}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        conn.close()

_GLOBAL_VAR_KEY_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_.-]{0,127}$')

def _validate_global_var_key(raw_key) -> str:
    key = str(raw_key or '').strip()
    if not key or not _GLOBAL_VAR_KEY_RE.fullmatch(key):
        raise HTTPException(status_code=422, detail='Invalid global variable key')
    return key

@router.get('/vars')
def read_global_vars(_user=require_permission('configuration', 'read')):
    conn = get_db_connection()
    try:
        vars = conn.execute('SELECT id, key, value FROM global_vars').fetchall()
        return [dict(v) for v in vars]
    finally:
        conn.close()

@router.post('/vars')
def create_global_var(var: dict=Body(...), user=require_permission('configuration', 'update')):
    key = _validate_global_var_key(var.get('key'))
    actor_username = str(user.get('username') or 'system')
    actor_role = str(user.get('role') or 'Operator')
    conn = get_db_connection()
    var_id = str(uuid.uuid4())
    try:
        conn.execute('INSERT INTO global_vars (id, key, value) VALUES (?, ?, ?)', (var_id, key, var.get('value')))
        conn.commit()
        log_audit_event(event_type='GLOBAL_VAR_CREATE', category='configuration', severity='low', status='success', summary=f"Created global variable {key}", actor_username=actor_username, actor_role=actor_role, target_type='global_var', target_id=var_id, target_name=key)
        return {'id': var_id, 'key': key, 'value': var.get('value')}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()

@router.put('/vars/{var_id}')
def update_global_var(var_id: str, var: dict=Body(...), user=require_permission('configuration', 'update')):
    key = _validate_global_var_key(var.get('key'))
    actor_username = str(user.get('username') or 'system')
    actor_role = str(user.get('role') or 'Operator')
    conn = get_db_connection()
    try:
        cursor = conn.execute('UPDATE global_vars SET key = ?, value = ? WHERE id = ?', (key, var.get('value'), var_id))
        if getattr(cursor, 'rowcount', 0) == 0:
            raise HTTPException(status_code=404, detail='Global variable not found')
        conn.commit()
        log_audit_event(event_type='GLOBAL_VAR_UPDATE', category='configuration', severity='low', status='success', summary=f"Updated global variable {key}", actor_username=actor_username, actor_role=actor_role, target_type='global_var', target_id=var_id, target_name=key)
        return {'success': True}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()

@router.delete('/vars/{var_id}')
def delete_global_var(var_id: str, user=require_permission('configuration', 'update')):
    actor_username = str(user.get('username') or 'system')
    actor_role = str(user.get('role') or 'Operator')
    conn = get_db_connection()
    try:
        row = conn.execute('SELECT key FROM global_vars WHERE id = ?', (var_id,)).fetchone()
        cursor = conn.execute('DELETE FROM global_vars WHERE id = ?', (var_id,))
        if getattr(cursor, 'rowcount', 0) == 0:
            raise HTTPException(status_code=404, detail='Global variable not found')
        conn.commit()
        target_name = row['key'] if row else var_id
        log_audit_event(event_type='GLOBAL_VAR_DELETE', category='configuration', severity='medium', status='success', summary=f"Deleted global variable {target_name}", actor_username=actor_username, actor_role=actor_role, target_type='global_var', target_id=var_id, target_name=target_name)
        return {'success': True}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        conn.close()
