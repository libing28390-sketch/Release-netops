from __future__ import annotations
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import logging
import os
from fastapi import APIRouter, Body, HTTPException, Query
from core.rbac import authorize_resource, is_global_administrator, require_permission, require_role
from core.tenant_policy import TENANT_ISOLATION_ENABLED
from core.textfsm import list_templates, list_template_suggestions, get_template_content, save_custom_template, delete_custom_template, get_supported_platforms, smart_parse_cli, template_action_code, template_content_hash, TemplateConflictError, canonical_template_filename, resolve_textfsm_platform, resolve_textfsm_template_namespace
from database import get_db_connection
from services.platform_registry_service import (
    ACTION_DEFINITIONS,
    PARAMETERIZED_ACTION_DEFINITIONS,
    RAW_OUTPUT_ACTION_CODES,
    get_profile_action_commands,
    iter_action_definitions,
    redact_raw_output,
)
from services.textfsm_sandbox_service import TextFSMSandboxError, parse_template_in_sandbox
from contextlib import contextmanager

@contextmanager
def _handle_template_errors(filename: str):
    try:
        yield
    except TemplateConflictError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f'Template operation failed for {filename}: {e}')
        raise HTTPException(status_code=500, detail=str(e))
router = APIRouter()
logger = logging.getLogger(__name__)

@router.get('/textfsm/templates')
def api_list_templates(platform: str=Query('', description='按平台过滤'), vendor: str=Query('', description='按厂商过滤'), platform_family: str=Query('', description='按平台族过滤，例如 h3c_comware'), version: str=Query('', description='按模板版本过滤，例如 v3|v5|v7|v9|common'), exact_platform: bool=Query(False, description='是否仅匹配该平台值，不合并兼容别名'), search: str=Query('', description='关键字搜索'), source: str=Query('', description='按来源过滤：builtin|custom'), page: int=Query(1, ge=1), page_size: int=Query(10, ge=1, le=200), _user=require_permission('textfsm', 'view')):
    items = list_templates(platform_filter=platform, search=search, exact_platform=exact_platform, vendor_filter=vendor, platform_family_filter=platform_family, version_filter=version)
    if source:
        items = [t for t in items if t.get('source') == source]
    total = len(items)
    start = (page - 1) * page_size
    end = start + page_size
    paginated_items = items[start:end]
    permissions = {'can_create': authorize_resource(_user, 'textfsm', 'create'), 'can_edit': authorize_resource(_user, 'textfsm', 'edit_draft'), 'can_test': authorize_resource(_user, 'textfsm', 'test'), 'can_delete': _user.get('role') == 'Administrator'}
    return {'success': True, 'data': {'total': total, 'items': paginated_items, 'permissions': permissions, 'page': page, 'page_size': page_size}, 'message': ''}

@router.get('/textfsm/platforms')
def api_list_platforms(_user=require_permission('textfsm', 'view')):
    return {'success': True, 'data': get_supported_platforms(), 'message': ''}
_H3C_ACTION_PROFILE_ALIASES = {'h3c_comware_v3': 'h3c_comware_v3', 'h3c_comware_v5': 'hp_comware', 'h3c_comware_v7': 'h3c_comware', 'h3c_comware_v9': 'h3c_comware9'}
_TEXTFSM_ACTION_GROUPS = {'get_interface_brief': ('基础网络查询', 'Basic network queries'), 'get_interfaces': ('基础网络查询', 'Basic network queries'), 'get_ip_interfaces': ('基础网络查询', 'Basic network queries'), 'get_arp_table': ('基础网络查询', 'Basic network queries'), 'get_mac_table': ('基础网络查询', 'Basic network queries'), 'get_vlan_table': ('基础网络查询', 'Basic network queries'), 'get_lldp_neighbors': ('基础网络查询', 'Basic network queries'), 'get_transceivers': ('基础网络查询', 'Basic network queries'), 'get_link_aggregation': ('基础网络查询', 'Basic network queries'), 'get_route_table': ('路由协议分析', 'Routing protocol analysis'), 'get_bgp_neighbors': ('路由协议分析', 'Routing protocol analysis'), 'get_ospf_neighbors': ('路由协议分析', 'Routing protocol analysis'), 'get_isis_neighbors': ('路由协议分析', 'Routing protocol analysis'), 'get_stp': ('路由协议分析', 'Routing protocol analysis'), 'get_bfd_sessions': ('路由协议分析', 'Routing protocol analysis'), 'get_ntp_status': ('路由协议分析', 'Routing protocol analysis'), 'get_bgp_routes': ('路由协议分析', 'Routing protocol analysis'), 'get_version': ('系统状态监控', 'System status monitoring'), 'get_temperature': ('系统状态监控', 'System status monitoring'), 'get_fans': ('系统状态监控', 'System status monitoring'), 'get_power': ('系统状态监控', 'System status monitoring'), 'get_logbuffer': ('系统状态监控', 'System status monitoring'), 'get_interface_description': ('系统状态监控', 'System status monitoring'), 'get_uptime': ('系统状态监控', 'System status monitoring'), 'get_irf': ('系统状态监控', 'System status monitoring'), 'get_cpu': ('系统状态监控', 'System status monitoring'), 'get_memory': ('系统状态监控', 'System status monitoring')}
_TEXTFSM_EXCLUDED_ACTION_CODES = frozenset({'get_running_config', 'get_startup_config'})

