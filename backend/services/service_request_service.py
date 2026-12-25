"""PostgreSQL-backed service requests, versioned SLA clocks, and ticket lists."""
from __future__ import annotations
import json, re, uuid
from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from fastapi import HTTPException
from core.rbac import enforce_resource_scope, resource_action_allowed
from core.tenant_policy import DEFAULT_TENANT_ID, TENANT_ISOLATION_ENABLED, tenant_id_for_write, tenant_scope_for_user
from services.incident_ticket_service import _scope_filter_sql, _actor as _incident_actor
from services.rack_scope_service import allowed_resource_scope

_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_REQUEST_STATUSES = {"submitted", "pending_approval", "accepted", "in_progress", "waiting_external", "pending_confirmation", "completed", "rejected", "cancelled"}
_ACTIVE_REQUEST_STATUSES = {"accepted", "in_progress", "waiting_external", "pending_confirmation"}
_SR_BROWSE_FILTER_SQL = (
    "(request.requester_id = ? OR request.assignee_id = ? "
    "OR EXISTS (SELECT 1 FROM ticket_assignment_group_members gm JOIN users member_user ON member_user.id = gm.user_id WHERE gm.group_id = request.assignment_group_id AND gm.user_id = ? AND lower(COALESCE(member_user.status, 'active')) = 'active') "
    "OR EXISTS (SELECT 1 FROM ticket_assignment_group_members gm JOIN users member_user ON member_user.id = gm.user_id WHERE gm.group_id = request.approval_group_id AND gm.user_id = ? AND lower(COALESCE(member_user.status, 'active')) = 'active'))"
)
_ACTION_SUMMARIES = {
    "approve": "审批通过", "reject": "审批拒绝", "assign": "更新责任分配", "claim": "处理人已认领",
    "acknowledge": "已响应申请", "start": "开始办理", "wait_external": "等待外部资源",
    "resume": "恢复办理", "deliver": "提交交付结果，等待申请人确认",
    "confirm_complete": "申请人确认完成", "return": "申请人退回补充处理", "cancel": "申请已取消",
}

def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)

def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).replace(microsecond=0).isoformat()

def _parse_dt(value: Any) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value

def _json_value(value: Any, fallback: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return fallback
    return value if value is not None else fallback

def _actor(user: dict[str, Any]) -> tuple[str, str]:
    return _incident_actor(user)

def _tenant(user: dict[str, Any]) -> str:
    return str(tenant_scope_for_user(user) or user.get("tenant_id") or DEFAULT_TENANT_ID).strip()

def _is_admin(user: dict[str, Any]) -> bool:
    return user.get("role") == "Administrator" or user.get("role_profile") == "System Administrator"

def _assert_resource(user: dict[str, Any], resource: str, action: str, tenant_id: str) -> None:
    if not resource_action_allowed(user, resource, action):
        raise HTTPException(status_code=403, detail="Insufficient permission")
    try:
        enforce_resource_scope(user, resource, action, tenant_id=tenant_id)
    except HTTPException as exc:
        if exc.status_code in {403, 404}:
            raise HTTPException(status_code=404, detail="Service request not found") from exc
        raise
    if user.get("role_profile") != "System Administrator" and _tenant(user) != str(tenant_id or DEFAULT_TENANT_ID):
        raise HTTPException(status_code=404, detail="Service request not found")

def _group(conn, group_id: str | None, tenant_id: str) -> dict[str, Any] | None:
    if not group_id:
        return None
    row = conn.execute("SELECT id, tenant_id, name FROM ticket_assignment_groups WHERE id = ? AND tenant_id = ?", (group_id, tenant_id)).fetchone()
    return dict(row) if row else None

def _group_members(conn, group_id: str | None) -> list[str]:
    if not group_id:
        return []
    rows = conn.execute("SELECT gm.user_id FROM ticket_assignment_group_members gm JOIN users u ON u.id = gm.user_id WHERE gm.group_id = ? AND COALESCE(u.status, 'active') = 'active' ORDER BY gm.user_id", (group_id,)).fetchall()
    return [str(r["user_id"]) for r in rows]

def _is_group_member(conn, group_id: str | None, user_id: str) -> bool:
    if not group_id or not user_id:
        return False
    return bool(conn.execute("SELECT 1 FROM ticket_assignment_group_members gm JOIN users u ON u.id = gm.user_id WHERE gm.group_id = ? AND gm.user_id = ? AND COALESCE(u.status, 'active') = 'active'", (group_id, user_id)).fetchone())

def _can_browse_all_service_requests(user: dict[str, Any]) -> bool:
    if _is_admin(user):
        return True
    if user.get("role_profile") == "Service Desk Manager":
        return resource_action_allowed(user, "service_request", "view")
    return user.get("role") == "Operator" and user.get("role_profile") != "Change Requester"

def _append_request_event(conn, request_id: str, event_type: str, actor: dict[str, Any], *, summary: str = "", evidence: Any = None, details: dict[str, Any] | None = None) -> None:
    aid, uname = _actor(actor)
    conn.execute("INSERT INTO service_request_events (id, request_id, event_type, actor_id, actor_username, summary, evidence_json, details_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?::jsonb, ?::jsonb, ?)",
                 (str(uuid.uuid4()), request_id, event_type, aid, uname, summary, json.dumps(evidence, ensure_ascii=False), json.dumps(details or {}, ensure_ascii=False), _iso(_now())))

def _append_sla_event(conn, clock_id: str, event_type: str, actor: dict[str, Any] | None, details: dict[str, Any] | None = None) -> None:
    aid, uname = _actor(actor or {})
    conn.execute("INSERT INTO ticket_sla_events (id, clock_id, event_type, actor_id, actor_username, details_json, created_at) VALUES (?, ?, ?, ?, ?, ?::jsonb, ?)",
                 (str(uuid.uuid4()), clock_id, event_type, aid, uname, json.dumps(details or {}, ensure_ascii=False), _iso(_now())))

def _validate_calendar_schedule(schedule: Any, holidays: Any) -> tuple[dict[str, list[dict[str, str]]], list[str]]:
    if not isinstance(schedule, dict) or set(schedule) - set(_WEEKDAYS):
        raise HTTPException(status_code=422, detail="工作时间须按 monday 至 sunday 设置")
    result: dict[str, list[dict[str, str]]] = {}
    s_re, e_re = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$"), re.compile(r"^(?:(?:[01]\d|2[0-3]):[0-5]\d|24:00)$")
    for wd in _WEEKDAYS:
        periods = schedule.get(wd, [])
        if not isinstance(periods, list):
            raise HTTPException(status_code=422, detail=f"{wd} 必须是时间区间列表")
        norm = []
        for p in periods:
            if not isinstance(p, dict):
                raise HTTPException(status_code=422, detail="工作时间区间格式无效")
            st, en = str(p.get("start") or ""), str(p.get("end") or "")
            if not s_re.fullmatch(st) or not e_re.fullmatch(en) or st >= en:
                raise HTTPException(status_code=422, detail="工作时间须为同日 HH:MM 区间，开始时间须早于结束时间")
            norm.append({"start": st, "end": en})
        norm.sort(key=lambda x: x["start"])
        if any(a["end"] > b["start"] for a, b in zip(norm, norm[1:])):
            raise HTTPException(status_code=422, detail=f"{wd} 的工作时间区间不能重叠")
        result[wd] = norm
    if not isinstance(holidays, list) or len(holidays) > 5000:
        raise HTTPException(status_code=422, detail="节假日必须是日期列表")
    try:
        norm_h = sorted({date.fromisoformat(str(v)).isoformat() for v in holidays})
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="节假日须使用 YYYY-MM-DD 格式") from exc
    return result, norm_h

def _validate_request_schema(schema: Any) -> dict[str, list[dict[str, Any]]]:
    if not isinstance(schema, dict) or not isinstance(schema.get("fields", []), list):
        raise HTTPException(status_code=422, detail="申请字段须使用 {fields: [...]} 格式")
    fields, seen = [], set()
    for it in schema.get("fields", []):
        if not isinstance(it, dict):
            raise HTTPException(status_code=422, detail="申请字段定义格式无效")
        k, lbl, ft = str(it.get("key") or "").strip(), str(it.get("label") or "").strip(), str(it.get("type") or "text").strip().lower()
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", k) or not lbl or ft not in {"text", "textarea", "number", "select", "boolean"}:
            raise HTTPException(status_code=422, detail="申请字段须提供合法 key、label 和支持的 type")
        if k in seen:
            raise HTTPException(status_code=422, detail="申请字段 key 不能重复")
        seen.add(k)
        if "required" in it and not isinstance(it["required"], bool):
            raise HTTPException(status_code=422, detail=f"{lbl} 的 required 须为布尔值")
        opts: list[str] = []
        if ft == "select":
            raw_o = it.get("options")
            if not isinstance(raw_o, list) or not raw_o or len(raw_o) > 100:
                raise HTTPException(status_code=422, detail=f"{lbl} 须至少配置一个选项")
            opts = [str(v)[:200] for v in raw_o]
        fields.append({"key": k, "label": lbl[:120], "type": ft, "required": bool(it.get("required", False)), **({"options": opts} if ft == "select" else {})})
    return {"fields": fields}

def _validate_details(schema: dict[str, Any], details: Any) -> dict[str, Any]:
    if not isinstance(details, dict):
        raise HTTPException(status_code=422, detail="申请内容必须是对象")
    fields = schema.get("fields", [])
    if set(details) - {f["key"] for f in fields}:
        raise HTTPException(status_code=422, detail="申请内容包含目录未定义的字段")
    result: dict[str, Any] = {}
    for f in fields:
        k, ft, lbl, v = f["key"], f["type"], f["label"], details.get(f["key"])
        if v is None or v == "":
            if f.get("required"):
                raise HTTPException(status_code=422, detail=f"请填写必填项：{lbl}")
            continue
        if ft in {"text", "textarea"} and (not isinstance(v, str) or len(v) > 8000):
            raise HTTPException(status_code=422, detail=f"{lbl} 须为不超过 8000 字符的文本")
        if ft == "number" and (isinstance(v, bool) or not isinstance(v, (int, float))):
            raise HTTPException(status_code=422, detail=f"{lbl} 须为数字")
        if ft == "boolean" and not isinstance(v, bool):
            raise HTTPException(status_code=422, detail=f"{lbl} 须为布尔值")
        if ft == "select" and v not in f.get("options", []):
            raise HTTPException(status_code=422, detail=f"{lbl} 须从已配置选项中选择")
        result[k] = v
    return result

