"""Read existing Huawei and H3C NQA and Cisco IP SLA echo instances over SNMP."""
from __future__ import annotations
import argparse
import asyncio
import ipaddress
import logging
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from database import get_db_connection
from services import snmp_service
from services.snmp_collection_policy_service import SNMP_COLLECTION_TIMEOUT_SECONDS
from services.wan_link_service import _now, _sample_time
logger = logging.getLogger(__name__)
_UPTIME = "1.3.6.1.2.1.1.3.0"
_HUAWEI = "1.3.6.1.4.1.2011.5.25.111"
_CISCO = "1.3.6.1.4.1.9.9.42.1.2"
_H3C_STATS = "1.3.6.1.4.1.25506.8.3.1.11.1"
_H3C_START = f"{_H3C_STATS}.10"
_PING_CONTROL_TYPE = "1.3.6.1.2.1.80.1.2.1.16"
_PING_ICMP_ECHO = "1.3.6.1.2.1.80.3.1"
_DEVICE_CLOCK = "1.3.6.1.2.1.25.1.2.0"
_FRESH_SECONDS = 120
_ADAPTERS = {"huawei_icmp", "h3c_icmp", "cisco_echo"}

def _instance_index(adapter: str, instance: str) -> str:
    if adapter == "cisco_echo" and instance.isascii() and instance.isdecimal() and 0 < int(instance) <= 2147483647:
        return str(int(instance))
    if adapter in {"huawei_icmp", "h3c_icmp"}:
        parts = instance.split("/")
        if len(parts) == 2 and all(part.isascii() and part.isprintable() and 0 < len(part) <= 32 for part in parts):
            return ".".join(str(value) for part in parts for value in (len(part), *part.encode("ascii")))
    raise ValueError("Expected a Cisco operation number or an owner/test instance")

def _oids(adapter: str, instance: str) -> dict[str, str]:
    index = _instance_index(adapter, instance)
    if adapter == "cisco_echo":
        return {
            "kind": f"{_CISCO}.1.1.4.{index}",
            "protocol": f"{_CISCO}.2.1.1.{index}",
            "target": f"{_CISCO}.2.1.2.{index}",
            "rtt": f"{_CISCO}.10.1.1.{index}",
            "outcome": f"{_CISCO}.10.1.2.{index}",
            "sequence": f"{_CISCO}.10.1.5.{index}",
        }
    return {
        "kind": f"{_HUAWEI}.2.1.1.4.{index}",
        "time_unit": f"{_HUAWEI}.2.2.1.83.{index}",
        "sequence": f"{_HUAWEI}.2.3.1.8.{index}",
        "target": f"{_HUAWEI}.4.1.1.20.{index}.0.0",
        "received": f"{_HUAWEI}.4.1.1.21.{index}.0.0",
        "sent": f"{_HUAWEI}.4.1.1.22.{index}.0.0",
        "outcome": f"{_HUAWEI}.4.1.1.25.{index}.0.0",
        "rtt": f"{_HUAWEI}.4.1.1.26.{index}.0.0",
    }

def _integer(value) -> int | None:
    text = str(value).strip() if value is not None else ""
    return int(text) if text.isascii() and text.isdecimal() and len(text) <= 12 else None

def _address(value):
    try:
        text = str(value)
        return ipaddress.ip_address(bytes.fromhex(text[2:]) if text.startswith("0x") else text)
    except ValueError:
        return None

def _snmp_datetime(value) -> datetime | None:
    try:
        raw = value if isinstance(value, bytes) else bytes.fromhex(value.removeprefix("0x"))
        if len(raw) not in (8, 11) or raw[7] > 9:
            return None
        zone = None
        if len(raw) == 11:
            direction, hours, minutes = raw[8:]
            if direction not in (ord("+"), ord("-")) or hours > 13 or minutes > 59:
                return None
            offset = timedelta(hours=hours, minutes=minutes)
            zone = timezone(offset if direction == ord("+") else -offset)
        return datetime(int.from_bytes(raw[:2], "big"), *raw[2:7], raw[7] * 100_000, tzinfo=zone)
    except (AttributeError, TypeError, ValueError):
        return None

