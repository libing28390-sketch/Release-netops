from __future__ import annotations

from api import grafana_metrics, health
from core import metrics
from database import core


def test_pg_connection_records_explicit_transaction_completion_metrics() -> None:
    class RawConnection:
        def commit(self):
            return None

        def rollback(self):
            return None

    before = core.get_pg_transaction_metrics_snapshot()
    connection = core._PgRawConnection(RawConnection())

    connection.commit()
    connection.rollback()

    after = core.get_pg_transaction_metrics_snapshot()
    assert after["commit"]["success"]["count"] == before["commit"]["success"]["count"] + 1
    assert after["rollback"]["success"]["count"] == before["rollback"]["success"]["count"] + 1
    assert after["commit"]["success"]["duration_seconds_sum"] >= before["commit"]["success"]["duration_seconds_sum"]


def test_metrics_endpoint_reuses_pg_pool_state_and_exports_transaction_metrics(monkeypatch) -> None:
    class Result:
        def fetchone(self):
            return (1,)

    class Connection:
        def execute(self, sql, _params=()):
            if sql.strip() == "SELECT 1":
                return Result()
            raise RuntimeError("optional source unavailable")

        def close(self):
            return None

    monkeypatch.setattr(grafana_metrics, "get_db_connection", lambda: Connection())
    monkeypatch.setattr(health, "_get_db_pool_status", lambda: {
        "active": 3,
        "max": 16,
        "overflow_active": 1,
        "overflow_max": 4,
    })
    monkeypatch.setattr(metrics.metrics_registry, "get_metrics", lambda: {
        "event_loop_lag_max_seconds": 0.03,
        "event_loop_lag_sample_count": 5,
    })
    monkeypatch.setattr(core, "get_pg_transaction_metrics_snapshot", lambda: {
        "commit": {
            "success": {"count": 2, "duration_seconds_sum": 0.125},
            "error": {"count": 1, "duration_seconds_sum": 0.05},
        },
        "rollback": {
            "success": {"count": 4, "duration_seconds_sum": 0.4},
            "error": {"count": 0, "duration_seconds_sum": 0.0},
        },
    })

    body = grafana_metrics._build_grafana_metrics()[0].decode("utf-8")

    assert "nexora_pg_pool_connections_active 3" in body
    assert "nexora_pg_pool_connections_max 16" in body
    assert "nexora_pg_pool_overflow_connections_active 1" in body
    assert 'nexora_pg_transaction_finishes_total{operation="commit",outcome="success"} 2' in body
    assert 'nexora_pg_transaction_finishes_total{operation="rollback",outcome="success"} 4' in body
    assert 'nexora_pg_transaction_finish_duration_seconds_sum{operation="commit",outcome="success"} 0.125' in body
    assert "nexora_backend_event_loop_lag_max_seconds 0.03" in body
    assert "nexora_backend_event_loop_lag_sample_count 5" in body
