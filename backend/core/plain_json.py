"""Preserve FastAPI conversion unless a read response is already plain JSON."""
from math import isfinite
from fastapi.responses import JSONResponse

def _plain_json(value, depth: int | None) -> bool:
    if depth is not None:
        if depth < 0:
            return False
        depth -= 1
    kind = type(value)
    if value is None or kind is str or kind is int or kind is bool:
        return True
    if kind is float:
        return isfinite(value)
    if kind is dict:
        return all( type(k) is str and not k.startswith('_sa') and _plain_json(v, depth)  for k, v in value.items())
    return kind is list and all(_plain_json(v, depth) for v in value)

def plain_json_response(payload, response, *, max_depth: int | None = None):
    # Direct calls, response overrides, cookies and headers need the original path.
    if response is None or response.status_code is not None or response.raw_headers:
        return payload
    try:
        plain = _plain_json(payload, max_depth)
    except RecursionError:
        return payload
    return JSONResponse(payload) if plain else payload
