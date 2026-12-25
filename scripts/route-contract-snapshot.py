#!/usr/bin/env python3
"""Extract deterministic backend FastAPI + frontend route contract snapshots.

Captures:
- Backend HTTP routes (method, path, handler_module, handler_name)
- Backend WebSocket routes (path, handler_module, handler_name)
- Frontend navigation routes (from src/components/AppSidebar/navConfig.ts)
- Frontend routeContext branches (from src/utils/routeContext.ts)
- Frontend DCIM sections & legacy redirect rules (from src/domain/dcimRoutes.ts)
- Frontend lazy-loaded page components (from src/components/AppMainContent.tsx & src/App.tsx)

Usage:
  python scripts/route-contract-snapshot.py [--output <path>] [--compare <baseline.json>]
"""
from __future__ import annotations
import argparse
import json
import os
import re
from unittest.mock import patch
import sys
from pathlib import Path
from typing import Any
REPO_ROOT = Path(__file__).resolve().parents[1]

def extract_backend_routes(repo_root: Path) -> dict[str, Any]:
    # Import routes only. Never inherit an application connection or start lifespan.
    os.environ.update(DATABASE_URL="postgresql://127.0.0.1:1/nexora_pytest_contract_offline",
                      REDIS_URL="redis://127.0.0.1:1/0", RUN_SCHEDULER="0",
                      CREDENTIAL_ENCRYPTION_KEY="contract-snapshot-placeholder", ENVIRONMENT="test")
    backend_dir = str(repo_root / "backend")
    if backend_dir not in sys.path:
        sys.path.insert(0, backend_dir)
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    from fastapi.routing import APIRoute, APIWebSocketRoute
    from starlette.routing import Route as StarletteRoute, WebSocketRoute
    with patch("psycopg2.connect", side_effect=RuntimeError("No database in route snapshot")) as connect:
        import main as backend_main
        if connect.called:
            raise RuntimeError("Backend import attempted a database connection")
    app = backend_main.app
    http_routes: list[dict[str, Any]] = []
    ws_routes: list[dict[str, Any]] = []
    def _record_http(path: str, methods: set[str] | list[str] | None, endpoint: Any, name: str | None) -> None:
        if not path or endpoint is None:
            return
        norm_methods = sorted(m for m in (methods or set()) if m not in {"HEAD", "OPTIONS"})
        handler = f"{getattr(endpoint, '__module__', '')}.{getattr(endpoint, '__qualname__', getattr(endpoint, '__name__', repr(endpoint)))}"
        for method in norm_methods:
            http_routes.append( {  "method": method,  "path": path,  "handler": handler,  "name": name or getattr(endpoint, "__name__", ""), })
    def _record_ws(path: str, endpoint: Any, name: str | None) -> None:
        if not path or endpoint is None:
            return
        handler = f"{getattr(endpoint, '__module__', '')}.{getattr(endpoint, '__qualname__', getattr(endpoint, '__name__', repr(endpoint)))}"
        ws_routes.append( {  "path": path,  "handler": handler,  "name": name or getattr(endpoint, "__name__", ""), })
    for route in app.routes:
        if hasattr(route, "effective_route_contexts"):
            for ctx in route.effective_route_contexts():
                orig = getattr(ctx, "original_route", None)
                starlette_route = getattr(ctx, "starlette_route", None)
                if isinstance(orig, APIRoute):
                    _record_http(
                        getattr(ctx, "path", orig.path),
                        getattr(ctx, "methods", orig.methods),
                        getattr(ctx, "endpoint", None) or orig.endpoint,
                        getattr(ctx, "name", None) or orig.name,
                    )
                elif isinstance(starlette_route, (APIWebSocketRoute, WebSocketRoute)):
                    _record_ws(starlette_route.path, starlette_route.endpoint, starlette_route.name)
                elif isinstance(starlette_route, StarletteRoute):
                    _record_http( starlette_route.path,  starlette_route.methods,  starlette_route.endpoint,  starlette_route.name,)
        elif isinstance(route, APIRoute):
            _record_http(route.path, route.methods, route.endpoint, route.name)
        elif isinstance(route, (APIWebSocketRoute, WebSocketRoute)):
            _record_ws(route.path, route.endpoint, route.name)
    http_routes.sort(key=lambda r: (r["path"], r["method"], r["handler"]))
    ws_routes.sort(key=lambda r: (r["path"], r["handler"]))
    if len(http_routes) < 100:
        raise RuntimeError( f"Unexpectedly few FastAPI HTTP routes extracted ({len(http_routes)}); check router traversal.")
    return { "http_count": len(http_routes),  "websocket_count": len(ws_routes),  "http_routes": http_routes,  "websocket_routes": ws_routes,}

