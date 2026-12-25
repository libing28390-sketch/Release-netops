"""Offline fixture contracts shared by the Knowledge Engine evaluation gates."""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
from typing import Any
import yaml
EVAL_DIR = Path(__file__).resolve().parents[1] / "docs" / "knowledge-engine" / "eval"
DATASET_PATH = EVAL_DIR / "eval-query-dataset-v1.yaml"
VENDORS = {"Huawei", "Cisco"}
INTENTS = {"vlan", "interface", "ospf", "ssh", "ntp", "route"}
SENSITIVE_MARKERS = ("sk-", "api_key", "apikey", "password", "secret", "bearer ", "authorization:")

def assert_no_secrets(record: dict[str, Any]) -> None:
    rendered = json.dumps(record, ensure_ascii=False).lower()
    assert not any(marker in rendered for marker in SENSITIVE_MARKERS)

def load_mapping(path: Path) -> dict[str, Any]:
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(value, dict), f"{path.name} must contain a mapping"
    return value

def load_coverage(dataset_path: Path, coverage_path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    dataset = load_mapping(dataset_path)
    coverage = load_mapping(coverage_path)
    assert coverage.get("schema_version") == 1
    assert coverage.get("status") == "frozen"
    assert coverage.get("parent_dataset_id") == dataset.get("dataset_id")
    assert coverage.get("source_policy", {}).get("database") == "none"
    assert coverage.get("source_policy", {}).get("sqlite") == "not_used"
    return dataset, coverage

def provenance(dataset_path: Path, child_path: Path, *, kind: str = "coverage") -> dict[str, Any]:
    return {
        "dataset_sha256": hashlib.sha256(dataset_path.read_bytes()).hexdigest(),
        f"{kind}_sha256": hashlib.sha256(child_path.read_bytes()).hexdigest(),
        "database": "none",
        "sqlite": "not_used",
        "external_network": "not_used",
        "secrets": False,
    }

def write_manifest(path: Path, report: dict[str, Any]) -> None:
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

def emit_report(path: Path, report: dict[str, Any]) -> None:
    write_manifest(path, report)
    print(json.dumps(report, ensure_ascii=False))
