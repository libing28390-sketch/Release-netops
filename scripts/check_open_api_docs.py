#!/usr/bin/env python3
"""Zero-dependency drift checker for Nexora Open Platform API v1 documentation.

Verifies that ``docs/open-api/`` stays strictly synchronized with the single source
of truth in ``backend/open_api/`` and ``backend/services/open_api_*.py``:
  1. Route parity (all FastAPI routes documented; no stale/orphan documented routes)
  2. TCE API 3.0 6-section template compliance per endpoint
  3. Scope parity against ``VALID_SCOPES``
  4. Data-type and field parity against Pydantic ``BaseModel`` definitions
  5. Error code parity against explicit ``OpenAPIError`` / helper calls
"""
from __future__ import annotations

import ast
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOCS_DIR = ROOT / "docs" / "open-api"
ENDPOINTS_DIR = DOCS_DIR / "endpoints"

ROUTE_SPECS: list[tuple[pathlib.Path, str]] = [
    (ROOT / "backend" / "open_api" / "routes_read.py", "/api/v1"),
    (ROOT / "backend" / "open_api" / "routes_write.py", "/api/v1"),
    (ROOT / "backend" / "open_api" / "routes_batch.py", "/api/v1"),
    (ROOT / "backend" / "api" / "open_api_admin.py", "/api/open-api"),
]
MODEL_FILES = [
    ROOT / "backend" / "open_api" / "schemas.py",
    ROOT / "backend" / "open_api" / "routes_batch.py",
    ROOT / "backend" / "api" / "open_api_admin.py",
]
ERROR_SOURCE_FILES = [
    ROOT / "backend" / "open_api" / "app.py",
    ROOT / "backend" / "open_api" / "auth.py",
    ROOT / "backend" / "open_api" / "routes_read.py",
    ROOT / "backend" / "open_api" / "routes_write.py",
    ROOT / "backend" / "open_api" / "routes_batch.py",
    ROOT / "backend" / "services" / "open_api_asset_write_service.py",
    ROOT / "backend" / "services" / "open_api_batch_service.py",
]
AUTH_FILE = ROOT / "backend" / "open_api" / "auth.py"

REQUIRED_SECTIONS = (
    "### 1. 接口描述",
    "### 2. 请求说明",
    "### 3. 输入参数",
    "### 4. 输出参数",
    "### 5. 调用示例",
    "### 6. 业务错误码",
)
HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete"})
ENDPOINT_HEADING_RE = re.compile(
    r"^##\s+.*?[（(]`(GET|POST|PUT|PATCH|DELETE)\s+(/(?:api/v1|api/open-api)/[^`]+)`[）)]\s*$"
)
FORBIDDEN_TYPE_TOKENS = frozenset({"str", "int", "bool", "dict", "list", "float", "None", "Any"})
TYPE_CELL_RE = re.compile(r"`([^`]+)`")
PYTHON_BLOCK_RE = re.compile(r"```python\s*\r?\n(.*?)```", re.S)


def _extract_code_routes() -> set[tuple[str, str]]:
    routes: set[tuple[str, str]] = set()
    for path, mount_prefix in ROUTE_SPECS:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute):
                        if (
                            isinstance(dec.func.value, ast.Name)
                            and dec.func.value.id == "router"
                            and dec.func.attr in HTTP_METHODS
                            and dec.args
                            and isinstance(dec.args[0], ast.Constant)
                            and isinstance(dec.args[0].value, str)
                        ):
                            raw_path = dec.args[0].value
                            full_path = f"{mount_prefix}{raw_path if raw_path.startswith('/') else '/' + raw_path}"
                            routes.add((dec.func.attr.upper(), full_path))
    return routes


