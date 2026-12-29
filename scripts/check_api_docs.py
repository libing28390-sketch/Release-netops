#!/usr/bin/env python3
"""Zero-dependency drift checker for Nexora internal platform API documentation.

Parses ``backend/core/app_bootstrap.py`` with Python AST to discover all mounted
routers (excluding ``open_api_admin_router`` and ``open_api_app``, which are
verified by ``scripts/check_open_api_docs.py``), recursively resolves package
routers, and verifies ``docs/api/`` against the code as the single source of truth:
  1. 100% route parity (no missing routes, no orphan routes, no duplicates)
  2. TCE API 3.0 6-section template compliance per endpoint
  3. Python SDK call example presence (at least one ```python block in ``### 5. 调用示例``) and ``ast.parse()`` syntax validity
  4. Standard JSON/OpenAPI type hygiene in parameter/data-type tables
  5. Relative Markdown link integrity across ``docs/api/``

Usage:
  python scripts/check_api_docs.py                  # Full platform verification
  python scripts/check_api_docs.py --domain system  # Single-domain verification
  python scripts/check_api_docs.py --list-routes    # Print extracted routes by domain
"""
from __future__ import annotations

import argparse
import ast
import pathlib
import re
import sys
from collections import defaultdict

ROOT = pathlib.Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "backend"
BOOTSTRAP_FILE = BACKEND_DIR / "core" / "app_bootstrap.py"
DOCS_DIR = ROOT / "docs" / "api"
DOMAINS_DIR = DOCS_DIR / "domains"

EXCLUDED_ROUTERS = frozenset({"open_api_admin_router"})

# Canonical domain ownership mapping for every mounted router in app_bootstrap.py.
# Any new router added to app_bootstrap.py is still discovered by AST and will
# fail full-repo verification until mapped and documented.
DOMAIN_ROUTERS: dict[str, tuple[str, ...]] = {
    "system": (
        "health_router",
        "grafana_metrics_router",
        "users_router",
        "setup_router",
        "system_router",
        "storage_router",
        "storage_usages_router",
        "storage_providers_router",
        "notifications_router",
        "tags_router",
        "audit_router",
        "access_router",
        "access_scopes_router",
    ),
    "assets-dcim": (
        "assets_router",
        "racks_router",
        "locations_router",
        "spatial_router",
        "fiber_router",
        "odf_router",
        "dcim_router",
        "cmdb_router",
        "business_services_router",
        "credentials_router",
        "platform_registry_router",
        "device_registry_router",
    ),
    "network-ipam": (
        "devices_router",
        "device_health_router",
        "interfaces_router",
        "ip_locator_router",
        "ipam_router",
        "topology_router",
        "topology_icons_router",
        "discovery_router",
        "graph_router",
        "capacity_router",
        "windows_management_router",
        "librenms_native_router",
    ),
    "monitoring-alerts": (
        "monitoring_router",
        "monitoring_v1_router",
        "telemetry_router",
        "monitoring_storage_router",
        "alerts_router",
        "reports_router",
        "collection_plans_router",
    ),
    "automation-config": (
        "jobs_router",
        "scheduled_jobs_router",
        "automation_router",
        "playbooks_router",
        "templates_router",
        "config_templates_router",
        "configs_router",
        "config_backup_policies_router",
        "config_drift_router",
        "config_search_router",
        "config_diff_analysis_router",
        "compliance_router",
        "inspections_router",
        "textfsm_templates_router",
    ),
    "ops-ai": (
        "pam_router",
        "pam_ws_router",
        "pam_web_router",
        "remote_desktop_router",
        "remote_desktop_ws_router",
        "change_orders_router",
        "incident_tickets_router",
        "knowledge_sources_router",
        "knowledge_contract_router",
        "knowledge_evaluation_router",
        "knowledge_uat_router",
        "knowledge_traces_router",
        "knowledge_documents_router",
        "knowledge_catalog_router",
        "knowledge_collections_router",
        "knowledge_ingestion_router",
        "ai_router",
        "ai_v1_chat_router",
    ),
}

ROUTER_TO_DOMAIN: dict[str, str] = {
    router_name: domain
    for domain, routers in DOMAIN_ROUTERS.items()
    for router_name in routers
}

REQUIRED_TOP_LEVEL_FILES = (
    DOCS_DIR / "README.md",
    DOCS_DIR / "authentication.md",
    DOCS_DIR / "error-codes.md",
)