def _h3c_window_age(start: datetime, interval: int, device_clock: datetime | None, now: datetime) -> float | None:
    if device_clock and (start.tzinfo is None) == (device_clock.tzinfo is None):
        return (device_clock - start).total_seconds() - interval
    if start.tzinfo is not None:
        return (now - start).total_seconds() - interval
    return None

async def _read_h3c_statistics(host, credential, port: int, version: str, bindings: list[dict]) -> list[dict]:
    # One bounded walk discovers the indices for all bound instances on the device.
    starts = defaultdict(list)
    for suffix, raw_start in await snmp_service._snmp_bulk_walk_complete( host, credential, _H3C_START, port, version=version, timeout=8, max_rows=1024,):
        index, _, sequence = suffix.rpartition(".")
        start = _snmp_datetime(raw_start)
        if start is not None and _integer(sequence) not in (None, 0):
            starts[index].append((sequence, start))
    def fields(index: str, sequence: str) -> dict[str, str]:
        return { name: f"{_H3C_STATS}.{column}.{index}.{sequence}"  for name, column in (("target", 3), ("rtt", 6), ("received", 7), ("sent", 8), ("start", 10), ("interval", 11))}
    instances = {}
    requested = {_UPTIME, _DEVICE_CLOCK}
    binary = {_DEVICE_CLOCK}
    for binding in bindings:
        index = _instance_index("h3c_icmp", binding["instance_id"])
        # The newest statistics row can still be accumulating probes.
        candidates = sorted(starts[index], key=lambda entry: entry[1].replace(tzinfo=None), reverse=True)[:2]
        kind_oid = f"{_PING_CONTROL_TYPE}.{index}"
        specs = [(sequence, start, fields(index, sequence)) for sequence, start in candidates]
        instances[index] = (kind_oid, specs)
        requested.add(kind_oid)
        for _, _, spec in specs:
            requested.update(spec.values())
            binary.update((spec["start"], spec["target"]))
    rows = await snmp_service.coalesced_get_many_versioned( host, credential, sorted(requested), port, version, consumer="wan_nqa_h3c", binary_oids=frozenset(binary),)
    now = _now()
    uptime = snmp_service.parse_snmp_uptime_seconds(rows.get(_UPTIME))
    device_clock = _snmp_datetime(rows.get(_DEVICE_CLOCK))
    failures = getattr(rows, "failed_oids", frozenset())
    results = []
    for binding in bindings:
        kind_oid, specs = instances[_instance_index("h3c_icmp", binding["instance_id"])]
        kind = str(rows.get(kind_oid) or "").lstrip(".")
        result = {"status": "unsupported_or_incomplete"}
        if uptime is None or kind_oid in failures:
            result = {"status": "read_error"}
        elif kind == _PING_ICMP_ECHO:
            for sequence, walked_start, spec in specs:
                if failures.intersection(spec.values()):
                    result = {"status": "read_error"}
                    break
                start = _snmp_datetime(rows.get(spec["start"]))
                interval = _integer(rows.get(spec["interval"]))
                if start != walked_start or not interval:
                    continue
                age = _h3c_window_age(start, interval, device_clock, now)
                if age is None or not 0 <= age <= _FRESH_SECONDS:
                    continue
                if _address(rows.get(spec["target"])) != _address(binding["target_ip"]):
                    result = {"status": "target_mismatch"}
                    break
                sent, received = (_integer(rows.get(spec[name])) for name in ("sent", "received"))
                if not sent or received is None or received > sent:
                    break
                result = {
                    "status": "observed", "sequence": int(sequence), "uptime": uptime,
                    "observed_at": now, "sampled_at": now - timedelta(seconds=age),
                    "outcome": "reply" if received else "timeout",
                    "rtt_ms": _integer(rows.get(spec["rtt"])) if received else None,
                    "packet_loss_percent": round((sent - received) / sent * 100, 2),
                }
                break
        results.append(result)
    return results