@router.get('/textfsm/action-options')
def api_textfsm_action_options(platform: str=Query('', description='具体解析平台，例如 h3c_comware_v7'), _user=require_permission('textfsm', 'view')):
    normalized_platform = str(platform or '').strip().lower()
    profile_code = _H3C_ACTION_PROFILE_ALIASES.get(normalized_platform, normalized_platform)
    parser_platform = resolve_textfsm_platform(normalized_platform) or normalized_platform
    if parser_platform == 'huawei_vrpv8':
        parser_platform = 'huawei_vrp'
    try:
        commands = get_profile_action_commands({'platform_code': profile_code, 'parser_platform': parser_platform})
    except Exception:
        commands = {}
    items = []
    for definition in iter_action_definitions():
        action_code = str(definition.get('action_code') or '')
        if action_code in _TEXTFSM_EXCLUDED_ACTION_CODES:
            continue
        group_zh, group_en = _TEXTFSM_ACTION_GROUPS.get(action_code, ('其他查询', 'Other queries'))
        items.append({'action_code': action_code, 'name_zh': definition.get('name_zh') or action_code, 'name_en': definition.get('name_en') or action_code, 'purpose': definition.get('purpose') or '', 'risk': definition.get('risk') or 'low', 'command': commands.get(action_code), 'group_zh': group_zh, 'group_en': group_en, 'available': bool(commands.get(action_code))})
    return {'success': True, 'data': items, 'message': ''}

@router.get('/textfsm/command-suggestions')
def api_command_suggestions(platform: str=Query('', description='资产平台'), query: str=Query('', min_length=0, description='命令模糊查询'), limit: int=Query(8, ge=1, le=20), _user=require_permission('textfsm', 'view')):
    return {'success': True, 'data': list_template_suggestions(platform, query, limit), 'message': ''}

@router.get('/textfsm/templates/{filename}')
def api_get_template(filename: str, _user=require_permission('textfsm', 'view')):
    try:
        content, source = get_template_content(filename)
        from core.textfsm import TEMPLATE_DEFAULT_SAMPLES
        display_filename = canonical_template_filename(filename)
        default_sample = TEMPLATE_DEFAULT_SAMPLES.get(display_filename, '')
        return {'success': True, 'data': {'filename': display_filename, 'content': content, 'source': source, 'editable': source == 'custom', 'default_sample': default_sample, 'action_code': template_action_code(content), 'content_hash': template_content_hash(content)}, 'message': ''}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f'模板不存在: {filename}')
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post('/textfsm/templates')
def api_create_template(body: dict=Body(...), _user=require_permission('textfsm', 'create')):
    filename = (body.get('filename') or '').strip()
    platform = (body.get('platform') or '').strip().lower()
    platform_family = (body.get('platform_family') or '').strip().lower()
    version = (body.get('version') or '').strip().lower()
    command = (body.get('command') or '').strip().lower()
    action_code = body.get('action_code')
    content = body.get('content') or ''
    if not content:
        raise HTTPException(status_code=400, detail='模板内容不能为空')
    if not filename:
        platform = resolve_textfsm_template_namespace(platform, platform_family=platform_family, version=version)
        if not platform or not command:
            raise HTTPException(status_code=400, detail='必须提供 filename 或 (platform + command)')
        import re
        cmd_part = re.sub('[^a-zA-Z0-9]+', '_', command).strip('_')
        filename = f'{platform}_{cmd_part}.textfsm'
    if not filename.endswith('.textfsm'):
        filename = f'{filename}.textfsm'
    with _handle_template_errors(filename):
        result = save_custom_template(filename, content, action_code=action_code, create_only=True)
        return {'success': True, 'data': result, 'message': '模板已保存'}