REQUIRED_SECTIONS = (
    "### 1. 接口描述",
    "### 2. 请求说明",
    "### 3. 输入参数",
    "### 4. 输出参数",
    "### 5. 调用示例",
    "### 6. 业务错误码",
)

HTTP_DECORATOR_METHODS = frozenset({"get", "post", "put", "patch", "delete", "head", "options"})
ENDPOINT_HEADING_RE = re.compile(
    r"^##\s+.*?[（(]`(GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS|WS)\s+(/[^`]+)`[）)]\s*$"
)
FORBIDDEN_TYPE_TOKENS = frozenset({"str", "int", "bool", "dict", "list", "float", "None", "Any"})
TYPE_CELL_RE = re.compile(r"`([^`]+)`")
INLINE_CODE_RE = re.compile(r"`[^`]*`")
MD_LINK_RE = re.compile(r"(?<!!)\[[^\]]*\]\(([^)]+)\)")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")


def _read_text(path: pathlib.Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def _join_route_path(*parts: str) -> str:
    """Join FastAPI prefixes and route path into a canonical normalized path."""
    cleaned: list[str] = []
    for part in parts:
        if not part:
            continue
        p = part.strip()
        if not p or p == "/":
            continue
        cleaned.append(p.strip("/"))
    if not cleaned:
        return "/"
    return "/" + "/".join(cleaned)


def _str_constant(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _kwarg_str(call: ast.Call, name: str) -> str:
    for kw in call.keywords:
        if kw.arg == name:
            val = _str_constant(kw.value)
            if val is not None:
                return val
    return ""


def _extract_methods_kwarg(call: ast.Call, default: list[str]) -> list[str]:
    for kw in call.keywords:
        if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple, ast.Set)):
            methods = [
                elt.value.upper()
                for elt in kw.value.elts
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
            ]
            if methods:
                return methods
    return default


def _resolve_module_file(module_name: str, current_file: pathlib.Path, level: int) -> pathlib.Path | None:
    """Resolve an absolute or relative Python module under ``backend/`` to its file."""
    if level > 0:
        base_dir = current_file.parent
        # For __init__.py, level=1 is the package directory itself; for regular module, also parent.
        for _ in range(level - 1):
            base_dir = base_dir.parent
        target = base_dir.joinpath(*module_name.split(".")) if module_name else base_dir
    else:
        target = BACKEND_DIR.joinpath(*module_name.split("."))

    py_file = target.with_suffix(".py")
    if py_file.is_file():
        return py_file
    init_file = target / "__init__.py"
    if init_file.is_file():
        return init_file
    return None


def _parse_imports(tree: ast.Module, file_path: pathlib.Path) -> dict[str, tuple[pathlib.Path, str]]:
    """Map local imported symbol name -> (resolved_file_path, original_attr_name)."""
    imports: dict[str, tuple[pathlib.Path, str]] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            for alias in node.names:
                local_name = alias.asname or alias.name
                if alias.name == "*":
                    continue
                resolved = _resolve_module_file(mod, file_path, node.level)
                if resolved is not None:
                    imports[local_name] = (resolved, alias.name)
                else:
                    # Handle `from pkg import submod as alias`
                    sub_mod = f"{mod}.{alias.name}" if mod else alias.name
                    sub_resolved = _resolve_module_file(sub_mod, file_path, node.level)
                    if sub_resolved is not None:
                        imports[local_name] = (sub_resolved, "__module__")
    return imports


def _is_api_router_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    fn = node.func
    if isinstance(fn, ast.Name) and fn.id == "APIRouter":
        return True
    if isinstance(fn, ast.Attribute) and fn.attr == "APIRouter":
        return True
    return False


def _extract_router_prefixes(tree: ast.Module) -> dict[str, str]:
    """Find every ``APIRouter(...)`` variable assignment in a module and its ``prefix``."""
    prefixes: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            if _is_api_router_call(node.value):
                prefix = _kwarg_str(node.value, "prefix")
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        prefixes[target.id] = prefix
            elif (
                len(node.targets) == 1
                and isinstance(node.targets[0], (ast.Tuple, ast.List))
                and isinstance(node.value, (ast.Tuple, ast.List))
                and len(node.targets[0].elts) == len(node.value.elts)
            ):
                for tgt, val in zip(node.targets[0].elts, node.value.elts):
                    if isinstance(tgt, ast.Name) and _is_api_router_call(val):
                        prefixes[tgt.id] = _kwarg_str(val, "prefix")
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
            if _is_api_router_call(node.value):
                prefixes[node.target.id] = _kwarg_str(node.value, "prefix")
    return prefixes


