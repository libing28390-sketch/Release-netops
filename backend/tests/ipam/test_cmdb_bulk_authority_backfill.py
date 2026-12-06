"""Native PostgreSQL regressions for set-based CMDB authority backfill."""
from database import get_db_connection
from services import cmdb_service


def test_bulk_authority_backfill_is_unambiguous_and_idempotent(isolated_db, monkeypatch):
    # Shadow application tables on this connection only. The fixtures represent
    # legacy states including duplicate names, even when current schema prevents
    # creating them through ordinary CRUD.
    monkeypatch.setattr(cmdb_service, "get_field_authority_quality", lambda conn: {})
    with get_db_connection() as conn:
        try:
            conn.execute("CREATE TEMP TABLE devices (id text, site text, site_id text)")
            conn.execute("CREATE TEMP TABLE sites (id text, site_code text, site_name text)")
            conn.execute("CREATE TEMP TABLE interfaces (id text, device_id text, interface_name text)")
            conn.execute("CREATE TEMP TABLE ip_addresses (id text, device_id text, interface_name text, interface_id text, revision integer)")
            conn.execute("""CREATE TEMP TABLE topology_links (id text, source_device_id text,
                source_port text, source_interface_id text, target_device_id text,
                target_port text, target_interface_id text)""")
            conn.execute("""INSERT INTO sites VALUES
                ('s1','unique','unique'), ('s2','ambiguous','x'), ('s3','y','ambiguous')""")
            conn.execute("""INSERT INTO devices VALUES
                ('d1','unique',NULL), ('d2','ambiguous',''), ('d3','missing',NULL),
                ('d4','unique','keep'), ('d5','','')""")
            conn.execute("""INSERT INTO interfaces VALUES
                ('i1','d1','Gi1'), ('i2','d1','Gi2'), ('i3','d1','Gi2'),
                ('i4','d2','Gi1'), ('i5','d1','')""")
            conn.execute("""INSERT INTO ip_addresses VALUES
                ('a1','d1','Gi1',NULL,7), ('a2','d1','Gi2','',8),
                ('a3','d2','Gi1','keep',9), ('a4','d1','missing',NULL,10),
                ('a5','d1','',NULL,11)""")
            conn.execute("""INSERT INTO topology_links VALUES
                ('l1','d1','Gi1',NULL,'d2','Gi1',''),
                ('l2','d1','Gi2',NULL,'d2','Gi1','keep'),
                ('l3','d1','',NULL,'d2','missing',NULL)""")
            conn.commit()
            result = cmdb_service.backfill_field_authority(conn)
            assert result["updated"] == {
                "devices_site_id": 1, "ip_addresses_interface_id": 1,
                "topology_source_interface_id": 1, "topology_target_interface_id": 1,
            }
            assert [tuple(r) for r in conn.execute("SELECT id,site_id FROM devices ORDER BY id").fetchall()] == [
                ("d1","s1"), ("d2",""), ("d3",None), ("d4","keep"), ("d5","")]
            assert [tuple(r) for r in conn.execute("SELECT id,interface_id,revision FROM ip_addresses ORDER BY id").fetchall()] == [
                ("a1","i1",8), ("a2","",8), ("a3","keep",9), ("a4",None,10), ("a5",None,11)]
            assert [tuple(r) for r in conn.execute("SELECT id,source_interface_id,target_interface_id FROM topology_links ORDER BY id").fetchall()] == [
                ("l1","i1","i4"), ("l2",None,"keep"), ("l3",None,None)]
            assert all(v == 0 for v in cmdb_service.backfill_field_authority(conn)["updated"].values())
        finally:
            conn.rollback()
            conn.execute("DROP TABLE IF EXISTS pg_temp.topology_links, pg_temp.ip_addresses, pg_temp.interfaces, pg_temp.devices, pg_temp.sites")
            conn.commit()
