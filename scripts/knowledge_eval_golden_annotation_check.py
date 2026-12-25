"""Validate Knowledge Engine EVAL-008 reviewed answer and citation annotations."""
from __future__ import annotations
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts import knowledge_eval_fixtures as fixtures
DATASET_PATH = fixtures.DATASET_PATH
ANNOTATION_PATH = fixtures.EVAL_DIR / "eval-golden-annotations-v1.yaml"
MANIFEST_PATH = fixtures.EVAL_DIR / "eval-golden-annotations-v1.manifest.json"

def validate_annotations() -> dict[str, Any]:
    dataset = fixtures.load_mapping(DATASET_PATH)
    annotations = fixtures.load_mapping(ANNOTATION_PATH)
    assert annotations.get("schema_version") == 1
    assert annotations.get("status") == "frozen"
    assert annotations.get("workflow_version") == 1
    assert annotations.get("parent_dataset_id") == dataset.get("dataset_id")
    assert annotations.get("source_policy", {}).get("database") == "none"
    assert annotations.get("source_policy", {}).get("sqlite") == "not_used"
    assert annotations.get("workflow", {}).get("stages") == ["draft", "peer_review", "adjudication", "frozen"]
    assert annotations.get("workflow", {}).get("primary_annotator_must_differ_from_reviewer") is True
    rules = annotations.get("label_rules") or {}
    assert set(rules) == {"answer", "clarify", "no_match"}
    records = annotations.get("annotations") or []
    assert len(records) == 12
    assert len({str(record.get("annotation_id")) for record in records}) == len(records)
    parent_by_id = {str(case.get("id")): case for case in dataset.get("cases") or []}
    vendor_intent_counts: Counter[str] = Counter()
    citation_count = 0
    for record in records:
        case_id = str(record.get("case_id"))
        parent = parent_by_id.get(case_id)
        assert parent is not None
        assert parent.get("query_type") == "exact"
        assert parent.get("expected_outcome") == "answer"
        assert record.get("status") == "frozen"
        assert str(record.get("annotator")) and str(record.get("reviewer"))
        assert record.get("annotator") != record.get("reviewer")
        assert record.get("vendor") in fixtures.VENDORS
        assert record.get("vendor") == parent.get("vendor")
        assert record.get("intent") in fixtures.INTENTS
        assert record.get("intent") == parent.get("intent")
        golden_answer = str(record.get("golden_answer") or "").strip()
        assert golden_answer and len(golden_answer) <= 1000
        applicability = record.get("applicability") or {}
        for field in ("vendor", "product_model", "os_family", "software_train"):
            assert applicability.get(field) == parent.get(field), f"{case_id} applicability mismatch: {field}"
        assert applicability.get("release_relation") == parent.get("expected_version_relation")
        assert applicability.get("release") == parent.get("software_release")
        citations = record.get("citations") or []
        assert citations
        gold_ids = set(str(item) for item in parent.get("gold_document_ids") or [])
        for citation in citations:
            assert isinstance(citation, dict)
            assert str(citation.get("document_id")) in gold_ids
            assert str(citation.get("source_version")) == str(parent.get("software_train"))
            assert str(citation.get("locator") or "").startswith("fixture/")
            assert citation.get("claim_ids")
            assert citation.get("official") is True
            citation_count += 1
        fixtures.assert_no_secrets(record)
        vendor_intent_counts[f"{record['vendor']}:{record['intent']}"] += 1
    assert len(vendor_intent_counts) == 12
    assert set(vendor_intent_counts.values()) == {1}
    report = {
        "status": "PASS",
        "annotation_set_id": annotations["annotation_set_id"],
        "parent_dataset_id": dataset["dataset_id"],
        "annotation_count": len(records),
        "citation_count": citation_count,
        "vendor_intent_counts": dict(sorted(vendor_intent_counts.items())),
        "review_status_counts": dict(Counter(str(record.get("status")) for record in records)),
        **fixtures.provenance(DATASET_PATH, ANNOTATION_PATH, kind="annotation"),
    }
    fixtures.write_manifest(MANIFEST_PATH, report)
    return report

def main() -> None:
    print(json.dumps(validate_annotations(), ensure_ascii=False))
if __name__ == "__main__":
    main()