def _extract_routes_from_router(
    file_path: pathlib.Path,
    router_var: str,
    outer_prefix: str,
    visited: set[tuple[pathlib.Path, str, str]],
) -> set[tuple[str, str]]:
    """Recursively extract all ``(METHOD, full_path)`` pairs from a router symbol."""
    state = (file_path.resolve(), router_var, outer_prefix)
    if state in visited:
        return set()
    visited.add(state)

    tree = ast.parse(_read_text(file_path), filename=str(file_path))
    imports = _parse_imports(tree, file_path)
    router_prefixes = _extract_router_prefixes(tree)

    # If the router symbol is re-exported from another module (e.g. playbooks/__init__.py)
    if router_var not in router_prefixes and router_var in imports:
        target_file, target_attr = imports[router_var]
        if target_attr != "__module__":
            return _extract_routes_from_router(target_file, target_attr, outer_prefix, visited)

    own_prefix = router_prefixes.get(router_var, "")
    base_prefix = _join_route_path(outer_prefix, own_prefix) if (outer_prefix or own_prefix) else ""
    routes: set[tuple[str, str]] = set()

    # 1. Decorated route functions
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for dec in node.decorator_list:
                if not (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)):
                    continue
                if not (isinstance(dec.func.value, ast.Name) and dec.func.value.id == router_var):
                    continue
                attr = dec.func.attr
                if not dec.args:
                    continue
                raw_path = _str_constant(dec.args[0])
                if raw_path is None:
                    continue
                full_path = _join_route_path(base_prefix, raw_path)
                if attr in HTTP_DECORATOR_METHODS:
                    routes.add((attr.upper(), full_path))
                elif attr == "websocket":
                    routes.add(("WS", full_path))
                elif attr == "api_route":
                    for method in _extract_methods_kwarg(dec, default=["GET"]):
                        routes.add((method, full_path))

    # 2. Top-level imperative calls: include_router, add_api_route, add_api_websocket_route
    for stmt in tree.body:
        if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)):
            continue
        call = stmt.value
        if not (isinstance(call.func, ast.Attribute) and isinstance(call.func.value, ast.Name)):
            continue
        if call.func.value.id != router_var:
            continue
        method_name = call.func.attr
        if method_name == "include_router" and call.args:
            sub_prefix = _kwarg_str(call, "prefix")
            combined_prefix = _join_route_path(base_prefix, sub_prefix) if (base_prefix or sub_prefix) else ""
            sub_arg = call.args[0]
            if isinstance(sub_arg, ast.Name):
                sub_name = sub_arg.id
                if sub_name in router_prefixes:
                    routes |= _extract_routes_from_router(file_path, sub_name, combined_prefix, visited)
                elif sub_name in imports:
                    sub_file, sub_attr = imports[sub_name]
                    if sub_attr != "__module__":
                        routes |= _extract_routes_from_router(sub_file, sub_attr, combined_prefix, visited)
            elif isinstance(sub_arg, ast.Attribute) and isinstance(sub_arg.value, ast.Name):
                mod_alias = sub_arg.value.id
                if mod_alias in imports:
                    sub_file, _ = imports[mod_alias]
                    routes |= _extract_routes_from_router(sub_file, sub_arg.attr, combined_prefix, visited)
        elif method_name == "add_api_route" and call.args:
            raw_path = _str_constant(call.args[0])
            if raw_path is not None:
                full_path = _join_route_path(base_prefix, raw_path)
                for method in _extract_methods_kwarg(call, default=["GET"]):
                    routes.add((method, full_path))
        elif method_name == "add_api_websocket_route" and call.args:
            raw_path = _str_constant(call.args[0])
            if raw_path is not None:
                routes.add(("WS", _join_route_path(base_prefix, raw_path)))

    return routes


