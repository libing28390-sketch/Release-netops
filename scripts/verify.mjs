#!/usr/bin/env node
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';

const ROOT = process.cwd();
const IS_WIN = process.platform === 'win32';

function printHelp() {
  console.log(`Nexora Verification Harness (zero-token local checks)

Usage:
  npm run verify                                # Changed-only checks (default)
  npm run verify -- --frontend                  # Run tsc --noEmit + frontend Vitest
  npm run verify -- --backend [test_paths...]   # Run py_compile + targeted Pytest
  npm run verify -- --all-backend               # Run full backend/tests (slow: ~4-5h)
  npm run verify -- --dry-run                   # Print planned commands without running
  npm run verify -- <path1> <path2>             # Run targeted frontend/backend tests

Env overrides:
  NEXORA_PYTHON   Explicit Python executable path
`);
}

function runCapture(cmd, args, opts = {}) {
  return spawnSync(cmd, args, {
    cwd: ROOT,
    encoding: 'utf8',
    shell: false,
    ...opts,
  });
}

function getMainRepoRoot() {
  const res = runCapture('git', ['rev-parse', '--git-common-dir']);
  if (res.status !== 0 || !res.stdout) return null;
  const commonDir = res.stdout.trim();
  const resolved = path.isAbsolute(commonDir) ? commonDir : path.resolve(ROOT, commonDir);
  if (path.basename(resolved) === '.git') {
    const candidate = path.dirname(resolved);
    if (path.resolve(candidate) !== path.resolve(ROOT)) {
      return candidate;
    }
  }
  return null;
}

const MAIN_REPO_ROOT = getMainRepoRoot();

function resolvePython() {
  const candidates = [];
  if (process.env.NEXORA_PYTHON) candidates.push(process.env.NEXORA_PYTHON);
  const relVenv = IS_WIN ? path.join('.venv', 'Scripts', 'python.exe') : path.join('.venv', 'bin', 'python');
  candidates.push(path.join(ROOT, relVenv));
  if (MAIN_REPO_ROOT) {
    candidates.push(path.join(MAIN_REPO_ROOT, relVenv));
  }

  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) return candidate;
  }

  for (const fallback of IS_WIN ? ['python', 'py'] : ['python3', 'python']) {
    const check = runCapture(fallback, ['--version']);
    if (check.status === 0) return fallback;
  }
  return null;
}

function resolveLocalNodeTool(binName, jsEntryRelPath) {
  const localModules = path.join(ROOT, 'node_modules');
  if (!fs.existsSync(localModules)) {
    return { missingLocalModules: true };
  }
  const jsEntry = path.join(localModules, ...jsEntryRelPath);
  if (fs.existsSync(jsEntry)) {
    return {
      cmd: process.execPath,
      prefixArgs: [jsEntry],
    };
  }
  const binFile = path.join(localModules, '.bin', IS_WIN ? `${binName}.cmd` : binName);
  if (fs.existsSync(binFile)) {
    return {
      cmd: binFile,
      prefixArgs: [],
    };
  }
  return null;
}

function getChangedFiles() {
  const files = new Set();
  const statusRes = runCapture('git', ['status', '--porcelain=v1', '-uall']);
  if (statusRes.status === 0 && statusRes.stdout) {
    for (const rawLine of statusRes.stdout.split(/\r?\n/)) {
      if (!rawLine || rawLine.length < 4) continue;
      let filePart = rawLine.slice(3).trim();
      if (filePart.includes(' -> ')) {
        filePart = filePart.split(' -> ').pop().trim();
      }
      filePart = filePart.replace(/^"|"$/g, '').replace(/\\/g, '/');
      if (filePart) files.add(filePart);
    }
  }
  return [...files].sort();
}

function findMatchingFrontendTests(changedFiles) {
  const matched = new Set();
  for (const file of changedFiles) {
    if (!file.startsWith('src/')) continue;
    if (/\.test\.(ts|tsx)$/.test(file) && fs.existsSync(path.join(ROOT, file))) {
      matched.add(file);
      continue;
    }
    if (/\.(ts|tsx)$/.test(file)) {
      const ext = path.extname(file);
      const stem = file.slice(0, -ext.length);
      for (const candidate of [`${stem}.test.ts`, `${stem}.test.tsx`]) {
        if (fs.existsSync(path.join(ROOT, candidate))) {
          matched.add(candidate);
        }
      }
    }
  }
  return [...matched].sort();
}

