import ast as _ast
import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
import re
import uuid
from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from ping3 import ping
from api.devices import _assert_operational_data_device_scope, _record_instant_execution
from core.rbac import enforce_resource_scope, is_global_administrator, require_role
from core.tenant_policy import TENANT_ISOLATION_ENABLED, tenant_id_for_write, tenant_scope_for_user
from database import get_db_connection
from services.audit_service import log_audit_event
from services.automation_service import AutomationService
from services.config_approval_service import ( approval_manifest_hash, approval_sequence_number, consume_approval, list_approvers_with_methods, request_approval, verify_code, )
from services.scheduled_job_authorization import ( authorize_job_resource, manifest_hash as scheduled_manifest_hash, normalize_job_manifest, scheduled_job_approval_type, script_snapshot, )
from services.vault_service import resolve_device_credentials
router = APIRouter()
logger = logging.getLogger(__name__)
_license_policy_revision_seen: int | None = None
def _get_live_license_status():
    """Return LicenseStatus synced with persisted policy_revision (fail closed)."""
    global _license_policy_revision_seen
    from core.license import get_license_status, get_live_policy_revision
    live_rev = int(get_live_policy_revision())
    if _license_policy_revision_seen is None or live_rev != _license_policy_revision_seen:
        status = get_license_status(force_refresh=True)
        _license_policy_revision_seen = live_rev
    else:
        status = get_license_status()
        if live_rev > 0 and int(getattr(status, 'policy_revision', 0) or 0) != live_rev:
            status = get_license_status(force_refresh=True)
    if live_rev > 0 and int(getattr(status, 'policy_revision', 0) or 0) != live_rev:
        raise RuntimeError(f'policy_revision mismatch (live={live_rev}, cached={getattr(status, "policy_revision", 0)})')
    return status
def _resolve_automation_protocol(device: dict) -> str:
    raw = str(device.get('connection_method') or '').strip().lower()
    if raw in ('', 'ssh'):
        return 'ssh'
    return raw
def _automation_access_allowed(
    device: dict | None = None,
    *,
    protocol: str | None = None,
    write: bool = False,
) -> tuple[bool, str, int]:
    """Check live policy_revision-aware automation entitlement (fail closed)."""
    from core.device_access_policy import can_access_device
    try:
        status = _get_live_license_status()
    except Exception:
        logger.exception("[Automation] Failed to verify live license status; failing closed")
        return False, 'license_check_failed', 0
    policy_rev = int(getattr(status, 'policy_revision', 0) or 0)
    if not status.has_module('automation'):
        return False, 'license_revoked', policy_rev
    if device is None and protocol is None:
        return True, '', policy_rev
    target_proto = str(protocol).strip().lower() if protocol is not None else _resolve_automation_protocol(device or {})
    if can_access_device(status, 'automation', protocol=target_proto, write=write):
        return True, target_proto, policy_rev
    return False, f'protocol_not_allowed:{target_proto}', policy_rev
def _require_live_automation_access(
    *,
    device: dict | None = None,
    protocol: str | None = None,
    write: bool = False,
) -> int:
    """Fail closed immediately when live policy_revision revokes automation."""
    allowed, reason, policy_rev = _automation_access_allowed(device, protocol=protocol, write=write)
    if not allowed:
        raise HTTPException(
            status_code=403,
            detail={
                'code': 'LICENSE_MODULE_DISABLED' if reason in ('license_revoked', 'license_check_failed') else 'DEVICE_PROTOCOL_DENIED',
                'module': 'automation',
                'reason': reason,
                'policy_revision': policy_rev,
                'message': 'Automation entitlement is not active or does not permit this operation',
            },
        )
    return policy_rev
def _require_live_monitoring_or_automation_icmp() -> int:
    """Live policy check for shared /devices/ping (monitoring or automation)."""
    try:
        status = _get_live_license_status()
    except Exception:
        logger.exception("[Automation] Failed to verify live license status for ping; failing closed")
        raise HTTPException(
            status_code=403,
            detail={'code': 'LICENSE_MODULE_DISABLED', 'module': 'automation', 'reason': 'license_check_failed', 'policy_revision': 0, 'message': 'Unable to verify license entitlement'},
        )
    policy_rev = int(getattr(status, 'policy_revision', 0) or 0)
    if not (status.has_module('monitoring') or status.has_module('automation')):
        raise HTTPException(
            status_code=403,
            detail={'code': 'LICENSE_MODULE_DISABLED', 'module': 'automation', 'reason': 'license_revoked', 'policy_revision': policy_rev, 'message': 'Monitoring or automation entitlement is required'},
        )
    return policy_rev
_HIGH_RISK_SCRIPT_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"(?i)\brm\s+-[a-z]*r[a-z]*f\b|\brm\s+-[a-z]*f[a-z]*r\b", "强制递归删除文件 (rm -rf)"),
    (r"(?i)\bmkfs(?:\.[a-z0-9]+)?\b", "格式化磁盘分区 (mkfs)"),
    (r"(?i)\bdd\s+if=.*\bof=/dev/", "直接覆写块设备 (dd of=/dev/)"),
    (r"(?i)\b(?:reboot|shutdown|poweroff|halt|init\s+[06])\b", "主机重启或关机指令"),
    (r"(?i)\breset\s+saved-configuration\b|\bwrite\s+erase\b|\berase\s+startup-config\b", "清空网络设备启动配置"),
    (r"(?i)\b(?:reload|format\s+flash:|delete\s+/unreserved)\b", "网络设备重启或不可恢复删除"),
    (r"(?i)\biptables\s+-F\b|\bufw\s+disable\b", "清空或关闭主机防火墙"),
)
_MEDIUM_RISK_SCRIPT_PATTERNS: tuple[tuple[str, str], ...] = ( (r"(?i)\bdisplay\s+ip\s+routing-table\s+verbose\b", "拉取全量详细路由表（大网易超时）"), (r"(?i)\bsystemctl\s+(?:stop|restart|disable)\b|\bservice\s+\S+\s+(?:stop|restart)\b", "停止或重启系统服务"), (r"(?i)\bkill\s+-9\b|\bpkill\s+-9\b", "强制终止进程 (kill -9)"), (r"(?i)^\s*(?:system-view|configure\s+terminal)\b", "进入网络设备配置视图"), )
_PLATFORM_GROUPS = { 'linux': ['linux', 'ubuntu', 'centos', 'debian', 'redhat'], 'cisco': ['cisco_ios', 'cisco_nxos', 'cisco_xr', 'cisco_asa', 'cisco'], 'huawei': ['huawei_vrp', 'huawei_vrpv8', 'huawei'], 'h3c': ['h3c_comware', 'h3c'], 'juniper': ['juniper_junos', 'juniper'], 'arista': ['arista_eos', 'arista'], 'ruijie': ['ruijie_rgos', 'ruijie'], }
_SHELL_BLOCK_OPEN = {'if': 'if', 'for': 'loop', 'while': 'loop', 'until': 'loop', 'case': 'case'}
_SHELL_BLOCK_CLOSE = { 'fi': ('if', 'fi（缺少匹配的 if）'), 'done': ('loop', 'done（缺少匹配的 for/while/until）'), 'esac': ('case', 'esac（缺少匹配的 case）'), }
_SHELL_UNCLOSED_MSG = {'if': 'if 语句缺少闭合的 fi', 'loop': '循环语句缺少闭合的 done', 'case': 'case 语句缺少闭合的 esac'}
@contextmanager
def _db(*, rollback_on_error: bool = False):
    conn = get_db_connection()
    try:
        yield conn
    except Exception:
        if rollback_on_error:
            conn.rollback()
        raise
    finally:
        conn.close()