@router.put('/textfsm/templates/{filename}')
def api_update_template(filename: str, body: dict=Body(...), _user=require_permission('textfsm', 'edit_draft')):
    content = body.get('content') or ''
    if not content:
        raise HTTPException(status_code=400, detail='模板内容不能为空')
    expected_hash = None
    if 'expected_hash' in body:
        supplied_hash = body.get('expected_hash')
        if not isinstance(supplied_hash, str) or not supplied_hash.strip():
            raise HTTPException(status_code=400, detail='expected_hash 必须是 SHA-256 十六进制值')
        expected_hash = supplied_hash.strip()
    expected_source = body.get('expected_source') if 'expected_source' in body else None
    with _handle_template_errors(filename):
        if 'action_code' not in body:
            try:
                existing_content, _ = get_template_content(filename)
                action_code = template_action_code(existing_content)
            except FileNotFoundError:
                action_code = None
        else:
            action_code = str(body.get('action_code') or '').strip()
        result = save_custom_template(filename, content, action_code=action_code, expected_hash=expected_hash, expected_source=expected_source)
        return {'success': True, 'data': result, 'message': '模板已更新'}

@router.delete('/textfsm/templates/{filename}')
def api_delete_template(filename: str, _user=require_role('Administrator')):
    try:
        try:
            _, source = get_template_content(filename)
            if source == 'builtin':
                raise HTTPException(status_code=403, detail='内置模板不可删除，只能通过上传同名自定义模板进行覆盖')
        except FileNotFoundError:
            pass
        ok = delete_custom_template(filename)
        if not ok:
            raise HTTPException(status_code=404, detail=f'自定义模板不存在: {filename}')
        return {'success': True, 'message': '模板已删除'}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.post('/textfsm/test')
def api_test_template(body: dict=Body(...), _user=require_permission('textfsm', 'test')):
    content = body.get('content') or ''
    sample = body.get('sample_output') or ''
    action_code = str(body.get('action_code') or '').strip() or None
    if not content:
        raise HTTPException(status_code=400, detail='模板内容不能为空')
    if not sample:
        raise HTTPException(status_code=400, detail='样本输出不能为空')
    try:
        records = parse_template_in_sandbox(content, sample, timeout_seconds=30, max_template_bytes=256000, max_output_bytes=2000000, max_records=1000, max_fields=128)
        from services.textfsm_builder_service import validate_records_against_action_contract
        contract_validation = validate_records_against_action_contract(records, action_code) if action_code else None
        payload_data = {
            'records': records,
            'count': len(records),
            'fields': list(records[0].keys()) if records else [],
        }
        if contract_validation is not None:
            payload_data['contract_validation'] = contract_validation
        return {'success': True, 'data': payload_data, 'message': '解析成功' if records else '模板匹配为空，请检查模板规则是否与样本匹配'}
    except TextFSMSandboxError as e:
        return {'success': False, 'data': None, 'error_code': e.code, 'message': e.message}

@router.post('/textfsm/auto-generate')
def api_auto_generate_template(body: dict=Body(...), _user=require_permission('textfsm', 'test')):
    sample = body.get('sample_output') or ''
    action_code = str(body.get('action_code') or '').strip() or None
    if not sample:
        raise HTTPException(status_code=400, detail='样本输出内容不能为空')
    from services.textfsm_builder_service import auto_generate_template, validate_records_against_action_contract
    try:
        res = auto_generate_template(sample)
        contract_validation = validate_records_against_action_contract(res.get('records') or [], action_code) if action_code else None
        data = {'content': res['template'], **res}
        if contract_validation is not None:
            data['contract_validation'] = contract_validation
        return {'success': True, 'data': data, 'message': '模板生成成功'}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _run_async_coro(coro):
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop and loop.is_running():
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, coro).result()
    return asyncio.run(coro)