def create_catalog_item(conn, user: dict[str, Any], *, key: str, name: str, description: str) -> dict[str, Any]:
    _assert_resource(user, "service_catalog", "create", _tenant(user))
    nkey = key.strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,79}", nkey):
        raise HTTPException(status_code=422, detail="目录标识只允许小写字母、数字、下划线和连字符")
    if not name.strip():
        raise HTTPException(status_code=422, detail="目录名称不能为空")
    item_id, aid, uname, now = str(uuid.uuid4()), *_actor(user), _iso(_now())
    try:
        conn.execute("INSERT INTO service_catalog_items (id, tenant_id, item_key, name, description, current_version, created_by_id, created_by_username, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?)",
                     (item_id, tenant_id_for_write(user=user), nkey, name.strip(), description.strip(), aid, uname, now, now))
    except Exception as exc:
        if getattr(exc, "sqlstate", None) == "23505" or getattr(exc, "pgcode", None) == "23505":
            raise HTTPException(status_code=409, detail="目录标识已存在") from exc
        raise
    return get_service_catalog_item(conn, item_id, user, include_inactive=True)

def _catalog_version_payload(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": str(row["id"]), "key": str(row["item_key"]), "name": str(row["name"]), "description": str(row.get("description") or ""),
        "current_version": int(row["current_version"] or 0), "version": int(row.get("version") or 0),
        "request_schema": _json_value(row.get("request_schema_json"), {"fields": []}), "requires_approval": bool(row.get("requires_approval")),
        "assignment_group_id": row.get("assignment_group_id"), "approval_group_id": row.get("approval_group_id"),
        "fulfillment_instructions": str(row.get("fulfillment_instructions") or ""), "acceptance_criteria": str(row.get("acceptance_criteria") or ""),
        "sla_policy_version_id": row.get("sla_policy_version_id"), "active": bool(row.get("active")),
    }

def _catalog_select(where: str = "") -> str:
    return (
        "SELECT item.*, version.id AS version_id, version.version, version.request_schema_json, version.requires_approval, "
        "version.assignment_group_id, assignment_group.name AS assignment_group_name, version.approval_group_id, "
        "approval_group.name AS approval_group_name, version.fulfillment_instructions, version.acceptance_criteria, version.sla_policy_version_id "
        "FROM service_catalog_items item LEFT JOIN service_catalog_versions version ON version.catalog_item_id = item.id AND version.version = item.current_version "
        f"LEFT JOIN ticket_assignment_groups assignment_group ON assignment_group.id = version.assignment_group_id LEFT JOIN ticket_assignment_groups approval_group ON approval_group.id = version.approval_group_id {where}"
    )

def list_service_catalog(conn, user: dict[str, Any], *, include_inactive: bool = False) -> list[dict[str, Any]]:
    if not resource_action_allowed(user, "service_catalog", "view"):
        raise HTTPException(status_code=403, detail="Insufficient permission")
    if include_inactive and not _is_admin(user):
        raise HTTPException(status_code=403, detail="Only administrators can view unpublished catalog items")
    clauses = ["item.tenant_id = ?"] + ([] if include_inactive else ["item.active = TRUE"])
    return [_catalog_version_payload(dict(r)) for r in conn.execute(_catalog_select("WHERE " + " AND ".join(clauses) + " ORDER BY item.name, item.item_key"), (_tenant(user),)).fetchall()]

def get_service_catalog_item(conn, item_id: str, user: dict[str, Any], *, include_inactive: bool = False) -> dict[str, Any]:
    clauses = ["item.id = ?", "item.tenant_id = ?"] + ([] if include_inactive else ["item.active = TRUE"])
    row = conn.execute(_catalog_select("WHERE " + " AND ".join(clauses)), (item_id, _tenant(user))).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="服务目录项不存在")
    return _catalog_version_payload(dict(row))

def publish_catalog_version(conn, item_id: str, user: dict[str, Any], *, request_schema: Any, requires_approval: bool, assignment_group_id: str | None, approval_group_id: str | None, fulfillment_instructions: str, acceptance_criteria: str, sla_policy_version_id: str | None) -> dict[str, Any]:
    _assert_resource(user, "service_catalog", "publish", _tenant(user))
    item = conn.execute("SELECT * FROM service_catalog_items WHERE id = ? AND tenant_id = ? FOR UPDATE", (item_id, _tenant(user))).fetchone()
    if not item:
        raise HTTPException(status_code=404, detail="服务目录项不存在")
    if requires_approval and not approval_group_id:
        raise HTTPException(status_code=422, detail="启用审批时必须指定审批责任组")
    if not assignment_group_id:
        raise HTTPException(status_code=422, detail="发布目录前必须指定受理责任组")
    for gid in (assignment_group_id, approval_group_id):
        if gid and not _group(conn, gid, str(item["tenant_id"])):
            raise HTTPException(status_code=422, detail="责任组不存在或不属于当前租户")
        if gid and not _group_members(conn, gid):
            raise HTTPException(status_code=422, detail="责任组至少需要一名有效成员")
    if sla_policy_version_id and not conn.execute(
        "SELECT version.id FROM ticket_sla_policy_versions version JOIN ticket_sla_policies policy ON policy.id = version.policy_id JOIN ticket_work_calendar_versions calendar ON calendar.id = version.calendar_version_id JOIN ticket_work_calendars calendar_parent ON calendar_parent.id = calendar.calendar_id WHERE version.id = ? AND policy.tenant_id = ? AND calendar_parent.tenant_id = ? AND version.source_type = 'service_request' AND version.priority = 'P3'",
        (sla_policy_version_id, item["tenant_id"], item["tenant_id"]),
    ).fetchone():
        raise HTTPException(status_code=422, detail="SLA 策略版本不存在或与当前目录租户/类型不匹配")
    nschema, (aid, uname), ver, now = _validate_request_schema(request_schema), _actor(user), int(item["current_version"]) + 1, _iso(_now())
    conn.execute(
        "INSERT INTO service_catalog_versions (id, catalog_item_id, version, request_schema_json, requires_approval, assignment_group_id, approval_group_id, fulfillment_instructions, acceptance_criteria, sla_policy_version_id, published_by_id, published_by_username, published_at) VALUES (?, ?, ?, ?::jsonb, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (str(uuid.uuid4()), item_id, ver, json.dumps(nschema), requires_approval, assignment_group_id or None, approval_group_id or None, fulfillment_instructions.strip(), acceptance_criteria.strip(), sla_policy_version_id or None, aid, uname, now),
    )
    conn.execute("UPDATE service_catalog_items SET current_version = ?, active = TRUE, updated_at = ? WHERE id = ?", (ver, now, item_id))
    return get_service_catalog_item(conn, item_id, user)

