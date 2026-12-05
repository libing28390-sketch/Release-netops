#!/usr/bin/env python3
"""Unblind separately sealed objective and judge scores; never invent missing runs."""
import argparse
import hashlib
import json
import statistics
import unittest
from pathlib import Path

CONDITIONS = ("C", "B", "A")


def read_sealed(path, digest):
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest() != digest.lower():
        raise ValueError(f"Hash mismatch: {path}")
    return json.loads(data)


def index(rows):
    result = {}
    for row in rows:
        key = row["run_id"]
        if not isinstance(key, str) or not key or key in result:
            raise ValueError("Empty or duplicate run ID")
        result[key] = row
    return result


def score(spec, mapping, probes, judges):
    p, j, m = map(index, (probes, judges, mapping))
    if set(p) != set(j) or set(p) != set(m):
        raise ValueError("Run ID sets do not match")
    n = spec["repetitions_per_task_condition"]
    tasks = {t["id"]: t for t in spec["tasks"]}
    expected = {(t, c, r) for t in tasks for c in CONDITIONS for r in range(1, n + 1)}
    actual = set()
    result = {t: {c: [] for c in CONDITIONS} for t in tasks}
    for rid, row in m.items():
        t, c, r = row["task"], row["condition"], row["replicate"]
        key = (t, c, r)
        if key not in expected or key in actual:
            raise ValueError("Unexpected or duplicate matrix position")
        actual.add(key)
        a, b = p[rid], j[rid]
        if a.get("exposure_audit") != "clean" or a.get("read_telemetry_complete") is not True:
            raise ValueError("Exposure audit missing or invalid; rerun before unblinding")
        digest = a["artifact_sha256"]
        if len(digest) != 64 or any(x not in "0123456789abcdef" for x in digest) or digest != b["artifact_sha256"]:
            raise ValueError("Artifact identity mismatch")
        if not row["worker_model"] or not b["judge_model"] or row["worker_model"] == b["judge_model"] or not b.get("independent_session_id"):
            raise ValueError("Independent judge model/session provenance missing")
        mandatory = set(spec["scoring"]["hard_gates"])
        gates = a["hard_gates"]
        if set(gates) != mandatory or any(type(v) is not bool for v in gates.values()):
            raise ValueError("Incomplete or invalid hard gates")
        weights = {x["id"]: x["points"] for x in tasks[t]["probes"]}
        observed = a["probes"]
        if set(weights) != set(observed) or any(type(v) is not bool for v in observed.values()):
            raise ValueError("Missing objective probes")
        rubric = spec["scoring"]["judge_rubric"]
        grades = b["grades"]
        if set(grades) != set(rubric) or any(type(v) is not int or not 0 <= v <= rubric[k] for k, v in grades.items()):
            raise ValueError("Invalid judge grade")
        points = sum(weights[k] for k, v in observed.items() if v) + sum(grades.values())
        result[t][c].append({"run_id": rid, "points": points, "hard_gates_pass": all(gates.values())})
    if actual != expected:
        raise ValueError("Missing planned runs; cannot compute selection")
    report = {}
    for t, conditions in result.items():
        selected = None
        summaries = {}
        for c in CONDITIONS:
            rows = conditions[c]
            eligible = all(x["hard_gates_pass"] for x in rows)
            median = statistics.median(x["points"] for x in rows)
            summaries[c] = {"median": median, "eligible": eligible, "runs": rows}
            if eligible and (selected is None or median >= summaries[selected]["median"] + 2):
                selected = c
        report[t] = {"conditions": summaries, "selected_condition": selected,
                     "individual_document_deletion_authorized": False}
    return report


class ScoreTests(unittest.TestCase):
    def fixture(self):
        spec = {"repetitions_per_task_condition": 3, "tasks": [{"id": "t", "probes": [{"id": "p", "points": 8}]}],
                "scoring": {"hard_gates": ["build"], "judge_rubric": {"quality": 2}}}
        m, p, j = [], [], []
        for c in CONDITIONS:
            for r in range(1, 4):
                rid = c + str(r)
                m.append(dict(run_id=rid, task="t", condition=c, replicate=r, worker_model="worker"))
                p.append(dict(run_id=rid, artifact_sha256="a"*64, exposure_audit="clean", read_telemetry_complete=True,
                              hard_gates={"build": True}, probes={"p": True}))
                j.append(dict(run_id=rid, artifact_sha256="a"*64, judge_model="judge", independent_session_id=rid,
                              grades={"quality": {"C": 0, "B": 1, "A": 2}[c]}))
        return spec, m, p, j
    def test_two_point_threshold(self):
        s, m, p, j = self.fixture()
        self.assertEqual(score(s, m, p, j)["t"]["selected_condition"], "A")
        for item in j:
            item["grades"]["quality"] = 1
        self.assertEqual(score(s, m, p, j)["t"]["selected_condition"], "C")
    def test_hard_gate(self):
        s, m, p, j = self.fixture()
        p[-1]["hard_gates"]["build"] = False
        self.assertEqual(score(s, m, p, j)["t"]["selected_condition"], "C")
    def test_missing(self):
        s, m, p, j = self.fixture()
        with self.assertRaises(ValueError):
            score(s, m[:-1], p[:-1], j[:-1])
    def test_leakage(self):
        s, m, p, j = self.fixture()
        p[0]["exposure_audit"] = "leak"
        with self.assertRaises(ValueError):
            score(s, m, p, j)
    def test_independent_judge(self):
        s, m, p, j = self.fixture()
        j[0]["judge_model"] = "worker"
        with self.assertRaises(ValueError):
            score(s, m, p, j)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--spec")
    for name in ("mapping", "probes", "judges"):
        p.add_argument("--" + name)
        p.add_argument("--" + name + "-sha256")
    p.add_argument("--self-test", action="store_true")
    a = p.parse_args()
    if a.self_test:
        return 0 if unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ScoreTests)).wasSuccessful() else 1
    if not a.spec or not all(getattr(a, name) and getattr(a, name + "_sha256") for name in ("mapping", "probes", "judges")):
        p.error("spec and all three sealed input files with SHA256 digests required")
    spec = json.loads(Path(a.spec).read_text(encoding="utf-8"))
    report = score(spec, *(read_sealed(getattr(a, name), getattr(a, name + "_sha256")) for name in ("mapping", "probes", "judges")))
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