def get_operator(user=require_role("Operator")):
    return user
def get_viewer(user=require_role("Viewer")):
    return user
def get_admin(user=require_role("Administrator")):
    return user
def _first_complete_credential_pair(*pairs: tuple[str, str]) -> tuple[str, str]:
    for username, password in pairs:
        if username and password:
            return username, password
    return '', ''
def _assert_execution_auth_role_allowed(user: dict, auth_role: str) -> None:
    if str(auth_role or '').strip().lower() == 'admin' and user.get('role') != 'Administrator':
        raise HTTPException(status_code=403, detail='使用设备特权账号需要管理员身份')
def _resolve_execution_credentials(device: dict, auth_role: str = 'normal') -> dict:
    creds = resolve_device_credentials(device)
    role = str(auth_role or 'normal').lower().strip()
    prefix = 'admin' if role == 'admin' else 'normal'
    username, password = _first_complete_credential_pair((creds.get(f'{prefix}_username') or '', creds.get(f'{prefix}_password') or ''))
    return { 'username': username, 'password': password, 'enable_password': (creds.get('enable_password') or '') if role == 'admin' else '', 'resolved_role': role, }
def _script_tenant_for_actor(user: dict, requested_tenant: str = '') -> str:
    actor_tenant, global_admin, req = str(user.get('tenant_id') or '').strip(), is_global_administrator(user), str(requested_tenant or '').strip()
    if not TENANT_ISOLATION_ENABLED:
        return tenant_id_for_write(requested=req, user=user)
    if req:
        if not global_admin and req != actor_tenant:
            raise HTTPException(status_code=403, detail='脚本只能归属当前账号所在租户')
        return req
    if actor_tenant:
        return actor_tenant
    if global_admin:
        return 'tenant-default'
    raise HTTPException(status_code=403, detail='当前账号未绑定租户')
def _assert_script_row_scope(user: dict, row: dict, action: str) -> str:
    tenant_id = str(row.get('tenant_id') or '').strip()
    if TENANT_ISOLATION_ENABLED and not is_global_administrator(user) and (not tenant_id or tenant_scope_for_user(user) != tenant_id):
        raise HTTPException(status_code=404, detail='Script not found')
    enforce_resource_scope(user, 'script', action, tenant_id=tenant_id)
    return tenant_id
def _resolve_script_approver(conn, approver_username: str, tenant_id: str, requester_id: str) -> dict:
    username = str(approver_username or '').strip()
    if not username:
        raise HTTPException(status_code=400, detail='请选择脚本审批人')
    sql = "SELECT id, username, role, role_profile, status, tenant_id, scope_mode FROM users WHERE LOWER(username) = LOWER(?)"
    params: tuple = (username, tenant_id) if TENANT_ISOLATION_ENABLED else (username,)
    if TENANT_ISOLATION_ENABLED:
        sql += " AND tenant_id = ?"
    row = conn.execute(sql, params).fetchone()
    if not row or str(row['status'] or '') != 'active':
        raise HTTPException(status_code=400, detail='审批人必须是当前租户内的有效账号' if TENANT_ISOLATION_ENABLED else '审批人必须是有效账号')
    approver = dict(row)
    if str(approver.get('id') or '') == str(requester_id or ''):
        raise HTTPException(status_code=403, detail='审批回避原则：审核人不能是提单人本人')
    enforce_resource_scope(approver, 'script', 'approve', tenant_id=tenant_id)
    enforce_resource_scope(approver, 'script', 'publish', tenant_id=tenant_id)
    return approver
def _script_content_hash(content: object) -> str:
    return hashlib.sha256(str(content or '').encode('utf-8')).hexdigest()
def _scan_script_risks(content: object) -> dict:
    effective = "\n".join(line for line in str(content or "").splitlines() if not line.lstrip().startswith("#"))
    high_hits = [label for pat, label in _HIGH_RISK_SCRIPT_PATTERNS if re.search(pat, effective, re.MULTILINE)]
    med_hits = [label for pat, label in _MEDIUM_RISK_SCRIPT_PATTERNS if re.search(pat, effective, re.MULTILINE)]
    if high_hits:
        return {"risk_level": "high", "risk_findings": high_hits + med_hits}
    if med_hits:
        return {"risk_level": "medium", "risk_findings": med_hits}
    return {"risk_level": "low", "risk_findings": []}
def _enrich_script_row(row: dict) -> dict:
    return {**dict(row), **_scan_script_risks(row.get("content"))}
def _validate_shell_syntax(content: str) -> list[str]:
    errors: list[str] = []
    in_heredoc: str | None = None
    quote: str | None = None
    quote_start_line = 0
    depths = {'if': 0, 'loop': 0, 'case': 0}
    for lineno, raw_line in enumerate(content.splitlines(), 1):
        stripped = raw_line.strip()
        if in_heredoc is not None:
            if stripped == in_heredoc:
                in_heredoc = None
            continue
        if quote is None and (not stripped or stripped.startswith("#")):
            continue
        escaped, cleaned_chars = False, []
        for ch in raw_line:
            if quote is None and ch == "#":
                break
            if escaped:
                escaped = False
                continue
            if ch == "\\" and quote != "'":
                escaped = True
                continue
            if quote is None:
                if ch in ("'", '"'):
                    quote, quote_start_line = ch, lineno
                    cleaned_chars.append(" ")
                else:
                    cleaned_chars.append(ch)
            elif ch == quote:
                quote = None
                cleaned_chars.append(" ")
        cleaned = "".join(cleaned_chars)
        if quote is None:
            hd = re.search(r'''<<-?\s*['"]?([A-Za-z_][A-Za-z0-9_]*)['"]?''', raw_line)
            if hd and not re.search(r"<<<", raw_line):
                in_heredoc = hd.group(1)
        for tok in re.findall(r"(?:^|[;&|()]\s*|\s)(if|fi|for|while|until|done|case|esac)(?=$|[;&|()\s])", cleaned):
            if tok in _SHELL_BLOCK_OPEN:
                depths[_SHELL_BLOCK_OPEN[tok]] += 1
            elif tok in _SHELL_BLOCK_CLOSE:
                kind, msg = _SHELL_BLOCK_CLOSE[tok]
                depths[kind] -= 1
                if depths[kind] < 0:
                    errors.append(f"Shell 语法错误（第 {lineno} 行）：出现多余的 {msg}")
                    depths[kind] = 0
    if quote is not None:
        errors.append(f"Shell 语法错误（第 {quote_start_line} 行起）：引号 {quote} 未闭合")
    if in_heredoc is not None:
        errors.append(f"Shell 语法错误：Heredoc 区块 <<{in_heredoc} 未闭合")
    for kind, count in depths.items():
        if count > 0:
            errors.append(f"Shell 语法错误：有 {count} 个 {_SHELL_UNCLOSED_MSG[kind]}")
    return errors
def _validate_script_syntax(content: str, script_type: str) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    stype, text = str(script_type or "shell").strip().lower(), str(content or "")
    if not text.strip():
        return ["脚本内容不能为空"], []
    if stype == "python":
        try:
            _ast.parse(text)
        except SyntaxError as exc:
            errors.append(f"Python 语法错误（{f'第 {exc.lineno} 行' if exc.lineno else '未知行'}）：{exc.msg}")
    elif stype == "shell":
        errors.extend(_validate_shell_syntax(text))
        if not text.lstrip().startswith("#!"):
            warnings.append("建议在首行添加 Shebang（如 #!/bin/bash）以明确解释器")
    elif stype == "cli":
        lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        if not lines:
            errors.append("CLI 命令集至少需要包含一条可执行命令")
        for idx, ln in enumerate(lines, 1):
            if re.search(r"(?i) (?:y/n|\[y/n\]) ", ln):
                warnings.append(f"第 {idx} 行可能触发交互确认提示：{ln}")
    return errors, warnings
