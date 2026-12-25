import ipaddress
import logging
from collections import deque
from typing import Any, Dict, List, Optional, Set
from database.core import get_db_connection
_logger = logging.getLogger(__name__)

class GraphService:
    def get_graph(self, types_filter: Optional[List[str]] = None) -> Dict[str, List[Dict[str, Any]]]:
        """Build the Network Knowledge Graph (nodes and edges) from SSoT tables."""
        allowed = set(types_filter) if types_filter else None
        need = (lambda *ts: True) if allowed is None else (lambda *ts: any(t in allowed for t in ts))
        with get_db_connection() as conn:
            devices = conn.execute("SELECT id, hostname, ip_address, platform, status, sn, model, version FROM devices").fetchall() if need("device") else []
            interfaces = conn.execute(
                "SELECT id, device_id, interface_name, name_display, description, interface_type, "
                "admin_status, oper_status, mac_address, speed, vrf_id, switchport_mode, access_vlan, native_vlan, allowed_vlans FROM interfaces"
            ).fetchall() if need("interface", "device", "vlan", "vrf", "ip_address", "route", "endpoint") else []
            vlans = conn.execute("SELECT id, vlan_id, name, status FROM vlans").fetchall() if need("vlan") else []
            vrfs = conn.execute("SELECT id, vrf_name, rd, description FROM vrfs").fetchall() if need("vrf") else []
            prefixes = conn.execute("SELECT id, prefix, gateway, description, status, name, vrf_id FROM prefixes").fetchall() if need("prefix") else []
            ips = conn.execute("SELECT id, subnet_id, address, device_id, interface_name, status, description, vrf_id, interface_id FROM ip_addresses").fetchall() if need("ip_address") else []
            routes = conn.execute("SELECT id, device_id, vrf_name, destination, next_hop, outgoing_interface, protocol, metric FROM route_table WHERE active = 1").fetchall() if need("route") else []
            endpoints = conn.execute("SELECT id, ip, mac, hostname, vendor, switch_id, switch_port, vlan, vrf, is_active FROM network_endpoints WHERE is_active = 1").fetchall() if need("endpoint") else []
            links = conn.execute("SELECT id, link_key, source_device_id, source_interface_id, source_port, target_device_id, target_interface_id, target_port, discovery_source, status FROM topology_links").fetchall() if need("interface") else []
        nodes: List[Dict[str, Any]] = []
        edges: List[Dict[str, Any]] = []
        added_nodes: Set[str] = set()
        def add_node(node_id: str, node_type: str, name: str, properties: Dict[str, Any]) -> None:
            if allowed is not None and node_type not in allowed:
                return
            if node_id not in added_nodes:
                nodes.append({"id": node_id, "type": node_type, "name": name, "label": name, "properties": properties})
                added_nodes.add(node_id)
        def add_edge(source: str, target: str, edge_type: str, properties: Optional[Dict[str, Any]] = None) -> None:
            if allowed is not None and (source not in added_nodes or target not in added_nodes):
                return
            edges.append({"source": source, "target": target, "type": edge_type, "properties": properties or {}})
        for d in devices:
            add_node(f"device:{d['id']}", "device", d["hostname"] or d["id"], {
                "ip_address": d["ip_address"] or "", "platform": d["platform"] or "",
                "vendor": d["sn"] or "", "model": d["model"] or "",
                "version": d["version"] or "", "status": d["status"] or "active",
            })
        interface_lookup: Dict[tuple, Any] = {}
        for i in interfaces:
            add_node(f"interface:{i['id']}", "interface", i["name_display"] or i["interface_name"], {
                "description": i["description"] or "", "interface_type": i["interface_type"] or "physical",
                "admin_status": i["admin_status"] or "down", "oper_status": i["oper_status"] or "down",
                "mac_address": i["mac_address"] or "", "speed": i["speed"] or 0.0,
            })
            interface_lookup[(i["device_id"], i["interface_name"].lower())] = i["id"]
            if i["name_display"]:
                interface_lookup[(i["device_id"], i["name_display"].lower())] = i["id"]
        for v in vlans:
            add_node(f"vlan:{v['vlan_id']}", "vlan", v["name"] or f"VLAN {v['vlan_id']}", {  "vlan_id": v["vlan_id"], "status": v["status"] or "active", })
        for vr in vrfs:
            add_node(f"vrf:{vr['vrf_name']}", "vrf", vr["vrf_name"], {  "rd": vr["rd"] or "", "description": vr["description"] or "", })
        for p in prefixes:
            add_node(f"prefix:{p['prefix']}", "prefix", p["prefix"], {
                "status": p["status"] or "active", "name": p["name"] or "",
                "gateway": p["gateway"] or "", "description": p["description"] or "",
            })
        for ip_ent in ips:
            add_node(f"ip:{ip_ent['address']}", "ip_address", ip_ent["address"], {  "status": ip_ent["status"] or "active", "description": ip_ent["description"] or "", })
        for r in routes:
            add_node(f"route:{r['device_id']}:{r['destination']}", "route", r["destination"], {
                "vrf": r["vrf_name"] or "default", "next_hop": r["next_hop"] or "",
                "outgoing_interface": r["outgoing_interface"] or "",
                "protocol": r["protocol"] or "static", "metric": r["metric"] or 0,
            })
        for e in endpoints:
            add_node(f"endpoint:{e['mac']}", "endpoint", e["ip"] or e["mac"], {
                "ip": e["ip"] or "", "mac": e["mac"], "hostname": e["hostname"] or "",
                "vendor": e["vendor"] or "", "vlan": e["vlan"] or "", "vrf": e["vrf"] or "",
            })
        for i in interfaces:
            iid = f"interface:{i['id']}"
            add_edge(f"device:{i['device_id']}", iid, "HAS_INTERFACE")
            vlan_ids = {v for v in (i["access_vlan"], i["native_vlan"]) if v}
            if i["allowed_vlans"]:
                vlan_ids.update(int(v.strip()) for v in str(i["allowed_vlans"]).split(",") if v.strip().isdigit())
            for vid in vlan_ids:
                add_edge(iid, f"vlan:{vid}", "MEMBER_OF_VLAN")
            if i["vrf_id"]:
                add_edge(iid, f"vrf:{i['vrf_id']}", "IN_VRF")
        for l in links:
            src_id = l["source_interface_id"] or interface_lookup.get((l["source_device_id"], l["source_port"].lower())) or f"{l['source_device_id']}:{l['source_port']}"
            tgt_id = l["target_interface_id"] or interface_lookup.get((l["target_device_id"], l["target_port"].lower())) or f"{l['target_device_id']}:{l['target_port']}"
            add_edge(f"interface:{src_id}", f"interface:{tgt_id}", "LINKED_TO", {  "discovery_source": l["discovery_source"] or "lldp", "status": l["status"] or "up", })
        prefix_nets = []
        for p in prefixes:
            try:
                prefix_nets.append((f"prefix:{p['prefix']}", ipaddress.ip_network(p["prefix"], strict=False)))
            except ValueError:
                pass
        for ip_ent in ips:
            if ip_ent["device_id"] and ip_ent["interface_name"]:
                intf_id = ip_ent["interface_id"] or interface_lookup.get((ip_ent["device_id"], ip_ent["interface_name"].lower())) or f"{ip_ent['device_id']}:{ip_ent['interface_name']}"
                add_edge(f"interface:{intf_id}", f"ip:{ip_ent['address']}", "ASSIGNED_IP")
            if prefix_nets:
                try:
                    ip_addr = ipaddress.ip_address(ip_ent["address"])
                    for pid, pnet in prefix_nets:
                        if ip_addr in pnet:
                            add_edge(f"ip:{ip_ent['address']}", pid, "MEMBER_OF_PREFIX")
                except ValueError:
                    pass
        prefix_nets.sort(key=lambda x: x[1].prefixlen)
        for idx, (cid, cnet) in enumerate(prefix_nets):
            for pid, pnet in prefix_nets[:idx]:
                if cnet.subnet_of(pnet) and cnet != pnet:
                    add_edge(pid, cid, "PARENT_OF_PREFIX")
                    break
        for r in routes:
            rnode = f"route:{r['device_id']}:{r['destination']}"
            add_edge(f"device:{r['device_id']}", rnode, "HAS_ROUTE")
            if r["next_hop"] and r["next_hop"].replace(".", "").isdigit():
                add_edge(rnode, f"ip:{r['next_hop']}", "NEXT_HOP_IP")
            if r["outgoing_interface"]:
                intf_id = interface_lookup.get((r["device_id"], r["outgoing_interface"].lower())) or f"{r['device_id']}:{r['outgoing_interface']}"
                add_edge(rnode, f"interface:{intf_id}", "OUTGOING_INTERFACE")
        for e in endpoints:
            if e["switch_id"] and e["switch_port"]:
                intf_id = interface_lookup.get((e["switch_id"], e["switch_port"].lower())) or f"{e['switch_id']}:{e['switch_port']}"
                add_edge(f"endpoint:{e['mac']}", f"interface:{intf_id}", "CONNECTED_TO")
        return {"nodes": nodes, "edges": edges}
    def find_path(self, source_id: str, target_id: str) -> List[Dict[str, Any]]:
        """Find shortest network path between two node IDs using O(V+E) BFS."""
        graph = self.get_graph()
        node_by_id = {n["id"]: n for n in graph["nodes"]}
        adj: Dict[str, List[tuple[str, Dict[str, Any]]]] = {}
        for edge in graph["edges"]:
            s, t = edge["source"], edge["target"]
            adj.setdefault(s, []).append((t, edge))
            adj.setdefault(t, []).append((s, edge))
        queue: deque[str] = deque([source_id])
        parent: Dict[str, Optional[tuple[str, Dict[str, Any]]]] = {source_id: None}
        while queue:
            curr = queue.popleft()
            if curr == target_id:
                chain: List[tuple[str, Optional[Dict[str, Any]]]] = []
                cur = curr
                while cur is not None:
                    prev = parent[cur]
                    if prev is None:
                        chain.append((cur, None))
                        break
                    chain.append((cur, prev[1]))
                    cur = prev[0]
                chain.reverse()
                result: List[Dict[str, Any]] = []
                for nid, edge_obj in chain:
                    if edge_obj is not None:
                        result.append({"type": "edge", "data": edge_obj})
                    nobj = node_by_id.get(nid)
                    if nobj is not None:
                        result.append({"type": "node", "data": nobj})
                return result
            for neighbor, edge in adj.get(curr, ()):
                if neighbor not in parent:
                    parent[neighbor] = (curr, edge)
                    queue.append(neighbor)
        return []