def _generate_template_via_llm(
    *,
    sample_output: str,
    platform: str,
    command: str,
    action_code: str | None,
    required_fields: list[str],
    optional_fields: list[str],
    user: dict,
) -> tuple[str | None, str | None]:
    """Optional maintenance-time AI template generator via the governed LLMGateway."""
    if os.environ.get('PYTEST_CURRENT_TEST') and not os.environ.get('NEXORA_ALLOW_MOCK_AI_TEXTFSM'):
        return None, 'test_mode_disabled'
    try:
        from ai.gateway.llm_gateway import llm_gateway
    except Exception as exc:
        return None, f'gateway_unavailable:{type(exc).__name__}'

    contract_hint = ''
    if action_code:
        contract_hint = (
            f"\nTarget Action Code: {action_code}\n"
            f"Required Value field names (uppercase TextFSM variables matching these semantic fields): {', '.join(required_fields) or 'none'}\n"
            f"Optional Value field names: {', '.join(optional_fields) or 'none'}\n"
        )
    clipped_sample = sample_output[:8000]
    messages = [
        {
            'role': 'system',
            'content': (
                'You are a senior network automation engineer writing deterministic TextFSM templates. '
                'Output ONLY valid TextFSM template syntax (Value lines + Start state rules), no explanations. '
                'Avoid catastrophic regex backtracking; use strict line anchors and explicit whitespace patterns.'
            ),
        },
        {
            'role': 'user',
            'content': (
                f"Generate a TextFSM template for:\n"
                f"Platform: {platform or 'unknown'}\n"
                f"Command: {command or 'unknown'}"
                f"{contract_hint}\n"
                f"Sample CLI Output:\n```\n{clipped_sample}\n```"
            ),
        },
    ]
    try:
        res = _run_async_coro(
            llm_gateway.chat(
                scene='textfsm_template_generate',
                messages=messages,
                temperature=0.1,
                max_tokens=1800,
                user_id=str(user.get('id') or user.get('user_id') or ''),
                tenant_id=str(user.get('tenant_id') or ''),
                roles=[str(user.get('role') or 'Operator')],
            )
        )
        raw_content = str((res or {}).get('content') or '').strip()
        if not raw_content:
            return None, 'empty_ai_response'
        from services.textfsm_builder_service import extract_textfsm_from_llm_response
        extracted = extract_textfsm_from_llm_response(raw_content)
        if 'Value ' not in extracted or 'Start' not in extracted:
            return None, 'invalid_textfsm_structure'
        return extracted, None
    except Exception as exc:
        logger.info('AI TextFSM generation fell back to heuristic builder: %s', type(exc).__name__)
        return None, f'ai_unavailable:{type(exc).__name__}'