function walkPyTests(dir, results = []) {
  if (!fs.existsSync(dir)) return results;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === '__pycache__') continue;
      walkPyTests(full, results);
    } else if (entry.isFile() && /^test_.*\.py$/.test(entry.name)) {
      results.push(path.relative(ROOT, full).replace(/\\/g, '/'));
    }
  }
  return results;
}

function findMatchingBackendTests(changedFiles) {
  const matched = new Set();
  const unmatchedDomains = new Set();
  let allTestFiles = null;

  for (const file of changedFiles) {
    if (!file.startsWith('backend/') || !file.endsWith('.py')) continue;
    if (file.startsWith('backend/tests/')) {
      if (path.basename(file).startsWith('test_') && fs.existsSync(path.join(ROOT, file))) {
        matched.add(file);
      }
      continue;
    }

    const base = path.basename(file, '.py');
    if (base === '__init__') continue;
    const parts = file.split('/');
    const domain = parts.length > 2 ? parts[1] : null;

    if (!allTestFiles) {
      allTestFiles = walkPyTests(path.join(ROOT, 'backend', 'tests'));
    }

    const exactName = `test_${base}.py`;
    const hits = allTestFiles.filter((t) => path.basename(t) === exactName);
    if (hits.length > 0) {
      for (const hit of hits) matched.add(hit);
    } else if (domain && fs.existsSync(path.join(ROOT, 'backend', 'tests', domain))) {
      unmatchedDomains.add(`backend/tests/${domain}`);
    }
  }

  return {
    tests: [...matched].sort(),
    unmatchedDomains: [...unmatchedDomains].sort(),
  };
}

function parseArgs(argv) {
  const opts = {
    frontend: false,
    backend: false,
    allBackend: false,
    dryRun: false,
    help: false,
    targets: [],
  };

  for (const arg of argv) {
    if (arg === '--help' || arg === '-h') opts.help = true;
    else if (arg === '--frontend') opts.frontend = true;
    else if (arg === '--backend') opts.backend = true;
    else if (arg === '--all-backend') {
      opts.backend = true;
      opts.allBackend = true;
    } else if (arg === '--dry-run') opts.dryRun = true;
    else if (arg.startsWith('-')) {
      console.error(`[verify] Unknown flag: ${arg}`);
      process.exit(2);
    } else {
      opts.targets.push(arg.replace(/\\/g, '/'));
    }
  }
  return opts;
}

function runStep(name, cmd, args, { dryRun, env }) {
  const display = `${cmd} ${args.join(' ')}`.trim();
  console.log(`\n[verify] ==> ${name}`);
  console.log(`[verify] $ ${display}`);
  if (dryRun) {
    return { name, status: 'DRY_RUN', ms: 0 };
  }
  const start = Date.now();
  const res = spawnSync(cmd, args, {
    cwd: ROOT,
    stdio: 'inherit',
    shell: false,
    env: env || process.env,
  });
  const ms = Date.now() - start;
  if (res.error) {
    console.error(`[verify] Failed to launch "${cmd}": ${res.error.message}`);
    return { name, status: 'FAIL', ms };
  }
  return { name, status: res.status === 0 ? 'PASS' : 'FAIL', ms };
}

