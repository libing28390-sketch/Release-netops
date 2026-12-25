"""Normalize model output shared by the four structured analysis services."""
from __future__ import annotations
import json
from typing import Any

def parse_analysis_object(content: Any) -> dict[str, Any]:
    """Keep only JSON objects; callers retain the original text for fallback."""
    if not content:
        return {}
    try:
        text = content.strip().removeprefix("```json").removeprefix("```")
        loaded = json.loads(text.removesuffix("```").strip())
    except Exception:
        return {}
    return loaded if isinstance(loaded, dict) else {}

def coerce_str_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if item is not None and str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []

def coerce_dict_list(value: Any, *, text_key: str) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        if isinstance(item, dict):
            result.append(item)
        elif item is not None and str(item).strip():
            result.append({text_key: str(item).strip()})
    return result