def _normalize(adapter: str, values: dict) -> dict | None:
    sequence = _integer(values.get("sequence"))
    target = _address(values.get("target"))
    if sequence is None or not target:
        return None
    outcome = _integer(values.get("outcome"))
    if adapter == "cisco_echo":
        if _integer(values.get("kind")) != 1 or _integer(values.get("protocol")) != 2 or outcome not in (1, 3, 4):
            return None
        rtt = _integer(values.get("rtt")) if outcome != 4 else None
        if outcome != 4 and rtt is None:
            return None
        return {"sequence": sequence, "target": target, "outcome": "timeout" if outcome == 4 else "reply",  "rtt_ms": rtt, "packet_loss_percent": None}
    sent, received = _integer(values.get("sent")), _integer(values.get("received"))
    if _integer(values.get("kind")) != 6 or outcome != 1 or not sent or received is None or received > sent:
        return None
    rtt = _integer(values.get("rtt"))
    unit = _integer(values.get("time_unit"))
    rtt_ms = rtt / (1000 if unit == 1 else 1) if received and rtt is not None and unit in (1, 2) else None
    return {"sequence": sequence, "target": target, "outcome": "reply" if received else "timeout",
            "rtt_ms": rtt_ms, "packet_loss_percent": round((sent - received) / sent * 100, 2)}

def bind_instance(*, tenant_id: str, link_id: str, adapter: str, instance: str, target: str) -> str:
    if adapter not in _ADAPTERS:
        raise ValueError("Unsupported NQA adapter")
    _instance_index(adapter, instance)
    instance = str(int(instance)) if adapter == "cisco_echo" else instance
    target_ip = str(ipaddress.ip_address(target))
    conn = get_db_connection()
    try:
        endpoint = conn.execute(
            """SELECT e.id, e.device_id, e.measurement_binding_version FROM wan_link_endpoints e
               JOIN wan_links l ON l.id = e.link_id AND l.tenant_id = e.tenant_id
               JOIN devices d ON d.id = e.device_id AND COALESCE(d.tenant_id, 'tenant-default') = e.tenant_id
               WHERE l.id = ? AND l.tenant_id = ? AND e.side = 'A'
                 AND e.endpoint_type = 'managed' AND e.device_id IS NOT NULL FOR UPDATE OF e""",
            (link_id, tenant_id),
        ).fetchone()
        if not endpoint:
            raise ValueError("Circuit has no managed A endpoint in the specified tenant")
        if not conn.execute("SELECT id FROM devices WHERE id = ? FOR UPDATE", (endpoint["device_id"],)).fetchone():
            raise ValueError("Circuit A endpoint device is unavailable")
        if conn.execute( "SELECT COUNT(*) FROM wan_nqa_bindings WHERE device_id = ?", (endpoint["device_id"],),).fetchone()[0] >= 32:
            raise ValueError("Device has reached the read-only NQA polling budget")
        binding_id = f"nqa-{uuid.uuid4().hex}"
        conn.execute(
            """INSERT INTO wan_nqa_bindings
                   (id, tenant_id, link_id, endpoint_id, endpoint_version, device_id, adapter, instance_id, target_ip)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?::inet)""",
            (binding_id, tenant_id, link_id, endpoint["id"], endpoint["measurement_binding_version"],  endpoint["device_id"], adapter, instance, target_ip),
        )
        conn.commit()
        return binding_id
    finally:
        conn.close()

