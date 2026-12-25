"""Lightweight versioned schema-migration runner with squashed-baseline support.

Historical migrations ``m0002`` through ``m0364`` have been consolidated into
``backend/database/baseline_schema.sql`` + ``baseline_seeds.json`` and are
represented by ``m0364_squashed_baseline``.

* Fresh databases apply ``m0001_baseline`` and ``m0364_squashed_baseline``
  (recording version 1 and 364).
* Existing latest-version production databases that already carry tracking rows
  ``1..364`` in ``schema_migrations`` upgrade smoothly: historical versions
  strictly below ``SQUASHED_UP_TO`` are recognized as superseded rather than
  unknown, while any unknown version above the squashed baseline still fails
  closed under ``strict_history=True``.
* New incremental migrations start from ``m0365_*`` onward.
"""
from __future__ import annotations
import hashlib
import importlib
import importlib.abc
import importlib.machinery
import json
import logging
import pkgutil
import re
import sys
import types
from dataclasses import dataclass
from datetime import datetime, timezone
logger = logging.getLogger(__name__)
_TRACKING_TABLE = "schema_migrations"
SQUASHED_BASELINE_VERSION = 364
_LEGACY_MIGRATION_RE = re.compile(r"^m(\d{4})_([a-zA-Z0-9_]+)$")

class MigrationHistoryError(RuntimeError):
    """Raised when the recorded migration history cannot be reconciled safely."""

@dataclass(frozen=True)
class MigrationPlan:
    """Read-only plan used by fresh installs and repeatable upgrades."""
    fresh_install: bool
    discovered_versions: tuple[int, ...]
    applied_versions: tuple[int, ...]
    pending_versions: tuple[int, ...]
    unknown_applied_versions: tuple[int, ...]
    name_drift: tuple[tuple[int, str, str], ...]
    @property
    def safe(self) -> bool:
        return not self.unknown_applied_versions and not self.name_drift
    def safe_for(self, *, strict_history: bool) -> bool:
        """Return whether this plan may run under the requested history mode."""
        return not self.name_drift and (not strict_history or not self.unknown_applied_versions)

def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _ensure_tracking_table(cursor) -> None:
    cursor.execute(
        f"""
        CREATE TABLE IF NOT EXISTS {_TRACKING_TABLE} (
            version    INTEGER PRIMARY KEY,
            name       TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )
        """
    )

def get_applied_records(conn) -> dict[int, str]:
    """Return the tracked version/name map without mutating migration state."""
    cursor = conn.cursor()
    _ensure_tracking_table(cursor)
    conn.commit()
    rows = cursor.execute(f"SELECT version, name FROM {_TRACKING_TABLE}").fetchall()
    return {int(row[0]): str(row[1]) for row in rows}

def _squashed_upper_bound(discovered: dict[int, object]) -> int | None:
    bounds = [ int(getattr(mod, "SQUASHED_UP_TO"))  for mod in discovered.values()  if getattr(mod, "SQUASHED_UP_TO", None) is not None]
    return max(bounds) if bounds else None

def build_migration_plan(conn, use_pg: bool | None = None) -> MigrationPlan:
    """Build a deterministic fresh/upgrade plan before executing any module."""
    if use_pg is None:
        from ..core import _USE_PG as use_pg  # type: ignore
    if not use_pg:
        raise MigrationHistoryError("Schema migrations require PostgreSQL")
    migrations = discover_migrations()
    discovered = {int(module.VERSION): module for module in migrations}
    if len(discovered) != len(migrations):
        raise MigrationHistoryError("Duplicate migration versions discovered")
    records = get_applied_records(conn)
    squashed_up_to = _squashed_upper_bound(discovered)
    unknown_candidates = set(records) - set(discovered)
    if squashed_up_to is not None:
        # Historical versions 2..(squashed_up_to - 1) recorded on existing prod
        # databases are superseded by the squashed baseline; unknown versions
        # above squashed_up_to still fail closed.
        unknown_candidates = { v for v in unknown_candidates if not (1 < v < squashed_up_to)}
    unknown = tuple(sorted(unknown_candidates))
    drift_entries = []
    for version in sorted(set(records) & set(discovered)):
        module = discovered[version]
        expected_name = str(getattr(module, "NAME", ""))
        legacy_names = getattr(module, "LEGACY_NAMES", ())
        if isinstance(legacy_names, str):
            legacy_names = (legacy_names,)
        accepted_names = {expected_name, *(str(name) for name in legacy_names)}
        if records[version] not in accepted_names:
            drift_entries.append((version, records[version], expected_name))
    drift = tuple(drift_entries)
    if records and 1 not in records:
        drift = drift + ((1, "<missing>", str(getattr(discovered.get(1), "NAME", "baseline"))),)
    pending = tuple(sorted(set(discovered) - set(records)))
    return MigrationPlan(
        fresh_install=not records,
        discovered_versions=tuple(sorted(discovered)),
        applied_versions=tuple(sorted(records)),
        pending_versions=pending,
        unknown_applied_versions=unknown,
        name_drift=drift,
    )