def _validate_script_output(sample_output: str, contract: dict | None) -> dict:
    cfg = contract if isinstance(contract, dict) else {}
    fmt = str(cfg.get("format") or "any").strip().lower()
    must_contain = [str(x).strip() for x in (cfg.get("must_contain") or []) if str(x).strip()]
    must_not_contain = [str(x).strip() for x in (cfg.get("must_not_contain") or []) if str(x).strip()]
    regex_pattern, text = str(cfg.get("regex") or "").strip(), str(sample_output or "")
    checks: list[dict] = []
    passed = True
    def add(rule: str, ok: bool, detail: str):
        nonlocal passed
        if not ok:
            passed = False
        checks.append({"rule": rule, "passed": ok, "detail": detail})
    if fmt == "json":
        try:
            json.loads(text)
            add("JSON 格式校验", True, "输出为合法 JSON")
        except Exception as exc:
            add("JSON 格式校验", False, f"JSON 解析失败：{exc}")
    elif fmt == "key_value":
        kv_lines = [ln for ln in text.splitlines() if re.match(r"^\s*[A-Za-z0-9_.-]+\s*[:=]\s*.+$", ln)]
        add("KEY=VALUE / KEY:VALUE 键值校验", bool(kv_lines), f"识别到 {len(kv_lines)} 行键值指标" if kv_lines else "未识别到任何 KEY=VALUE 或 KEY:VALUE 格式行")
    elif fmt == "numeric":
        m = re.search(r"(?m)^\s*(?:[A-Za-z0-9_]+[:=]\s*)?(-?\d+(?:\.\d+)?)\s*$", text)
        add("纯数值指标校验", m is not None, f"提取到数值：{m.group(1)}" if m else "未提取到合法数值输出（如 42.50 或 KEY:42.50）")
    for kw in must_contain:
        ok = kw in text
        add(f"必须包含关键字「{kw}」", ok, "命中" if ok else f"输出中缺少「{kw}」")
    for kw in must_not_contain:
        ok = kw.lower() not in text.lower()
        add(f"禁止包含异常词「{kw}」", ok, "未触发异常词" if ok else f"检测到异常关键词「{kw}」")
    if regex_pattern:
        try:
            ok = re.search(regex_pattern, text, re.MULTILINE) is not None
            add(f"正则匹配 /{regex_pattern}/", ok, "正则匹配成功" if ok else "输出未匹配指定正则表达式")
        except re.error as exc:
            add("正则表达式合法性", False, f"正则语法错误：{exc}")
    return {"passed": passed, "checks": checks}
def _prepare_script_submission(conn, user: dict, approver_name: str, content: str, script_type: str, tenant_id: str, actor_id: str) -> tuple[str, str, str]:
    enforce_resource_scope(user, 'script', 'submit', tenant_id=tenant_id)
    approver = _resolve_script_approver(conn, approver_name, tenant_id, actor_id)
    if not content.strip():
        raise HTTPException(status_code=400, detail='提交审批的脚本内容不能为空')
    syntax_errors, _ = _validate_script_syntax(content, script_type)
    if syntax_errors:
        raise HTTPException(status_code=400, detail='；'.join(syntax_errors))
    return str(approver['username']), str(approver['id']), _script_content_hash(content)
def _audit_script(conn, event_type: str, script_id: str, name: str, user: dict, summary: str, *, severity: str = 'medium', status: str = 'success', details: dict | None = None) -> None:
    log_audit_event( event_type=event_type, category='automation', severity=severity, status=status, summary=summary, actor_id=str(user.get('user_id') or user.get('id') or '').strip(), actor_username=str(user.get('username') or '').strip(), actor_role=user.get('role'), target_type='script', target_id=script_id, target_name=str(name or script_id), details=details or {}, conn=conn, )
@router.post("/scripts/validate")
async def validate_script_endpoint(payload: dict = Body(...), user: dict = Depends(get_operator)):
    _require_live_automation_access(write=False)
    content, script_type = str(payload.get("content") or ""), str(payload.get("script_type") or "shell")
    syntax_errors, syntax_warnings = _validate_script_syntax(content, script_type)
    risk = _scan_script_risks(content)
    output_result = _validate_script_output(str(payload.get("sample_output") or ""), payload.get("output_contract")) if ( payload.get("sample_output") is not None and payload.get("output_contract") is not None ) else None
    return { "valid": not syntax_errors and (output_result["passed"] if output_result is not None else True), "syntax_errors": syntax_errors, "syntax_warnings": syntax_warnings, "risk_level": risk["risk_level"], "risk_findings": risk["risk_findings"], "output_validation": output_result, }
