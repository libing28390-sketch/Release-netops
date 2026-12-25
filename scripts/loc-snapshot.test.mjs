import assert from 'node:assert/strict';
import { execFileSync, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const cli = fileURLToPath(new URL('./loc-snapshot.mjs', import.meta.url));

function fixture(t) {
  const base = path.resolve(os.tmpdir());
  const cwd = fs.mkdtempSync(path.join(base, 'nexora-loc-'));
  t.after(() => {
    assert.equal(path.dirname(cwd), base);
    assert.ok(path.basename(cwd).startsWith('nexora-loc-'));
    fs.rmSync(cwd, { recursive: true, force: true });
  });
  // Never inherit a hook's GIT_DIR, GIT_INDEX_FILE or GIT_WORK_TREE into this fixture.
  const env = Object.fromEntries(Object.entries(process.env).filter(([k]) => !/^GIT_/i.test(k)));
  env.GIT_CEILING_DIRECTORIES = base;
  const opts = { cwd, env, encoding: 'utf8' };
  function write(name, text) {
    const file = path.join(cwd, name);
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, text);
  }
  const git = (...args) => execFileSync('git', args, opts);
  const run = (...args) => spawnSync(process.execPath, [cli, '--root', cwd, ...args], opts);
  function snapshot(...args) {
    const result = run(...args);
    assert.equal(result.status, 0, result.stderr);
    return JSON.parse(result.stdout);
  }
  return { write, git, run, snapshot };
}

test('tracked mode counts current files, not stale index contents or generated roots', (t) => {
  const { write, git, snapshot } = fixture(t);
  git('init', '--quiet');
  write('src/有 空格.js', 'initial\n');
  write('tests/a.py', 'pass\n');
  write('src/tmp/real.ts', 'real\n');
  write('tmp/generated.ts', 'skip\n');
  write('artifacts/report.html', 'skip\n');
  write('src/build/bundle.js', 'skip\n');
  write('src/binary.js', 'x\0y');
  git('-c', 'core.autocrlf=false', 'add', '-f', '--', '.');
  write('src/有 空格.js', 'one\r\n\r\ntwo');
  write('src/untracked.ts', 'skip\n');
  const tracked = snapshot('--tracked-only');
  assert.equal(tracked.scope, 'tracked-worktree');
  assert.deepEqual(tracked.summary.total, { files: 3, total_lines: 5, non_blank_lines: 4 });
  assert.equal(tracked.summary.tests.total_lines, 1);
  assert.equal(tracked.summary.production.total_lines, 4);
  const original = snapshot();
  assert.equal(original.scope, undefined);
  assert.equal(original.summary.total.files, 6);
  write('baseline.json', JSON.stringify(tracked));
  const compared = snapshot('--tracked-only', '--compare', 'baseline.json');
  assert.equal(compared.comparison.delta_total_lines, 0);
});

test('no silent fallback outside Git; no comparison across scopes or exclusion lists', (t) => {
  const { write, git, run, snapshot } = fixture(t);
  write('app.js', 'x\n');
  const original = snapshot();
  assert.equal(original.summary.total.files, 1);
  assert.notEqual(run('--tracked-only').status, 0);
  git('init', '--quiet');
  write('baseline.json', JSON.stringify(original));
  assert.match(run('--tracked-only', '--compare', 'baseline.json').stderr, /Incompatible LOC scopes/);
  const tracked = snapshot('--tracked-only');
  tracked.excluded_roots = [];
  write('baseline.json', JSON.stringify(tracked));
  assert.match(run('--tracked-only', '--compare', 'baseline.json').stderr, /excluded_roots/);
});