@router.post('/textfsm/ai-generate')
def api_ai_generate_template(body: dict=Body(...), _user=require_permission('textfsm', 'test')):
    sample = str(body.get('sample_output') or '')
    platform = str(body.get('platform') or '').strip().lower()
    command = str(body.get('command') or '').strip()
    action_code = str(body.get('action_code') or '').strip() or None
    use_ai = bool(body.get('use_ai', True))
    if not sample.strip():
        raise HTTPException(status_code=400, detail='样本输出内容不能为空')

    from services.textfsm_builder_service import auto_generate_template, validate_records_against_action_contract
    all_defs = {str(d['action_code']): d for d in (*ACTION_DEFINITIONS, *PARAMETERIZED_ACTION_DEFINITIONS)}
    defn = all_defs.get(action_code or '') or {}
    required_fields = [str(f) for f in (defn.get('fields') or [])]
    optional_fields = [str(f) for f in (defn.get('optional_fields') or [])]

    heuristic = auto_generate_template(sample)
    chosen_content = heuristic['template']
    chosen_records: list[dict] = []
    sandbox_valid = False
    sandbox_error: str | None = None
    generator_mode = 'heuristic'
    ai_fallback_reason: str | None = None
    warnings = list(heuristic.get('warnings') or [])

    def _sandbox_eval(tpl_content: str) -> tuple[bool, list[dict], str | None]:
        try:
            recs = parse_template_in_sandbox(
                tpl_content, sample,
                timeout_seconds=15, max_template_bytes=256000, max_output_bytes=2000000, max_records=1000, max_fields=128,
            )
            return True, recs, None
        except TextFSMSandboxError as exc:
            return False, [], exc.message
        except Exception as exc:
            return False, [], str(exc)

    h_valid, h_records, h_err = _sandbox_eval(heuristic['template'])
    h_contract = validate_records_against_action_contract(h_records, action_code) if action_code else None
    chosen_records, sandbox_valid, sandbox_error = h_records, h_valid, h_err
    chosen_contract = h_contract

    if use_ai:
        ai_tpl, ai_err = _generate_template_via_llm(
            sample_output=sample,
            platform=platform,
            command=command,
            action_code=action_code,
            required_fields=required_fields,
            optional_fields=optional_fields,
            user=_user,
        )
        if ai_tpl:
            ai_valid, ai_records, ai_sb_err = _sandbox_eval(ai_tpl)
            ai_contract = validate_records_against_action_contract(ai_records, action_code) if action_code else None
            ai_passes_contract = bool(ai_contract and ai_contract.get('passed')) if action_code else True
            h_passes_contract = bool(h_contract and h_contract.get('passed')) if action_code else False
            if ai_valid and ai_records and (ai_passes_contract or not h_passes_contract or len(ai_records) >= len(h_records)):
                chosen_content = ai_tpl
                chosen_records = ai_records
                sandbox_valid = True
                sandbox_error = None
                chosen_contract = ai_contract
                generator_mode = 'ai'
                warnings = []
            else:
                ai_fallback_reason = ai_sb_err or ('ai_matched_zero_rows' if not ai_records else 'ai_contract_incomplete')
        else:
            ai_fallback_reason = ai_err

    fields = list(chosen_records[0].keys()) if chosen_records else list(heuristic.get('columns') or [])
    candidate_rows = int(heuristic.get('candidate_rows') or len(chosen_records))
    matched_rows = len(chosen_records)
    match_rate = round(min(1.0, matched_rows / candidate_rows), 3) if candidate_rows > 0 else (1.0 if matched_rows > 0 else 0.0)
    return {
        'success': True,
        'data': {
            'content': chosen_content,
            'generator_mode': generator_mode,
            'ai_fallback_reason': ai_fallback_reason,
            'records': chosen_records,
            'count': matched_rows,
            'fields': fields,
            'candidate_rows': candidate_rows,
            'matched_rows': matched_rows,
            'match_rate': match_rate,
            'sandbox_valid': sandbox_valid,
            'sandbox_error': sandbox_error,
            'contract_validation': chosen_contract,
            'warnings': warnings,
        },
        'message': (
            'AI 模板生成并通过沙箱验证'
            if generator_mode == 'ai'
            else '已使用规则引擎生成并通过沙箱验证'
        ),
    }


