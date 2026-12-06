#!/usr/bin/env python3
"""Differential tests of actual IPAM preview and gateway projection code.

Loads source from an immutable baseline and HEAD; fake query results isolate
CPU and preserve the same rows. This is not a PostgreSQL/API latency benchmark.
"""
import argparse
import ast
import copy
import ipaddress
import json
import random
import statistics
import subprocess
import textwrap
import time
import unittest
from pathlib import Path

BASE = "05733f659735e21f74165f5b6b14257e764162a5"
PATH = "backend/services/ipam_service.py"
OLD = subprocess.check_output(["git", "show", BASE + ":" + PATH], encoding="utf-8")
NEW = Path(PATH).read_text(encoding="utf-8")


def section(source, first, last):
    start = source.index(first)
    end = source.index(last, start)
    return textwrap.dedent(source[start:end])


def gateway_function(source, old=False):
    names = {"_normalize_address", "_configured_prefix_gateway",
             "_mark_prefix_gateway_item", "_build_prefix_gateway_item",
             "_synthesize_prefix_gateways"}
    funcs = [n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name in names]
    ns = {"ipaddress": ipaddress}
    exec(compile(ast.Module(body=funcs, type_ignores=[]), PATH, "exec"), ns)
    if old:
        body = section(source, "        # Prefix gateway configuration is authoritative",
                       "        for item in all_items:\n            if item.get('_registered_ipam_record')")
        exec("def _synthesize_prefix_gateways(all_items, prefix_catalog):\n" + textwrap.indent(body, "    "), ns)
    return ns["_synthesize_prefix_gateways"]


class PreviewConnection:
    def __init__(self, rows, legacy):
        self.rows, self.legacy = rows, legacy

    def execute(self, sql, params):
        if "address_space_id IS NULL" in sql:
            selected = [r for r in self.legacy if r["prefix_cidr"] in params]
        elif "address_space_id IN" in sql:
            selected = [r for r in self.rows if r["address_space_id"] in params]
        else:
            raise AssertionError(sql)
        self.selected = selected
        return self

    def fetchall(self):
        return self.selected


def preview(source, groups, rows, legacy, candidates):
    body = section(source, "        explicit_space_ids = sorted({", "        addresses_by_space: dict")
    duplicate_start = ("        selected_prefixes_for_address:" if "        selected_prefixes_for_address:" in source
                       else "        selected_groups_for_address:")
    dup = section(source, duplicate_start,
                  "        for group in groups_by_key.values():\n            space_id = str(group['_address_space_id'] or '')\n            if not space_id:\n                continue\n            expected_prefix_id")
    ns = {"ipaddress": ipaddress, "_PH": "%s", "conn": PreviewConnection(rows, legacy),
          "groups_by_key": copy.deepcopy(groups), "resolved_candidates": candidates}
    exec(compile(body + "\n" + dup, PATH, "exec"), ns)
    return ns["groups_by_key"]


def group(prefix, space="space-a", tenant="t1", ips=()):
    return dict(_prefix=prefix, _address_space_id=space, _tenant_id=tenant,
                _status="to_create" if space else "scope_pending",
                _existing_prefix_id=None, _blockers=set(), _ip_keys=set(ips))


def existing(key, prefix, canonical=None, space="space-a", tenant="t1", vrf=""):
    return dict(id=key, prefix=prefix, prefix_cidr=canonical,
                address_space_id=space, tenant_id=tenant, vrf_id=vrf)


def candidates(groups):
    return [dict(address_space_id=g["_address_space_id"], tenant_id=g["_tenant_id"],
                 _preview_space={"vrf_id": ""}) for g in groups.values()]