def discover_mounted_routes() -> tuple[dict[str, set[tuple[str, str]]], dict[str, set[tuple[str, str]]], list[str]]:
    """Parse ``app_bootstrap.py`` and return ``(routes_by_router, routes_by_domain, unmapped_routers)``."""
    tree = ast.parse(_read_text(BOOTSTRAP_FILE), filename=str(BOOTSTRAP_FILE))
    imports = _parse_imports(tree, BOOTSTRAP_FILE)

    routes_by_router: dict[str, set[tuple[str, str]]] = {}
    routes_by_domain: dict[str, set[tuple[str, str]]] = defaultdict(set)
    unmapped_routers: list[str] = []

    for stmt in tree.body:
        if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call)):
            continue
        call = stmt.value
        if not (
            isinstance(call.func, ast.Attribute)
            and isinstance(call.func.value, ast.Name)
            and call.func.value.id == "app"
            and call.func.attr == "include_router"
            and call.args
            and isinstance(call.args[0], ast.Name)
        ):
            continue

        router_name = call.args[0].id
        if router_name in EXCLUDED_ROUTERS:
            continue
        if router_name not in imports:
            raise RuntimeError(f"Could not resolve import for mounted router `{router_name}` in app_bootstrap.py")

        mount_prefix = _kwarg_str(call, "prefix")
        target_file, target_attr = imports[router_name]
        routes = _extract_routes_from_router(target_file, target_attr, mount_prefix, visited=set())
        routes_by_router[router_name] = routes

        domain = ROUTER_TO_DOMAIN.get(router_name)
        if domain is None:
            unmapped_routers.append(router_name)
        else:
            routes_by_domain[domain] |= routes

    return routes_by_router, dict(routes_by_domain), unmapped_routers


def _iter_non_code_lines(lines: list[str]):
    """Yield ``(1-based lineno, line)`` skipping fenced code blocks."""
    in_fence = False
    fence_char = ""
    fence_len = 0
    for idx, line in enumerate(lines, 1):
        m = FENCE_RE.match(line)
        if m:
            marker = m.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                continue
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
                fence_char = ""
                fence_len = 0
                continue
        if not in_fence:
            yield idx, line


def _extract_python_code_blocks(lines: list[str]) -> list[tuple[int, str]]:
    """Extract ``(1-based start_lineno, code)`` for every fenced ``python`` block."""
    blocks: list[tuple[int, str]] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    is_python = False
    start_lineno = 0
    buf: list[str] = []
    for idx, line in enumerate(lines, 1):
        m = FENCE_RE.match(line)
        if m:
            marker = m.group(1)
            info = line[m.end():].strip().lower()
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                is_python = info in ("python", "py") or info.startswith(("python ", "py "))
                start_lineno = idx + 1
                buf = []
                continue
            elif marker[0] == fence_char and len(marker) >= fence_len and not info:
                if is_python:
                    blocks.append((start_lineno, "\n".join(buf)))
                in_fence = False
                fence_char = ""
                fence_len = 0
                is_python = False
                buf = []
                continue
        if in_fence and is_python:
            buf.append(line)
    return blocks