@router.get('/textfsm/parse-gaps')
def api_list_parse_gaps(
    days: int = Query(30, ge=1, le=365),
    limit: int = Query(20, ge=1, le=100),
    _user=require_permission('textfsm', 'view'),
):
    since = (datetime.now(timezone.utc) - timedelta(days=days)).replace(microsecond=0).isoformat()
    is_global = is_global_administrator(_user)
    tenant_id = str(_user.get('tenant_id') or '').strip()
    tenant_clause = ''
    params: list = [since]
    if TENANT_ISOLATION_ENABLED and not is_global:
        if not tenant_id:
            return {'success': True, 'data': {'items': [], 'total': 0, 'days': days}, 'message': ''}
        tenant_clause = ' AND r.tenant_id = ?'
        params.append(tenant_id)

    conn = get_db_connection()
    try:
        rows = conn.execute(
            f"""
            SELECT r.id, r.device_id, r.action_code, r.status, r.failure_stage, r.error_code,
                   r.record_count, r.raw_output_encrypted, r.raw_output_expires_at, r.created_at,
                   p.platform_code, p.parser_platform, p.vendor,
                   a.command AS release_command,
                   d.hostname AS device_hostname, d.platform AS device_platform
              FROM platform_action_runs r
              LEFT JOIN platform_profiles p ON p.id = r.platform_profile_id
              LEFT JOIN platform_release_actions a ON a.release_id = r.platform_release_id AND a.action_code = r.action_code
              LEFT JOIN devices d ON d.id = r.device_id
             WHERE r.created_at >= ?
               AND (
                    r.error_code IN ('TEMPLATE_NOT_MATCHED', 'FIELD_CONTRACT_VIOLATION', 'PARSER_TIMEOUT', 'PARSER_OUTPUT_LIMIT_EXCEEDED')
                    OR r.failure_stage = 'parse'
               )
               {tenant_clause}
             ORDER BY r.created_at DESC
             LIMIT 2000
            """,
            tuple(params),
        ).fetchall()
    finally:
        conn.close()

    all_defs = {str(d['action_code']): d for d in (*ACTION_DEFINITIONS, *PARAMETERIZED_ACTION_DEFINITIONS)}
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    existing_templates = list_templates()
    tpl_keys: set[tuple[str, str]] = set()
    tpl_actions: set[tuple[str, str]] = set()
    for t in existing_templates:
        plat = str(t.get('platform') or '').strip().lower()
        cmd = ' '.join(str(t.get('command') or '').strip().lower().split())
        act = str(t.get('action_code') or '').strip().lower()
        if plat and cmd:
            tpl_keys.add((plat, cmd))
        if plat and act:
            tpl_actions.add((plat, act))

    buckets: dict[tuple[str, str, str], dict] = {}
    for row in rows:
        item = dict(row)
        act_code = str(item.get('action_code') or '').strip()
        if not act_code or act_code in RAW_OUTPUT_ACTION_CODES:
            continue
        plat_code = str(item.get('platform_code') or item.get('device_platform') or 'unknown').strip().lower()
        parser_plat = str(item.get('parser_platform') or resolve_textfsm_platform(plat_code) or plat_code).strip().lower()
        cmd = str(item.get('release_command') or '').strip()
        key = (plat_code, act_code, cmd.lower())
        entry = buckets.get(key)
        if entry is None:
            defn = all_defs.get(act_code) or {}
            norm_cmd = ' '.join(cmd.lower().split())
            has_tpl = (parser_plat, norm_cmd) in tpl_keys or (plat_code, norm_cmd) in tpl_keys or (parser_plat, act_code.lower()) in tpl_actions
            entry = {
                'platform_code': plat_code,
                'parser_platform': parser_plat,
                'vendor': str(item.get('vendor') or ''),
                'action_code': act_code,
                'action_name_zh': str(defn.get('name_zh') or act_code),
                'action_name_en': str(defn.get('name_en') or act_code),
                'required_fields': list(defn.get('fields') or []),
                'optional_fields': list(defn.get('optional_fields') or []),
                'command': cmd,
                'gap_count': 0,
                'device_ids': set(),
                'sample_devices': [],
                'error_codes': set(),
                'last_seen_at': str(item.get('created_at') or ''),
                'latest_sample_run_id': None,
                'has_sample_output': False,
                'has_template': has_tpl,
            }
            buckets[key] = entry
        entry['gap_count'] += 1
        dev_id = str(item.get('device_id') or '')
        if dev_id:
            entry['device_ids'].add(dev_id)
        host = str(item.get('device_hostname') or '')
        if host and host not in entry['sample_devices'] and len(entry['sample_devices']) < 3:
            entry['sample_devices'].append(host)
        err_c = str(item.get('error_code') or '').strip()
        if err_c:
            entry['error_codes'].add(err_c)
        created = str(item.get('created_at') or '')
        if created > entry['last_seen_at']:
            entry['last_seen_at'] = created
        has_valid_sample = bool(
            item.get('raw_output_encrypted')
            and (not item.get('raw_output_expires_at') or str(item['raw_output_expires_at']) >= now_iso)
        )
        if has_valid_sample and not entry['latest_sample_run_id']:
            entry['latest_sample_run_id'] = str(item['id'])
            entry['has_sample_output'] = True

    ranked = sorted(
        buckets.values(),
        key=lambda x: (-x['gap_count'], -len(x['device_ids']), x['last_seen_at']),
    )
    items_out = [
        {
            'platform_code': e['platform_code'],
            'parser_platform': e['parser_platform'],
            'vendor': e['vendor'],
            'action_code': e['action_code'],
            'action_name_zh': e['action_name_zh'],
            'action_name_en': e['action_name_en'],
            'required_fields': e['required_fields'],
            'optional_fields': e['optional_fields'],
            'command': e['command'],
            'gap_count': e['gap_count'],
            'affected_device_count': len(e['device_ids']),
            'sample_devices': e['sample_devices'],
            'error_codes': sorted(e['error_codes']),
            'last_seen_at': e['last_seen_at'],
            'latest_sample_run_id': e['latest_sample_run_id'],
            'has_sample_output': e['has_sample_output'],
            'has_template': e['has_template'],
        }
        for e in ranked[:limit]
    ]
    return {'success': True, 'data': {'items': items_out, 'total': len(ranked), 'days': days}, 'message': ''}