@router.get("/scripts")
async def read_scripts(
    q: str = Query('', description='Search script name, id or description'),
    platform: str = Query('', description='Platform or platform group'),
    category: str = Query('', description='Script category'),
    script_type: str = Query('', description='Script type'),
    status: str = Query('', description='Script status'),
    domain: str = Query('', description='Target domain: network | server'),
    page: int | None = Query(None, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    user: dict = Depends(get_viewer),
):
    _require_live_automation_access(write=False)
    with _db() as conn:
        clauses, params = [], []
        tenant_id = None if is_global_administrator(user) else tenant_scope_for_user(user)
        if TENANT_ISOLATION_ENABLED and tenant_id is None and not is_global_administrator(user):
            _script_tenant_for_actor(user)
        if tenant_id is not None:
            enforce_resource_scope(user, 'script', 'view', tenant_id=tenant_id)
            clauses.append('tenant_id = ?')
            params.append(tenant_id)
        else:
            enforce_resource_scope(user, 'script', 'view')
        if q.strip():
            clauses.append("(LOWER(id) LIKE ? OR LOWER(name) LIKE ? OR LOWER(COALESCE(description, '')) LIKE ?)")
            fuzzy = f"%{q.strip().lower()}%"
            params.extend([fuzzy, fuzzy, fuzzy])
        if platform and platform.lower() not in ('all', 'any'):
            values = _PLATFORM_GROUPS.get(platform.lower(), [platform])
            clauses.append(f"LOWER(COALESCE(platform, '')) IN ({','.join('?' for _ in values)})")
            params.extend(v.lower() for v in values)
        if category and category.lower() not in ('all', 'any'):
            cl = category.lower()
            if cl == 'inspection':
                clauses.append("LOWER(COALESCE(category, '')) IN ('inspection', 'standard')")
            elif cl == 'system':
                clauses.append("(LOWER(COALESCE(submitter_name, '')) = 'system' OR LOWER(COALESCE(author, '')) = 'system')")
            else:
                clauses.append("LOWER(COALESCE(category, '')) = ?")
                params.append(cl)
        for col, val in (('script_type', script_type), ('status', status)):
            if val and val.lower() not in ('all', 'any'):
                clauses.append(f"LOWER(COALESCE({col}, '')) = ?")
                params.append(val.lower())
        if domain and domain.lower() == 'network':
            clauses.append("(LOWER(COALESCE(platform, '')) NOT IN ('linux', 'ubuntu', 'centos', 'debian', 'redhat', 'windows') OR LOWER(COALESCE(id, '')) LIKE '%network%')")
        elif domain and domain.lower() == 'server':
            clauses.append("(LOWER(COALESCE(platform, '')) IN ('linux', 'ubuntu', 'centos', 'debian', 'redhat', 'windows') AND LOWER(COALESCE(id, '')) NOT LIKE '%network%')")
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ''
        if page is None:
            return [_enrich_script_row(dict(s)) for s in conn.execute(f'SELECT * FROM scripts{where} ORDER BY updated_at DESC', tuple(params)).fetchall()]
        total_row = conn.execute(f'SELECT COUNT(*) AS total FROM scripts{where}', tuple(params)).fetchone()
        total = int(total_row['total'] or 0) if total_row else 0
        rows = conn.execute(f'SELECT * FROM scripts{where} ORDER BY updated_at DESC LIMIT ? OFFSET ?', tuple(params + [page_size, (page - 1) * page_size])).fetchall()
        return { 'items': [_enrich_script_row(dict(row)) for row in rows], 'total': total, 'page': page, 'page_size': page_size, 'total_pages': max(1, (total + page_size - 1) // page_size), }
@router.get("/scripts/approvers")
def list_script_approvers(user: dict = Depends(get_operator)):
    _require_live_automation_access(write=False)
    tenant_id = _script_tenant_for_actor(user)
    enforce_resource_scope(user, 'script', 'submit', tenant_id=tenant_id)
    with _db() as conn:
        sql = "SELECT id, username, role, role_profile, status, tenant_id, scope_mode FROM users WHERE status = 'active'"
        rows = conn.execute(sql + (" AND tenant_id = ? ORDER BY username" if TENANT_ISOLATION_ENABLED else " ORDER BY username"), (tenant_id,) if TENANT_ISOLATION_ENABLED else ()).fetchall()
        items = []
        for row in rows:
            approver = dict(row)
            try:
                enforce_resource_scope(approver, 'script', 'approve', tenant_id=tenant_id)
                enforce_resource_scope(approver, 'script', 'publish', tenant_id=tenant_id)
            except HTTPException:
                continue
            items.append({'id': str(approver.get('id') or ''), 'username': str(approver.get('username') or ''), 'role': str(approver.get('role') or '')})
        return {'items': items}
@router.post("/scripts")
async def create_script(script: dict = Body(...), user: dict = Depends(get_operator)):
    _require_live_automation_access(write=True)
    script_id = str(script.get('id') or '').strip()
    tenant_id = _script_tenant_for_actor(user, script.get('tenant_id') or '')
    enforce_resource_scope(user, 'script', 'create', tenant_id=tenant_id)
    actor_id, submitter = str(user.get('user_id') or user.get('id') or '').strip(), str(user.get('username') or '').strip()
    if not actor_id or not submitter:
        raise HTTPException(status_code=403, detail='脚本操作需要稳定的用户身份')
    if not re.match(r'^[a-zA-Z0-9_\-]+$', script_id):
        raise HTTPException(status_code=400, detail="标识码(Code ID)仅支持英文、数字和下划线")
    now = datetime.now(timezone.utc).isoformat()
    with _db(rollback_on_error=True) as conn:
        try:
            status = str(script.get('status') or 'draft').strip().lower()
            if status not in {'draft', 'pending_audit'}:
                raise HTTPException(status_code=403, detail='新脚本必须先保存草稿或提交独立审批')
            content = str(script.get('content') or '')
            approver_username = approver_id = content_sha256 = ''
            if status == 'pending_audit':
                approver_username, approver_id, content_sha256 = _prepare_script_submission( conn, user, str(script.get('approver_username') or ''), content, str(script.get('script_type', 'shell')), tenant_id, actor_id )
            conn.execute(
                '''INSERT INTO scripts ( id, name, platform, description, content, script_type, category, author, version, status, submitter_name, approver_username, created_at, updated_at, created_by_id, tenant_id, approver_id, approved_by_id, content_sha256, parent_script_id ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                ( script_id, script.get('name'), script.get('platform'), script.get('description'), content, script.get('script_type', 'shell'), script.get('category', 'custom'), submitter, script.get('version', 'v1.0.0'), status, submitter, approver_username, now, now, actor_id, tenant_id, approver_id, '', content_sha256, str(script.get('parent_script_id') or '').strip(), ),
            )
            _audit_script( conn, 'SCRIPT_CREATE', script_id, script.get('name'), user, f"Created script {script_id}", details={'status': status, 'tenant_id': tenant_id, 'content_sha256': content_sha256, **_scan_script_risks(content)}, )
            conn.commit()
            return {"success": True, "id": script_id}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Failed to create script: {e}")
            raise HTTPException(status_code=409 if 'unique' in str(e).lower() else 500, detail='Failed to create script')
@router.put("/scripts/{script_id}")
async def update_script(script_id: str, script: dict = Body(...), user: dict = Depends(get_operator)):
    _require_live_automation_access(write=True)
    now = datetime.now(timezone.utc).isoformat()
    actor_id = str(user.get('user_id') or user.get('id') or '').strip()
    with _db(rollback_on_error=True) as conn:
        try:
            existing = conn.execute('SELECT * FROM scripts WHERE id = ?', (script_id,)).fetchone()
            if not existing:
                raise HTTPException(status_code=404, detail="Script not found")
            current = dict(existing)
            current_status = str(current.get('status') or 'draft').strip().lower()
            target_status = str(script.get('status') or current_status).strip().lower()
            tenant_id = _assert_script_row_scope(user, current, 'approve' if current_status == 'pending_audit' else 'edit_draft')
            if current.get('status') == 'released':
                raise HTTPException(status_code=409, detail='已发布脚本不可修改；请以新脚本 ID 提交新版本')
            if not actor_id:
                raise HTTPException(status_code=403, detail='脚本操作需要稳定的用户身份')
            if current_status != 'pending_audit' and user.get('role') != 'Administrator' and str(current.get('created_by_id') or '') != actor_id:
                raise HTTPException(status_code=403, detail='只有脚本提交人或租户管理员可以编辑草稿')
            if current_status == 'pending_audit':
                actual_hash = _script_content_hash(current.get('content'))
                if actual_hash != str(current.get('content_sha256') or ''):
                    raise HTTPException(status_code=409, detail='待审批脚本内容与提交快照不一致，必须重新提交')
                if str(script.get('content', current.get('content')) or '') != str(current.get('content') or ''):
                    raise HTTPException(status_code=409, detail='待审批期间脚本内容不可修改')
                if target_status not in {'released', 'rejected'}:
                    raise HTTPException(status_code=409, detail='待审批脚本只能由指定审批人批准或驳回')
                if str(current.get('approver_id') or '') != actor_id:
                    raise HTTPException(status_code=403, detail='当前账号不是该脚本的指定审批人')
                enforce_resource_scope(user, 'script', 'approve', tenant_id=tenant_id)
                if target_status == 'released':
                    enforce_resource_scope(user, 'script', 'publish', tenant_id=tenant_id)
                conn.execute( "UPDATE scripts SET status = ?, approved_by_id = ?, rejected_reason = ?, updated_at = ? WHERE id = ?", (target_status, actor_id if target_status == 'released' else '', str(script.get('rejected_reason') or '')[:2000], now, script_id), )
                _audit_script( conn, 'SCRIPT_REVIEW', script_id, current.get('name'), user, f"{target_status.title()} script {script_id}", severity='high', status=target_status, details={'content_sha256': actual_hash, 'tenant_id': tenant_id}, )
            elif current_status in {'draft', 'rejected'}:
                if target_status not in {'draft', 'pending_audit'}:
                    raise HTTPException(status_code=403, detail='草稿必须先提交独立审批，不能直接发布')
                content = str(script.get('content', current.get('content')) or '')
                approver_username = approver_id = content_sha256 = ''
                if target_status == 'pending_audit':
                    approver_username, approver_id, content_sha256 = _prepare_script_submission( conn, user, str(script.get('approver_username') or current.get('approver_username') or ''), content, str(script.get('script_type', current.get('script_type', 'shell'))), tenant_id, actor_id, )
                fields = {
                    'name': script.get('name', current.get('name')), 'platform': script.get('platform', current.get('platform')),
                    'description': script.get('description', current.get('description')), 'content': content,
                    'script_type': script.get('script_type', current.get('script_type')), 'category': script.get('category', current.get('category')),
                    'version': script.get('version', current.get('version')), 'status': target_status,
                    'approver_username': approver_username, 'approver_id': approver_id, 'approved_by_id': '',
                    'content_sha256': content_sha256, 'rejected_reason': '', 'updated_at': now,
                }
                conn.execute('UPDATE scripts SET ' + ', '.join(f'{k} = ?' for k in fields) + ' WHERE id = ?', (*fields.values(), script_id))
                _audit_script( conn, 'SCRIPT_UPDATE' if target_status == 'draft' else 'SCRIPT_SUBMIT', script_id, fields['name'], user, f"{target_status.title()} script {script_id}", details={'content_sha256': content_sha256, 'tenant_id': tenant_id, **_scan_script_risks(content)}, )
            else:
                raise HTTPException(status_code=409, detail='脚本状态无效，不能继续流转')
            conn.commit()
            return {"success": True}
        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"Failed to update script {script_id}: {e}")
            raise HTTPException(status_code=500, detail='Failed to update script')
@router.delete("/scripts/{script_id}")
async def delete_script(script_id: str, user: dict = Depends(get_admin)):
    _require_live_automation_access(write=True)
    with _db(rollback_on_error=True) as conn:
        row = conn.execute('SELECT * FROM scripts WHERE id = ?', (script_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='Script not found')
        current = dict(row)
        tenant_id = _assert_script_row_scope(user, current, 'delete')
        conn.execute('DELETE FROM scripts WHERE id = ?', (script_id,))
        _audit_script( conn, 'SCRIPT_DELETE', script_id, current.get('name'), user, f"Deleted script {script_id}", severity='high', details={'tenant_id': tenant_id, 'content_sha256': current.get('content_sha256') or ''}, )
        conn.commit()
        return {"success": True}
def _normalize_execution_commands(value) -> list[str]:
    if isinstance(value, str):
        raw_lines = value.splitlines()
    elif isinstance(value, list):
        raw_lines = []
        for item in value:
            if not isinstance(item, str):
                raise HTTPException(status_code=400, detail='Commands must be text')
            raw_lines.extend(item.splitlines())
    else:
        return []
    return [line.strip() for line in raw_lines if line and line.strip()]
def _is_h3c_read_only_command_batch(device: dict, commands: list[str]) -> bool:
    from core.platform_utils import normalize_device_platform
    return bool(commands) and normalize_device_platform('', str(device.get('platform') or '')) == 'h3c_comware' and all( re.match(r'^(?:display|show)(?:\s|$)', cmd, re.IGNORECASE) for cmd in commands )
def _resolve_change_order_target_ids(conn, target_devices: list) -> list[str]:
    resolved: list[str] = []
    for target in target_devices:
        if not isinstance(target, dict):
            raise HTTPException(status_code=409, detail='变更单目标设备格式无效')
        device_id = str(target.get('device_id') or target.get('id') or '').strip()
        if device_id:
            matches = conn.execute('SELECT id FROM devices WHERE id = ?', (device_id,)).fetchall()
        else:
            pairs = [(col, str(target.get(col) or '').strip()) for col in ('ip_address', 'hostname') if str(target.get(col) or '').strip()]
            if not pairs:
                raise HTTPException(status_code=409, detail='变更单目标设备缺少稳定标识')
            matches = conn.execute(f"SELECT id FROM devices WHERE {' OR '.join(f'{c} = ?' for c, _ in pairs)}", tuple(v for _, v in pairs)).fetchall()
        if len(matches) != 1:
            raise HTTPException(status_code=409, detail='变更单目标设备无法唯一匹配资产记录')
        resolved.append(str(matches[0]['id']))
    if not resolved or len(set(resolved)) != len(resolved):
        raise HTTPException(status_code=409, detail='变更单目标设备为空或包含重复项')
    return resolved
async def _execute_approved_change_order( conn, *, order_number: str, requested_device_ids: list[str], requested_commands: list[str], auth_role: str, user: dict ) -> dict:
    import database as database_module
    from services.change_order_service import get_change_order
    from api.change_orders.helpers import ( APPROVAL_SNAPSHOT_VERSION, approval_snapshot_hash, assert_change_order_window_open, assert_explicit_execution_profile, assert_order_mfa_valid, resolve_active_order_implementer, )
    from drivers.ssh_compat import contains_paging_prompt
    from services.pam_audit_service import redact_output
    initial_policy_rev = _require_live_automation_access(write=True)
    if database_module._USE_PG:
        conn.execute('SELECT id FROM change_orders WHERE order_number = ? FOR UPDATE', (order_number,))
    row = conn.execute('SELECT id FROM change_orders WHERE order_number = ?', (order_number,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail='变更工单不存在')
    order = get_change_order(conn, str(row['id']))
    if not order or str(order.get('status') or '') != 'implementing':
        raise HTTPException(status_code=409, detail='只有已进入实施阶段的变更工单可以执行')
    actor_id = str(user.get('user_id') or user.get('id') or '')
    tenant_id = str(order.get('tenant_id') or '').strip()
    actor_row = conn.execute('SELECT id, username, role, role_profile, status, tenant_id, scope_mode FROM users WHERE id = ?', (actor_id,)).fetchone()
    if not actor_row or str(actor_row['status'] or '').lower() != 'active':
        raise HTTPException(status_code=403, detail='当前账号已停用或不可用')
    actor_name = str(actor_row['username'] or user.get('username') or '')
    execution_user = {**user, **dict(actor_row), 'user_id': actor_id}
    if not actor_id or actor_id != str(resolve_active_order_implementer(conn, order).get('id') or '').strip():
        raise HTTPException(status_code=403, detail='当前账号不是变更工单指定的实施人')
    if TENANT_ISOLATION_ENABLED and (not tenant_id or tenant_scope_for_user(execution_user) != tenant_id):
        raise HTTPException(status_code=404, detail='变更工单不存在')
    approver_id = str(order.get('final_approver_id') or order.get('approver_id') or '')
    if not approver_id or approver_id == actor_id:
        raise HTTPException(status_code=403, detail='终审人不能作为该工单的实施人')
    enforce_resource_scope(execution_user, 'pam', 'intervene', tenant_id=tenant_id)
    assert_explicit_execution_profile(execution_user, 'command')
    expected_snapshot = approval_snapshot_hash(order)
    result_detail = order.get('result_detail') if isinstance(order.get('result_detail'), dict) else {}
    if int(result_detail.get('approval_snapshot_version') or 0) != APPROVAL_SNAPSHOT_VERSION:
        raise HTTPException(status_code=409, detail='工单使用旧版审批快照，必须重新审批')
    if not expected_snapshot or str(result_detail.get('approval_snapshot_hash') or '') != expected_snapshot or str(result_detail.get('executing_snapshot_hash') or '') != expected_snapshot:
        raise HTTPException(status_code=409, detail='工单批准快照缺失或已变化，必须重新审批')
    if not str(result_detail.get('execution_token_id') or '').strip() or not str(result_detail.get('execution_token_consumed_at') or '').strip():
        raise HTTPException(status_code=409, detail='工单缺少有效的单次执行授权')
    if result_detail.get('execution_started_at'):
        raise HTTPException(status_code=409, detail='该工单的执行授权已被消费，不能重复执行')
    assert_order_mfa_valid(order, actor_id, actor_name)
    assert_change_order_window_open(order)
    approved_commands = _normalize_execution_commands(order.get('commands'))
    if not approved_commands or requested_commands != approved_commands:
        raise HTTPException(status_code=409, detail='执行命令与最终审批的工单命令不一致')
    expected_device_ids = _resolve_change_order_target_ids(conn, order.get('target_devices') or [])
    if len(requested_device_ids) != len(set(requested_device_ids)) or set(requested_device_ids) != set(expected_device_ids) or len(requested_device_ids) != len(expected_device_ids):
        raise HTTPException(status_code=409, detail='执行目标设备与最终审批的工单范围不一致')
    placeholders = ','.join('?' for _ in requested_device_ids)
    devices_by_id = {str(r['id']): dict(r) for r in conn.execute(f'SELECT * FROM devices WHERE id IN ({placeholders})', tuple(requested_device_ids)).fetchall()}
    if set(devices_by_id) != set(requested_device_ids):
        raise HTTPException(status_code=409, detail='工单目标设备已从资产库删除')
    for device in devices_by_id.values():
        device_tenant = str(device.get('tenant_id') or '')
        if TENANT_ISOLATION_ENABLED and device_tenant != tenant_id:
            raise HTTPException(status_code=403, detail='工单包含其他租户的设备')
        scope = {'tenant_id': device_tenant, 'site_id': device.get('site_id') or device.get('site'), 'device_group_id': device.get('device_group_id')}
        enforce_resource_scope(execution_user, 'command', 'execute', **scope)
        if auth_role == 'admin':
            _assert_execution_auth_role_allowed(execution_user, auth_role)
            enforce_resource_scope(execution_user, 'credential', 'use', **scope)
    execution_fingerprint = hashlib.sha256(json.dumps({ 'order_id': str(order.get('id') or ''), 'snapshot': expected_snapshot, 'device_ids': sorted(requested_device_ids), 'commands': requested_commands, 'actor_id': actor_id, }, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()
    started_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    updated_detail = {**result_detail, 'execution_started_at': started_at, 'execution_started_by': actor_id, 'execution_request_hash': execution_fingerprint}
    conn.execute( "UPDATE change_orders SET result_detail_json = ?, updated_at = ? WHERE id = ? AND status = 'implementing'", (json.dumps(updated_detail, ensure_ascii=False, sort_keys=True), started_at, str(order['id'])), )
    conn.commit()
    service, batch_results = AutomationService(), {}
    revoked_mid_batch: tuple[str, int] | None = None
    for device_id in requested_device_ids:
        device = devices_by_id[device_id]
        use_op = _is_h3c_read_only_command_batch(device, approved_commands)
        if revoked_mid_batch is None:
            allowed_now, access_reason, current_rev = _automation_access_allowed(device, write=not use_op)
            if not allowed_now:
                revoked_mid_batch = (access_reason, current_rev)
        if revoked_mid_batch is not None:
            batch_results[device_id] = {
                'status': 'paused',
                'reason': revoked_mid_batch[0],
                'policy_revision': revoked_mid_batch[1],
                'output': 'Paused: automation license revoked mid-batch; device not executed',
                'commands': approved_commands,
            }
            continue
        try:
            creds = _resolve_execution_credentials(device, auth_role)
            device.update({'username': creds['username'], 'password': creds['password'], 'enable_password': creds['enable_password']})
            rows = await asyncio.get_event_loop().run_in_executor(None, lambda d=device, op=use_op: service.execute_commands(d, approved_commands, is_config=not op))
            lines, all_success = [], bool(rows)
            if use_op and len(rows) != len(approved_commands):
                all_success = False
                lines.append(f'Error: Received {len(rows)} of {len(approved_commands)} command results; the remaining commands may not have run.')
            for result in rows:
                ok = bool(result.get('success')) if isinstance(result, dict) else False
                out = str((result or {}).get('output') or (result or {}).get('stdout') or '') if isinstance(result, dict) else ''
                if out:
                    lines.append(out)
                if contains_paging_prompt(out):
                    all_success = False
                    lines.append('Error: CLI output stopped at a pagination prompt and is incomplete.')
                elif not ok:
                    all_success = False
                    lines.append(f"Error: {str((result or {}).get('error') or (result or {}).get('stderr') or 'Command failed')}")
            output_text = '\n'.join(lines)
            safe_output, _ = redact_output(output_text)
            _record_instant_execution(device_id, f"ChangeOrder {order_number}", approved_commands, 'completed' if all_success else 'failed', platform=device.get('platform') or 'unknown', output=output_text, device_info=device)
            batch_results[device_id] = {'status': 'success' if all_success else 'failed', 'output': safe_output, 'commands': approved_commands}
        except Exception as exc:
            safe_error, _ = redact_output(str(exc))
            _record_instant_execution(device_id, f"ChangeOrder {order_number}", approved_commands, 'failed', platform=device.get('platform') or 'unknown', error=safe_error, device_info=device)
            batch_results[device_id] = {'status': 'failed', 'output': f'Error: {safe_error}', 'commands': approved_commands}
    execution_status = 'paused_license' if revoked_mid_batch is not None else ('completed' if all(v['status'] == 'success' for v in batch_results.values()) else 'partial_failure')
    statuses = {k: v['status'] for k, v in batch_results.items()}
    audit_policy_rev = revoked_mid_batch[1] if revoked_mid_batch is not None else initial_policy_rev
    log_audit_event(
        event_type='CHANGE_ORDER_EXECUTION', category='change_order', severity='high', status=execution_status,
        summary=f"Executed approved change order {order_number}", actor_id=actor_id, actor_username=actor_name, actor_role=user.get('role'),
        target_type='change_order', target_id=str(order.get('id') or ''), target_name=order_number,
        details={'order_number': order_number, 'execution_request_hash': execution_fingerprint, 'device_count': len(requested_device_ids), 'command_count': len(approved_commands), 'result_statuses': statuses, 'policy_revision': audit_policy_rev},
        conn=conn,
    )
    if database_module._USE_PG:
        conn.execute('SELECT id FROM change_orders WHERE id = ? FOR UPDATE', (str(order['id']),))
    latest_order = get_change_order(conn, str(order['id']))
    latest_detail = latest_order.get('result_detail') if latest_order and isinstance(latest_order.get('result_detail'), dict) else {}
    exec_results = latest_detail.get('execution_results') if isinstance(latest_detail.get('execution_results'), list) else []
    exec_results.append({ 'execution_id': execution_fingerprint, 'started_at': started_at, 'finished_at': datetime.now(timezone.utc).replace(microsecond=0).isoformat(), 'actor': {'id': actor_id, 'username': actor_name}, 'device_statuses': statuses, 'status': execution_status, })
    latest_detail['execution_results'] = exec_results
    conn.execute( 'UPDATE change_orders SET result_detail_json = ?, updated_at = ? WHERE id = ?', (json.dumps(latest_detail, ensure_ascii=False, sort_keys=True), datetime.now(timezone.utc).isoformat(), str(order['id'])), )
    conn.commit()
    return {'status': execution_status, 'results': batch_results, **({'policy_revision': revoked_mid_batch[1]} if revoked_mid_batch is not None else {})}
@router.post("/execute")
async def execute_task(request: Request, payload: dict = Body(...), user: dict = Depends(get_operator)):
    _require_live_automation_access(write=bool(payload.get('isConfig') or payload.get('change_ticket') or payload.get('order_number')))
    raw_device_ids = payload.get('device_ids', [])
    if isinstance(raw_device_ids, str):
        try:
            raw_device_ids = json.loads(raw_device_ids)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail='device_ids must be a JSON array')
    if not isinstance(raw_device_ids, list):
        raise HTTPException(status_code=400, detail='device_ids must be a JSON array')
    device_id = str(payload.get('device_id') or '').strip()
    device_ids = [str(v).strip() for v in raw_device_ids if str(v).strip()]
    if device_id and device_id not in device_ids:
        device_ids.insert(0, device_id)
    if not device_ids or len(device_ids) != len(set(device_ids)):
        raise HTTPException(status_code=400, detail='device_id(s) must contain at least one unique device')
    if len(device_ids) > 200:
        raise HTTPException(status_code=400, detail='A single execution is limited to 200 devices')
    if payload.get('script_id'):
        raise HTTPException(status_code=403, detail='直接执行不能运行可变脚本；请使用已发布 Playbook 并关联变更工单')
    commands = _normalize_execution_commands(payload.get('command'))
    if not commands:
        raise HTTPException(status_code=400, detail='No command provided')
    if any(cmd.startswith('#!') for cmd in commands):
        raise HTTPException(status_code=403, detail='直接执行不允许运行 Shell 脚本')
    auth_role = str(payload.get('auth_role') or payload.get('role') or 'normal').strip().lower()
    if auth_role not in {'normal', 'admin'}:
        raise HTTPException(status_code=400, detail='auth_role must be normal or admin; automatic credential fallback is disabled')
    order_number = str(payload.get('change_ticket') or payload.get('order_number') or '').strip()
    if order_number:
        if not bool(payload.get('isConfig')):
            raise HTTPException(status_code=400, detail='变更工单执行必须声明为配置变更')
        with _db() as conn:
            return await _execute_approved_change_order( conn, order_number=order_number, requested_device_ids=device_ids, requested_commands=commands, auth_role=auth_role, user=user, )
    if bool(payload.get('isConfig')) or payload.get('approval_token'):
        raise HTTPException(status_code=403, detail='配置变更必须通过已批准并进入实施阶段的变更工单执行')
    from api.change_orders.helpers import assert_explicit_execution_profile
    from services.platform_registry_service import PlatformRegistryError, execute_platform_action, preview_platform_action, resolve_device_action_code
    assert_explicit_execution_profile(user, 'command')
    with _db() as conn:
        placeholders = ','.join('?' for _ in device_ids)
        devices_by_id = {str(r['id']): dict(r) for r in conn.execute(f'SELECT * FROM devices WHERE id IN ({placeholders})', tuple(device_ids)).fetchall()}
        if set(devices_by_id) != set(device_ids):
            raise HTTPException(status_code=404, detail='One or more target devices were not found')
        actions: dict[str, list[str]] = {}
        for target_id in device_ids:
            _require_live_automation_access(device=devices_by_id[target_id], write=False)
            _assert_operational_data_device_scope(user, devices_by_id[target_id])
            actions[target_id] = []
            for command in commands:
                try:
                    action_code = resolve_device_action_code(target_id, command)
                    if not action_code:
                        raise HTTPException(status_code=403, detail=f'命令未绑定到当前已发布平台动作：{command[:80]}')
                    preview_platform_action(target_id, action_code, user=user)
                    actions[target_id].append(action_code)
                except PlatformRegistryError as exc:
                    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
        results: dict[str, dict] = {}
        revoked_mid_batch: tuple[str, int] | None = None
        for idx, target_id in enumerate(device_ids):
            if revoked_mid_batch is None:
                allowed_now, access_reason, current_rev = _automation_access_allowed(devices_by_id[target_id], write=False)
                if not allowed_now:
                    if idx == 0:
                        raise HTTPException(
                            status_code=403,
                            detail={'code': 'LICENSE_MODULE_DISABLED' if access_reason in ('license_revoked', 'license_check_failed') else 'DEVICE_PROTOCOL_DENIED', 'module': 'automation', 'reason': access_reason, 'policy_revision': current_rev, 'message': 'Automation entitlement is not active or does not permit this operation'},
                        )
                    revoked_mid_batch = (access_reason, current_rev)
            if revoked_mid_batch is not None:
                results[target_id] = {'status': 'paused', 'reason': revoked_mid_batch[0], 'policy_revision': revoked_mid_batch[1], 'output': 'Paused: automation license revoked mid-batch; device not executed', 'commands': []}
                continue
            action_rows, outputs = [], []
            for command, action_code in zip(commands, actions[target_id]):
                allowed_cmd, cmd_reason, cmd_rev = _automation_access_allowed(devices_by_id[target_id], write=False)
                if not allowed_cmd:
                    revoked_mid_batch = (cmd_reason, cmd_rev)
                    break
                try:
                    result = execute_platform_action(target_id, action_code, user=user, include_raw_output=True)
                except PlatformRegistryError as exc:
                    raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc
                output = str(result.get('raw_output') or '')
                action_rows.append({ 'command': command, 'action_code': action_code, 'success': bool(result.get('success')), 'output': output, 'records': result.get('records') or [], 'parse_status': result.get('parse_status'), 'error': result.get('error') or '', })
                outputs.append(output or json.dumps(result.get('records') or [], ensure_ascii=False))
            if revoked_mid_batch is not None and not action_rows:
                if idx == 0:
                    raise HTTPException(
                        status_code=403,
                        detail={'code': 'LICENSE_MODULE_DISABLED', 'module': 'automation', 'reason': revoked_mid_batch[0], 'policy_revision': revoked_mid_batch[1], 'message': 'Automation entitlement is not active'},
                    )
                results[target_id] = {'status': 'paused', 'reason': revoked_mid_batch[0], 'policy_revision': revoked_mid_batch[1], 'output': 'Paused: automation license revoked mid-batch; device not executed', 'commands': []}
                continue
            output_text = '\n'.join(outputs)
            success = all(item['success'] for item in action_rows) and revoked_mid_batch is None
            _record_instant_execution( target_id, payload.get('task_name') or 'Published Platform Action Query', commands, 'completed' if success else ('paused_license' if revoked_mid_batch is not None else 'failed'), platform=devices_by_id[target_id].get('platform') or 'unknown', output=output_text, device_info=devices_by_id[target_id], )
            results[target_id] = {'status': 'paused' if (revoked_mid_batch is not None and len(action_rows) < len(actions[target_id])) else ('success' if success else 'failed'), 'output': output_text, 'commands': action_rows, **({'policy_revision': revoked_mid_batch[1]} if revoked_mid_batch is not None else {})}
        if len(device_ids) > 1:
            return {'status': 'paused_license' if revoked_mid_batch is not None else 'completed', 'results': results, **({'policy_revision': revoked_mid_batch[1]} if revoked_mid_batch is not None else {})}
        return {'status': results[device_ids[0]]['status'], **results[device_ids[0]]}
@router.get("/config-approval/approvers")
def list_config_approval_approvers(user: dict = Depends(get_operator)):
    _require_live_automation_access(write=False)
    requester_id = str(user.get('user_id') or user.get('id') or '').strip()
    if not requester_id:
        raise HTTPException(status_code=401, detail='Authenticated user ID is unavailable')
    return {"success": True, "data": list_approvers_with_methods(tenant_id_for_write(user=user), requester_id=requester_id)}
def _build_approval_manifest(approval_type: str, payload: dict, user: dict) -> dict:
    source = payload.get('operation_manifest')
    if not isinstance(source, dict) or not source:
        raise HTTPException(status_code=400, detail='审批申请必须包含待批准操作清单')
    requester_id, tenant_id = str(user.get('user_id') or user.get('id') or ''), str(user.get('tenant_id') or '')
    if approval_type in {'alert_rule', 'alert_rule_delete'}:
        from services.alert_rule_service import build_alert_rule_approval_manifest
        operation = str(source.get('operation') or '').strip().upper()
        if operation not in ({'CREATE', 'UPDATE', 'TOGGLE'} if approval_type == 'alert_rule' else {'DELETE'}):
            raise HTTPException(status_code=400, detail='审批类型与告警规则操作不匹配')
        try:
            return build_alert_rule_approval_manifest(payload, tenant_id=tenant_id, requester_id=requester_id, expected_operation=operation)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if approval_type in {'scheduled_job', 'scheduled_job_delete', 'execution_plan'}:
        from services.scheduled_job_authorization import ( assert_authorization_grant_link_access, current_authorization_grant_input, normalize_authorization_grant, validate_authorization_grant_ticket, )
        with _db() as conn:
            manifest_tenant_id = tenant_id_for_write(user=user)
            operation, job_id, current = str(source.get('operation') or '').upper(), str(source.get('job_id') or '').strip(), None
            if operation != 'CREATE':
                if not job_id:
                    raise HTTPException(status_code=400, detail='审批清单缺少计划作业 ID')
                row = conn.execute('SELECT * FROM scheduled_jobs WHERE id = ?', (job_id,)).fetchone()
                if not row or dict(row).get('deleted_at'):
                    raise HTTPException(status_code=404, detail='计划作业不存在')
                current = dict(row)
                manifest_tenant_id = str(current.get('tenant_id') or '')
                action = {'UPDATE': 'update', 'ENABLE': 'enable', 'DISABLE': 'disable', 'DELETE': 'delete'}.get(operation)
                if not action:
                    raise HTTPException(status_code=400, detail='计划作业操作类型无效')
                try:
                    authorize_job_resource(user, current, action)
                except PermissionError as exc:
                    raise HTTPException(status_code=403, detail=str(exc)) from exc
            try:
                script_sha, _ = script_snapshot(conn, str(source.get('script_id') or ''), require_released=operation != 'DELETE')
            except ValueError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            nested_grant = source.get('authorization_grant')
            if operation in {'CREATE', 'UPDATE', 'ENABLE'}:
                try:
                    if normalize_authorization_grant(nested_grant) != normalize_authorization_grant(payload.get('authorization_grant')):
                        raise HTTPException(status_code=400, detail='顶层授权条款必须与审批清单中的授权条款一致')
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
            elif operation in {'DELETE', 'DISABLE'}:
                candidate = nested_grant if isinstance(nested_grant, dict) else (current_authorization_grant_input(conn, current) if current is not None else None)
                if isinstance(candidate, dict):
                    try:
                        nested_grant = normalize_authorization_grant(candidate)
                        source = {**source, 'authorization_grant': nested_grant}
                    except ValueError:
                        nested_grant = None
                        source = {k: v for k, v in source.items() if k != 'authorization_grant'}
            try:
                if isinstance(nested_grant, dict):
                    source = {**source, 'authorization_grant': nested_grant}
                manifest = normalize_job_manifest(source, operation=operation, requester_id=requester_id, tenant_id=manifest_tenant_id, script_sha256=script_sha, job_id=job_id)
                if operation in {'CREATE', 'UPDATE', 'ENABLE'}:
                    validate_authorization_grant_ticket(conn, manifest['authorization_grant'], tenant_id=manifest_tenant_id)
                    assert_authorization_grant_link_access(conn, manifest['authorization_grant'], user)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if scheduled_job_approval_type(manifest) != approval_type:
                raise HTTPException(status_code=400, detail='审批类型与作业操作不匹配')
            return manifest
    return {'operation': source, 'requester_id': requester_id, 'tenant_id': tenant_id, 'approval_type': approval_type}
@router.post("/config-approval/request")
async def request_config_approval(payload: dict = Body(...), user: dict = Depends(get_operator)):
    _require_live_automation_access(write=True)
    approval_type = str(payload.get('approval_type') or 'config').strip()
    if approval_type not in {'config', 'scheduled_job', 'scheduled_job_delete', 'execution_plan', 'alert_rule', 'alert_rule_delete'}:
        raise HTTPException(status_code=400, detail='不支持的审批业务类型')
    manifest = _build_approval_manifest(approval_type, payload, user)
    token, err = request_approval(
        approver_username=(payload.get('approver_username') or '').strip(),
        requester_username=user.get('username', 'unknown'),
        requester_id=str(user.get('user_id') or ''),
        requester_tenant_id=tenant_id_for_write(user=user),
        config_reason=(payload.get('config_reason') or '').strip(),
        device_hostname=str(payload.get('device_hostname') or ''),
        command_preview=str(payload.get('command_preview') or ''),
        approval_type=approval_type,
        operation_manifest=manifest,
        extra_fields=payload.get('extra_fields') if isinstance(payload.get('extra_fields'), dict) else None,
        verification_method=str(payload.get('verification_method') or 'feishu'),
    )
    if err:
        raise HTTPException(status_code=400, detail=err)
    return {"success": True, "approval_token": token, "approval_type": approval_type, "approval_seq": approval_sequence_number(token)}
@router.post("/config-approval/verify")
async def verify_config_approval(payload: dict = Body(...), user: dict = Depends(get_operator)):
    _require_live_automation_access(write=True)
    approval_type = str(payload.get('approval_type') or '').strip() or None
    if not approval_type:
        raise HTTPException(status_code=400, detail='审批类型不能为空')
    manifest = _build_approval_manifest(approval_type, payload, user)
    binding_hash = scheduled_manifest_hash(manifest) if approval_type in {'scheduled_job', 'scheduled_job_delete', 'execution_plan'} else approval_manifest_hash(manifest)
    ok, err = verify_code( payload.get('approval_token', '').strip(), payload.get('code', '').strip(), requester_id=str(user.get('user_id') or ''), requester_username=str(user.get('username') or ''), expected_approval_type=approval_type, expected_binding_hash=binding_hash, )
    if not ok:
        raise HTTPException(status_code=400, detail=err)
    return {"success": True}
@router.post("/devices/ping")
async def ping_device(payload: dict = Body(...), user: dict = Depends(get_operator)):
    _require_live_monitoring_or_automation_icmp()
    import ipaddress
    raw_ip = str(payload.get('ip_address') or '').strip() if isinstance(payload, dict) else ''
    try:
        ip = str(ipaddress.ip_address(raw_ip))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Valid IP address is required") from exc
    delay = await asyncio.get_event_loop().run_in_executor(None, lambda: ping(ip, timeout=2))
    return {"status": "success", "output": f"Time: {delay*1000:.2f}ms"} if delay else JSONResponse(status_code=500, content={"status": "error"})