def _extract_nav_routes(nav_config_path: Path) -> list[dict[str, str]]:
    text = nav_config_path.read_text(encoding="utf-8")
    # Match sidebar entries with id and path on same object block.
    item_re = re.compile( r"\{\s*id:\s*['\"]([^'\"]+)['\"][^}]*?path:\s*['\"]([^'\"]+)['\"]",  re.DOTALL,)
    seen: set[tuple[str, str]] = set()
    routes: list[dict[str, str]] = []
    for match in item_re.finditer(text):
        item_id, route_path = match.group(1).strip(), match.group(2).strip()
        if not route_path.startswith("/"):
            continue
        key = (route_path, item_id)
        if key not in seen:
            seen.add(key)
            routes.append({"id": item_id, "path": route_path})
    routes.sort(key=lambda r: (r["path"], r["id"]))
    return routes

def _extract_route_context_branches(route_context_path: Path) -> list[str]:
    text = route_context_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    current_first: str | None = None
    in_legacy_else = False
    paths: set[str] = set()
    first_re = re.compile(r"first\s*===\s*['\"]([^'\"]+)['\"]")
    second_re = re.compile(r"second\s*===\s*['\"]([^'\"]+)['\"]")
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("//") or not stripped:
            continue
        if re.match(r"^else\s*\{", stripped) and current_first is not None:
            in_legacy_else = True
            current_first = None
            continue
        first_matches = first_re.findall(stripped)
        if first_matches:
            if in_legacy_else:
                for token in first_matches:
                    paths.add(f"/{token}")
            else:
                current_first = first_matches[0]
                for token in first_matches:
                    paths.add(f"/{token}")
            continue
        second_matches = second_re.findall(stripped)
        if second_matches and current_first:
            for token in second_matches:
                paths.add(f"/{current_first}/{token}")
    return sorted(paths)

def _extract_dcim_routes(dcim_routes_path: Path) -> dict[str, Any]:
    text = dcim_routes_path.read_text(encoding="utf-8")
    sections_match = re.search(r"DCIM_SECTIONS\s*=\s*\[([^\]]+)\]", text)
    sections = ( re.findall(r"['\"]([^'\"]+)['\"]", sections_match.group(1))  if sections_match  else [])
    redirect_re = re.compile( r"\{\s*from:\s*['\"]([^'\"]+)['\"]\s*,\s*to:\s*['\"]([^'\"]+)['\"]\s*\}")
    redirects = sorted( [{"from": m.group(1), "to": m.group(2)} for m in redirect_re.finditer(text)],  key=lambda item: (item["from"], item["to"]),)
    return { "sections": sorted(sections),  "section_paths": sorted(f"/dcim/{s}" for s in sections),  "legacy_redirects": redirects,}

def _extract_lazy_pages(files: list[Path]) -> list[dict[str, str]]:
    lazy_re = re.compile( r"const\s+([A-Za-z0-9_]+)\s*=\s*lazy\(\s*\(\)\s*=>\s*import\(['\"]([^'\"]+)['\"]\)")
    pages: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for path in files:
        if not path.is_file():
            raise RuntimeError(f"Expected frontend file missing: {path}")
        text = path.read_text(encoding="utf-8")
        for match in lazy_re.finditer(text):
            comp, target = match.group(1), match.group(2)
            key = (comp, target)
            if key not in seen:
                seen.add(key)
                pages.append( {  "component": comp,  "import_path": target,  "source": path.relative_to(REPO_ROOT).as_posix(), })
    pages.sort(key=lambda item: (item["component"], item["import_path"]))
    return pages

