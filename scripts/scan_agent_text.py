#!/usr/bin/env python3
"""Produce a review-required statement ledger from immutable Git blobs."""
import argparse
import csv
import json
import re
import subprocess
import unittest
from collections import Counter
from pathlib import Path

FENCE = re.compile(r"^\s*(\x60{3,}|~{3,})")
LIST = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
REQUIREMENT = re.compile(r"\b(must|never|required|shall|forbid|only|ensure|reject|validate|enforce)\b|必须|不得|禁止|严禁|仅允许|强制|校验|至少|上限|不允许", re.I)
JUDGMENT = re.compile(r"\b(prefer|trade.off|consider|why|rationale|prioritize|avoid|should)\b|建议|权衡|原因|优先|原则|取舍|尽量|适当", re.I)
CODE = re.compile(r"(?:backend/|src/|scripts/|npm run|pytest|GET /api/)|\w+\.(?:py|tsx?|json|mjs)\b|\x60[^\x60]+\x60", re.I)


def blocks(text):
    pending, start, fence, heading, kind = [], 0, None, "", "prose"
    lines = text.splitlines()
    for i, line in enumerate(lines, 1):
        match = FENCE.match(line)
        if fence:
            pending.append(line)
            if match and match.group(1)[0] == fence[0] and len(match.group(1)) >= len(fence):
                yield start, i, heading, "code_example", "\n".join(pending)
                pending, fence, kind = [], None, "prose"
            continue
        h = re.match(r"^\s{0,3}#{1,6}\s+(.+)", line)
        if (not line.strip() or h or match or LIST.match(line) or line.lstrip().startswith("|")) and pending:
            yield start, i - 1, heading, kind, "\n".join(pending)
            pending = []
        if h:
            heading = h.group(1)
        elif match:
            fence, start, pending = match.group(1), i, [line]
        elif line.strip():
            if not pending:
                start = i
                kind = "table_row" if line.lstrip().startswith("|") else "prose"
            pending.append(line)
    if pending:
        yield start, len(lines), heading, "code_example" if fence else kind, "\n".join(pending)


def hint(text, kind):
    # These are only triage hints, not semantic findings or deletion approvals.
    if kind == "code_example":
        return "code_restatement", "review_example_required"
    if REQUIREMENT.search(text):
        return "mechanism", "verify_enforceability"
    if JUDGMENT.search(text):
        return "judgment", "verify_irreducibility"
    if CODE.search(text):
        return "code_restatement", "verify_against_source"
    return "judgment", "uncertain_default"


def scan(ref, inventory, out):
    counts = Counter()
    with open(inventory, encoding="utf-8", newline="") as f:
        manifest = {r["path"]: r for r in csv.DictReader(f)}
    tree = {}
    raw = subprocess.check_output(["git", "ls-tree", "-r", "-l", "-z", ref])
    for item in raw.split(b"\0"):
        if not item:
            continue
        meta, path = item.split(b"\t", 1)
        mode, kind, sha, size = meta.split()
        name = path.decode("utf-8", "surrogateescape")
        if kind == b"blob":
            tree[name] = (sha.decode(), int(size))
    out.parent.mkdir(parents=True, exist_ok=True)
    with subprocess.Popen(["git", "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        with out.open("w", encoding="utf-8", newline="\n") as f:
            for path, entry in sorted(manifest.items()):
                sha, size = tree[path]
                if int(entry["bytes"]) != size or entry["blob_sha"] != sha:
                    raise ValueError(f"Inventory mismatch: {path}")
                proc.stdin.write((sha + "\n").encode())
                proc.stdin.flush()
                header = proc.stdout.readline().split()
                if len(header) != 3 or header[0].decode() != sha or header[1] != b"blob" or int(header[2]) != size:
                    raise ValueError(f"Unexpected object: {path}")
                data = proc.stdout.read(size)
                if len(data) != size or proc.stdout.read(1) != b"\n":
                    raise ValueError(f"Truncated object: {path}")
                counts["files"] += 1
                counts["source_bytes"] += size
                for first, last, section, kind, value in blocks(data.decode("utf-8-sig", errors="replace")):
                    candidate, reason = hint(value, kind)
                    counts["blocks"] += 1
                    counts[candidate] += 1
                    row = dict(path=path, blob_sha=sha, line_start=first, line_end=last, heading=section,
                               block_kind=kind, text=value, scope_candidate=entry["scope_candidate"],
                               classification_hint=candidate, review_reason=reason,
                               review_status="pending", deletion_authorized=False)
                    f.write(json.dumps(row, ensure_ascii=True) + "\n")
        proc.stdin.close()
        if proc.wait() != 0:
            raise RuntimeError("git cat-file failed")
    return dict(counts)


class ScannerTests(unittest.TestCase):
    def test_list_and_fence(self):
        t = "# Head\n\n- First\n  continuation\n- Second\n\n~~~py\nmust_not_parse()\n~~~\n"
        b = list(blocks(t))
        self.assertEqual([(x[0], x[1], x[3]) for x in b], [(3, 4, "prose"), (5, 5, "prose"), (7, 9, "code_example")])
    def test_hints(self):
        self.assertEqual(hint("必须禁止越权", "prose")[0], "mechanism")
        self.assertEqual(hint("建议权衡", "prose")[0], "judgment")
        self.assertEqual(hint("src/foo.ts", "prose")[0], "code_restatement")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ref")
    p.add_argument("--inventory", type=Path)
    p.add_argument("--output", type=Path)
    p.add_argument("--self-test", action="store_true")
    args = p.parse_args()
    if args.self_test:
        return 0 if unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ScannerTests)).wasSuccessful() else 1
    if not all((args.ref, args.inventory, args.output)):
        p.error("--ref, --inventory and --output required")
    print(json.dumps(scan(args.ref, args.inventory, args.output), sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
