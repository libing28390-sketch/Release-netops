"""Allow outbound probe runs to record missing connectivity evidence."""

VERSION = 366
NAME = "outbound_probe_unknown_measurements"


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("Outbound probe measurement states require PostgreSQL")
    cursor.execute("ALTER TABLE outbound_probe_results ALTER COLUMN success DROP NOT NULL")
    cursor.execute("ALTER TABLE outbound_probe_runs ALTER COLUMN availability_percent DROP NOT NULL")


def downgrade(cursor, use_pg: bool) -> None:
    # Older binaries can write booleans without reimposing constraints or
    # rewriting unknown samples as measured failures.
    pass
