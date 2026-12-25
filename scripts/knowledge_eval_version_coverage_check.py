"""Validate Knowledge Engine EVAL-004 version-state coverage offline."""
from __future__ import annotations
import sys
from collections import Counter
from pathlib import Path
from typing import Any
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts import knowledge_eval_fixtures as fixtures
DATASET_PATH = fixtures.DATASET_PATH
COVERAGE_PATH = fixtures.EVAL_DIR / "eval-version-coverage-v1.yaml"
MANIFEST_PATH = fixtures.EVAL_DIR / "eval-version-coverage-v1.manifest.json"
EXPECTED_CLASSES = {"specified", "unspecified", "conflict", "unknown"}

def _assert_parent_cases(cases: list[dict[str, Any]], spec: dict[str, Any]) -> None:
    assert len(cases) == int(spec["case_count"]) == 12
    expected_relation = str(spec["expected_version_relation"])
    expected_outcome = str(spec["expected_outcome"])
    expected_citation = bool(spec["citation_required"])
    for case in cases:
        assert case.get("expected_version_relation") == expected_relation
        assert case.get("expected_outcome") == expected_outcome
        assert bool(case.get("citation_required")) is expected_citation
        fixtures.assert_no_secrets(case)
        if expected_relation == "exact":
            assert case.get("software_release")
            assert case.get("gold_document_ids")
        elif expected_relation == "unspecified":
            assert case.get("software_release") is None
            assert case.get("gold_document_ids")
        elif expected_relation == "conflict":
            assert case.get("software_release") is not None
            assert not case.get("gold_document_ids")

def validate_versions() -> dict[str, Any]:
    dataset, coverage = fixtures.load_coverage(DATASET_PATH, COVERAGE_PATH)
    classes = coverage.get("classes") or []
    assert {str(item.get("class_id")) for item in classes} == EXPECTED_CLASSES
    assert len(classes) == 4
    parent_cases = dataset.get("cases") or []
    parent_ids = {str(case.get("id")) for case in parent_cases}
    class_counts: Counter[str] = Counter()
    unknown_vendor_intent: Counter[str] = Counter()
    unknown_ids: set[str] = set()
    for spec in classes:
        class_id = str(spec["class_id"])
        if class_id != "unknown":
            assert spec.get("source") == "parent_dataset"
            query_type = str(spec["parent_query_type"])
            matching = [case for case in parent_cases if case.get("query_type") == query_type]
            _assert_parent_cases(matching, spec)
            class_counts[class_id] = len(matching)
            continue
        assert spec.get("source") == "eval_fixture"
        unknown_cases = spec.get("cases") or []
        assert len(unknown_cases) == int(spec["case_count"]) == 12
        for case in unknown_cases:
            case_id = str(case.get("id"))
            assert case_id and case_id not in parent_ids and case_id not in unknown_ids
            unknown_ids.add(case_id)
            vendor = str(case.get("vendor"))
            intent = str(case.get("intent"))
            assert vendor in fixtures.VENDORS and intent in fixtures.INTENTS
            requested = str(case.get("requested_version") or "")
            supported = {str(item) for item in case.get("supported_versions") or []}
            assert requested and requested not in supported
            assert str(case.get("expected_version_relation", "unknown")) == "unknown"
            assert str(case.get("expected_outcome", "no_match")) == "no_match"
            assert case.get("gold_document_ids", []) == []
            assert case.get("citation_required", False) is False
            query = str(case.get("query", ""))
            assert requested.lower() in query.lower()
            assert "version" in query.lower()
            fixtures.assert_no_secrets(case)
            unknown_vendor_intent[f"{vendor}:{intent}"] += 1
        class_counts[class_id] = len(unknown_cases)
    assert set(class_counts.values()) == {12}
    assert len(unknown_vendor_intent) == 12
    assert set(unknown_vendor_intent.values()) == {1}
    return {
        "status": "PASS",
        "coverage_id": coverage["coverage_id"],
        "parent_dataset_id": dataset["dataset_id"],
        "class_counts": dict(sorted(class_counts.items())),
        "unknown_vendor_intent_counts": dict(sorted(unknown_vendor_intent.items())),
        "unknown_case_ids": sorted(unknown_ids),
        **fixtures.provenance(DATASET_PATH, COVERAGE_PATH),
    }

def main() -> None:
    fixtures.emit_report(MANIFEST_PATH, validate_versions())
if __name__ == "__main__":
    main()
