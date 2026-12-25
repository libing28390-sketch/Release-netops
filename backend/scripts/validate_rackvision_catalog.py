"""Validate generated RackVision catalog invariants in CI or a release build."""
from __future__ import annotations
import argparse
import json
from pathlib import Path

VALID_STATUSES = {"draft", "review", "approved", "deprecated"}
VALID_MOUNT_REFS = {
    "rack_u1_floor",
    "center_full_depth",
    "front_rail",
    "rear_rail",
    "floor",
    "wall",
    "anchor_origin",
}
VALID_WIDTH_CLASSES = {
    "full_19in",
    "half_width",
    "rack_600",
    "rack_800",
    "open_frame",
    "module",
    "facility",
}
VALID_AIRFLOWS = {
    "front_to_back",
    "back_to_front",
    "side_to_side",
    "downflow",
    "upflow",
    "none",
}
VALID_SLOT_KINDS = {
    "lpu", "mpu", "sfu", "subslot", "nim_ehwic", "pic", "psu", "fan",
    "drive_bay", "pcie", "ocp_nic", "blade", "ctrl", "nic_bay", "cassette",
    "ups_power_mod", "ups_bypass", "ups_ctrl", "battery_shelf", "battery_cell",
    "odf_tray", "door_front", "door_rear_l", "door_rear_r", "roof_fan",
    "pdu_0u", "cable_duct", "mccb_bay", "hmi_bay", "blank",
}
V3_OPTIONAL_FIELDS = {
    "asset_version",
    "mount_reference",
    "floor_offset_y",
    "width_class",
    "airflow_direction",
    "slot_schema_version",
    "accepted_fru_keys",
    "lod_paths",
    "front_image_path",
    "rear_image_path",
}