class DifferentialTests(unittest.TestCase):
    def test_preview_exact_legacy_duplicates_and_scope(self):
        groups = {
            "exact": group("10.1.0.0/16", ips=["10.1.0.1"]),
            "nested": group("10.1.0.0/24", ips=["10.1.0.1"]),
            "legacy_shape": group("10.2.0.0/16"),
            "legacy": group("10.3.0.0/16"),
            "other": group("10.1.0.0/24", "space-b", ips=["10.1.0.1"]),
            "pending": group("10.1.0.0/24", None, ips=["10.1.0.1"]),
            "v6": group("2001:db8::/64"), "invalid": group("bad"),
        }
        rows = [existing("first", "10.1.0.0/16", "10.1.0.0/16"),
                existing("second", "10.1.0.0/16", "10.1.0.0/16"),
                existing("oldshape", "10.2.0.9/16"),
                existing("invalid", "bad"), existing("v6", "2001:db8::1/64"),
                existing("foreign", "10.1.0.0/24", "10.1.0.0/24", "space-c")]
        legacy = [existing("legacy", "10.3.0.0/16", "10.3.0.0/16", None)]
        old = preview(OLD, groups, rows, legacy, candidates(groups))
        new = preview(NEW, groups, rows, legacy, candidates(groups))
        self.assertEqual(new, old)
        self.assertEqual(new["exact"]["_existing_prefix_id"], "first")
        self.assertTrue(new["nested"]["_blockers"])
        self.assertTrue(new["legacy_shape"]["_blockers"])
        self.assertTrue(new["legacy"]["_blockers"])
        self.assertTrue(new["v6"]["_blockers"])
        self.assertFalse(new["other"]["_blockers"])
        self.assertFalse(new["pending"]["_blockers"])

    def test_gateway_projection(self):
        prefixes = [dict(id="a", prefix="10.0.0.0/24", gateway="10.0.0.1"),
                    dict(id="b", prefix="10.0.0.0/24", gateway="10.0.0.1"),
                    dict(id="c", prefix="2001:db8::/64", gateway="2001:db8::1"),
                    dict(id="d", prefix="10.0.0.0/24", gateway="10.0.0.255"),
                    dict(id="b", prefix="10.0.0.0/24", gateway="10.0.0.1")]
        items = [dict(id="1", subnet_id="a", address="10.0.0.1/24", status="released"),
                 dict(id="2", subnet_id="a", address="10.0.0.1", status="active"),
                 dict(id="3", subnet_id="a", address="bad"),
                 dict(id="4", subnet_id="c", address="2001:0db8:0:0::1"),
                 dict(id="5", subnet_id="foreign", address="10.0.0.1")]
        a, b = copy.deepcopy(items), copy.deepcopy(items)
        gateway_function(OLD, True)(a, prefixes)
        gateway_function(NEW)(b, prefixes)
        self.assertEqual(a, b)
        self.assertEqual(b[0]["status"], "active")
        self.assertNotIn("is_prefix_gateway", b[4])
        self.assertEqual(len(b), 6)

    def test_random_preview(self):
        for seed in range(10):
            rng = random.Random(seed)
            rows, groups = [], {}
            for i in range(120):
                p = f"10.{rng.randrange(12)}.{rng.randrange(12)}.0/24"
                space = rng.choice(["space-a", "space-b"])
                rows.append(existing(str(i), p, rng.choice([p, None]), space))
                groups[str(i)] = group(p, space, ips=[f"10.0.0.{rng.randrange(1, 32)}"])
            self.assertEqual(preview(OLD, groups, rows, [], candidates(groups)),
                             preview(NEW, groups, rows, [], candidates(groups)))


def benchmark():
    a, b = gateway_function(OLD, True), gateway_function(NEW)
    for count in (1000, 3000):
        prefixes = [dict(id=str(i), prefix=f"10.{i//256}.{i%256}.0/24",
                         gateway=f"10.{i//256}.{i%256}.1") for i in range(count)]
        items = [dict(id=f"{i}:{j}", subnet_id=str(i), address=f"10.{i//256}.{i%256}.{j}")
                 for i in range(count) for j in range(1, 11)]
        random.Random(42).shuffle(items)
        samples, outputs = [], []
        for fn in (a, b):
            times = []
            for _ in range(3):
                work = copy.deepcopy(items)
                start = time.perf_counter()
                fn(work, prefixes)
                times.append(time.perf_counter() - start)
            samples.append(statistics.median(times))
            outputs.append(work)
        assert outputs[0] == outputs[1]
        print(json.dumps(dict(case="gateway_projection", prefixes=count, ips=len(items),
                              old_seconds=samples[0], new_seconds=samples[1],
                              speedup=samples[0]/samples[1], identical=True)), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--benchmark", action="store_true")
    args = p.parse_args()
    if not unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(DifferentialTests)).wasSuccessful():
        raise SystemExit(1)
    if args.benchmark:
        benchmark()
