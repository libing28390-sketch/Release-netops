#!/usr/bin/env python3
"""Run the actual baseline/current hierarchy functions without DB or third-party dependencies.

This isolates algorithm CPU cost; it is not an end-to-end database benchmark.
"""
import argparse
import ast
import ipaddress
import json
import logging
import random
import statistics
import subprocess
import time
import unittest
from pathlib import Path

SOURCE = "backend/services/ipam_service.py"
BASE = "05733f659735e21f74165f5b6b14257e764162a5"
NAMES = {"_prefix_hierarchy_scope_key", "rebuild_prefixes_hierarchy"}


def load(source):
    tree = ast.parse(source)
    funcs = [x for x in tree.body if isinstance(x, ast.FunctionDef) and x.name in NAMES]
    if len(funcs) != len(NAMES):
        raise AssertionError("Expected both hierarchy functions")
    ns = {"ipaddress": ipaddress, "_PH": "%s", "logger": logging.getLogger(__name__)}
    exec(compile(ast.Module(body=funcs, type_ignores=[]), SOURCE, "exec"), ns)
    return ns["rebuild_prefixes_hierarchy"]


def baseline():
    return load(subprocess.check_output(["git", "show", BASE + ":" + SOURCE], text=True, encoding="utf-8"))


def current():
    return load(Path(SOURCE).read_text(encoding="utf-8"))


class FakeConnection:
    def __init__(self, rows):
        self.rows = rows
        self.parents = {r["id"]: r["parent_prefix_id"] for r in rows}
        self.commits = 0
        self.updates = 0

    def execute(self, sql, params=()):
        if "SELECT" in sql:
            self.selected = self.rows if not params else [
                r for r in self.rows if r["address_space_id"] in params or (
                    "IS NULL" in sql and r["address_space_id"] is None)]
        elif "UPDATE prefixes" in sql:
            parent, key = params
            self.parents[key] = parent
            self.updates += 1
        else:
            raise AssertionError(sql)
        return self

    def fetchall(self):
        return self.selected

    def commit(self):
        self.commits += 1


def row(key, prefix, space="s1", tenant="t1", vrf="", site="site", parent=None):
    return dict(id=key, prefix=prefix, address_space_id=space, tenant_id=tenant,
                vrf_id=vrf, site_id=site, parent_prefix_id=parent)


def run(fn, rows, **kwargs):
    c = FakeConnection(rows)
    fn(c, **kwargs)
    return c


class HierarchyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = staticmethod(baseline())
        cls.new = staticmethod(current())

    def compare(self, rows, **kwargs):
        a, b = run(self.old, rows, **kwargs), run(self.new, rows, **kwargs)
        self.assertEqual(a.parents, b.parents)
        self.assertEqual(a.updates, b.updates)
        self.assertEqual(a.commits, b.commits)
        return b

    def test_duplicates_mixed_family_and_scope(self):
        rows = [row("root", "0.0.0.0/0"), row("dup", "0.0.0.0/0"),
                row("p", "10.0.0.1/8"), row("p2", "10.0.0.0/8"),
                row("leaf", "10.2.3.4/32"), row("next", "11.0.0.0/8"),
                row("v6", "::/0"), row("v6leaf", "2001:db8::1/128"),
                row("other", "10.0.0.0/8", space="s2", parent="stale"),
                row("legacy", "10.0.0.0/8", space=None, tenant="t2"),
                row("legacychild", "10.1.0.0/16", space=None, tenant="t2"),
                row("legacyother", "10.1.0.0/16", space=None, tenant="t3"),
                row("invalid", "bad", parent="unchanged")]
        for seed in range(20):
            random.Random(seed).shuffle(rows)
            c = self.compare(rows)
            self.assertEqual(c.parents["other"], None)
            self.assertEqual(c.parents["invalid"], "unchanged")
            self.assertEqual(c.parents["legacychild"], "legacy")

    def test_scope_and_transaction(self):
        rows = [row("a", "10.0.0.0/8"), row("b", "10.1.0.0/16"),
                row("c", "10.1.0.0/16", space="s2", parent="leave"),
                row("d", "10.0.0.0/8", space=None),
                row("e", "10.1.0.0/16", space=None)]
        c = self.compare(rows, scope_keys={("space", "s1")}, commit=False)
        self.assertEqual(c.parents["b"], "a")
        self.assertEqual(c.parents["c"], "leave")
        self.assertEqual(c.parents["e"], None)
        self.assertEqual(c.commits, 0)
        c = self.compare(rows, scope_keys={("legacy", "t1", "", "site")})
        self.assertEqual(c.parents["e"], "d")
        self.compare(rows, scope_keys=set())

    def test_random_differential(self):
        for seed in range(12):
            rng = random.Random(seed)
            rows = []
            for i in range(500):
                family = rng.choice([4, 6])
                width = 32 if family == 4 else 128
                plen = rng.randrange(width + 1)
                value = rng.getrandbits(width)
                cls = ipaddress.IPv4Network if family == 4 else ipaddress.IPv6Network
                net = cls((value, plen), strict=False)
                if i and i % 9 == 0:
                    net = rows[-1]["prefix"]
                rows.append(row(str(i), str(net), space=rng.choice(["s1", "s2", None]),
                                tenant=rng.choice(["t1", "t2"]), parent="stale"))
            self.compare(rows)


def benchmark():
    old, new = baseline(), current()
    results = []
    for count in (1000, 3000, 10000):
        # Mix containing /8, /16, and disjoint /24 networks.
        rows = [row("root", "10.0.0.0/8")]
        rows += [row("p" + str(i), f"10.{i}.0.0/16") for i in range(64)]
        rows += [row(str(i), f"10.{i // 256}.{i % 256}.0/24") for i in range(count)]
        random.Random(42).shuffle(rows)
        a, b = run(old, rows), run(new, rows)
        assert a.parents == b.parents and a.updates == b.updates
        times = []
        for fn in (old, new):
            samples = []
            for _ in range(3):
                t = time.perf_counter()
                run(fn, rows)
                samples.append(time.perf_counter() - t)
            times.append(statistics.median(samples))
        results.append(dict(prefixes=len(rows), old_seconds=times[0], new_seconds=times[1],
                            speedup=times[0] / times[1], identical=True))
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--benchmark", action="store_true")
    args = parser.parse_args()
    if not unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(HierarchyTests)).wasSuccessful():
        raise SystemExit(1)
    if args.benchmark:
        benchmark()
