#!/usr/bin/env node
/**
 * Deterministic repository LOC snapshot tool for Nexora.
 *
 * Counts source code lines broken down by top-level directory, 2-level subdir,
 * file extension, and production vs test split while excluding VCS/build/venv dirs.
 *
 * Usage:
 *   node scripts/loc-snapshot.mjs [--root <dir>] [--tracked-only] [--output <file.json>] [--compare <baseline.json>] [--top <n>]
 */

import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const EXCLUDED_DIRS = new Set([
  '.git',
  'node_modules',
  '.venv',
  'venv',
  '__pycache__',
  'dist',
  'build',
  '.pytest_cache',
  '.mypy_cache',
  '.ruff_cache',
  '.tmp',
  'coverage',
  '.next',
]);

const CODE_EXTENSIONS = new Set([
  '.py',
  '.ts',
  '.tsx',
  '.js',
  '.jsx',
  '.mjs',
  '.cjs',
  '.css',
  '.scss',
  '.html',
  '.sql',
  '.sh',
  '.ps1',
  '.textfsm',
]);

function parseArgs(argv) {
  const repoDefault = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
  const opts = {
    root: repoDefault,
    output: null,
    compare: null,
    trackedOnly: false,
    top: 25,
  };
  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === '--root' && argv[i + 1]) {
      opts.root = path.resolve(argv[++i]);
    } else if (arg === '--output' && argv[i + 1]) {
      opts.output = path.resolve(argv[++i]);
    } else if (arg === '--compare' && argv[i + 1]) {
      opts.compare = path.resolve(argv[++i]);
    } else if (arg === '--tracked-only') {
      opts.trackedOnly = true;
    } else if (arg === '--top' && argv[i + 1]) {
      opts.top = Math.max(1, Number.parseInt(argv[++i], 10) || 25);
    } else if (arg === '--help' || arg === '-h') {
      console.log(
        'Usage: node scripts/loc-snapshot.mjs [--root <dir>] [--tracked-only] [--output <file.json>] [--compare <baseline.json>] [--top <n>]',
      );
      console.log('--tracked-only: count current Git-tracked files, excluding generated project roots.');
      process.exit(0);
    } else {
      throw new Error(`Unknown argument: ${arg}`);
    }
  }
  return opts;
}

function emptyBucket() {
  return { files: 0, total_lines: 0, non_blank_lines: 0 };
}

function addBucket(map, key, totalLines, nonBlankLines) {
  let entry = map.get(key);
  if (!entry) {
    entry = emptyBucket();
    map.set(key, entry);
  }
  entry.files += 1;
  entry.total_lines += totalLines;
  entry.non_blank_lines += nonBlankLines;
}

function isTestPath(relPosix) {
  const parts = relPosix.split('/');
  if (parts[0] === 'tests') return true;
  if (parts[0] === 'backend' && parts[1] === 'tests') return true;
  if (parts.includes('__tests__')) return true;
  const base = parts[parts.length - 1];
  return /\.(test|spec)\.[a-z0-9]+$/i.test(base) || /^test_.*\.py$/i.test(base);
}

function countLines(filePath) {
  const buf = fs.readFileSync(filePath);
  if (buf.length === 0) return { total: 0, nonBlank: 0, binary: false };
  // Guard against binary files with unexpected extensions.
  const sampleLen = Math.min(buf.length, 8192);
  for (let i = 0; i < sampleLen; i += 1) {
    if (buf[i] === 0) return { total: 0, nonBlank: 0, binary: true };
  }
  const text = buf.toString('utf8');
  const lines = text.split(/\r?\n/);
  if (lines.length > 0 && lines[lines.length - 1] === '') {
    lines.pop();
  }
  let nonBlank = 0;
  for (let i = 0; i < lines.length; i += 1) {
    if (lines[i].trim().length > 0) nonBlank += 1;
  }
  return { total: lines.length, nonBlank, binary: false };
}

function mapToSortedObject(map) {
  const out = {};
  for (const key of Array.from(map.keys()).sort((a, b) => a.localeCompare(b))) {
    out[key] = map.get(key);
  }
  return out;
}

// Use the Git index for membership, but count the current working files, not staged blobs.
// Keep these generated directories out of the tracked snapshot only at the project root.
const TRACKED_ROOT_EXCLUSIONS = ['.codex-tmp', '.quick', 'artifacts', 'output', 'scratch', 'tmp'];

function trackedPaths(rootDir) {
  const names = execFileSync('git', ['ls-files', '--cached', '-z', '--', '.'], {
    cwd: rootDir,
    encoding: 'utf8',
    maxBuffer: 64 * 1024 * 1024,
  });
  const paths = new Set();
  for (const name of names.split('\0')) {
    if (!name || TRACKED_ROOT_EXCLUSIONS.includes(name.split('/')[0])) continue;
    paths.add(name);
    // Prune untracked directories before walking them; keep the usual symlink checks.
    for (let i = name.indexOf('/'); i !== -1; i = name.indexOf('/', i + 1)) {
      paths.add(name.slice(0, i + 1));
    }
  }
  return paths;
}

