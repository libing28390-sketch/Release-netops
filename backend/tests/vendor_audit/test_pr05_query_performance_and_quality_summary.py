"""PR-05 (PERF-01) PostgreSQL verification for C-03 (VLAN O(1) SQL + scoped interface counts) and R-08 (no summary truncation)."""

from __future__ import annotations

import uuid

from services import cmdb_service, rack_data_quality_service, rack_service


def _uid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


class _SqlTracker:
    """Transparent DB connection proxy recording executed SQL statements."""

    def __init__(self, conn):
        self._conn = conn
        self.queries: list[str] = []

    def execute(self, statement, params=None):
        self.queries.append(str(statement))
        if params is None:
            return self._conn.execute(statement)
        return self._conn.execute(statement, params)

    def __getattr__(self, name):
        return getattr(self._conn, name)


def test_pr05_c03_vlan_details_sql_count_is_constant_not_linear(isolated_db):
    """C-03: list_vlans(include_details=True) must execute O(1) SQL regardless of VLAN count."""
    conn = isolated_db["module"].get_db_connection()
    try:
        site_small = cmdb_service.create_site(conn, site_name=_uid("vlan-small"))
        site_large = cmdb_service.create_site(conn, site_name=_uid("vlan-large"))

        dev_small = _uid("dev-s")
        dev_large = _uid("dev-l")
        for did, sid, ip in ((dev_small, site_small["id"], "10.90.1.1"), (dev_large, site_large["id"], "10.90.2.1")):
            conn.execute(
                """INSERT INTO devices (id, hostname, ip_address, platform, status, site_id, tenant_id)
                   VALUES (?, ?, ?, 'huawei_vrp', 'online', ?, 'tenant-default')""",
                (did, did, ip, sid),
            )

        # Seed 5 VLANs in site_small and 25 VLANs in site_large, each with ARP + MAC rows.
        for count, sid, did in ((5, site_small["id"], dev_small), (25, site_large["id"], dev_large)):
            for idx in range(1, count + 1):
                vid = 100 + idx
                cmdb_service.create_vlan(conn, vlan_id=vid, name=f"V{vid}", site_id=sid)
                conn.execute(
                    """INSERT INTO arp_table (id, device_id, ip_address, mac_address, vlan_id, interface_name, last_updated)
                       VALUES (?, ?, ?, ?, ?, ?, '2026-01-01T00:00:00+00:00')""",
                    (_uid("arp"), did, f"10.{count}.{idx}.10", f"00:11:22:33:{count:02x}:{idx:02x}", vid, f"Vlanif{vid}"),
                )
                conn.execute(
                    """INSERT INTO mac_table (id, device_id, mac_address, vlan_id, interface_name, last_updated)
                       VALUES (?, ?, ?, ?, ?, '2026-01-01T00:00:00+00:00')""",
                    (_uid("mac"), did, f"00:11:22:33:{count:02x}:{idx:02x}", vid, f"GE1/0/{idx}"),
                )
        conn.commit()

        tracker_small = _SqlTracker(conn)
        res_small = cmdb_service.list_vlans(
            tracker_small, site_id=site_small["id"], include_details=True, device_scoped=True
        )
        tracker_large = _SqlTracker(conn)
        res_large = cmdb_service.list_vlans(
            tracker_large, site_id=site_large["id"], include_details=True, device_scoped=True
        )

        # Before PR-05: 25 VLANs executed 60+ MORE queries than 5 VLANs (3 per VLAN).
        # After PR-05: SQL execute count is identical (O(1))!
        assert len(tracker_large.queries) == len(tracker_small.queries), (
            f"SQL count grew with VLAN count: 5 VLANs={len(tracker_small.queries)}, "
            f"25 VLANs={len(tracker_large.queries)}"
        )
        assert len(res_small) == 5
        assert len(res_large) == 25
        # Verify ARP/MAC detail rows are still populated accurately.
        assert all(row.get("arp_count", 0) >= 1 and row.get("mac_count", 0) >= 1 for row in res_large)
    finally:
        conn.close()