def _validate_fru_catalog(root: Path, registry_keys: set[str], issues: list[str]) -> tuple[int, set[str]]:
    fru_path = root / "fru_catalog.json"
    if not fru_path.exists():
        return 0, set()
    data = json.loads(fru_path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        if data.get("schema_version") not in {"3.1", "3.0"}:
            issues.append(f"fru_catalog.json has unexpected schema_version: {data.get('schema_version')}")
        frus = data.get("frus")
    elif isinstance(data, list):
        frus = data
    else:
        issues.append("fru_catalog.json must be an object with 'frus' list or a list")
        return 0, set()
    if not isinstance(frus, list):
        issues.append("fru_catalog.json 'frus' must be a list")
        return 0, set()
    seen_keys: set[str] = set()
    for item in frus:
        if not isinstance(item, dict):
            issues.append("fru_catalog.json entries must be objects")
            continue
        fkey = str(item.get("fru_key") or "")
        if not fkey or fkey != fkey.lower() or " " in fkey:
            issues.append(f"invalid fru_key (must be non-empty snake_case): {fkey!r}")
            continue
        if fkey in seen_keys:
            issues.append(f"duplicate fru_key in fru_catalog.json: {fkey}")
        seen_keys.add(fkey)
        if not fkey.startswith("fru_"):
            issues.append(f"fru_key must start with 'fru_': {fkey}")
        fru_type = item.get("fru_type")
        if fru_type is not None and fru_type != fkey[4:]:
            issues.append(f"fru_type mismatch for {fkey}: {fru_type!r} != {fkey[4:]!r}")
        slot_kind = str(item.get("slot_kind") or "")
        if slot_kind not in VALID_SLOT_KINDS:
            issues.append(f"invalid slot_kind for {fkey}: {slot_kind!r}")
        status = str(item.get("status") or "")
        if status not in VALID_STATUSES:
            issues.append(f"invalid status for FRU {fkey}: {status!r}")
        if status == "approved" and not item.get("glb_path"):
            issues.append(f"approved FRU has no glb_path: {fkey}")
        mount_ref = item.get("mount_reference")
        if mount_ref is not None and mount_ref != "anchor_origin":
            issues.append(f"FRU {fkey} mount_reference must be 'anchor_origin', got {mount_ref!r}")
        for host_key in item.get("compatible_host_keys") or []:
            if host_key not in registry_keys:
                issues.append(f"FRU {fkey} references unknown compatible_host_key: {host_key}")
        host_slots = item.get("host_slots") or {}
        if not isinstance(host_slots, dict):
            issues.append(f"FRU {fkey} host_slots must be an object")
        else:
            for host_key, slot_list in host_slots.items():
                if host_key not in registry_keys:
                    issues.append(f"FRU {fkey} host_slots references unknown host: {host_key}")
                if not isinstance(slot_list, list) or not all(isinstance(s, str) and s for s in slot_list):
                    issues.append(f"FRU {fkey} host_slots[{host_key}] must be a list of non-empty slot IDs")
        lod_paths = item.get("lod_paths")
        if lod_paths is not None and not isinstance(lod_paths, dict):
            issues.append(f"FRU {fkey} lod_paths must be an object")
    return len(frus), seen_keys


def _validate_registry_v3_fields(entry: dict, fru_keys: set[str], issues: list[str]) -> None:
    key = str(entry.get("asset_key") or "")
    has_v3 = any(k in entry for k in V3_OPTIONAL_FIELDS)
    if not has_v3:
        return
    mount_ref = entry.get("mount_reference")
    if mount_ref is not None and mount_ref not in VALID_MOUNT_REFS:
        issues.append(f"invalid mount_reference for {key}: {mount_ref!r}")
    floor_off = entry.get("floor_offset_y")
    if floor_off is not None and not isinstance(floor_off, (int, float)):
        issues.append(f"floor_offset_y must be numeric for {key}")
    width_class = entry.get("width_class")
    if width_class is not None and width_class not in VALID_WIDTH_CLASSES:
        issues.append(f"invalid width_class for {key}: {width_class!r}")
    airflow = entry.get("airflow_direction")
    if airflow is not None and airflow not in VALID_AIRFLOWS:
        issues.append(f"invalid airflow_direction for {key}: {airflow!r}")
    accepted = entry.get("accepted_fru_keys")
    if accepted is not None:
        if not isinstance(accepted, list):
            issues.append(f"accepted_fru_keys must be a list for {key}")
        elif fru_keys:
            for fk in accepted:
                if fk not in fru_keys:
                    issues.append(f"asset {key} accepted_fru_keys references unknown FRU: {fk}")
    lod_paths = entry.get("lod_paths")
    if lod_paths is not None:
        if not isinstance(lod_paths, dict):
            issues.append(f"lod_paths must be an object for {key}")
        else:
            for tier, p in lod_paths.items():
                if tier not in {"lod1", "lod2"}:
                    issues.append(f"unexpected lod_paths tier {tier!r} for {key}")
                if p is not None and not isinstance(p, str):
                    issues.append(f"lod_paths.{tier} must be string or null for {key}")
    for img_key in ("front_image_path", "rear_image_path"):
        val = entry.get(img_key)
        if val is not None and not isinstance(val, str):
            issues.append(f"{img_key} must be string or null for {key}")
    ver = entry.get("asset_version")
    if ver is not None and (not isinstance(ver, str) or not ver.strip()):
        issues.append(f"asset_version must be non-empty string or null for {key}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--catalog-dir", type=Path, default=Path("assets/catalog"))
    args = parser.parse_args()
    root = args.catalog_dir
    manifest = json.loads((root / "catalog_manifest.json").read_text(encoding="utf-8"))
    summary = json.loads((root / "catalog_summary.json").read_text(encoding="utf-8"))
    network = json.loads((root / "network_devices.json").read_text(encoding="utf-8"))
    rack_assets = json.loads((root / "rack_assets.json").read_text(encoding="utf-8"))
    cables = json.loads((root / "cables_optics.json").read_text(encoding="utf-8"))
    priorities = json.loads((root / "modeling_priorities.json").read_text(encoding="utf-8"))
    registry = json.loads((root / "asset_registry.json").read_text(encoding="utf-8"))
    mapping = json.loads((root / "model_mapping.json").read_text(encoding="utf-8"))
    issues: list[str] = []
    if summary.get("sheet_index") != 0 or not summary.get("rows"):
        issues.append("catalog_summary.json must preserve the workbook explanation/KPI sheet")
    if manifest.get("summary", {}).get("records") != len(summary.get("rows") or []):
        issues.append("catalog summary count does not match manifest")
    expected_network = manifest["sheets"]["network_devices"]["records"]
    expected_mapping = manifest["registry"]["exact_sku_mappings"]
    if expected_network != 120 or expected_mapping != 120:
        issues.append("the reviewed workbook must contain 120 network exact-SKU rows/mappings")
    if len(mapping) != expected_mapping:
        issues.append("model_mapping.json count does not match manifest")
    for name, records in (
        ("network_devices", network),
        ("rack_assets", rack_assets),
        ("cables_optics", cables),
        ("modeling_priorities", priorities),
    ):
        expected = manifest["sheets"][name]["records"]
        if not isinstance(records, list) or len(records) != expected:
            issues.append(f"{name}.json count does not match manifest")
    network_keys = [str(item.get("catalog_key") or "") for item in network]
    if any(not key for key in network_keys) or len(network_keys) != len(set(network_keys)):
        issues.append("network device catalog keys must be present and unique")
    registry_keys = [str(item.get("asset_key") or "") for item in registry]
    if not all(registry_keys) or len(registry_keys) != len(set(registry_keys)):
        issues.append("asset registry keys must be present and unique")
    mapping_pairs = [
        (str(item.get("vendor") or "").casefold(), str(item.get("exact_model") or "").casefold())
        for item in mapping
    ]
    if any(not vendor or not model for vendor, model in mapping_pairs):
        issues.append("every model mapping requires vendor and exact_model")
    if len(mapping_pairs) != len(set(mapping_pairs)):
        issues.append("vendor/exact_model mappings must be unique")
    for entry in registry:
        status = str(entry.get("status") or "")
        if status not in VALID_STATUSES:
            issues.append(f"invalid registry status for {entry.get('asset_key')}")
        if status == "approved" and not entry.get("glb_path"):
            issues.append(f"approved asset has no glb_path: {entry.get('asset_key')}")
    fru_count, fru_keys = _validate_fru_catalog(root, set(registry_keys), issues)
    for entry in registry:
        _validate_registry_v3_fields(entry, fru_keys, issues)
    if issues:
        for issue in issues:
            print(f"ERROR: {issue}")
        return 1
    out = {
        "valid": True,
        "network_devices": len(network),
        "rack_assets": len(rack_assets),
        "cables_optics": len(cables),
        "modeling_priorities": len(priorities),
        "registry_entries": len(registry),
        "mappings": len(mapping),
    }
    if fru_count:
        out["fru_entries"] = fru_count
    print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