function buildPythonEnv() {
  const env = { ...process.env };
  const backendDir = path.join(ROOT, 'backend');
  const entries = [backendDir, ROOT];
  if (env.PYTHONPATH) entries.push(env.PYTHONPATH);
  env.PYTHONPATH = entries.join(path.delimiter);
  return env;
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  if (opts.help) {
    printHelp();
    process.exit(0);
  }

  const changedFiles = getChangedFiles();
  const explicitFrontendTargets = opts.targets.filter((t) => /\.(ts|tsx)$/.test(t));
  const explicitBackendTargets = opts.targets.filter(
    (t) => t.endsWith('.py') || t.startsWith('backend/tests/')
  );

  const frontendChanged = changedFiles.some(
    (f) =>
      f.startsWith('src/') ||
      f === 'tsconfig.json' ||
      f === 'vite.config.ts' ||
      f === 'vitest.config.ts'
  );
  const backendChangedPy = changedFiles.filter(
    (f) => f.startsWith('backend/') && f.endsWith('.py') && fs.existsSync(path.join(ROOT, f))
  );

  const runFrontend = opts.frontend || explicitFrontendTargets.length > 0 || (!opts.backend && frontendChanged);
  const runBackend = opts.backend || explicitBackendTargets.length > 0 || (!opts.frontend && backendChangedPy.length > 0);

  const results = [];

  // 1. Always run fast git diff whitespace/conflict check when changes exist
  if (changedFiles.length > 0) {
    results.push(runStep('git diff --check', 'git', ['diff', '--check'], { dryRun: opts.dryRun }));
  }

  // 2. Frontend verification
  if (runFrontend) {
    const tsc = resolveLocalNodeTool('tsc', ['typescript', 'bin', 'tsc']);
    if (tsc?.missingLocalModules) {
      const linkHint = MAIN_REPO_ROOT
        ? ` or link/junction ${path.join(MAIN_REPO_ROOT, 'node_modules')}`
        : '';
      console.error(
        `[verify] Local node_modules not found in ${ROOT}. Run \`npm ci\`${linkHint} before running frontend checks.`
      );
      results.push({ name: 'frontend:node_modules', status: 'FAIL', ms: 0 });
    } else {
      if (!tsc) {
        console.error('[verify] TypeScript (tsc) not found in node_modules. Run `npm ci` first.');
        results.push({ name: 'frontend:tsc', status: 'FAIL', ms: 0 });
      } else {
        results.push(
          runStep('frontend:tsc', tsc.cmd, [...tsc.prefixArgs, '--noEmit'], {
            dryRun: opts.dryRun,
          })
        );
      }

      const vitestTargets =
        explicitFrontendTargets.length > 0
          ? explicitFrontendTargets
          : opts.frontend
            ? []
            : findMatchingFrontendTests(changedFiles);

      if (opts.frontend || vitestTargets.length > 0) {
        const vitest = resolveLocalNodeTool('vitest', ['vitest', 'vitest.mjs']);
        if (!vitest || vitest.missingLocalModules) {
          console.error('[verify] Vitest not found in node_modules. Run `npm ci` first.');
          results.push({ name: 'frontend:vitest', status: 'FAIL', ms: 0 });
        } else {
          const vitestArgs = [...vitest.prefixArgs, 'run', '--config', 'vitest.config.ts', ...vitestTargets];
          results.push(
            runStep('frontend:vitest', vitest.cmd, vitestArgs, {
              dryRun: opts.dryRun,
            })
          );
        }
      } else {
        console.log('\n[verify] No direct frontend *.test.{ts,tsx} matched changed files (typecheck ran).');
      }
    }
  }

  // 3. Backend verification
  if (runBackend) {
    const python = resolvePython();
    if (!python) {
      console.error('[verify] Python interpreter not found. Set NEXORA_PYTHON or create .venv.');
      results.push({ name: 'backend:python', status: 'FAIL', ms: 0 });
    } else {
      if (backendChangedPy.length > 0) {
        results.push(
          runStep('backend:py_compile', python, ['-m', 'py_compile', ...backendChangedPy], {
            dryRun: opts.dryRun,
          })
        );
      }

      let pytestTargets = [];
      let unmatchedDomains = [];
      if (opts.allBackend) {
        pytestTargets = ['backend/tests'];
      } else if (explicitBackendTargets.length > 0) {
        pytestTargets = explicitBackendTargets;
      } else {
        const matched = findMatchingBackendTests(changedFiles);
        pytestTargets = matched.tests;
        unmatchedDomains = matched.unmatchedDomains;
      }

      if (pytestTargets.length > 0) {
        results.push(
          runStep('backend:pytest', python, ['-m', 'pytest', '-q', ...pytestTargets], {
            dryRun: opts.dryRun,
            env: buildPythonEnv(),
          })
        );
      } else {
        const hint =
          unmatchedDomains.length > 0
            ? ` Suggested domain tests: npm run verify -- --backend ${unmatchedDomains.join(' ')}`
            : ' Pass explicit paths: npm run verify -- --backend backend/tests/<domain>/test_x.py';
        console.log(`\n[verify] Skipped full backend pytest (5,800+ tests).${hint}`);
      }
    }
  }

  if (results.length === 0) {
    console.log('[verify] No frontend or backend source changes detected. Nothing to run.');
    process.exit(0);
  }

  console.log('\n[verify] Summary:');
  let failed = false;
  for (const r of results) {
    const secs = (r.ms / 1000).toFixed(2);
    console.log(`  - ${r.name}: ${r.status}${opts.dryRun ? '' : ` (${secs}s)`}`);
    if (r.status === 'FAIL') failed = true;
  }

  process.exit(failed ? 1 : 0);
}

main();
