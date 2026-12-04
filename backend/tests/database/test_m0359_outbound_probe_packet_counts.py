import pytest

import database
from database.migrations.m0359_outbound_probe_packet_counts import upgrade


def test_m0359_adds_nullable_postgres_count_columns_and_constraint_idempotently(isolated_db):
    connection = database.get_db_connection()
    try:
        cursor = connection.cursor()
        upgrade(cursor, use_pg=True)
        upgrade(cursor, use_pg=True)
        connection.commit()

        columns = {
            str(row[0]): str(row[1])
            for row in cursor.execute(
                """SELECT column_name, data_type
                     FROM information_schema.columns
                    WHERE table_schema = current_schema()
                      AND table_name = 'outbound_probe_results'"""
            ).fetchall()
        }
        assert columns["packets_sent"] == "bigint"
        assert columns["packets_received"] == "bigint"

        constraints = {
            str(row[0])
            for row in cursor.execute(
                """SELECT constraint_name
                     FROM information_schema.table_constraints
                    WHERE table_schema = current_schema()
                      AND table_name = 'outbound_probe_results'"""
            ).fetchall()
        }
        assert "ck_outbound_probe_results_packet_counts" in constraints

        for row_id, sent, received in (
            ("packet-count-valid", 10, 9),
            ("packet-count-no-measurement", None, None),
            ("packet-count-zero-replies", 10, 0),
        ):
            cursor.execute(
                """INSERT INTO outbound_probe_results (
                       id, run_id, target_id, target_name, group_name, probe_type, sampled_at,
                       packets_sent, packets_received
                   ) VALUES (?, 'run', 'target', 'target', 'business', 'ICMP_PING', '2026-12-04T00:00:00Z', ?, ?)""",
                (row_id, sent, received),
            )
        connection.commit()

        for index, sent, received in (
            (1, None, 0),
            (2, 0, 0),
            (3, 4, 5),
            (4, 4, -1),
        ):
            cursor.execute("SAVEPOINT packet_count_check")
            with pytest.raises(Exception):
                cursor.execute(
                    """INSERT INTO outbound_probe_results (
                           id, run_id, target_id, target_name, group_name, probe_type, sampled_at,
                           packets_sent, packets_received
                       ) VALUES (?, 'run', 'target', 'target', 'business', 'ICMP_PING', '2026-12-04T00:00:00Z', ?, ?)""",
                    (f"packet-count-invalid-{index}", sent, received),
                )
            cursor.execute("ROLLBACK TO SAVEPOINT packet_count_check")
            cursor.execute("RELEASE SAVEPOINT packet_count_check")
    finally:
        connection.close()


def test_m0359_rejects_non_postgres_migration_mode(isolated_db):
    connection = database.get_db_connection()
    try:
        with pytest.raises(RuntimeError, match="requires PostgreSQL"):
            upgrade(connection.cursor(), use_pg=False)
    finally:
        connection.close()