def _extract_doc_routes_and_check_template() -> tuple[set[tuple[str, str]], list[str]]:
    doc_routes: set[tuple[str, str]] = set()
    errors: list[str] = []

    if not ENDPOINTS_DIR.is_dir():
        return doc_routes, [f"Missing endpoints directory: {ENDPOINTS_DIR}"]

    for md_file in sorted(ENDPOINTS_DIR.glob("*.md")):
        lines = md_file.read_text(encoding="utf-8").splitlines()
        headings: list[tuple[int, str, str]] = []
        for idx, line in enumerate(lines):
            match = ENDPOINT_HEADING_RE.match(line.strip())
            if match:
                method, route_path = match.group(1), match.group(2)
                key = (method, route_path)
                if key in doc_routes:
                    errors.append(f"Duplicate endpoint heading `{method} {route_path}` in {md_file.relative_to(ROOT)}")
                doc_routes.add(key)
                headings.append((idx, method, route_path))

        for pos, (start_idx, method, route_path) in enumerate(headings):
            end_idx = headings[pos + 1][0] if pos + 1 < len(headings) else len(lines)
            block = "\n".join(lines[start_idx:end_idx])
            for sec in REQUIRED_SECTIONS:
                if sec not in block:
                    errors.append(
                        f"Missing section `{sec}` for `{method} {route_path}` in {md_file.relative_to(ROOT)}"
                    )
            sec5_match = re.search(r"### 5\. 调用示例\s*\n(.*?)(?=\n### 6\. 业务错误码|\Z)", block, re.S)
            if sec5_match:
                py_blocks = PYTHON_BLOCK_RE.findall(sec5_match.group(1))
                if not py_blocks:
                    errors.append(
                        f"Missing ```python SDK example in `### 5. 调用示例` for `{method} {route_path}` in {md_file.relative_to(ROOT)}"
                    )
        # Validate syntax of every ```python block in endpoint docs
        full_text = "\n".join(lines)
        for idx, match in enumerate(PYTHON_BLOCK_RE.finditer(full_text), 1):
            code = match.group(1)
            lineno = full_text.count("\n", 0, match.start()) + 1
            try:
                ast.parse(code, filename=f"{md_file.relative_to(ROOT)}:python#{idx}")
            except SyntaxError as exc:
                errors.append(
                    f"Invalid Python syntax in {md_file.relative_to(ROOT)}:{lineno} (block #{idx}): {exc.msg}"
                )
    return doc_routes, errors


def _extract_valid_scopes() -> set[str]:
    tree = ast.parse(AUTH_FILE.read_text(encoding="utf-8"), filename=str(AUTH_FILE))
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "VALID_SCOPES":
            if isinstance(node.value, ast.Call) and node.value.args:
                arg = node.value.args[0]
                if isinstance(arg, (ast.Set, ast.List, ast.Tuple)):
                    return {
                        elt.value
                        for elt in arg.elts
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
                    }
    raise RuntimeError("Could not extract VALID_SCOPES from backend/open_api/auth.py")


def _extract_pydantic_models() -> dict[str, list[str]]:
    models: dict[str, list[str]] = {}
    for path in MODEL_FILES:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in tree.body:
            if not isinstance(node, ast.ClassDef):
                continue
            base_names = {
                base.id if isinstance(base, ast.Name) else (base.value.id if isinstance(base, ast.Subscript) and isinstance(base.value, ast.Name) else "")
                for base in node.bases
            }
            if not (base_names & {"BaseModel", "AssetSummary", "AssetWritePayloadBase", "BatchUpsertRequest"}):
                continue
            fields: list[str] = []
            for stmt in node.body:
                if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                    if stmt.target.id != "model_config":
                        fields.append(stmt.target.id)
            models[node.name] = fields
    return models


def _extract_error_codes() -> set[str]:
    codes: set[str] = set()
    code_re = re.compile(r"^[A-Z][A-Z0-9_]{2,}$")

    for path in ERROR_SOURCE_FILES:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func.id if isinstance(node.func, ast.Name) else (
                    node.func.attr if isinstance(node.func, ast.Attribute) else ""
                )
                if fn in ("OpenAPIError", "_err", "_api_error") and len(node.args) >= 2:
                    arg = node.args[1]
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and code_re.match(arg.value):
                        codes.add(arg.value)
                elif fn in ("_invalid", "_conflict", "_failed") and len(node.args) >= 2:
                    arg = node.args[1]
                    if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and code_re.match(arg.value):
                        codes.add(arg.value)
                elif fn == "_error_response":
                    for kw in node.keywords:
                        if (
                            kw.arg == "code"
                            and isinstance(kw.value, ast.Constant)
                            and isinstance(kw.value.value, str)
                            and code_re.match(kw.value.value)
                        ):
                            codes.add(kw.value.value)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == "code_map" and isinstance(node.value, ast.Dict):
                        for val in node.value.values:
                            if isinstance(val, ast.Constant) and isinstance(val.value, str) and code_re.match(val.value):
                                codes.add(val.value)
    return codes


