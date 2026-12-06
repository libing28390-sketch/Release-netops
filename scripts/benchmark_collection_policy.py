#!/usr/bin/env python3
"""Compare baseline and current collection-policy decisions in isolation."""
import argparse
import json
import random
import statistics
import subprocess
import time
from pathlib import Path
from typing import Any

BASE = "05733f659735e21f74165f5b6b14257e764162a5"
SOURCE = "backend/services/collection_plan_service.py"


def load(source):
    constants = source[source.index("COLLECTORS = ("):source.index("_BULK_PRESET_TEMPLATES =")]
    functions = source[source.index("def _as_bool("):source.index("def explicit_collector_override(")]
    ns = {"Any": Any, "json": json}
    exec(compile(constants + "\n" + functions, SOURCE, "exec"), ns)
    return ns["resolve_collection_plan"], ns["should_collect"], ns["COLLECTORS"]


def fixtures():
    rng = random.Random(42)
    roles = ["router", "Core Switch", "aggregation", "access", "server", "virtual-machine",
             "firewall", "Wireless AC", "L3 Switch", "", None, "unknown", "storage", "load-balancer"]
    platforms = ["linux", "h3c_comware", "huawei_vrp", "cisco_ios", "windows", "", None, "esxi"]
    templates = ["role_default", "basic", "layer2_switch", "layer3_gateway", "firewall", "wireless", "custom", "invalid"]
    policies = [None, "", "bad", "[]", {}, {"arp": "enabled", "vlan": False},
                {"collectors": {"arp": "sometimes", "future": 1}}, {"collectors": []}]
    devices = []
    for role in roles:
        for platform in platforms:
            for template in templates:
                for has_svi in (False, True):
                    policy = {"template": template, "collectors": {"routes": rng.choice([True, False, "enabled", 0, None]),
                              "prefix_projection": rng.choice([True, False]), "future": True}}
                    devices.append(dict(role=role, platform=platform, _has_svi=has_svi,
                                        collection_policy_json=json.dumps(policy)))
    for i in range(1200):
        devices.append(dict(role=rng.choice(roles), platform=rng.choice(platforms),
                            _has_svi=rng.choice([True, False]), collection_policy_json=rng.choice(policies)))
    return devices


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--benchmark", action="store_true")
    args = parser.parse_args()
    old, old_check, collectors = load(subprocess.check_output(["git", "show", BASE + ":" + SOURCE], encoding="utf-8"))
    new, new_check, current = load(Path(SOURCE).read_text(encoding="utf-8"))
    assert collectors == current
    devices = fixtures()
    for d in devices:
        assert old(d) == new(d), d
        for collector in (*collectors, "unknown"):
            assert old_check(d, collector) == new_check(d, collector), (d, collector)
    # The returned policy must not share mutable data across calls.
    first = new(devices[0])
    first["effective"]["arp"] = not first["effective"]["arp"]
    assert new(devices[0]) == old(devices[0])
    print(json.dumps(dict(case="collection_policy_differential", devices=len(devices),
                          decisions=len(devices)*(len(collectors)+1), identical=True)), flush=True)
    if args.benchmark:
        times = []
        for fn in (old, new):
            samples = []
            for _ in range(5):
                start = time.perf_counter()
                for d in devices:
                    fn(d)
                samples.append(time.perf_counter() - start)
            times.append(statistics.median(samples))
        print(json.dumps(dict(case="collection_policy_cpu", devices=len(devices),
                              old_seconds=times[0], new_seconds=times[1],
                              speedup=times[0]/times[1], identical=True)), flush=True)


if __name__ == "__main__":
    main()