async def _read_device(device: dict, bindings: list[dict], semaphore: asyncio.Semaphore) -> list[dict]:
    from services.snmp_collection_policy_service import is_snmp_collection_enabled
    from services.vault_service import resolve_collector_credentials
    h3c_bindings = [binding for binding in bindings if binding["adapter"] == "h3c_icmp"]
    echo_bindings = [binding for binding in bindings if binding["adapter"] != "h3c_icmp"]
    h3c_results_by_id = {}
    async with semaphore:
        try:
            profile = (await asyncio.to_thread(resolve_collector_credentials, device) or {}).get("snmp") or {}
            if not profile.get("configured") or not is_snmp_collection_enabled(device):
                return [{"status": "collection_unavailable"} for _ in bindings]
            host = str(profile.get("server") or device.get("ip_address") or "").strip()
            port = int(profile.get("port") or 161)
            version = str(profile.get("version") or "2c")
            credential = profile if snmp_service._normalize_snmp_version(version) == "3" else str(profile.get("community") or "")
            if not host or not credential or not 1 <= port <= 65535:
                return [{"status": "collection_unavailable"} for _ in bindings]
            if h3c_bindings:
                try:
                    h3c_results = await _read_h3c_statistics(host, credential, port, version, h3c_bindings)
                except Exception as exc:
                    logger.warning("H3C NQA statistics read failed (%s)", type(exc).__name__)
                    h3c_results = [{"status": "read_error"} for _ in h3c_bindings]
                h3c_results_by_id = {binding["id"]: result for binding, result in zip(h3c_bindings, h3c_results)}
            if not echo_bindings:
                return [h3c_results_by_id[binding["id"]] for binding in bindings]
            specs = [_oids(b["adapter"], b["instance_id"]) for b in echo_bindings]
            requested = [_UPTIME, *(oid for spec in specs for oid in spec.values())]
            rows = await snmp_service.coalesced_get_many_versioned( host, credential, requested, port, version, consumer="wan_nqa_echo", binary_oids=frozenset(spec["target"] for spec in specs),)
            # Keep the closing sequence/sysUpTime.0 bracket uncoalesced so mid-read rollover detection stays live.
            sequences = await snmp_service._snmp_get_many_versioned( host, credential, [_UPTIME, *(spec["sequence"] for spec in specs)], port, version,)
        except Exception as exc:
            logger.warning("WAN NQA batch read failed (%s)", type(exc).__name__)
            return [h3c_results_by_id.get(binding["id"], {"status": "read_error"}) for binding in bindings]
    observed_at = _now()
    uptime = snmp_service.parse_snmp_uptime_seconds(rows.get(_UPTIME))
    end_uptime = snmp_service.parse_snmp_uptime_seconds(sequences.get(_UPTIME))
    results = []
    failed_oids = getattr(rows, "failed_oids", set()) | getattr(sequences, "failed_oids", set())
    for binding, spec in zip(echo_bindings, specs):
        if failed_oids.intersection(spec.values()):
            results.append({"status": "read_error"})
            continue
        if uptime is None or end_uptime is None or end_uptime < uptime or end_uptime - uptime > 10:
            results.append({"status": "read_error"})
            continue
        normalized = _normalize(binding["adapter"], {key: rows.get(oid) for key, oid in spec.items()})
        if not normalized:
            results.append({"status": "unsupported_or_incomplete"})
        elif _integer(sequences.get(spec["sequence"])) != normalized["sequence"]:
            results.append({"status": "unstable_result"})
        elif normalized["target"] != _address(binding["target_ip"]):
            results.append({"status": "target_mismatch"})
        else:
            results.append({**normalized, "status": "observed", "uptime": uptime, "observed_at": observed_at})
    by_id = {**h3c_results_by_id, **{binding["id"]: result for binding, result in zip(echo_bindings, results)}}
    return [by_id[binding["id"]] for binding in bindings]