def _check_domain_docs(md_files: list[pathlib.Path]) -> tuple[set[tuple[str, str]], list[str]]:
    """Extract documented endpoints, enforce 6-section template, Python SDK examples, and check duplicates."""
    doc_routes: set[tuple[str, str]] = set()
    errors: list[str] = []

    for md_file in md_files:
        lines = _read_text(md_file).splitlines()
        rel_path = md_file.relative_to(ROOT)
        headings: list[tuple[int, str, str]] = []
        for lineno, line in _iter_non_code_lines(lines):
            match = ENDPOINT_HEADING_RE.match(line.strip())
            if match:
                method, route_path = match.group(1), match.group(2)
                key = (method, route_path)
                if key in doc_routes:
                    errors.append(
                        f"Duplicate endpoint heading `{method} {route_path}` in {rel_path}:{lineno}"
                    )
                doc_routes.add(key)
                headings.append((lineno - 1, method, route_path))

        for pos, (start_idx, method, route_path) in enumerate(headings):
            end_idx = headings[pos + 1][0] if pos + 1 < len(headings) else len(lines)
            section_lines = lines[start_idx:end_idx]
            block_lines = [line for _, line in _iter_non_code_lines(section_lines)]
            block_text = "\n".join(block_lines)
            for sec in REQUIRED_SECTIONS:
                if sec not in block_text:
                    errors.append(
                        f"Missing section `{sec}` for `{method} {route_path}` in {rel_path}"
                    )

            # Locate `### 5. 调用示例` .. `### 6. 业务错误码` and require >= 1 ```python block
            sec5_idx: int | None = None
            sec6_idx: int = len(section_lines)
            for offset, raw_line in enumerate(section_lines):
                stripped = raw_line.strip()
                if stripped == "### 5. 调用示例" and sec5_idx is None:
                    sec5_idx = offset
                elif sec5_idx is not None and stripped == "### 6. 业务错误码":
                    sec6_idx = offset
                    break
            if sec5_idx is not None:
                py_blocks = _extract_python_code_blocks(section_lines[sec5_idx:sec6_idx])
                if not py_blocks:
                    errors.append(
                        f"Missing ```python SDK example in `### 5. 调用示例` for `{method} {route_path}` in {rel_path}"
                    )
                else:
                    for block_offset, code in py_blocks:
                        abs_line = start_idx + sec5_idx + block_offset
                        try:
                            ast.parse(code, filename=f"{rel_path}:{abs_line}")
                        except SyntaxError as exc:
                            errors.append(
                                f"Invalid Python syntax in `{method} {route_path}` example at {rel_path}:{abs_line + (exc.lineno or 1) - 1}: {exc.msg}"
                            )

        # Also validate any Python code blocks outside endpoint section 5
        for start_line, code in _extract_python_code_blocks(lines):
            try:
                ast.parse(code, filename=f"{rel_path}:{start_line}")
            except SyntaxError as exc:
                errors.append(
                    f"Invalid Python syntax in {rel_path}:{start_line + (exc.lineno or 1) - 1}: {exc.msg}"
                )
    return doc_routes, errors


def _check_type_hygiene(md_files: list[pathlib.Path]) -> list[str]:
    """Ensure parameter/data-type tables use standard OpenAPI/JSON types only."""
    errors: list[str] = []
    for md_file in md_files:
        if not md_file.is_file():
            continue
        lines = _read_text(md_file).splitlines()
        type_col_idx: int | None = None
        for lineno, raw_line in _iter_non_code_lines(lines):
            line = raw_line.strip()
            if not line.startswith("|"):
                type_col_idx = None
                continue
            cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip("|"))]
            if type_col_idx is None:
                if "类型" in cells:
                    type_col_idx = cells.index("类型")
                continue
            if all(set(c) <= {"-", ":", " "} for c in cells):
                continue
            if type_col_idx < len(cells):
                type_cell = cells[type_col_idx]
                tokens = TYPE_CELL_RE.findall(type_cell)
                if not tokens:
                    # Also guard against unquoted bare Python types like `str` or `int`
                    cleaned_bare = re.sub(r"\[[^\]]*\]\([^)]*\)", "", type_cell)
                    tokens = [cleaned_bare]
                for token in tokens:
                    cleaned = token.replace("\\|", "|")
                    for part in re.split(r"[|\[\]\s,<>()]+", cleaned):
                        if part in FORBIDDEN_TYPE_TOKENS:
                            errors.append(
                                f"Non-standard type token `{part}` in {md_file.relative_to(ROOT)}:{lineno} ({type_cell})"
                            )
    return errors


def _check_relative_links(md_files: list[pathlib.Path]) -> list[str]:
    """Verify all relative Markdown links resolve to existing files or directories."""
    errors: list[str] = []
    for md_file in md_files:
        if not md_file.is_file():
            continue
        lines = _read_text(md_file).splitlines()
        for lineno, line in _iter_non_code_lines(lines):
            cleaned_line = INLINE_CODE_RE.sub("", line)
            for match in MD_LINK_RE.finditer(cleaned_line):
                raw_target = match.group(1).strip()
                if not raw_target or raw_target.startswith("#"):
                    continue
                if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", raw_target):
                    continue
                # Strip optional link title and fragment/query
                target_path_str = raw_target.split()[0].split("#", 1)[0].split("?", 1)[0]
                if not target_path_str:
                    continue
                resolved = (md_file.parent / target_path_str).resolve()
                if not resolved.exists():
                    errors.append(
                        f"Broken relative link `{raw_target}` in {md_file.relative_to(ROOT)}:{lineno}"
                    )
    return errors