def discover_migrations() -> list:
    """Import every ``mNNNN_*`` module in this package, sorted by VERSION."""
    found = []
    seen_versions: dict[int, str] = {}
    for mod_info in pkgutil.iter_modules(__path__):
        name = mod_info.name
        if not name.startswith("m") or "_" not in name:
            continue
        version_part = name[1:].split("_", 1)[0]
        if not version_part.isdigit():
            continue
        module = importlib.import_module(f"{__name__}.{name}")
        if not hasattr(module, "VERSION") or not hasattr(module, "upgrade"):
            logger.warning("Skipping malformed migration module: %s", name)
            continue
        version = int(module.VERSION)
        if version in seen_versions:
            raise RuntimeError( f"Duplicate migration VERSION {version} in '{name}' and "  f"'{seen_versions[version]}'")
        seen_versions[version] = name
        found.append(module)
    found.sort(key=lambda m: int(m.VERSION))
    return found

def get_applied_versions(conn) -> set[int]:
    return set(get_applied_records(conn))

def run_migrations( conn,  use_pg: bool | None = None,  *,  strict_history: bool = False,) -> int:
    """Apply all pending migrations in version order.

    Returns the number of migrations applied. Never raises: a failing migration
    is logged, rolled back, and halts higher-version migrations for this run.
    """
    if use_pg is None:
        from ..core import _USE_PG as use_pg  # type: ignore
    try:
        plan = build_migration_plan(conn, use_pg)
    except Exception as exc:
        logger.error("[migrations] Planning failed: %s", exc, exc_info=True)
        return 0
    if not plan.safe_for(strict_history=strict_history):
        logger.error( "[migrations] Unsafe history (strict=%s): unknown=%s name_drift=%s; no migration applied",  strict_history,  plan.unknown_applied_versions,  plan.name_drift,)
        return 0
    logger.info( "[migrations] Plan fresh=%s applied=%d pending=%s",  plan.fresh_install,  len(plan.applied_versions),  plan.pending_versions,)
    migrations_by_version = {int(module.VERSION): module for module in discover_migrations()}
    cursor = conn.cursor()
    applied = set(plan.applied_versions)
    count = 0
    for version in plan.pending_versions:
        module = migrations_by_version[version]
        version = int(module.VERSION)
        name = getattr(module, "NAME", getattr(module, "__name__", "<migration>"))
        if version in applied:
            continue
        try:
            module.upgrade(cursor, use_pg)
            cursor.execute( f"INSERT INTO {_TRACKING_TABLE} (version, name, applied_at) VALUES (?, ?, ?)",  (version, name, _utc_now_iso()),)
            conn.commit()
            count += 1
            logger.info("[migrations] Applied %04d_%s", version, name)
        except Exception as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            logger.error( "[migrations] FAILED %04d_%s: %s — halting further migrations.",  version,  name,  exc,  exc_info=True,)
            break
    return count

def _make_squashed_stub(fullname: str, version: int, name: str) -> types.ModuleType:
    """Lightweight compatibility stub for squashed historical migration imports."""
    mod = types.ModuleType(fullname)
    mod.__file__ = __file__
    mod.VERSION = version
    mod.NAME = name
    mod.SQUASHED = True
    def _noop_upgrade(cursor, use_pg: bool = True) -> None:  # noqa: ARG001
        return None
    def _noop_downgrade(cursor, use_pg: bool = True) -> None:  # noqa: ARG001
        return None
    def _checksum(value) -> str:
        raw = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()
    mod.upgrade = _noop_upgrade
    mod.downgrade = _noop_downgrade
    mod._checksum = _checksum
    return mod

class _SquashedMigrationFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Resolve squashed historical ``m0002..m0364`` imports as idempotent no-ops."""
    _PREFIXES = ("database.migrations.", "backend.database.migrations.")
    def find_spec(self, fullname: str, path=None, target=None):  # noqa: ARG002
        for prefix in self._PREFIXES:
            if fullname.startswith(prefix):
                leaf = fullname[len(prefix):]
                match = _LEGACY_MIGRATION_RE.match(leaf)
                if match and "." not in leaf:
                    version = int(match.group(1))
                    if 1 < version <= SQUASHED_BASELINE_VERSION:
                        return importlib.machinery.ModuleSpec(fullname, self)
        return None
    def create_module(self, spec):
        leaf = spec.name.rsplit(".", 1)[-1]
        match = _LEGACY_MIGRATION_RE.match(leaf)
        assert match is not None
        return _make_squashed_stub(spec.name, int(match.group(1)), match.group(2))
    def exec_module(self, module):
        return None
if not any(isinstance(f, _SquashedMigrationFinder) for f in sys.meta_path):
    # Append at the end so real physical migration files ALWAYS take precedence.
    sys.meta_path.append(_SquashedMigrationFinder())

def __getattr__(name: str):
    match = _LEGACY_MIGRATION_RE.match(name)
    if match:
        version = int(match.group(1))
        if 1 < version <= SQUASHED_BASELINE_VERSION:
            fullname = f"{__name__}.{name}"
            mod = sys.modules.get(fullname)
            if mod is None:
                mod = _make_squashed_stub(fullname, version, match.group(2))
                sys.modules[fullname] = mod
            return mod
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