def _check_type_hygiene() -> list[str]:
    """Ensure parameter and data-type tables use standard OpenAPI/JSON types rather than Python names."""
    errors: list[str] = []
    targets = [DOCS_DIR / "data-types.md", *sorted(ENDPOINTS_DIR.glob("*.md"))]
    for md_file in targets:
        if not md_file.is_file():
            continue
        type_col_idx: int | None = None
        for lineno, raw_line in enumerate(md_file.read_text(encoding="utf-8").splitlines(), 1):
            line = raw_line.strip()
            if not line.startswith("|"):
                type_col_idx = None
                continue
            # Split unescaped pipe cells (preserve escaped `\|` inside `string \| null`)
            cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip("|"))]
            if type_col_idx is None:
                if "类型" in cells:
                    type_col_idx = cells.index("类型")
                continue
            if all(set(c) <= {"-", ":", " "} for c in cells):
                continue
            if type_col_idx < len(cells):
                type_cell = cells[type_col_idx]
                for token in TYPE_CELL_RE.findall(type_cell):
                    cleaned = token.replace("\\|", "|")
                    for part in re.split(r"[|\[\]\s,<>]+", cleaned):
                        if part in FORBIDDEN_TYPE_TOKENS:
                            errors.append(
                                f"Non-standard type token `{part}` in {md_file.relative_to(ROOT)}:{lineno} ({type_cell})"
                            )
    return errors


def main() -> int:
    errors: list[str] = []

    required_files = [
        DOCS_DIR / "SPEC.md",
        DOCS_DIR / "README.md",
        DOCS_DIR / "CHANGELOG.md",
        DOCS_DIR / "authentication.md",
        DOCS_DIR / "error-codes.md",
        DOCS_DIR / "data-types.md",
        DOCS_DIR / "endpoints" / "client-management.md",
        DOCS_DIR / "guides" / "third-party-sync.md",
    ]
    for req in required_files:
        if not req.is_file():
            errors.append(f"Missing required doc file: {req.relative_to(ROOT)}")

    # 1. Routes & 6-section template
    code_routes = _extract_code_routes()
    doc_routes, template_errors = _extract_doc_routes_and_check_template()
    errors.extend(template_errors)

    missing_routes = sorted(code_routes - doc_routes)
    orphan_routes = sorted(doc_routes - code_routes)
    for method, route in missing_routes:
        errors.append(f"Undocumented route in code: {method} {route}")
    for method, route in orphan_routes:
        errors.append(f"Orphan documented route not found in code: {method} {route}")

    # 2. Scopes
    auth_doc = (DOCS_DIR / "authentication.md").read_text(encoding="utf-8") if (DOCS_DIR / "authentication.md").is_file() else ""
    valid_scopes = _extract_valid_scopes()
    for scope in sorted(valid_scopes):
        if f"`{scope}`" not in auth_doc:
            errors.append(f"Scope `{scope}` missing from docs/open-api/authentication.md")

    # 3. Data types & fields
    dt_doc = (DOCS_DIR / "data-types.md").read_text(encoding="utf-8") if (DOCS_DIR / "data-types.md").is_file() else ""
    models = _extract_pydantic_models()
    for model_name, fields in sorted(models.items()):
        heading_pattern = re.compile(rf"^###\s+`{re.escape(model_name)}(?:<[^>]+>)?`\s*$", re.M)
        m = heading_pattern.search(dt_doc)
        if not m:
            errors.append(f"Data type `{model_name}` heading missing from docs/open-api/data-types.md")
            continue
        # Slice until next '### ' or '## ' heading
        rest = dt_doc[m.end():]
        next_hdr = re.search(r"^#{2,3}\s+", rest, re.M)
        section_text = rest[: next_hdr.start()] if next_hdr else rest
        for field_name in fields:
            if f"`{field_name}`" not in section_text:
                errors.append(f"Field `{model_name}.{field_name}` missing from docs/open-api/data-types.md")

    # 4. Error codes
    err_doc = (DOCS_DIR / "error-codes.md").read_text(encoding="utf-8") if (DOCS_DIR / "error-codes.md").is_file() else ""
    error_codes = _extract_error_codes()
    for code in sorted(error_codes):
        if f"`{code}`" not in err_doc:
            errors.append(f"Error code `{code}` missing from docs/open-api/error-codes.md")

    # 5. Standard type naming hygiene
    errors.extend(_check_type_hygiene())

    if errors:
        print("Open API documentation drift check FAILED:")
        for item in errors:
            print(f"  - {item}")
        return 1

    print(
        f"Open API documentation drift check PASSED: "
        f"{len(code_routes)} routes, {len(valid_scopes)} scopes, "
        f"{len(models)} data types, {len(error_codes)} error codes verified."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