def _record(conn, binding: dict, result: dict, now) -> None:
    status = result["status"]
    generation = binding["sample_generation"]
    uptime, sequence = result.get("uptime"), result.get("sequence")
    if status == "observed":
        previous = _integer(binding["last_sequence"])
        prior_uptime = binding["device_uptime"]
        restarted = prior_uptime is not None and uptime < prior_uptime
        reset = restarted or (previous is not None and sequence < previous)
        if reset:
            generation += 1
        status = "awaiting_new_run"
        sampled_at = None
        source = "completion_observed_between_polls"
        if not reset and previous is not None and sequence > previous:
            if binding["adapter"] == "h3c_icmp":
                sampled_at = result["sampled_at"]
                source = "device_statistics_window_end"
            elif binding["adapter"] == "cisco_echo":
                age = uptime - sequence / 100
                if 0 <= age <= _FRESH_SECONDS:
                    sampled_at = now - timedelta(seconds=age)
                    source = "device_uptime"
            else:
                prior_poll = _sample_time(binding["polled_at"])
                if prior_poll and (now - prior_poll).total_seconds() <= _FRESH_SECONDS and binding["poll_status"] in { "awaiting_new_run", "current", "unchanged",}:
                    sampled_at = prior_poll
        if sampled_at:
            conn.execute(
                """INSERT INTO wan_nqa_samples
                   (binding_id, generation, sequence, sampled_at, observed_at, sample_time_source,
                    outcome, rtt_ms, packet_loss_percent)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING""",
                (binding["id"], generation, str(sequence), sampled_at, now, source,  result["outcome"], result["rtt_ms"], result["packet_loss_percent"]),
            )
            status = "current"
        elif not reset and sequence == previous:
            status = "unchanged"
    conn.execute(
        """UPDATE wan_nqa_bindings
              SET poll_status = ?, polled_at = ?, sample_generation = ?,
                  device_uptime = COALESCE(?, device_uptime), last_sequence = COALESCE(?, last_sequence)
            WHERE id = ?""",
        (status, now, generation, uptime, str(sequence) if sequence is not None else None, binding["id"]),
    )
_CURRENT_NQA_BINDINGS = """
    SELECT b.*, HOST(b.target_ip) AS target_ip
      FROM wan_nqa_bindings b
      JOIN wan_links l ON l.id = b.link_id AND l.tenant_id = b.tenant_id
      JOIN wan_link_endpoints e ON e.id = b.endpoint_id AND e.device_id = b.device_id
       AND e.link_id = b.link_id AND e.side = 'A' AND e.endpoint_type = 'managed'
       AND e.tenant_id = b.tenant_id AND e.measurement_binding_version = b.endpoint_version
      JOIN devices d ON d.id = b.device_id AND COALESCE(d.tenant_id, 'tenant-default') = b.tenant_id
     WHERE l.enabled IS TRUE
"""

