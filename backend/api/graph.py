from typing import Optional
from fastapi import APIRouter, Body, HTTPException, Query
from core.rbac import require_role
from services.graph_service import GraphService
router = APIRouter()

@router.get('/graph')
def api_get_graph( types: Optional[str] = Query(None, description="Comma-separated list of node types to filter, e.g. device,interface"),  _user=require_role('Operator'),):
    types_list = [t.strip().lower() for t in types.split(",")] if types else None
    return GraphService().get_graph(types_filter=types_list)

@router.get('/graph/search')
def api_search_graph( q: str = Query(..., min_length=1, description="Query string matching name, IP, MAC, hostname, or description"),  _user=require_role('Operator'),):
    query = str(q).strip().lower()
    graph = GraphService().get_graph()
    matched = [
        node for node in graph["nodes"]
        if query in str(node.get("id", "")).lower()
        or query in str(node.get("name", "")).lower()
        or any(val and query in str(val).lower() for val in (node.get("properties") or {}).values())
    ]
    return {"query": q, "results_count": len(matched), "nodes": matched}

@router.post('/graph/path')
def api_find_graph_path(
    source: str = Body(..., embed=True, description="Source node ID, e.g. endpoint:00:11:22:33:44:55"),
    target: str = Body(..., embed=True, description="Target node ID, e.g. device:core-switch-01"),
    _user=require_role('Operator'),
):
    path = GraphService().find_path(source, target)
    if not path:
        raise HTTPException( status_code=404,  detail=f"No path found in Network Knowledge Graph between source '{source}' and target '{target}'",)
    return {"source": source, "target": target, "hops_count": len(path) // 2 + 1, "path": path}