@router.get('/textfsm/parse-gaps/sample/{run_id}')
def api_get_parse_gap_sample(run_id: str, _user=require_permission('textfsm', 'test')):
    conn = get_db_connection()
    try:
        row = conn.execute(
            """
            SELECT r.id, r.tenant_id, r.device_id, r.action_code, r.raw_output, r.raw_output_encrypted,
                   r.raw_output_expires_at, r.created_at,
                   p.platform_code, p.parser_platform,
                   a.command AS release_command,
                   d.hostname AS device_hostname, d.platform AS device_platform
              FROM platform_action_runs r
              LEFT JOIN platform_profiles p ON p.id = r.platform_profile_id
              LEFT JOIN platform_release_actions a ON a.release_id = r.platform_release_id AND a.action_code = r.action_code
              LEFT JOIN devices d ON d.id = r.device_id
             WHERE r.id = ?
            """,
            (run_id,),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        raise HTTPException(status_code=404, detail='执行样本记录不存在')
    item = dict(row)
    user_tenant = str(_user.get('tenant_id') or '').strip()
    row_tenant = str(item.get('tenant_id') or '').strip()
    if TENANT_ISOLATION_ENABLED and not is_global_administrator(_user):
        if not user_tenant or not row_tenant or user_tenant != row_tenant:
            raise HTTPException(status_code=403, detail='无权访问该租户的执行样本')
    if str(item.get('action_code') or '') in RAW_OUTPUT_ACTION_CODES:
        raise HTTPException(status_code=403, detail='敏感配置动作不允许导出原始回显样本')
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    if item.get('raw_output_expires_at') and str(item['raw_output_expires_at']) < now_iso:
        raise HTTPException(status_code=410, detail='该执行样本已过期并被清理')
    if not item.get('raw_output_encrypted'):
        raise HTTPException(status_code=404, detail='该执行记录未保存原始回显样本')
    from services.playbook_output_service import PlaybookOutputError, load_output
    try:
        raw_val = load_output(item.get('raw_output_encrypted'), item.get('raw_output'))
    except PlaybookOutputError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    sample_text = redact_raw_output(raw_val if isinstance(raw_val, str) else str(raw_val))
    return {
        'success': True,
        'data': {
            'run_id': str(item['id']),
            'platform_code': str(item.get('platform_code') or item.get('device_platform') or ''),
            'parser_platform': str(item.get('parser_platform') or ''),
            'action_code': str(item.get('action_code') or ''),
            'command': str(item.get('release_command') or ''),
            'device_hostname': str(item.get('device_hostname') or ''),
            'created_at': str(item.get('created_at') or ''),
            'sample_output': sample_text,
        },
        'message': '',
    }

@router.post('/textfsm/smart-parse')
def api_smart_parse_cli(body: dict=Body(...), _user=require_permission('textfsm', 'test')):
    output = body.get('output') or ''
    command = body.get('command') or ''
    platform = body.get('platform') or None
    version = body.get('version') or None
    model = body.get('model') or None
    if not output:
        raise HTTPException(status_code=400, detail='设备输出内容不能为空')
    if not command:
        raise HTTPException(status_code=400, detail='查询命令不能为空')
    try:
        res = smart_parse_cli(output=output, command=command, platform=platform, version=version, model=model)
        return res
    except Exception as e:
        logger.error('Failed to run smart_parse_cli via API: %s', e, exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))