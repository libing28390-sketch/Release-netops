# Nexora (NetOps) Agent Harness Guide

Compact repository map, verification commands, and non-negotiable guardrails for coding agents. Keep this file under 100 lines; put deep domain rules in `.agents/skills/`.

## 1. Repository Map
- `src/` — React 19 + Vite + TypeScript frontend (`api/`, `components/`, `domain/`, `hooks/`, `pages/`, `store/`, `utils/`). Unit tests live alongside code as `src/**/*.test.{ts,tsx}`.
- `backend/` — Python backend (`api/`, `ai/`, `collectors/`, `core/`, `database/`, `domain/`, `drivers/`, `models/`, `repository/`, `schemas/`, `services/`, `tasks/`).
- `backend/tests/` — Pytest suites organized by domain (`ai/`, `alerts/`, `change_orders/`, `database/`, `ipam/`, `monitoring/`, `rackvision/`, `release/`, `security/`, `snmp/`, `topology/`, etc.).
- `scripts/` — Dev runners, build scripts, verification harness (`verify.mjs`), and offline eval/check scripts.
- `docker/`, `docker-compose.yml`, `deploy-ubuntu.sh` — Container and deployment definitions.

## 2. Verification Commands (Zero-Token Local Loop)
Always run the narrowest relevant check first via the unified harness:
- `npm run verify` — Default changed-only mode: inspects `git status`/`git diff`, runs `tsc --noEmit` + matched Vitest files for `src/` changes, and `py_compile` + matched Pytest targets for `backend/` changes.
- `npm run verify -- --frontend` — Frontend typecheck (`tsc --noEmit`) + Vitest run.
- `npm run verify -- --backend` — Backend syntax check + targeted Pytest (or pass explicit test paths: `npm run verify -- --backend backend/tests/ai/test_foo.py`).
- `npm run verify -- --dry-run` — Preview exactly which checks will run without executing them.

Direct commands:
- Frontend typecheck: `npm run lint` (`tsc --noEmit`)
- Single frontend test: `npx vitest run --config vitest.config.ts <path>`
- Single backend test: `.venv/Scripts/python.exe -m pytest <path>` (Linux: `.venv/bin/python -m pytest <path>`)

> **Important**: The full `backend/tests/` suite contains 5,800+ tests and takes ~4–5 hours sequentially. Never run unscoped `pytest backend/tests` during routine iteration; target the affected test file(s) or domain subdirectory first.

## 3. Domain Skills (Load On Demand)
- **AI Copilot / RAG / MCP / AI Security**: Read `.agents/skills/netops-ai-copilot/SKILL.md` before modifying `backend/ai/` or `src/pages/ai/`.

## 4. Non-Negotiable Guardrails
1. **Database safety**: PostgreSQL is the production database. Never run destructive migrations or test DB initialization against dev/prod databases; use isolated `nexora_pytest_*` test databases and leave zero leaked test DBs.
2. **AI egress & permissions**: Never bypass `AI_PROVIDER_ALLOWLIST`, endpoint allowlists, or server-side authorization scopes (`copilot_scope.py`). Never make live billable LLM calls or connect to live network devices during automated tests.
3. **Windows / Linux parity**: Default backend port is `15310` on Windows and `5310` on Linux (override via `BACKEND_PORT`). Use `npm run dev` (`scripts/dev-backend.mjs`) rather than raw `uvicorn --reload` on Windows.
4. **Minimal diff & clean repo**: Keep edits scoped to the task. Do not commit `.tmp/`, generated artifacts, or unrelated formatting churn.
5. **Fail closed on errors**: When a data source, DB query, or device collector fails, surface the failure explicitly—never fabricate healthy/compliant/empty conclusions from caught exceptions.