def extract_frontend_routes(repo_root: Path) -> dict[str, Any]:
    nav_path = repo_root / "src" / "components" / "AppSidebar" / "navConfig.ts"
    route_ctx_path = repo_root / "src" / "utils" / "routeContext.ts"
    dcim_path = repo_root / "src" / "domain" / "dcimRoutes.ts"
    main_content_path = repo_root / "src" / "components" / "AppMainContent.tsx"
    app_tsx_path = repo_root / "src" / "App.tsx"
    for required in (nav_path, route_ctx_path, dcim_path, main_content_path, app_tsx_path):
        if not required.is_file():
            raise RuntimeError(f"Required frontend route source not found: {required}")
    nav_routes = _extract_nav_routes(nav_path)
    context_paths = _extract_route_context_branches(route_ctx_path)
    dcim = _extract_dcim_routes(dcim_path)
    lazy_pages = _extract_lazy_pages([main_content_path, app_tsx_path])
    all_paths = sorted( set(r["path"] for r in nav_routes)  | set(context_paths)  | set(dcim["section_paths"])  | set(r["from"] for r in dcim["legacy_redirects"]))
    if not nav_routes or not context_paths:
        raise RuntimeError("Failed to extract frontend navigation or routeContext paths")
    return {
        "nav_route_count": len(nav_routes),
        "context_branch_count": len(context_paths),
        "unique_path_count": len(all_paths),
        "lazy_page_count": len(lazy_pages),
        "nav_routes": nav_routes,
        "context_paths": context_paths,
        "dcim": dcim,
        "unique_paths": all_paths,
        "lazy_pages": lazy_pages,
    }

def compare_contracts(current: dict[str, Any], baseline: dict[str, Any]) -> dict[str, Any]:
    base_http = {(r["method"], r["path"]) for r in baseline["backend"]["http_routes"]}
    curr_http = {(r["method"], r["path"]) for r in current["backend"]["http_routes"]}
    base_ws = {r["path"] for r in baseline["backend"]["websocket_routes"]}
    curr_ws = {r["path"] for r in current["backend"]["websocket_routes"]}
    base_fe = set(baseline["frontend"]["unique_paths"])
    curr_fe = set(current["frontend"]["unique_paths"])
    base_pages = {p["component"] for p in baseline["frontend"]["lazy_pages"]}
    curr_pages = {p["component"] for p in current["frontend"]["lazy_pages"]}
    missing_http = sorted(f"{m} {p}" for m, p in (base_http - curr_http))
    added_http = sorted(f"{m} {p}" for m, p in (curr_http - base_http))
    missing_ws = sorted(base_ws - curr_ws)
    added_ws = sorted(curr_ws - base_ws)
    missing_fe = sorted(base_fe - curr_fe)
    added_fe = sorted(curr_fe - base_fe)
    missing_pages = sorted(base_pages - curr_pages)
    added_pages = sorted(curr_pages - base_pages)
    passed = not (missing_http or missing_ws or missing_fe or missing_pages)
    return {
        "passed": passed,
        "missing_backend_http": missing_http,
        "added_backend_http": added_http,
        "missing_backend_ws": missing_ws,
        "added_backend_ws": added_ws,
        "missing_frontend_paths": missing_fe,
        "added_frontend_paths": added_fe,
        "missing_frontend_pages": missing_pages,
        "added_frontend_pages": added_pages,
    }

def main() -> int:
    parser = argparse.ArgumentParser(description="Extract Nexora backend & frontend route contracts.")
    parser.add_argument("--output", type=Path, default=None, help="Write JSON snapshot to file.")
    parser.add_argument("--compare", type=Path, default=None, help="Compare against baseline contract JSON.")
    args = parser.parse_args()
    snapshot = { "schema_version": 1,  "backend": extract_backend_routes(REPO_ROOT),  "frontend": extract_frontend_routes(REPO_ROOT),}
    exit_code = 0
    if args.compare is not None:
        baseline = json.loads(args.compare.read_text(encoding="utf-8"))
        diff = compare_contracts(snapshot, baseline)
        snapshot["comparison"] = diff
        if not diff["passed"]:
            exit_code = 1
    serialized = json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n"
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(serialized, encoding="utf-8")
    else:
        sys.stdout.write(serialized)
    return exit_code
if __name__ == "__main__":
    raise SystemExit(main())