export function collectLocSnapshot(rootDir, topLimit = 25, { trackedOnly = false } = {}) {
  if (!fs.existsSync(rootDir)) {
    throw new Error(`Root directory does not exist: ${rootDir}`);
  }
  const tracked = trackedOnly ? trackedPaths(rootDir) : null;
  const totals = emptyBucket();
  const production = emptyBucket();
  const tests = emptyBucket();
  const byTopDir = new Map();
  const bySubdir = new Map();
  const byExtension = new Map();
  const fileStats = [];

  function walk(absDir, relPosix) {
    const entries = fs
      .readdirSync(absDir, { withFileTypes: true })
      .sort((a, b) => a.name.localeCompare(b.name));
    for (const ent of entries) {
      if (EXCLUDED_DIRS.has(ent.name)) continue;
      if (ent.isSymbolicLink()) continue;
      const absPath = path.join(absDir, ent.name);
      const nextRel = relPosix ? `${relPosix}/${ent.name}` : ent.name;
      if (tracked && !tracked.has(ent.isDirectory() ? nextRel + '/' : nextRel)) continue;
      if (ent.isDirectory()) {
        walk(absPath, nextRel);
      } else if (ent.isFile()) {
        const ext = path.extname(ent.name).toLowerCase();
        if (!CODE_EXTENSIONS.has(ext)) continue;
        const { total, nonBlank, binary } = countLines(absPath);
        if (binary) continue;

        const parts = nextRel.split('/');
        const topDir = parts.length > 1 ? parts[0] : '(root)';
        const subdir = parts.length > 2 ? `${parts[0]}/${parts[1]}` : topDir;

        totals.files += 1;
        totals.total_lines += total;
        totals.non_blank_lines += nonBlank;

        const splitTarget = isTestPath(nextRel) ? tests : production;
        splitTarget.files += 1;
        splitTarget.total_lines += total;
        splitTarget.non_blank_lines += nonBlank;

        addBucket(byTopDir, topDir, total, nonBlank);
        addBucket(bySubdir, subdir, total, nonBlank);
        addBucket(byExtension, ext, total, nonBlank);

        fileStats.push({
          path: nextRel,
          total_lines: total,
          non_blank_lines: nonBlank,
        });
      }
    }
  }

  walk(rootDir, '');

  fileStats.sort(
    (a, b) =>
      b.total_lines - a.total_lines ||
      b.non_blank_lines - a.non_blank_lines ||
      a.path.localeCompare(b.path),
  );

  return {
    schema_version: 1,
    ...(trackedOnly ? { scope: 'tracked-worktree', excluded_roots: [...TRACKED_ROOT_EXCLUSIONS] } : {}),
    excluded_dirs: Array.from(EXCLUDED_DIRS).sort(),
    code_extensions: Array.from(CODE_EXTENSIONS).sort(),
    summary: {
      total: totals,
      production,
      tests,
    },
    by_top_level_dir: mapToSortedObject(byTopDir),
    by_subdir: mapToSortedObject(bySubdir),
    by_extension: mapToSortedObject(byExtension),
    largest_files: fileStats.slice(0, topLimit),
  };
}

function buildComparison(current, baseline) {
  if (current.scope !== baseline.scope) {
    throw new Error('Incompatible LOC scopes: use the same --tracked-only setting for both snapshots.');
  }
  if (current.scope) {
    for (const key of ['schema_version', 'excluded_roots', 'excluded_dirs', 'code_extensions']) {
      if (JSON.stringify(current[key]) !== JSON.stringify(baseline[key])) {
        throw new Error('Incompatible LOC baseline: ' + key);
      }
    }
  }
  const curTot = current.summary.total;
  const baseTot = baseline.summary.total;
  const deltaTotal = curTot.total_lines - baseTot.total_lines;
  const deltaNonBlank = curTot.non_blank_lines - baseTot.non_blank_lines;
  const pctTotal =
    baseTot.total_lines > 0 ? Number(((deltaTotal / baseTot.total_lines) * 100).toFixed(2)) : 0;
  const pctNonBlank =
    baseTot.non_blank_lines > 0
      ? Number(((deltaNonBlank / baseTot.non_blank_lines) * 100).toFixed(2))
      : 0;
  return {
    baseline_total_lines: baseTot.total_lines,
    current_total_lines: curTot.total_lines,
    delta_total_lines: deltaTotal,
    delta_total_pct: pctTotal,
    baseline_non_blank_lines: baseTot.non_blank_lines,
    current_non_blank_lines: curTot.non_blank_lines,
    delta_non_blank_lines: deltaNonBlank,
    delta_non_blank_pct: pctNonBlank,
  };
}

function main() {
  const opts = parseArgs(process.argv.slice(2));
  const snapshot = collectLocSnapshot(opts.root, opts.top, { trackedOnly: opts.trackedOnly });
  if (opts.compare) {
    const baseline = JSON.parse(fs.readFileSync(opts.compare, 'utf8'));
    snapshot.comparison = buildComparison(snapshot, baseline);
  }
  const serialized = `${JSON.stringify(snapshot, null, 2)}\n`;
  if (opts.output) {
    fs.mkdirSync(path.dirname(opts.output), { recursive: true });
    fs.writeFileSync(opts.output, serialized, 'utf8');
  } else {
    process.stdout.write(serialized);
  }
}

const isEntrypoint =
  process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isEntrypoint) {
  process.stdout.on('error', (err) => {
    if (err && err.code === 'EPIPE') process.exit(0);
    throw err;
  });
  main();
}