def collect_nqa_once(*, scheduler_lease=None, fabric_device_id=None):
    from core.scheduler_lock import check_collection_owner
    from services.snmp_fabric_scheduler import legacy_filter, legacy_slot
    scope = " AND b.device_id = ?" if fabric_device_id else legacy_filter("nqa")
    params = (fabric_device_id,) if fabric_device_id else ()
    outcomes = []
    conn = get_db_connection()
    try:
        bindings = [dict(row) for row in conn.execute(_CURRENT_NQA_BINDINGS + scope + " ORDER BY b.id", params).fetchall()]
        grouped = defaultdict(list)
        for binding in bindings:
            grouped[binding["device_id"]].append(binding)
        if not grouped:
            return "skipped" if fabric_device_id else None
        devices = { row["id"]: dict(row) for row in conn.execute(  "SELECT * FROM devices WHERE id = ANY(?)", (list(grouped),), ).fetchall()}
    finally:
        conn.close()
    def persist(group, batch):
        now = _now()
        conn = get_db_connection()
        try:
            # One locked re-read per device, never hold a connection during UDP.
            current = {
                row["id"]: dict(row) for row in conn.execute(
                    _CURRENT_NQA_BINDINGS +
                    " AND b.id = ANY(?) ORDER BY b.id FOR UPDATE OF b FOR SHARE OF e, l, d",
                    ([binding["id"] for binding in group],),
                ).fetchall()
            }
            for binding, result in zip(group, batch, strict=True):
                if current.get(binding["id"]) != binding:
                    logger.warning("Discarding stale NQA result for binding %s", binding["id"])
                    continue
                _record(conn, binding, result, result.get("observed_at", now))
            # Validate last so an expired owner cannot publish samples, even
            # if renewal failed while a device or a row lock was slow.
            if scheduler_lease is not None:
                scheduler_lease.require_active(conn)
            check_collection_owner(conn)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    async def poll():
        semaphore = asyncio.Semaphore(4)
        pending = iter(devices.items())
        failures = 0
        async def worker():
            nonlocal failures
            for device_id, device in pending:
                if scheduler_lease is not None:
                    scheduler_lease.require_active()
                group = grouped[device_id]
                try:
                    if any(b["tenant_id"] != (device.get("tenant_id") or "tenant-default") for b in group):
                        raise RuntimeError("NQA device tenant changed")
                    async with legacy_slot(device, "nqa") as allowed:
                        if not allowed:
                            continue
                        try:
                            # One device budget covers both the H3C walk and all
                            # subsequent GETs, including sequence confirmation.
                            async with asyncio.timeout(SNMP_COLLECTION_TIMEOUT_SECONDS):
                                batch = await _read_device(device, group, semaphore)
                        except TimeoutError:
                            logger.warning("NQA device budget exhausted for %s", device_id)
                            batch = [{"status": "read_error"} for _ in group]
                        await asyncio.to_thread(persist, group, batch)
                        outcomes.extend(item["status"] for item in batch)
                except Exception as exc:
                    failures += 1
                    logger.warning("NQA collection failed for device %s (%s)", device_id, type(exc).__name__)
        async with asyncio.TaskGroup() as workers:
            for _ in range(min(4, len(devices))):
                workers.create_task(worker())
        if failures:
            raise RuntimeError(f"NQA collection failed for {failures} device(s)")
    if devices:
        asyncio.run(poll())
    if fabric_device_id:
        good = outcomes.count("observed")
        return "success" if good and good == len(outcomes) else "partial" if good else "failed"

def link_results(conn, tenant_id: str, link_id: str) -> list[dict]:
    rows = conn.execute(
        """SELECT b.id AS binding_id, b.adapter, b.instance_id, b.device_id, b.endpoint_version,
                  HOST(b.target_ip) AS target_ip, b.polled_at, b.poll_status,
                  CASE WHEN e.device_id = b.device_id AND e.measurement_binding_version = b.endpoint_version
                       THEN TRUE ELSE FALSE END AS binding_current,
                  s.sampled_at, s.sample_time_source, s.outcome, s.rtt_ms, s.packet_loss_percent
             FROM wan_nqa_bindings b JOIN wan_link_endpoints e ON e.id = b.endpoint_id
             LEFT JOIN LATERAL (
                 SELECT * FROM wan_nqa_samples WHERE binding_id = b.id AND generation = b.sample_generation
                  ORDER BY sampled_at DESC LIMIT 1
             ) s ON TRUE
            WHERE b.tenant_id = ? AND b.link_id = ? ORDER BY b.adapter, b.instance_id""",
        (tenant_id, link_id),
    ).fetchall()
    now = _now()
    results = []
    for row in rows:
        result = dict(row)
        sampled_at = _sample_time(result["sampled_at"])
        age = (now - sampled_at).total_seconds() if sampled_at else None
        result["sample_age_seconds"] = age
        result["fresh"] = bool( age is not None and 0 <= age <= _FRESH_SECONDS and result["binding_current"]  and result["poll_status"] in {"current", "unchanged"})
        result["path_verified"] = False
        results.append(result)
    return results

def main() -> None:
    parser = argparse.ArgumentParser(description="Bind an existing read-only NQA or IP SLA instance")
    parser.add_argument("tenant_id")
    parser.add_argument("link_id")
    parser.add_argument("adapter", choices=sorted(_ADAPTERS))
    parser.add_argument("instance")
    parser.add_argument("target")
    print(bind_instance(**vars(parser.parse_args())))
if __name__ == "__main__":
    main()