def _collect_md_files(domain: str | None) -> tuple[list[pathlib.Path], list[pathlib.Path]]:
    """Return ``(domain_md_files, all_checked_md_files)``."""
    if domain:
        target_dir = DOMAINS_DIR / domain
        domain_mds = sorted(target_dir.rglob("*.md")) if target_dir.is_dir() else []
        return domain_mds, domain_mds
    domain_mds = sorted(DOMAINS_DIR.rglob("*.md")) if DOMAINS_DIR.is_dir() else []
    all_mds = sorted(DOCS_DIR.rglob("*.md")) if DOCS_DIR.is_dir() else []
    return domain_mds, all_mds


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Nexora internal API documentation against backend code.")
    parser.add_argument(
        "--domain",
        choices=sorted(DOMAIN_ROUTERS.keys()),
        help="Check only a single domain subfolder under docs/api/domains/<domain>/",
    )
    parser.add_argument(
        "--list-routes",
        action="store_true",
        help="List all mounted routes discovered from app_bootstrap.py (optionally filtered by --domain)",
    )
    args = parser.parse_args()

    routes_by_router, routes_by_domain, unmapped_routers = discover_mounted_routes()

    if args.list_routes:
        domains_to_show = [args.domain] if args.domain else list(DOMAIN_ROUTERS.keys())
        total = 0
        for dom in domains_to_show:
            dom_routes = sorted(routes_by_domain.get(dom, set()), key=lambda x: (x[1], x[0]))
            total += len(dom_routes)
            print(f"=== {dom} ({len(dom_routes)} routes) ===")
            for router_name in DOMAIN_ROUTERS[dom]:
                r_routes = sorted(routes_by_router.get(router_name, set()), key=lambda x: (x[1], x[0]))
                print(f"  [{router_name}] ({len(r_routes)})")
                for method, path in r_routes:
                    print(f"    {method:<7} {path}")
        if unmapped_routers and not args.domain:
            print(f"=== UNMAPPED ROUTERS: {unmapped_routers} ===")
        print(f"Total routes listed: {total}")
        return 0

    errors: list[str] = []

    if args.domain:
        expected_routes = routes_by_domain.get(args.domain, set())
        target_dir = DOMAINS_DIR / args.domain
        if not target_dir.is_dir():
            errors.append(f"Missing domain docs directory: {target_dir.relative_to(ROOT)}")
        domain_mds, all_mds = _collect_md_files(args.domain)
    else:
        for req in REQUIRED_TOP_LEVEL_FILES:
            if not req.is_file():
                errors.append(f"Missing required doc file: {req.relative_to(ROOT)}")
        if unmapped_routers:
            errors.append(f"Unmapped routers in app_bootstrap.py (add to DOMAIN_ROUTERS): {', '.join(unmapped_routers)}")
        expected_routes = set().union(*routes_by_router.values()) if routes_by_router else set()
        domain_mds, all_mds = _collect_md_files(None)

    doc_routes, template_errors = _check_domain_docs(domain_mds)
    errors.extend(template_errors)

    missing_routes = sorted(expected_routes - doc_routes, key=lambda x: (x[1], x[0]))
    orphan_routes = sorted(doc_routes - expected_routes, key=lambda x: (x[1], x[0]))
    for method, route in missing_routes:
        errors.append(f"Undocumented route in code: {method} {route}")
    for method, route in orphan_routes:
        errors.append(f"Orphan documented route not found in code: {method} {route}")

    # Also validate ```python syntax inside top-level docs (README/auth/error-codes)
    if not args.domain:
        for req in REQUIRED_TOP_LEVEL_FILES:
            if req.is_file():
                rel_path = req.relative_to(ROOT)
                for start_line, code in _extract_python_code_blocks(_read_text(req).splitlines()):
                    try:
                        ast.parse(code, filename=f"{rel_path}:{start_line}")
                    except SyntaxError as exc:
                        errors.append(
                            f"Invalid Python syntax in {rel_path}:{start_line + (exc.lineno or 1) - 1}: {exc.msg}"
                        )

    errors.extend(_check_type_hygiene(all_mds))
    errors.extend(_check_relative_links(all_mds))

    scope_label = f"domain `{args.domain}`" if args.domain else "all domains"
    if errors:
        print(f"Platform API documentation check FAILED ({scope_label}): {len(errors)} issue(s)")
        for item in errors:
            print(f"  - {item}")
        return 1

    print(
        f"Platform API documentation check PASSED ({scope_label}): "
        f"{len(expected_routes)} routes across {len(all_mds)} markdown file(s) verified."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