def test_pr05_c03_scoped_interface_counts_preserve_aliases_and_avoid_full_scan(isolated_db):
    """C-03: list_cmdb_devices and list_resource_search query interfaces only for scoped/paged device IDs."""
    conn = isolated_db["module"].get_db_connection()
    try:
        site_a = cmdb_service.create_site(conn, site_name=_uid("intf-sa"))
        site_b = cmdb_service.create_site(conn, site_name=_uid("intf-sb"))

        dev_a = _uid("dev-a")
        dev_b = _uid("dev-b")
        for did, sid, ip in ((dev_a, site_a["id"], "10.91.1.1"), (dev_b, site_b["id"], "10.91.2.1")):
            conn.execute(
                """INSERT INTO devices (id, hostname, ip_address, platform, status, site_id, tenant_id)
                   VALUES (?, ?, ?, 'huawei_vrp', 'online', ?, 'tenant-default')""",
                (did, did, ip, sid),
            )
        # dev_a has two aliases for the same port (GE1/0/1 & GigabitEthernet1/0/1) plus GE1/0/2 => 2 distinct identities.
        for idx, name in enumerate(("GE1/0/1", "GigabitEthernet1/0/1", "GE1/0/2"), start=1):
            conn.execute(
                "INSERT INTO interfaces (id, device_id, interface_name) VALUES (?, ?, ?)",
                (_uid(f"ifa{idx}"), dev_a, name),
            )
        for idx in range(1, 6):
            conn.execute(
                "INSERT INTO interfaces (id, device_id, interface_name) VALUES (?, ?, ?)",
                (_uid(f"ifb{idx}"), dev_b, f"GE1/0/{idx}"),
            )
        conn.commit()

        tracker = _SqlTracker(conn)
        devices = cmdb_service.list_cmdb_devices(tracker, site_ids=(site_a["id"],))
        assert [d["id"] for d in devices] == [dev_a]
        assert devices[0]["interface_count"] == 2, "Interface alias normalization must collapse GE1/0/1 and GigabitEthernet1/0/1"
        intf_queries = [q for q in tracker.queries if "FROM interfaces" in q]
        assert intf_queries and all("WHERE device_id IN (" in q for q in intf_queries), (
            f"Expected scoped WHERE device_id IN (...) query, got: {intf_queries}"
        )

        tracker_search = _SqlTracker(conn)
        res = cmdb_service.list_resource_search(tracker_search, site_ids=(site_a["id"],), page=1, page_size=10)
        assert [item["device_id"] for item in res["items"]] == [dev_a]
        assert res["items"][0]["interface_count"] == 2
        search_intf_queries = [q for q in tracker_search.queries if "FROM interfaces" in q]
        assert search_intf_queries and all("WHERE device_id IN (" in q for q in search_intf_queries)
    finally:
        conn.close()


def test_pr05_r08_quality_summary_has_no_500_row_truncation(isolated_db):
    """R-08: rack_data_quality_service.summarize must aggregate all rows in SQL without 500-row truncation."""
    conn = isolated_db["module"].get_db_connection()
    try:
        site = cmdb_service.create_site(conn, site_name=_uid("qual-site"))
        rack = rack_service.create_rack(
            conn, name=_uid("qual-rack"), site_id=site["id"], total_u=42, rack_code=_uid("QR")
        )
        # Insert 520 issues (510 open, 10 resolved) directly linked to this rack.
        for idx in range(520):
            status = "open" if idx < 510 else "resolved"
            severity = "error" if idx < 300 else "warning"
            code = "U_CONFLICT" if idx < 300 else "UNKNOWN_HEIGHT"
            conn.execute(
                """INSERT INTO rack_data_quality_issues (
                       id, entity_type, entity_id, issue_code, severity,
                       details_json, status, detected_at
                   ) VALUES (?, 'rack', ?, ?, ?, '{}', ?, '2026-01-01T00:00:00+00:00')""",
                (_uid(f"qi{idx}"), rack["id"], code, severity, status),
            )
        conn.commit()

        summary = rack_data_quality_service.summarize(conn, rack_id=rack["id"])
        assert summary["total"] == 520
        assert summary["open"] == 510
        assert summary["by_code"] == {"U_CONFLICT": 300, "UNKNOWN_HEIGHT": 220}
        assert summary["by_severity"] == {"error": 300, "warning": 220}
    finally:
        conn.close()
