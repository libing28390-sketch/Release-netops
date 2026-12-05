#!/usr/bin/env python3
"""Reject newly tracked local/generated debris and enforce the existing root instruction line cap."""
import argparse
import subprocess
from pathlib import PurePosixPath
import unittest


def forbidden(path):
    p = PurePosixPath(path)
    return (p.parts[0] in {'.tmp', 'dist', 'node_modules', '.venv'}
            or '__pycache__' in p.parts or p.suffix == '.pyc')


def violations(paths, root_text):
    errors = [f'generated/local path: {p}' for p in paths if forbidden(p)]
    if len(root_text.splitlines()) > 100:
        errors.append('AGENTS.md exceeds 100 lines')
    return errors


def git(*args):
    return subprocess.check_output(['git', *args])


class GateTests(unittest.TestCase):
    def test_forbidden(self):
        for p in ('.tmp/run.log', 'dist/a.js', 'node_modules/x/a', '.venv/bin/python', 'backend/__pycache__/a.py', 'backend/a.pyc'):
            self.assertTrue(forbidden(p), p)

    def test_allowed(self):
        for p in ('docs/tmp.md', 'src/distinct.ts', 'backend/tests/fixture.json', 'artifacts/baseline.json', '.env.example'):
            self.assertFalse(forbidden(p), p)

    def test_line_cap(self):
        self.assertEqual(violations([], 'a\n' * 100), [])
        self.assertTrue(violations([], 'a\n' * 101))

    def test_multiple_findings(self):
        self.assertEqual(len(violations(['.tmp/a', 'src/a.ts', 'backend/a.pyc'], 'a\n' * 101)), 3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base')
    parser.add_argument('--head', default='HEAD')
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    if args.self_test:
        return 0 if unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(GateTests)).wasSuccessful() else 1
    if not args.base:
        parser.error('--base is required')
    paths = git('diff', '--name-only', '-z', '--diff-filter=ACMRT', '--no-renames', args.base, args.head, '--').decode('utf-8', 'surrogateescape').split('\0')
    root = git('show', f'{args.head}:AGENTS.md').decode('utf-8')
    errors = violations([p for p in paths if p], root)
    for error in errors:
        print(error)
    return int(bool(errors))


if __name__ == '__main__':
    raise SystemExit(main())