def _calendar_by_version(conn, version_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT cv.*, c.id AS calendar_id, c.name AS calendar_name, c.tenant_id AS tenant_id FROM ticket_work_calendar_versions cv JOIN ticket_work_calendars c ON c.id = cv.calendar_id WHERE cv.id = ?", (version_id,)).fetchone()
    if not row:
        return None
    res = dict(row)
    res["schedule"], res["holidays"] = _json_value(res.pop("schedule_json", None), {}), _json_value(res.pop("holidays_json", None), [])
    return res

def list_work_calendars(conn, user: dict[str, Any]) -> list[dict[str, Any]]:
    if not resource_action_allowed(user, "service_catalog", "view"):
        raise HTTPException(status_code=403, detail="Insufficient permission")
    rows = conn.execute("SELECT calendar.*, version.id AS version_id, version.version, version.timezone, version.schedule_json, version.holidays_json FROM ticket_work_calendars calendar JOIN ticket_work_calendar_versions version ON version.calendar_id = calendar.id AND version.version = calendar.current_version WHERE calendar.tenant_id = ? ORDER BY calendar.name, calendar.id", (_tenant(user),)).fetchall()
    return [{"id": str(r["id"]), "version_id": str(r["version_id"]), "name": str(r["name"]), "version": int(r["version"]), "timezone": str(r["timezone"]), "schedule": _json_value(r["schedule_json"], {}), "holidays": _json_value(r["holidays_json"], [])} for r in rows]

def create_or_version_work_calendar(conn, user: dict[str, Any], *, calendar_id: str | None, name: str, timezone_name: str, schedule: Any, holidays: Any) -> dict[str, Any]:
    _assert_resource(user, "service_catalog", "manage_calendar", _tenant(user))
    try:
        ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError as exc:
        raise HTTPException(status_code=422, detail="时区须使用有效的 IANA 名称") from exc
    nsched, nhol = _validate_calendar_schedule(schedule, holidays)
    if not name.strip():
        raise HTTPException(status_code=422, detail="工作日历名称不能为空")
    tid, (aid, uname), now = tenant_id_for_write(user=user), _actor(user), _iso(_now())
    if calendar_id:
        cal = conn.execute("SELECT * FROM ticket_work_calendars WHERE id = ? AND tenant_id = ? FOR UPDATE", (calendar_id, tid)).fetchone()
        if not cal:
            raise HTTPException(status_code=404, detail="工作日历不存在")
        calendar_id, ver = str(cal["id"]), int(cal["current_version"]) + 1
        conn.execute("UPDATE ticket_work_calendars SET current_version = ?, name = ?, updated_at = ? WHERE id = ?", (ver, name.strip(), now, calendar_id))
    else:
        calendar_id, ver = str(uuid.uuid4()), 1
        conn.execute("INSERT INTO ticket_work_calendars(id, tenant_id, name, current_version, created_by_id, created_by_username, created_at, updated_at) VALUES (?, ?, ?, 1, ?, ?, ?, ?)", (calendar_id, tid, name.strip(), aid, uname, now, now))
    vid = str(uuid.uuid4())
    conn.execute("INSERT INTO ticket_work_calendar_versions (id, calendar_id, version, timezone, schedule_json, holidays_json, created_by_id, created_by_username, created_at) VALUES (?, ?, ?, ?, ?::jsonb, ?::jsonb, ?, ?, ?)", (vid, calendar_id, ver, timezone_name, json.dumps(nsched), json.dumps(nhol), aid, uname, now))
    return {"id": calendar_id, "version_id": vid, "name": name.strip(), "version": ver, "timezone": timezone_name, "schedule": nsched, "holidays": nhol}

def list_sla_policies(conn, user: dict[str, Any]) -> list[dict[str, Any]]:
    if not resource_action_allowed(user, "service_catalog", "view"):
        raise HTTPException(status_code=403, detail="Insufficient permission")
    rows = conn.execute(
        "SELECT policy.id, policy.name, version.id AS version_id, version.version, version.source_type, version.priority, version.response_target_minutes, version.restore_target_minutes, version.fulfillment_target_minutes, version.warning_before_minutes, version.calendar_version_id, assignment.source_type AS assigned_source_type "
        "FROM ticket_sla_policies policy JOIN ticket_sla_policy_versions version ON version.policy_id = policy.id LEFT JOIN ticket_sla_policy_assignments assignment ON assignment.policy_version_id = version.id WHERE policy.tenant_id = ? ORDER BY policy.name, version.version DESC",
        (_tenant(user),),
    ).fetchall()
    return [
        {"id": str(r["id"]), "version_id": str(r["version_id"]), "name": str(r["name"]), "version": int(r["version"]),
         "source_type": str(r["source_type"]), "priority": str(r["priority"]), "response_target_minutes": r["response_target_minutes"],
         "restore_target_minutes": r["restore_target_minutes"], "fulfillment_target_minutes": r["fulfillment_target_minutes"],
         "warning_before_minutes": r["warning_before_minutes"], "calendar_version_id": str(r["calendar_version_id"]), "active": bool(r["assigned_source_type"])}
        for r in rows
    ]

def create_or_version_sla_policy(conn, user: dict[str, Any], *, policy_id: str | None, name: str, source_type: str, priority: str, response_target_minutes: int | None, restore_target_minutes: int | None, fulfillment_target_minutes: int | None, warning_before_minutes: int | None, calendar_version_id: str) -> dict[str, Any]:
    _assert_resource(user, "service_catalog", "manage_sla", _tenant(user))
    if not any((response_target_minutes, restore_target_minutes, fulfillment_target_minutes)):
        raise HTTPException(status_code=422, detail="至少设置一项正数服务时限")
    if not name.strip():
        raise HTTPException(status_code=422, detail="SLA 策略名称不能为空")
    if source_type == "incident" and fulfillment_target_minutes is not None:
        raise HTTPException(status_code=422, detail="故障工单不配置履约时限")
    if source_type == "service_request" and restore_target_minutes is not None:
        raise HTTPException(status_code=422, detail="服务申请不配置恢复时限")
    cal = _calendar_by_version(conn, calendar_version_id)
    if not cal or str(cal["tenant_id"]) != _tenant(user):
        raise HTTPException(status_code=422, detail="工作日历版本不存在或不属于当前租户")
    tid, (aid, uname), now = tenant_id_for_write(user=user), _actor(user), _iso(_now())
    if policy_id:
        pol = conn.execute("SELECT * FROM ticket_sla_policies WHERE id = ? AND tenant_id = ? FOR UPDATE", (policy_id, tid)).fetchone()
        if not pol:
            raise HTTPException(status_code=404, detail="SLA 策略不存在")
        ver = int(pol["current_version"]) + 1
        conn.execute("UPDATE ticket_sla_policies SET name = ?, current_version = ?, updated_at = ? WHERE id = ?", (name.strip(), ver, now, policy_id))
    else:
        policy_id, ver = str(uuid.uuid4()), 1
        conn.execute("INSERT INTO ticket_sla_policies(id, tenant_id, name, current_version, created_by_id, created_by_username, created_at, updated_at) VALUES (?, ?, ?, 1, ?, ?, ?, ?)", (policy_id, tid, name.strip(), aid, uname, now, now))
    vid = str(uuid.uuid4())
    conn.execute("INSERT INTO ticket_sla_policy_versions (id, policy_id, version, source_type, priority, response_target_minutes, restore_target_minutes, fulfillment_target_minutes, warning_before_minutes, calendar_version_id, created_by_id, created_by_username, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                 (vid, policy_id, ver, source_type, priority, response_target_minutes, restore_target_minutes, fulfillment_target_minutes, warning_before_minutes, calendar_version_id, aid, uname, now))
    conn.execute("INSERT INTO ticket_sla_policy_assignments (tenant_id, source_type, priority, policy_version_id, updated_by_id, updated_by_username, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT (tenant_id, source_type, priority) DO UPDATE SET policy_version_id = excluded.policy_version_id, updated_by_id = excluded.updated_by_id, updated_by_username = excluded.updated_by_username, updated_at = excluded.updated_at",
                 (tid, source_type, priority, vid, aid, uname, now))
    return {"id": policy_id, "version_id": vid, "name": name.strip(), "version": ver, "source_type": source_type, "priority": priority, "response_target_minutes": response_target_minutes, "restore_target_minutes": restore_target_minutes, "fulfillment_target_minutes": fulfillment_target_minutes, "warning_before_minutes": warning_before_minutes, "calendar_version_id": calendar_version_id, "active": True}

def _calendar_boundary(calendar_day: date, value: str, tz: ZoneInfo) -> datetime:
    lv = datetime.combine(calendar_day + timedelta(days=1), time.min, tzinfo=tz) if value == "24:00" else datetime.combine(calendar_day, time.fromisoformat(value), tzinfo=tz)
    return lv.astimezone(timezone.utc)

def _calendar_working_seconds(conn, calendar_version_id: str, start: datetime, end: datetime) -> int:
    if end <= start or not (cal := _calendar_by_version(conn, calendar_version_id)):
        return 0
    tz = ZoneInfo(str(cal["timezone"]))
    sched = cal["schedule"] if isinstance(cal["schedule"], dict) else {}
    hols = set(cal["holidays"] if isinstance(cal["holidays"], list) else [])
    s_utc, e_utc = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    cur_d, end_d, total = start.astimezone(tz).date(), end.astimezone(tz).date(), 0
    while cur_d <= end_d:
        if cur_d.isoformat() not in hols:
            for p in sched.get(_WEEKDAYS[cur_d.weekday()], []):
                ov_s, ov_e = max(s_utc, _calendar_boundary(cur_d, p["start"], tz)), min(e_utc, _calendar_boundary(cur_d, p["end"], tz))
                if ov_e > ov_s:
                    total += int((ov_e - ov_s).total_seconds())
        cur_d += timedelta(days=1)
    return total

def _add_working_seconds(conn, calendar_version_id: str, start: datetime, seconds: int) -> datetime:
    rem = max(0, int(seconds))
    if rem == 0:
        return start.astimezone(timezone.utc)
    if not (cal := _calendar_by_version(conn, calendar_version_id)):
        raise HTTPException(status_code=409, detail="SLA 绑定的工作日历版本不存在")
    tz = ZoneInfo(str(cal["timezone"]))
    sched = cal["schedule"] if isinstance(cal["schedule"], dict) else {}
    hols = set(cal["holidays"] if isinstance(cal["holidays"], list) else [])
    cursor = start.astimezone(timezone.utc)
    for _ in range(3660):
        ld = cursor.astimezone(tz).date()
        if ld.isoformat() not in hols:
            for p in sched.get(_WEEKDAYS[ld.weekday()], []):
                ws, we = _calendar_boundary(ld, p["start"], tz), _calendar_boundary(ld, p["end"], tz)
                begin = max(cursor, ws)
                if begin >= we:
                    continue
                avail = int((we - begin).total_seconds())
                if rem <= avail:
                    return begin + timedelta(seconds=rem)
                rem -= avail
                cursor = we
        cursor = datetime.combine(ld + timedelta(days=1), time.min, tzinfo=tz).astimezone(timezone.utc)
    raise HTTPException(status_code=422, detail="目标时限超出工作日历可计算范围")

def _active_policy(conn, tenant_id: str, source_type: str, priority: str, pinned_policy_id: str | None = None) -> dict[str, Any] | None:
    if pinned_policy_id:
        row = conn.execute("SELECT version.* FROM ticket_sla_policy_versions version JOIN ticket_sla_policies policy ON policy.id = version.policy_id JOIN ticket_work_calendar_versions calendar ON calendar.id = version.calendar_version_id JOIN ticket_work_calendars calendar_parent ON calendar_parent.id = calendar.calendar_id WHERE version.id = ? AND policy.tenant_id = ? AND calendar_parent.tenant_id = ?", (pinned_policy_id, tenant_id, tenant_id)).fetchone()
        return dict(row) if row and row["source_type"] == source_type and row["priority"] == priority else None
    row = conn.execute("SELECT version.* FROM ticket_sla_policy_assignments assignment JOIN ticket_sla_policy_versions version ON version.id = assignment.policy_version_id WHERE assignment.tenant_id = ? AND assignment.source_type = ? AND assignment.priority = ?", (tenant_id, source_type, priority)).fetchone()
    return dict(row) if row else None

def initialize_sla_clocks(conn, *, source_type: str, source_id: str, tenant_id: str, priority: str, actor: dict[str, Any] | None = None, pinned_policy_id: str | None = None) -> int:
    if not (policy := _active_policy(conn, tenant_id, source_type, priority, pinned_policy_id)):
        return 0
    kinds = [("response", policy.get("response_target_minutes")), ("restore", policy.get("restore_target_minutes"))] if source_type == "incident" else [("response", policy.get("response_target_minutes")), ("fulfillment", policy.get("fulfillment_target_minutes"))]
    created, now = 0, _now()
    inc_id, sr_id = (source_id, None) if source_type == "incident" else (None, source_id)
    for kind, tmin in kinds:
        if not tmin or conn.execute("SELECT id FROM ticket_sla_clocks WHERE source_type = ? AND (incident_ticket_id = ? OR service_request_id = ?) AND kind = ?", (source_type, inc_id, sr_id, kind)).fetchone():
            continue
        deadline, cid, now_s = _add_working_seconds(conn, str(policy["calendar_version_id"]), now, int(tmin) * 60), str(uuid.uuid4()), _iso(now)
        conn.execute("INSERT INTO ticket_sla_clocks (id, source_type, incident_ticket_id, service_request_id, kind, policy_version_id, tenant_id, status, started_at, running_since, deadline_at, remaining_work_seconds, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'running', ?, ?, ?, ?, ?, ?)",
                     (cid, source_type, inc_id, sr_id, kind, policy["id"], tenant_id, now_s, now_s, _iso(deadline), int(tmin) * 60, now_s, now_s))
        _append_sla_event(conn, cid, "started", actor, {"policy_version_id": policy["id"], "target_minutes": int(tmin)})
        created += 1
    return created

def _stop_sla_clock(conn, *, source_type: str, source_id: str, kind: str, event_type: str, actor: dict[str, Any] | None) -> None:
    col = "incident_ticket_id" if source_type == "incident" else "service_request_id"
    row = conn.execute(f"SELECT clock.*, policy.calendar_version_id FROM ticket_sla_clocks clock JOIN ticket_sla_policy_versions policy ON policy.id = clock.policy_version_id WHERE clock.{col} = ? AND clock.kind = ? AND clock.status IN ('running', 'paused') ORDER BY clock.created_at DESC LIMIT 1 FOR UPDATE OF clock", (source_id, kind)).fetchone()
    if not row:
        return
    now = _now()
    elapsed = _calendar_working_seconds(conn, str(row["calendar_version_id"]), _parse_dt(row["running_since"]), now) if row["status"] == "running" and row.get("running_since") else 0
    rem = max(0, int(row["remaining_work_seconds"] or 0) - elapsed)
    conn.execute("UPDATE ticket_sla_clocks SET status = 'met', remaining_work_seconds = ?, running_since = NULL, completed_at = ?, updated_at = ? WHERE id = ?", (rem, _iso(now), _iso(now), row["id"]))
    _append_sla_event(conn, str(row["id"]), event_type, actor, {"remaining_work_seconds": rem})

def _stop_active_sla_clocks(conn, *, source_type: str, source_id: str, event_type: str, actor: dict[str, Any] | None) -> None:
    col, now = ("incident_ticket_id" if source_type == "incident" else "service_request_id"), _iso(_now())
    for row in conn.execute(f"SELECT id FROM ticket_sla_clocks WHERE {col} = ? AND status IN ('running', 'paused') FOR UPDATE", (source_id,)).fetchall():
        conn.execute("UPDATE ticket_sla_clocks SET status = 'stopped', running_since = NULL, completed_at = ?, updated_at = ? WHERE id = ?", (now, now, row["id"]))
        _append_sla_event(conn, str(row["id"]), event_type, actor, {})

def _pause_resume_sla_clocks(conn, *, source_type: str, source_id: str, pause: bool, actor: dict[str, Any]) -> None:
    col, target_st = ("incident_ticket_id" if source_type == "incident" else "service_request_id"), ("running" if pause else "paused")
    now = _now()
    for row in conn.execute(f"SELECT clock.*, policy.calendar_version_id FROM ticket_sla_clocks clock JOIN ticket_sla_policy_versions policy ON policy.id = clock.policy_version_id WHERE clock.{col} = ? AND clock.status = ? FOR UPDATE", (source_id, target_st)).fetchall():
        rem = int(row["remaining_work_seconds"] or 0)
        if pause and row.get("running_since"):
            rem = max(0, rem - _calendar_working_seconds(conn, str(row["calendar_version_id"]), _parse_dt(row["running_since"]), now))
            st, rs_val, dl, ev = "paused", None, row["deadline_at"], "paused"
        else:
            st, rs_val, dl, ev = "running", _iso(now), _iso(_add_working_seconds(conn, str(row["calendar_version_id"]), now, rem)), "resumed"
        conn.execute("UPDATE ticket_sla_clocks SET status = ?, remaining_work_seconds = ?, running_since = ?, deadline_at = ?, updated_at = ? WHERE id = ?", (st, rem, rs_val, dl, _iso(now), row["id"]))
        _append_sla_event(conn, str(row["id"]), ev, actor, {"remaining_work_seconds": rem})

def _request_row(conn, request_id: str, *, lock: bool = False) -> dict[str, Any]:
    row = conn.execute(
        f"SELECT request.*, assignment_group.name AS assignment_group_name, approval_group.name AS approval_group_name FROM service_requests request LEFT JOIN ticket_assignment_groups assignment_group ON assignment_group.id = request.assignment_group_id LEFT JOIN ticket_assignment_groups approval_group ON approval_group.id = request.approval_group_id WHERE request.id = ?{' FOR UPDATE OF request' if lock else ''}",
        (request_id,),
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Service request not found")
    item = dict(row)
    item["details"] = _json_value(item.pop("details_json", {}), {})
    item["catalog_snapshot"] = _json_value(item.pop("catalog_snapshot_json", {}), {})
    item["delivery_evidence"] = _json_value(item.pop("delivery_evidence_json", None), None)
    item.update(ticket_key=str(item.get("request_number") or ""), source_type="service_request", source_id=str(item["id"]), current_owner_username=str(item.get("assignee_username") or item.get("assignment_group_name") or ""))
    return item

def _can_request_action(conn, request: dict[str, Any], user: dict[str, Any], action: str) -> bool:
    uid, _ = _actor(user)
    req_is_me, ass_is_me, admin = uid == str(request.get("requester_id") or ""), uid == str(request.get("assignee_id") or ""), _is_admin(user)
    ass_mem = _is_group_member(conn, str(request.get("assignment_group_id") or ""), uid)
    app_mem = _is_group_member(conn, str(request.get("approval_group_id") or ""), uid)
    st, active = str(request.get("status") or ""), str(request.get("status") or "") not in {"completed", "rejected", "cancelled"}
    handler = ass_is_me or ass_mem or admin
    if action in {"approve", "reject"}:
        return st == "pending_approval" and not req_is_me and (admin or app_mem)
    if action == "assign":
        return active and resource_action_allowed(user, "service_request", "assign")
    if action == "claim":
        return st in {"accepted", "in_progress"} and not request.get("assignee_id") and ass_mem and resource_action_allowed(user, "service_request", "claim")
    if action in {"acknowledge", "start"}:
        return st in {"accepted", "in_progress"} and handler and resource_action_allowed(user, "service_request", action)
    if action == "wait_external":
        return st == "in_progress" and handler and resource_action_allowed(user, "service_request", action)
    if action == "resume":
        return st == "waiting_external" and handler and resource_action_allowed(user, "service_request", action)
    if action == "deliver":
        return st in {"in_progress", "waiting_external"} and handler and resource_action_allowed(user, "service_request", action)
    if action in {"confirm_complete", "return"}:
        return st == "pending_confirmation" and (req_is_me or admin)
    if action == "cancel":
        return active and (req_is_me or admin)
    if action == "link_change_order":
        return active and (req_is_me or handler or app_mem) and resource_action_allowed(user, "service_request", "link_change_order")
    return False

def _allowed_request_actions(conn, request: dict[str, Any], user: dict[str, Any]) -> list[str]:
    if str(request.get("business_kind") or "legacy") != "legacy":
        return []
    allowed, uid = [], _actor(user)[0]
    for act in ("approve", "reject", "assign", "claim", "acknowledge", "start", "wait_external", "resume", "deliver", "confirm_complete", "return", "cancel", "link_change_order"):
        if not _can_request_action(conn, request, user, act):
            continue
        try:
            _assert_resource(user, "service_request", act, str(request["tenant_id"]))
        except HTTPException:
            if (act in {"approve", "reject"} and (user.get("role") == "Administrator" or _is_group_member(conn, str(request.get("approval_group_id") or ""), uid))) or (act in {"confirm_complete", "return", "cancel"} and uid == str(request.get("requester_id") or "")):
                allowed.append(act)
            continue
        allowed.append(act)
    return allowed

def _sla_detail(conn, *, source_type: str, source_id: str) -> dict[str, Any]:
    col = "incident_ticket_id" if source_type == "incident" else "service_request_id"
    rows = conn.execute(f"SELECT clock.*, policy.calendar_version_id, calendar_version.timezone AS calendar_timezone FROM ticket_sla_clocks clock JOIN ticket_sla_policy_versions policy ON policy.id = clock.policy_version_id JOIN ticket_work_calendar_versions calendar_version ON calendar_version.id = policy.calendar_version_id WHERE clock.{col} = ? ORDER BY clock.created_at, clock.kind", (source_id,)).fetchall()
    now, clocks = _now(), []
    for r in rows:
        rem = int(r["remaining_work_seconds"] or 0)
        if r["status"] == "running" and r.get("running_since"):
            rem = max(0, rem - _calendar_working_seconds(conn, str(r["calendar_version_id"]), _parse_dt(r["running_since"]), now))
        clocks.append({"kind": str(r["kind"]), "status": str(r["status"]), "configured": True, "started_at": _iso(r["started_at"]), "deadline_at": _iso(r["deadline_at"]), "remaining_seconds": rem, "calendar_timezone": str(r["calendar_timezone"])})
    expected = {"response", "restore"} if source_type == "incident" else {"response", "fulfillment"}
    configured = bool(expected.intersection(c["kind"] for c in clocks))
    for k in expected:
        if not any(c["kind"] == k for c in clocks):
            clocks.append({"kind": k, "status": "not_configured", "configured": False, "started_at": None, "deadline_at": None, "remaining_seconds": None, "calendar_timezone": None})
    clocks.sort(key=lambda x: (x["kind"] != "response", x["kind"]))
    return {"configured": configured, "clocks": clocks}

def _sr_scope_clauses(conn, user: dict[str, Any]) -> tuple[list[str], list[Any]]:
    scope = allowed_resource_scope(conn, user, "service_request", "view")
    clauses, params = ["request.tenant_id = ?"], [_tenant(user)]
    if TENANT_ISOLATION_ENABLED and scope.tenant_id:
        clauses.append("request.tenant_id = ?"); params.append(scope.tenant_id)
    if not _can_browse_all_service_requests(user):
        uid = _actor(user)[0]
        clauses.append(_SR_BROWSE_FILTER_SQL); params.extend((uid, uid, uid, uid))
    return clauses, params

def _inc_scope_clauses(conn, user: dict[str, Any]) -> tuple[bool, list[str], list[Any]]:
    isc, asc = allowed_resource_scope(conn, user, "incident_ticket", "view"), allowed_resource_scope(conn, user, "asset", "view")
    if any(i.site_ids == () and i.device_group_ids == () for i in (isc, asc)):
        return False, [], []
    clauses, params = [], []
    if user.get("role_profile") != "System Administrator":
        clauses.append("t.tenant_id = ?"); params.append(_tenant(user))
    if TENANT_ISOLATION_ENABLED and isc.tenant_id:
        clauses.append("t.tenant_id = ?"); params.append(isc.tenant_id)
    ssql, sp = _scope_filter_sql((isc, asc))
    clauses.append(ssql); params.extend(sp)
    return True, clauses, params

def list_service_requests(conn, user: dict[str, Any], *, page: int = 1, page_size: int = 10, status: str = "", search: str = "", my_todo: bool = False) -> dict[str, Any]:
    if not resource_action_allowed(user, "service_request", "view"):
        return {"items": [], "total": 0, "page": page, "page_size": page_size}
    clauses, params = _sr_scope_clauses(conn, user)
    if status:
        clauses.append("request.status NOT IN ('completed', 'rejected', 'cancelled')" if status == "active" else "request.status = ?")
        if status != "active":
            params.append(status)
    if search:
        pat = f"%{search.strip()}%"
        clauses.append("(request.title ILIKE ? OR request.request_number ILIKE ? OR request.requester_username ILIKE ?)"); params.extend((pat, pat, pat))
    if my_todo:
        uid = _actor(user)[0]
        clauses.append("((request.requester_id = ? AND request.status IN ('pending_confirmation', 'rejected')) OR (request.assignee_id = ? AND request.status IN ('accepted', 'in_progress', 'waiting_external')) OR (request.status = 'pending_approval' AND EXISTS (SELECT 1 FROM ticket_assignment_group_members gm WHERE gm.group_id = request.approval_group_id AND gm.user_id = ?)) OR (request.status IN ('accepted', 'in_progress') AND request.assignee_id IS NULL AND EXISTS (SELECT 1 FROM ticket_assignment_group_members gm WHERE gm.group_id = request.assignment_group_id AND gm.user_id = ?)))")
        params.extend((uid, uid, uid, uid))
    where = "WHERE " + " AND ".join(clauses)
    total = int(conn.execute(f"SELECT COUNT(*) FROM service_requests request {where}", tuple(params)).fetchone()[0])
    rows = conn.execute(f"SELECT request.*, group_row.name AS assignment_group_name FROM service_requests request LEFT JOIN ticket_assignment_groups group_row ON group_row.id = request.assignment_group_id {where} ORDER BY CASE request.status WHEN 'pending_approval' THEN 0 WHEN 'accepted' THEN 1 WHEN 'in_progress' THEN 2 ELSE 3 END, request.updated_at DESC, request.id LIMIT ? OFFSET ?", tuple([*params, page_size, max(0, page - 1) * page_size])).fetchall()
    return {"items": [_request_row(conn, str(r["id"])) for r in rows], "total": total, "page": page, "page_size": page_size}

def list_unified_tickets(conn, user: dict[str, Any], *, page: int = 1, page_size: int = 10, source_type: str = "all", status: str = "", search: str = "", my_todo: bool = False) -> dict[str, Any]:
    if source_type not in {"all", "incident", "service_request"}:
        raise HTTPException(status_code=422, detail="工单类型无效")
    unions, params = [], []
    if source_type in {"all", "incident"} and resource_action_allowed(user, "incident_ticket", "view"):
        ok, ic, ip = _inc_scope_clauses(conn, user)
        if ok:
            if status:
                ic.append("t.status = ?"); ip.append(status)
            if search:
                pat = f"%{search.strip()}%"; ic.append("(t.title ILIKE ? OR t.ticket_number ILIKE ? OR t.description ILIKE ?)"); ip.extend((pat, pat, pat))
            if my_todo:
                uid = _actor(user)[0]
                ic.append("((t.assignee_id = ? AND t.status IN ('open','in_progress')) OR (t.created_by_id = ? AND t.status = 'pending_confirmation') OR (t.assignee_id IS NULL AND t.status = 'open' AND EXISTS (SELECT 1 FROM ticket_assignment_group_members gm WHERE gm.group_id = t.assigned_group_id AND gm.user_id = ?)))")
                ip.extend((uid, uid, uid))
            unions.append(f"SELECT 'incident' AS source_type, t.id AS source_id, t.ticket_number AS ticket_key, t.title, t.status, t.priority, t.created_by_username AS requester_username, COALESCE(NULLIF(t.assignee_username, ''), group_row.name, '') AS current_owner_username, group_row.name AS assignment_group_name, t.assignee_username, t.created_at, t.updated_at, t.tenant_id, t.id AS incident_ticket_id, NULL::text AS service_request_id FROM incident_tickets t LEFT JOIN ticket_assignment_groups group_row ON group_row.id = t.assigned_group_id WHERE {' AND '.join(ic)}")
            params.extend(ip)
    if source_type in {"all", "service_request"} and resource_action_allowed(user, "service_request", "view"):
        rc, rp = _sr_scope_clauses(conn, user)
        if status:
            rc.append("request.status = ?"); rp.append(status)
        if search:
            pat = f"%{search.strip()}%"; rc.append("(request.title ILIKE ? OR request.request_number ILIKE ? OR request.requester_username ILIKE ?)"); rp.extend((pat, pat, pat))
        if my_todo:
            uid = _actor(user)[0]
            rc.append("((request.requester_id = ? AND request.status = 'pending_confirmation') OR (request.assignee_id = ? AND request.status IN ('accepted','in_progress','waiting_external')) OR (request.status = 'pending_approval' AND EXISTS (SELECT 1 FROM ticket_assignment_group_members gm WHERE gm.group_id = request.approval_group_id AND gm.user_id = ?)) OR (request.status IN ('accepted','in_progress') AND request.assignee_id IS NULL AND EXISTS (SELECT 1 FROM ticket_assignment_group_members gm WHERE gm.group_id = request.assignment_group_id AND gm.user_id = ?)))")
            rp.extend((uid, uid, uid, uid))
        unions.append(f"SELECT 'service_request' AS source_type, request.id AS source_id, request.request_number AS ticket_key, request.title, request.status, request.priority, request.requester_username, COALESCE(NULLIF(request.assignee_username, ''), group_row.name, '') AS current_owner_username, group_row.name AS assignment_group_name, request.assignee_username, request.created_at, request.updated_at, request.tenant_id, NULL::text AS incident_ticket_id, request.id AS service_request_id FROM service_requests request LEFT JOIN ticket_assignment_groups group_row ON group_row.id = request.assignment_group_id WHERE {' AND '.join(rc)}")
        params.extend(rp)
    if not unions:
        return {"items": [], "total": 0, "page": page, "page_size": page_size}
    combined = " UNION ALL ".join(unions)
    total = int(conn.execute(f"SELECT COUNT(*) FROM ({combined}) unified", tuple(params)).fetchone()[0])
    rows = conn.execute(f"SELECT * FROM ({combined}) unified ORDER BY CASE status WHEN 'pending_approval' THEN 0 WHEN 'open' THEN 1 WHEN 'accepted' THEN 2 WHEN 'in_progress' THEN 3 ELSE 4 END, updated_at DESC, source_type, source_id LIMIT ? OFFSET ?", tuple([*params, page_size, max(0, page - 1) * page_size])).fetchall()
    items = []
    for r in rows:
        it = dict(r)
        if it["source_type"] == "incident":
            from services.incident_ticket_service import get_ticket_detail
            det = get_ticket_detail(conn, str(it["source_id"]), user)
            it["allowed_actions"], it["next_step"] = det["ticket"].get("allowed_actions", []), _incident_next_step(det["ticket"])
        else:
            req = _request_row(conn, str(it["source_id"]))
            _assert_resource(user, "service_request", "view", str(req["tenant_id"]))
            it["allowed_actions"] = _allowed_request_actions(conn, req, user)
            it["next_step"] = _service_request_next_step(req, it["allowed_actions"])
        items.append(it)
    return {"items": items, "total": total, "page": page, "page_size": page_size}

def get_ticket_summary(conn, user: dict[str, Any], *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise HTTPException(status_code=422, detail="结束日期不能早于开始日期")
    if (to_date - from_date).days + 1 > 366:
        raise HTTPException(status_code=422, detail="统计范围最多为 366 天")
    try:
        s_txt, e_txt = _iso(datetime.combine(from_date, time.min, tzinfo=timezone.utc)), _iso(datetime.combine(to_date + timedelta(days=1), time.min, tzinfo=timezone.utc))
    except OverflowError as exc:
        raise HTTPException(status_code=422, detail="日期范围超出可统计边界") from exc
    qs, qp = [], []
    if resource_action_allowed(user, "incident_ticket", "view"):
        ok, ic, ip = _inc_scope_clauses(conn, user)
        if ok:
            qs.append(f"SELECT 'incident'::text AS source_type, t.id AS source_id, t.priority, t.status, t.created_at, t.closed_at, NULL::timestamptz AS completed_at, t.assigned_group_id AS assignment_group_id FROM incident_tickets t WHERE {' AND '.join(['t.created_at >= ?', 't.created_at < ?', *ic])}")
            qp.extend([s_txt, e_txt, *ip])
    if resource_action_allowed(user, "service_request", "view"):
        rc, rp = _sr_scope_clauses(conn, user)
        qs.append(f"SELECT 'service_request'::text AS source_type, request.id AS source_id, request.priority, request.status, request.created_at, NULL::timestamptz AS closed_at, request.completed_at, request.assignment_group_id FROM service_requests request WHERE {' AND '.join(['request.created_at >= ?', 'request.created_at < ?', *rc])}")
        qp.extend([s_txt, e_txt, *rp])
    v_cte = f"WITH visible_tickets AS ({' UNION ALL '.join(qs)}) " if qs else "WITH visible_tickets AS (SELECT NULL::text AS source_type, NULL::text AS source_id, NULL::text AS priority, NULL::text AS status, NULL::timestamptz AS created_at, NULL::timestamptz AS closed_at, NULL::timestamptz AS completed_at, NULL::text AS assignment_group_id WHERE FALSE) "
    vp = tuple(qp) if qs else ()
    tot = conn.execute(
        v_cte + "SELECT COUNT(*)::int AS all_count, COUNT(*) FILTER (WHERE source_type = 'incident')::int AS incident_count, COUNT(*) FILTER (WHERE source_type = 'service_request')::int AS service_request_count, "
        "COUNT(*) FILTER (WHERE (source_type = 'incident' AND status NOT IN ('closed', 'cancelled', 'merged')) OR (source_type = 'service_request' AND status NOT IN ('completed', 'rejected', 'cancelled')))::int AS active_count, "
        "COUNT(*) FILTER (WHERE (source_type = 'incident' AND status = 'closed') OR (source_type = 'service_request' AND status = 'completed'))::int AS closed_count FROM visible_tickets", vp,
    ).fetchone()
    p_cnt = {str(r["priority"] or ""): int(r["count"] or 0) for r in conn.execute(v_cte + "SELECT priority, COUNT(*)::int AS count FROM visible_tickets GROUP BY priority", vp).fetchall()}
    g_rows = conn.execute(v_cte + "SELECT item.assignment_group_id AS id, COALESCE(group_row.name, '未分组') AS name, COUNT(*)::int AS count FROM visible_tickets item LEFT JOIN ticket_assignment_groups group_row ON group_row.id = item.assignment_group_id GROUP BY item.assignment_group_id, group_row.name ORDER BY count DESC, name, item.assignment_group_id", vp).fetchall()
    d_rows = conn.execute(
        v_cte + ", duration_samples AS ("
        "SELECT 'first_response_avg'::text AS metric, EXTRACT(EPOCH FROM (MIN(e.created_at) - t.created_at))::float8 AS seconds FROM visible_tickets t JOIN incident_ticket_events e ON e.ticket_id = t.source_id WHERE t.source_type = 'incident' AND e.event_type = 'start' AND e.created_at >= t.created_at GROUP BY t.source_id, t.created_at "
        "UNION ALL SELECT 'first_response_avg'::text, EXTRACT(EPOCH FROM (MIN(e.created_at) - t.created_at))::float8 FROM visible_tickets t JOIN service_request_events e ON e.request_id = t.source_id WHERE t.source_type = 'service_request' AND e.event_type IN ('acknowledge', 'start') AND e.created_at >= t.created_at GROUP BY t.source_id, t.created_at "
        "UNION ALL SELECT 'incident_restore_avg'::text, EXTRACT(EPOCH FROM (MIN(e.created_at) - t.created_at))::float8 FROM visible_tickets t JOIN incident_ticket_events e ON e.ticket_id = t.source_id WHERE t.source_type = 'incident' AND e.event_type = 'request_confirmation' AND e.created_at >= t.created_at GROUP BY t.source_id, t.created_at "
        "UNION ALL SELECT 'service_fulfillment_avg'::text, EXTRACT(EPOCH FROM (MIN(e.created_at) - t.created_at))::float8 FROM visible_tickets t JOIN service_request_events e ON e.request_id = t.source_id WHERE t.source_type = 'service_request' AND e.event_type = 'confirm_complete' AND e.created_at >= t.created_at GROUP BY t.source_id, t.created_at "
        "UNION ALL SELECT 'close_avg'::text, EXTRACT(EPOCH FROM (t.closed_at - t.created_at))::float8 FROM visible_tickets t WHERE t.source_type = 'incident' AND t.status = 'closed' AND t.closed_at IS NOT NULL AND t.closed_at >= t.created_at "
        "UNION ALL SELECT 'close_avg'::text, EXTRACT(EPOCH FROM (t.completed_at - t.created_at))::float8 FROM visible_tickets t WHERE t.source_type = 'service_request' AND t.status = 'completed' AND t.completed_at IS NOT NULL AND t.completed_at >= t.created_at"
        ") SELECT metric, COUNT(*)::int AS sample_count, AVG(seconds)::float8 AS average_seconds FROM duration_samples GROUP BY metric", vp,
    ).fetchall()
    durations = {k: None for k in ("first_response_avg", "incident_restore_avg", "service_fulfillment_avg", "close_avg")}
    samples = {k: 0 for k in durations}
    for r in d_rows:
        k = str(r["metric"])
        samples[k] = int(r["sample_count"] or 0)
        durations[k] = round(float(r["average_seconds"]), 2) if r["average_seconds"] is not None and samples[k] > 0 else None
    return {
        "from": from_date.isoformat(), "to": to_date.isoformat(),
        "totals": {"all": int(tot["all_count"] or 0), "incident": int(tot["incident_count"] or 0), "service_request": int(tot["service_request_count"] or 0), "active": int(tot["active_count"] or 0), "closed": int(tot["closed_count"] or 0)},
        "by_priority": [{"priority": p, "count": p_cnt.get(p, 0)} for p in ("P1", "P2", "P3", "P4")],
        "by_assignment_group": [{"id": r["id"], "name": str(r["name"]), "count": int(r["count"])} for r in g_rows],
        "durations_seconds": durations, "sample_counts": samples, "duration_basis": "elapsed_utc_ticket_events",
    }

def _incident_next_step(ticket: dict[str, Any]) -> str:
    return {"open": "指派或认领" if not ticket.get("assignee_id") else "开始处理", "in_progress": "恢复后提交确认", "pending_confirmation": "等待确认关闭", "closed": "已关闭", "cancelled": "已取消", "merged": "已合并"}.get(str(ticket.get("status") or ""), "查看工单状态")

def _service_request_next_step(request: dict[str, Any], allowed_actions: list[str]) -> str:
    return {
        "pending_approval": "等待审批", "submitted": "等待受理",
        "accepted": "开始受理" if "start" in allowed_actions else "指派或认领",
        "in_progress": "填写交付结果" if "deliver" in allowed_actions else "等待处理",
        "waiting_external": "等待外部资源" if "resume" not in allowed_actions else "恢复受理",
        "pending_confirmation": "等待申请人确认", "completed": "已完成", "rejected": "已拒绝", "cancelled": "已取消",
    }.get(str(request.get("status") or ""), "查看申请状态")

def create_service_request(conn, user: dict[str, Any], *, catalog_item_id: str, version: int, title: str, details: Any) -> dict[str, Any]:
    _assert_resource(user, "service_request", "create", _tenant(user))
    if not title.strip():
        raise HTTPException(status_code=422, detail="申请标题不能为空")
    cat = conn.execute(_catalog_select("WHERE item.id = ? AND item.tenant_id = ? AND item.active = TRUE AND version.version = item.current_version"), (catalog_item_id, _tenant(user))).fetchone()
    if not cat or int(cat["version"]) != int(version):
        raise HTTPException(status_code=409, detail="服务目录版本已变化，请刷新后重新提交")
    for gid in (cat["assignment_group_id"], cat["approval_group_id"]):
        if gid and not _group(conn, str(gid), str(cat["tenant_id"])):
            raise HTTPException(status_code=409, detail="服务目录引用了其他租户或已失效的责任组")
    crow = dict(cat)
    rschema = _json_value(crow.get("request_schema_json"), {"fields": []})
    vdetails = _validate_details(rschema, details)
    req_id, (rid, rname), tid = str(uuid.uuid4()), _actor(user), tenant_id_for_write(requested=crow["tenant_id"], user=user)
    gid, agid = (str(crow.get("assignment_group_id") or "") or None), (str(crow.get("approval_group_id") or "") or None)
    st, rnum, now = ("pending_approval" if crow["requires_approval"] else "accepted"), f"SR-{_now():%Y%m%d}-{req_id.replace('-', '').upper()[:8]}", _iso(_now())
    snap = {
        "catalog_item_id": catalog_item_id, "key": crow["item_key"], "name": crow["name"], "version": int(crow["version"]),
        "request_schema": rschema, "requires_approval": bool(crow["requires_approval"]), "assignment_group_id": gid,
        "assignment_group_name": crow.get("assignment_group_name"), "approval_group_id": agid, "approval_group_name": crow.get("approval_group_name"),
        "fulfillment_instructions": crow.get("fulfillment_instructions") or "", "acceptance_criteria": crow.get("acceptance_criteria") or "",
        "sla_policy_version_id": crow.get("sla_policy_version_id"),
    }
    conn.execute("INSERT INTO service_requests (id, request_number, catalog_item_id, catalog_version_id, tenant_id, title, priority, status, requester_id, requester_username, assignment_group_id, approval_group_id, details_json, catalog_snapshot_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'P3', ?, ?, ?, ?, ?, ?::jsonb, ?::jsonb, ?, ?)",
                 (req_id, rnum, catalog_item_id, crow["version_id"], tid, title.strip(), st, rid, rname, gid, agid, json.dumps(vdetails, ensure_ascii=False), json.dumps(snap, ensure_ascii=False), now, now))
    _append_request_event(conn, req_id, "submitted", user, summary="服务申请已提交", details={"catalog_version": int(version)})
    _append_request_event(conn, req_id, "approval_requested" if st == "pending_approval" else "accepted", user, summary="已提交审批" if st == "pending_approval" else "申请已受理")
    initialize_sla_clocks(conn, source_type="service_request", source_id=req_id, tenant_id=tid, priority="P3", actor=user, pinned_policy_id=snap.get("sla_policy_version_id"))
    _enqueue_group_notification(conn, source_type="service_request", source_id=req_id, tenant_id=tid, group_id=(agid if st == "pending_approval" else gid), event_key=f"service_request:{req_id}:{st}", title="服务申请待审批" if st == "pending_approval" else "新服务申请待受理", message=title.strip())
    return _request_row(conn, req_id)

def _enqueue_group_notification(conn, *, source_type: str, source_id: str, tenant_id: str, group_id: str | None, event_key: str, title: str, message: str, also_user_ids: list[str] | None = None) -> int:
    if not group_id and not also_user_ids:
        return 0
    recs = set(also_user_ids or []) | set(_group_members(conn, group_id))
    inc_id, sr_id = (source_id, None) if source_type == "incident" else (None, source_id)
    now = _iso(_now())
    payload_str = json.dumps({"title": title[:200], "message": message[:2000], "ticket_type": source_type, "ticket_id": source_id, "path": f"/tickets?{'ticket_id' if source_type == 'incident' else 'request_id'}={source_id}"}, ensure_ascii=False)
    for uid in sorted(recs):
        conn.execute("INSERT INTO ticket_notification_outbox (id, event_key, source_type, incident_ticket_id, service_request_id, tenant_id, recipient_user_id, payload_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?::jsonb, ?, ?) ON CONFLICT (event_key, recipient_user_id) DO NOTHING",
                     (str(uuid.uuid4()), event_key, source_type, inc_id, sr_id, tenant_id, uid, payload_str, now, now))
    return len(recs)

def enqueue_incident_ticket_notification(conn, ticket_id: str, *, event_key: str, title: str, message: str, recipients: list[str] | None = None, include_group: bool = True) -> int:
    t = conn.execute("SELECT tenant_id, assigned_group_id FROM incident_tickets WHERE id = ?", (ticket_id,)).fetchone()
    if not t:
        return 0
    return _enqueue_group_notification(conn, source_type="incident", source_id=ticket_id, tenant_id=str(t["tenant_id"] or DEFAULT_TENANT_ID), group_id=str(t["assigned_group_id"] or "") if include_group else None, event_key=event_key, title=title, message=message, also_user_ids=recipients)

def _assert_request_access(conn, request: dict[str, Any], user: dict[str, Any], action: str) -> None:
    _assert_resource(user, "service_request", action, str(request["tenant_id"]))
    uid = _actor(user)[0]
    if not (_is_admin(user) or _can_browse_all_service_requests(user) or uid == str(request.get("requester_id") or "") or _is_group_member(conn, str(request.get("assignment_group_id") or ""), uid) or _is_group_member(conn, str(request.get("approval_group_id") or ""), uid)):
        raise HTTPException(status_code=404, detail="Service request not found")

def get_service_request_detail(conn, request_id: str, user: dict[str, Any]) -> dict[str, Any]:
    req = _request_row(conn, request_id)
    _assert_request_access(conn, req, user, "view")
    events, tid = [], str(req["tenant_id"])
    for r in conn.execute("SELECT * FROM service_request_events WHERE request_id = ? ORDER BY created_at, id", (request_id,)).fetchall():
        it = dict(r)
        it["evidence"], it["details"] = _json_value(it.pop("evidence_json", None), None), _json_value(it.pop("details_json", {}), {})
        if it.get("event_type") == "change_order_linked":
            lid = str((it["details"] or {}).get("change_order_id") or "")
            if not (lid and _visible_change_order_summary(conn, lid, user, expected_tenant_id=tid)):
                it["summary"], it["details"] = "关联了变更单", {"linked": True}
        events.append(it)
    req["allowed_actions"] = _allowed_request_actions(conn, req, user)
    req["next_step"] = _service_request_next_step(req, req["allowed_actions"])
    linked = [s for lnk in conn.execute("SELECT change_order_id FROM service_request_change_order_links WHERE service_request_id = ? ORDER BY created_at, id", (request_id,)).fetchall() if (s := _visible_change_order_summary(conn, str(lnk["change_order_id"]), user, expected_tenant_id=tid))]
    return {"request": req, "events": events, "sla": _sla_detail(conn, source_type="service_request", source_id=request_id), "linked_change_orders": linked}

def _visible_change_order_summary(conn, change_order_id: str, user: dict[str, Any], *, expected_tenant_id: str) -> dict[str, Any] | None:
    from api.change_orders.core import _require_change_order_access
    from services.change_order_service import get_change_order
    order = get_change_order(conn, change_order_id)
    if not order or str(order.get("tenant_id") or DEFAULT_TENANT_ID) != expected_tenant_id:
        return None
    try:
        _require_change_order_access(order, user, "view")
        enforce_resource_scope(user, "change_order", "view", tenant_id=expected_tenant_id)
        for tgt in (order.get("target_devices") if isinstance(order.get("target_devices"), list) else []):
            tid = str((tgt.get("id") or tgt.get("device_id")) if isinstance(tgt, dict) else tgt or "").strip()
            if not tid:
                return None
            dev = conn.execute("SELECT COALESCE(NULLIF(tenant_id, ''), ?) AS tenant_id, COALESCE(NULLIF(site_id, ''), NULLIF(site, ''), '') AS site_id, COALESCE(NULLIF(device_group_id, ''), '') AS device_group_id FROM devices WHERE id = ?", (DEFAULT_TENANT_ID, tid)).fetchone()
            if not dev:
                return None
            for res_name in ("change_order", "asset"):
                enforce_resource_scope(user, res_name, "view", tenant_id=str(dev["tenant_id"] or "") or None, site_id=str(dev["site_id"] or "") or None, device_group_id=str(dev["device_group_id"] or "") or None)
    except HTTPException:
        return None
    return {k: order.get(k) for k in ("id", "order_number", "title", "status", "priority", "created_at")}

def link_change_order_to_service_request(conn, request_id: str, user: dict[str, Any], *, change_order_number: str) -> dict[str, Any]:
    req = _request_row(conn, request_id, lock=True)
    _assert_resource(user, "service_request", "link_change_order", str(req["tenant_id"]))
    uid, uname = _actor(user)
    if not (_is_admin(user) or uid in {str(req.get("requester_id") or ""), str(req.get("assignee_id") or "")} or _is_group_member(conn, str(req.get("assignment_group_id") or ""), uid) or _is_group_member(conn, str(req.get("approval_group_id") or ""), uid)):
        raise HTTPException(status_code=404, detail="Service request not found")
    if req["status"] in {"completed", "rejected", "cancelled"}:
        raise HTTPException(status_code=409, detail="已结束的服务申请不能关联变更单")
    orow = conn.execute("SELECT id, tenant_id FROM change_orders WHERE order_number = ?", (change_order_number.strip(),)).fetchone()
    if not orow or str(orow["tenant_id"] or DEFAULT_TENANT_ID) != str(req["tenant_id"]):
        raise HTTPException(status_code=404, detail="Change order not found")
    oid = str(orow["id"])
    summary = _visible_change_order_summary(conn, oid, user, expected_tenant_id=str(req["tenant_id"]))
    if not summary:
        raise HTTPException(status_code=404, detail="Change order not found")
    if conn.execute("SELECT id FROM service_request_change_order_links WHERE service_request_id = ? AND change_order_id = ?", (request_id, oid)).fetchone():
        return {"created": False, "linked_change_order": summary}
    conn.execute("INSERT INTO service_request_change_order_links (id, service_request_id, change_order_id, linked_by_id, linked_by_username, created_at) VALUES (?, ?, ?, ?, ?, ?)", (str(uuid.uuid4()), request_id, oid, uid, uname, _iso(_now())))
    _append_request_event(conn, request_id, "change_order_linked", user, summary=f"关联变更单 {summary['order_number']}", details={"change_order_id": oid, "change_order_number": summary["order_number"]})
    return {"created": True, "linked_change_order": summary}

def perform_service_request_action(conn, request_id: str, user: dict[str, Any], *, action: str, assignment_group_id: str | None = None, assignee_id: str | None = None, reason: str = "", summary: str = "", evidence: Any = None, change_order_number: str | None = None) -> dict[str, Any]:
    req = _request_row(conn, request_id, lock=True)
    if str(req.get("business_kind") or "legacy") != "legacy":
        raise HTTPException(status_code=409, detail={"code": "BUSINESS_WORKFLOW_REQUEST", "message": "This request follows a business workflow; use the business request actions"})
    if action not in _allowed_request_actions(conn, req, user):
        raise HTTPException(status_code=403, detail="当前账号不能执行此操作")
    if action == "link_change_order":
        if not change_order_number or not change_order_number.strip():
            raise HTTPException(status_code=422, detail="请填写变更单编号")
        link_change_order_to_service_request(conn, request_id, user, change_order_number=change_order_number)
        return _request_row(conn, request_id)
    prev, (aid, uname), now, ref = str(req["status"]), _actor(user), _iso(_now()), str(uuid.uuid4())
    upd: dict[str, Any] = {"updated_at": now}
    ev_sum = summary.strip() or _ACTION_SUMMARIES.get(action, "更新服务申请")
    def _notify(gid, suffix, title, msg, users=None):
        _enqueue_group_notification(conn, source_type="service_request", source_id=request_id, tenant_id=req["tenant_id"], group_id=gid, event_key=f"service_request:{request_id}:{suffix}:{ref}", title=title, message=msg, also_user_ids=users)
    if action == "approve":
        upd["status"] = "accepted"
        _notify(req.get("assignment_group_id"), "accepted", "服务申请已审批", req["title"], [req["requester_id"]])
    elif action == "reject":
        if not reason.strip():
            raise HTTPException(status_code=422, detail="请填写拒绝原因")
        upd["status"], ev_sum = "rejected", reason.strip()
        _notify(None, "rejected", "服务申请未通过", ev_sum, [req["requester_id"]])
        _stop_active_sla_clocks(conn, source_type="service_request", source_id=request_id, event_type="rejected", actor=user)
    elif action == "assign":
        if not assignment_group_id:
            raise HTTPException(status_code=422, detail="请选择受理责任组")
        grp = _group(conn, assignment_group_id, str(req["tenant_id"]))
        if not grp:
            raise HTTPException(status_code=422, detail="责任组不存在或不属于当前租户")
        if assignee_id:
            mem = conn.execute("SELECT user_id, username FROM ticket_assignment_group_members gm JOIN users u ON u.id = gm.user_id WHERE gm.group_id = ? AND gm.user_id = ? AND COALESCE(u.status, 'active') = 'active'", (assignment_group_id, assignee_id)).fetchone()
            if not mem:
                raise HTTPException(status_code=422, detail="受理人必须是当前责任组的有效成员")
            upd.update(assignee_id=assignee_id, assignee_username=str(mem["username"] or ""))
        else:
            upd.update(assignee_id=None, assignee_username="")
        upd["assignment_group_id"], ev_sum = assignment_group_id, (reason.strip() or f"指派至 {grp['name']}")
        _notify(assignment_group_id, "assigned", "有服务申请指派给责任组", req["title"], [assignee_id] if assignee_id else [])
    elif action == "claim":
        upd.update(assignee_id=aid, assignee_username=uname)
    elif action in {"acknowledge", "start"}:
        if action == "start":
            upd["status"] = "in_progress"
        _stop_sla_clock(conn, source_type="service_request", source_id=request_id, kind="response", event_type="response_acknowledged", actor=user)
    elif action in {"wait_external", "resume"}:
        upd["status"] = "waiting_external" if action == "wait_external" else "in_progress"
        _pause_resume_sla_clocks(conn, source_type="service_request", source_id=request_id, pause=(action == "wait_external"), actor=user)
    elif action == "deliver":
        if not summary.strip():
            raise HTTPException(status_code=422, detail="请填写交付结果")
        upd.update(status="pending_confirmation", delivery_summary=summary.strip(), delivery_evidence_json=json.dumps(evidence, ensure_ascii=False))
        _pause_resume_sla_clocks(conn, source_type="service_request", source_id=request_id, pause=True, actor=user)
        _notify(None, "pending_confirmation", "服务申请待确认", summary.strip(), [req["requester_id"]])
    elif action == "confirm_complete":
        upd.update(status="completed", completed_at=now)
        _stop_sla_clock(conn, source_type="service_request", source_id=request_id, kind="fulfillment", event_type="fulfillment_confirmed", actor=user)
    elif action == "return":
        if not reason.strip():
            raise HTTPException(status_code=422, detail="请填写退回原因")
        upd["status"], ev_sum = "in_progress", reason.strip()
        _pause_resume_sla_clocks(conn, source_type="service_request", source_id=request_id, pause=False, actor=user)
        _notify(req.get("assignment_group_id"), "returned", "服务申请被退回", ev_sum)
    elif action == "cancel":
        upd["status"], ev_sum = "cancelled", (reason.strip() or "服务申请已取消")
        _stop_active_sla_clocks(conn, source_type="service_request", source_id=request_id, event_type="cancelled", actor=user)
    conn.execute(f"UPDATE service_requests SET {', '.join(f'{c} = ?' for c in upd)} WHERE id = ?", tuple([*upd.values(), request_id]))
    _append_request_event(conn, request_id, action, user, summary=ev_sum, evidence=evidence, details={"from_status": prev, "to_status": upd.get("status", prev), "reason": reason.strip()})
    _notify(None, f"event:{action}", f"服务申请 {req['request_number']} 状态更新", ev_sum, [req["requester_id"]] if aid != req["requester_id"] else [])
    return _request_row(conn, request_id)

def get_incident_sla_detail(conn, ticket_id: str) -> dict[str, Any]:
    return _sla_detail(conn, source_type="incident", source_id=ticket_id)

def apply_incident_sla_event(conn, ticket_id: str, event_type: str, actor: dict[str, Any] | None = None) -> None:
    if event_type in {"start", "acknowledge"}:
        _stop_sla_clock(conn, source_type="incident", source_id=ticket_id, kind="response", event_type="response_acknowledged", actor=actor)
    elif event_type == "request_confirmation":
        _stop_sla_clock(conn, source_type="incident", source_id=ticket_id, kind="restore", event_type="recovery_submitted", actor=actor)
    elif event_type in {"confirm_close", "cancel", "merge"}:
        _stop_active_sla_clocks(conn, source_type="incident", source_id=ticket_id, event_type=event_type, actor=actor)
    t = conn.execute("SELECT ticket_number, title, created_by_id, assigned_group_id, assignee_id, assignee_username FROM incident_tickets WHERE id = ?", (ticket_id,)).fetchone()
    if not t:
        return
    if event_type == "assign":
        recs, title, msg, inc_g = ([str(t["assignee_id"])] if t["assignee_id"] else []), "故障工单已更新责任分配", f"{t['ticket_number']} {t['title']}", True
    elif event_type == "request_confirmation":
        recs, title, msg, inc_g = ([str(t["created_by_id"])] if t["created_by_id"] else []), "故障工单待确认恢复", f"{t['ticket_number']} {t['title']}", False
    elif event_type in {"confirm_close", "cancel"}:
        recs, title, msg, inc_g = ([str(t["created_by_id"])] if t["created_by_id"] else []), "故障工单状态更新", f"{t['ticket_number']} {event_type}", (event_type == "cancel")
    else:
        return
    enqueue_incident_ticket_notification(conn, ticket_id, event_key=f"incident_ticket:{ticket_id}:{event_type}:{uuid.uuid4()}", title=title, message=msg, recipients=recs, include_group=inc_g)

def evaluate_due_sla_clocks(conn, *, limit: int = 100) -> int:
    now, now_s = _now(), _iso(_now())
    rows = conn.execute(
        "SELECT clock.*, policy.warning_before_minutes FROM ticket_sla_clocks clock JOIN ticket_sla_policy_versions policy ON policy.id = clock.policy_version_id "
        "WHERE clock.status = 'running' AND (clock.deadline_at <= ? OR (policy.warning_before_minutes IS NOT NULL AND clock.warning_sent_at IS NULL AND clock.deadline_at <= ?::timestamptz + (policy.warning_before_minutes * INTERVAL '1 minute'))) "
        "ORDER BY clock.deadline_at, clock.id LIMIT ? FOR UPDATE OF clock SKIP LOCKED", (now_s, now_s, max(1, min(500, int(limit)))),
    ).fetchall()
    for r in rows:
        dl = _parse_dt(r["deadline_at"])
        breached = dl <= now
        if breached:
            conn.execute("UPDATE ticket_sla_clocks SET status = 'breached', updated_at = ? WHERE id = ? AND status = 'running'", (now_s, r["id"]))
            ev_t, suf, sum_t, msg = "breached", "breached", "工单 SLA 已超时", f"{r['kind']} 时限已超出。"
        else:
            conn.execute("UPDATE ticket_sla_clocks SET warning_sent_at = ?, updated_at = ? WHERE id = ? AND status = 'running' AND warning_sent_at IS NULL", (now_s, now_s, r["id"]))
            ev_t, suf, sum_t, msg = "warning_approaching", "warning", "工单 SLA 即将超时", f"{r['kind']} 时限将在 {int(r['warning_before_minutes'])} 分钟内到期。"
        _append_sla_event(conn, str(r["id"]), ev_t, None, {"deadline_at": _iso(dl), "warning_before_minutes": r["warning_before_minutes"]})
        st = str(r["source_type"])
        sid = str(r["incident_ticket_id"] if st == "incident" else r["service_request_id"])
        src = conn.execute("SELECT tenant_id, assigned_group_id AS gid, created_by_id AS rid, title FROM incident_tickets WHERE id = ?" if st == "incident" else "SELECT tenant_id, assignment_group_id AS gid, requester_id AS rid, title FROM service_requests WHERE id = ?", (sid,)).fetchone()
        if src:
            _enqueue_group_notification(conn, source_type=st, source_id=sid, tenant_id=str(src["tenant_id"]), group_id=src["gid"], event_key=f"sla:{r['id']}:{suf}", title=(f"工单 SLA 超时：{src['title']}" if breached else sum_t), message=msg, also_user_ids=[src["rid"]] if src["rid"] else [])
    return len(rows)

def _serialize_outbox(row: Any) -> dict[str, Any]:
    it = dict(row)
    it["payload"] = _json_value(it.pop("payload_json", {}), {})
    return it

def claim_ticket_notifications(conn, *, limit: int = 50, worker_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "WITH candidates AS (SELECT id FROM ticket_notification_outbox WHERE status IN ('pending','failed','sending') AND available_at <= clock_timestamp() AND (lease_until IS NULL OR lease_until <= clock_timestamp()) ORDER BY available_at, created_at, id LIMIT ? FOR UPDATE SKIP LOCKED) "
        "UPDATE ticket_notification_outbox outbox SET status = 'sending', lease_owner = ?, lease_until = clock_timestamp() + (? * INTERVAL '1 second'), attempts = attempts + 1, updated_at = clock_timestamp() FROM candidates WHERE outbox.id = candidates.id RETURNING outbox.*",
        (max(1, min(100, int(limit))), worker_id, 60),
    ).fetchall()
    deliveries, now = [_serialize_outbox(r) for r in rows], _iso(_now())
    for d in deliveries:
        conn.execute("INSERT INTO ticket_notification_attempts(id, outbox_id, attempt_no, phase, worker_id, created_at) VALUES (?, ?, ?, 'started', ?, ?) ON CONFLICT(outbox_id, attempt_no, phase) DO NOTHING", (str(uuid.uuid4()), d["id"], int(d["attempts"]), worker_id, now))
    return deliveries

def finish_ticket_notification(conn, *, delivery_id: str, worker_id: str, success: bool, error_code: str = "", suppressed: bool = False) -> None:
    row = conn.execute("SELECT attempts FROM ticket_notification_outbox WHERE id = ? AND status = 'sending' AND lease_owner = ? FOR UPDATE", (delivery_id, worker_id)).fetchone()
    if not row:
        return
    att = max(1, int(row["attempts"] or 1))
    phase = "suppressed" if suppressed and success else "sent" if success else "failed"
    conn.execute("INSERT INTO ticket_notification_attempts(id, outbox_id, attempt_no, phase, worker_id, error_code, created_at) VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(outbox_id, attempt_no, phase) DO NOTHING", (str(uuid.uuid4()), delivery_id, att, phase, worker_id, str(error_code or "")[:160], _iso(_now())))
    if success:
        conn.execute("UPDATE ticket_notification_outbox SET status = ?, sent_at = clock_timestamp(), lease_owner = '', lease_until = NULL, last_error = '', updated_at = clock_timestamp() WHERE id = ?", ("suppressed" if suppressed else "sent", delivery_id))
    else:
        conn.execute("UPDATE ticket_notification_outbox SET status = 'failed', available_at = clock_timestamp() + (? * INTERVAL '1 second'), lease_owner = '', lease_until = NULL, last_error = ?, updated_at = clock_timestamp() WHERE id = ?", (min(3600, 2 ** min(att, 10) * 5), str(error_code or "delivery_failed")[:160], delivery_id))

def ticket_notification_delivery_payload(row: dict[str, Any]) -> dict[str, Any]:
    p = row.get("payload") if isinstance(row.get("payload"), dict) else {}
    return {"title": str(p.get("title") or "工单通知"), "message": str(p.get("message") or "工单状态有更新"), "object_name": str(p.get("ticket_id") or ""), "status": "active", "severity": "info", "notification_user_ids": [str(row["recipient_user_id"])], "tenant_id": str(row["tenant_id"])}

def relay_ticket_notifications_once(*, limit: int = 50) -> dict[str, int]:
    wid, db = str(uuid.uuid4()), __import__("database")
    conn = db.get_db_connection()
    try:
        evaluated = evaluate_due_sla_clocks(conn, limit=limit)
        conn.commit()
        rows = claim_ticket_notifications(conn, limit=limit, worker_id=wid)
        conn.commit()
    except Exception:
        conn.rollback(); raise
    finally:
        conn.close()
    counts = {"evaluated": evaluated, "claimed": len(rows), "sent": 0, "failed": 0, "suppressed": 0}
    from services import notification_service
    for r in rows:
        c = db.get_db_connection()
        try:
            if not notification_service.automatic_notifications_enabled():
                finish_ticket_notification(c, delivery_id=r["id"], worker_id=wid, success=True, suppressed=True); counts["suppressed"] += 1
            else:
                res = notification_service.dispatch_to_user_ids(ticket_notification_delivery_payload(r), [str(r["recipient_user_id"])], str(r["tenant_id"]), raise_on_error=True)
                fails = [x for x in res if not x.get("success", False)]
                if not res or fails:
                    finish_ticket_notification(c, delivery_id=r["id"], worker_id=wid, success=False, error_code=str(fails[0].get("error") or "delivery_failed") if fails else "delivery_unavailable"); counts["failed"] += 1
                else:
                    finish_ticket_notification(c, delivery_id=r["id"], worker_id=wid, success=True); counts["sent"] += 1
            c.commit()
        except Exception as exc:
            c.rollback()
            rc = db.get_db_connection()
            try:
                finish_ticket_notification(rc, delivery_id=r["id"], worker_id=wid, success=False, error_code=type(exc).__name__); rc.commit()
            except Exception:
                rc.rollback()
            finally:
                rc.close()
            counts["failed"] += 1
        finally:
            c.close()
    return counts

__all__ = [
    "apply_incident_sla_event", "claim_ticket_notifications", "create_catalog_item", "create_or_version_sla_policy",
    "create_or_version_work_calendar", "create_service_request", "evaluate_due_sla_clocks", "finish_ticket_notification",
    "get_incident_sla_detail", "get_service_catalog_item", "get_service_request_detail", "initialize_sla_clocks",
    "enqueue_incident_ticket_notification", "list_service_catalog", "list_sla_policies", "list_unified_tickets",
    "list_work_calendars", "link_change_order_to_service_request", "perform_service_request_action",
    "publish_catalog_version", "relay_ticket_notifications_once", "ticket_notification_delivery_payload",
]
