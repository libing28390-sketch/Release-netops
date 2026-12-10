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

## 5. GitHub / Gitee 发布同步

- GitHub 发布远端 `release`（`libing28390-sketch/Release-netops`）是发布源。Gitee 发布远端 `gitee`（`leerbon/nexora`）同步 GitHub 已发布的 `main` 提交。
- 暂存并提交本次确认发布的文件。每次推送 `main` 前先让用户审阅，并取得对这一次推送的明确确认。
- 本地 `main` 已确认发布时执行 `git publish-both`。若 GitHub 已完成发布，或 GitHub 成功但 Gitee 同步失败，在解决报错后用 `git sync-gitee` 补同步。
- 发布后分别执行 `git ls-remote --exit-code release refs/heads/main` 和 `git ls-remote --exit-code gitee refs/heads/main`。两条命令都成功且完整提交 SHA 相同，才报告双仓同步成功。
- 这两个 Git 别名保存在发布机当前克隆的本地配置。已有 `release` 和 `gitee` 远端的新克隆可以用下面的命令恢复别名。

```powershell
git config --local alias.sync-gitee '!git fetch --no-tags release main && git push gitee FETCH_HEAD:refs/heads/main'
git config --local alias.publish-both '!git push release refs/heads/main:refs/heads/main && git sync-gitee'
```
