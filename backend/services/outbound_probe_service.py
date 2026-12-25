"""Production-grade internet outbound health probes."""
from __future__ import annotations

import concurrent.futures
import http.client
import ipaddress
import json
import logging
import os
import platform
import re
import socket
import ssl
import struct
import subprocess
import time
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from core.config import settings
from database import get_db_connection

logger = logging.getLogger(__name__)
STATUS_HEALTHY = "healthy"
STATUS_DEGRADED = "degraded"
STATUS_UNAVAILABLE = "unavailable"
STATUS_UNKNOWN = "unknown"
PROBE_TYPES = {"TCP_CONNECT", "HTTP_GET", "HTTPS_GET", "DNS_RESOLVE", "ICMP_PING"}
GROUPS = {"domestic", "international", "dns", "web", "business"}
PURPOSES = {"platform_egress", "customer_reachability", "wan_path"}
EGRESS_PURPOSE = "platform_egress"
ERROR_TYPES = {
    "DNS_FAILED", "CONNECT_TIMEOUT", "CONNECTION_REFUSED", "NETWORK_UNREACHABLE",
    "TLS_FAILED", "HTTP_STATUS_ERROR", "SSRF_BLOCKED", "UNKNOWN",
}
_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9._:-]{1,253}$")
_MAX_BODY_BYTES = 64 * 1024
OUTBOUND_MAX_HISTORY_HOURS = 7 * 24
OUTBOUND_MAX_HISTORY_POINTS = 1500
ICMP_ECHO_COUNT = 5
_POLICY_CACHE_TTL = 30.0
_policy_cache: dict[str, Any] = {"expires": 0.0, "networks": []}
_ALWAYS_DENIED = tuple(ipaddress.ip_network(n) for n in ("169.254.0.0/16", "100.100.100.200/32", "fd00:ec2::254/128"))

_TARGET_COLS = (
    "id, target_name, host, port, probe_type, group_name, url, expected_status_code, "
    "expected_keyword, timeout_ms, enabled, is_active, tenant_id, created_at, updated_at, "
    "purpose, customer_id, service_id, link_id"
)
_RUN_COLS = (
    "id, node_id, started_at, finished_at, status, raw_status, status_reason, "
    "success_count, total_targets, availability_percent, average_latency_ms, "
    "public_ip, public_ip_changed, consecutive_failure_count, consecutive_recovery_count, "
    "group_status_json, created_at, public_ip_source, public_ip_verified"
)
_RESULT_COLS = (
    "id, run_id, target_id, target_name, group_name, probe_type, sampled_at, "
    "success, latency_ms, packet_loss_percent, rtt_jitter_ms, packets_sent, packets_received, "
    "packet_loss_source, packet_loss_quality, error_type, error_message, resolved_ip, "
    "http_status, dns_answers_json"
)
_RESULT_JOIN_COLS = ", ".join(f"result.{c.strip()}" for c in _RESULT_COLS.split(","))
_EVENT_COLS = (
    "id, node_id, observed_at, previous_ip, confirmed_ip, source_a_ip, source_b_ip, "
    "consistent, error_message, public_ip_source, public_ip_verified"
)
_NODE_COLS = "id, node_name, enabled, last_seen_at, updated_at"

_WIN_UNREACHABLE_TOKENS = (
    "destination host unreachable", "destination net unreachable", "destination network unreachable",
    "general failure", "无法访问目标主机", "无法访问目标网络", "一般故障",
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso_dt(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _bounded_history_hours(history_hours: int) -> int:
    return max(1, min(int(history_hours or 24), OUTBOUND_MAX_HISTORY_HOURS))


def _downsample_history(items: list[dict], max_points: int = OUTBOUND_MAX_HISTORY_POINTS) -> list[dict]:
    if len(items) <= max_points:
        return items
    if max_points < 2:
        return items[-1:]
    step = (len(items) - 1) / (max_points - 1)
    return [items[round(i * step)] for i in range(max_points)]


def _allow_private_targets() -> bool:
    return os.environ.get("OUTBOUND_PROBE_ALLOW_PRIVATE_NETWORKS", "false").lower() in {"1", "true", "yes"}


def _allowed_private_networks() -> list[ipaddress._BaseNetwork]:
    nets = []
    for item in os.environ.get("OUTBOUND_PROBE_ALLOWED_CIDRS", "").split(","):
        if item := item.strip():
            try:
                nets.append(ipaddress.ip_network(item, strict=False))
            except ValueError:
                logger.warning("Ignoring invalid OUTBOUND_PROBE_ALLOWED_CIDRS entry")
    return nets


def _approved_policy_networks() -> list[ipaddress._BaseNetwork]:
    now = time.monotonic()
    if _policy_cache["expires"] > now:
        return list(_policy_cache["networks"])
    nets: list[ipaddress._BaseNetwork] = []
    try:
        conn = get_db_connection()
        try:
            rows = conn.execute(
                "SELECT network::text AS network FROM probe_destination_policies "
                "WHERE enabled AND (expires_at IS NULL OR expires_at > now())"
            ).fetchall()
        finally:
            conn.close()
        for row in rows:
            try:
                nets.append(ipaddress.ip_network(str(row["network"]), strict=False))
            except ValueError:
                continue
    except Exception:
        logger.warning("Probe destination policies unavailable; using environment allow-list only", exc_info=True)
    _policy_cache.update(expires=now + _POLICY_CACHE_TTL, networks=nets)
    return nets


def reset_policy_cache() -> None:
    _policy_cache.update(expires=0.0, networks=[])


def _ip_in_any(addr: ipaddress.IPv4Address | ipaddress.IPv6Address, nets: Any) -> bool:
    return any(addr.version == n.version and addr in n for n in nets)


def _is_allowed_ip(address: str) -> bool:
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return False
    if (mapped := getattr(parsed, "ipv4_mapped", None)) is not None:
        parsed = mapped
    if parsed.is_loopback or parsed.is_link_local or parsed.is_multicast or parsed.is_unspecified or parsed.is_reserved:
        return False
    if _ip_in_any(parsed, _ALWAYS_DENIED) or (parsed.version == 4 and parsed == ipaddress.ip_address("255.255.255.255")):
        return False
    if not parsed.is_global:
        return _allow_private_targets() and (_ip_in_any(parsed, _allowed_private_networks()) or _ip_in_any(parsed, _approved_policy_networks()))
    return True


def _validate_host_syntax(host: str) -> str:
    value = (host or "").strip().rstrip(".")
    if not value or len(value) > 253 or not _HOSTNAME_RE.fullmatch(value):
        raise ValueError("Invalid target host")
    try:
        ipaddress.ip_address(value)
    except ValueError:
        if value.lower() in {"localhost", "localhost.localdomain"}:
            raise ValueError("Target host is not allowed")
    return value


def _resolve_and_validate(host: str, port: int) -> list[str]:
    host = _validate_host_syntax(host)
    try:
        addresses = [str(ipaddress.ip_address(host))]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            addresses = list(dict.fromkeys(str(item[4][0]) for item in infos if item[4]))
        except socket.gaierror as exc:
            raise OSError("DNS_FAILED") from exc
    if not addresses:
        raise OSError("DNS_FAILED")
    if any(not _is_allowed_ip(a) for a in addresses):
        raise PermissionError("SSRF_BLOCKED")
    return addresses


def _int_in_range(raw: Any, name: str, lo: int, hi: int, default: int | None = None) -> int:
    try:
        val = int(default if raw is None and default is not None else raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer") from exc
    if not lo <= val <= hi:
        raise ValueError(f"{name} must be between {lo} and {hi}")
    return val


def normalize_target_payload(payload: dict, *, target_id: str | None = None) -> dict:
    name = str(payload.get("target_name") or payload.get("name") or "").strip()
    host = str(payload.get("host") or "").strip()
    probe_type = str(payload.get("probe_type") or "TCP_CONNECT").strip().upper()
    group_name = str(payload.get("group_name") or payload.get("group") or "business").strip().lower()
    purpose = str(payload.get("purpose") or ("customer_reachability" if group_name == "business" else EGRESS_PURPOSE)).strip().lower()
    url = str(payload.get("url") or "").strip()
    if not name or len(name) > 100:
        raise ValueError("Target name must be 1-100 characters")
    if probe_type not in PROBE_TYPES:
        raise ValueError(f"Unsupported probe type: {probe_type}")
    if group_name not in GROUPS:
        raise ValueError(f"Unsupported target group: {group_name}")
    if purpose not in PURPOSES:
        raise ValueError(f"Unsupported target purpose: {purpose}")
    if probe_type in {"HTTP_GET", "HTTPS_GET"}:
        if not url:
            url = f"{'https' if probe_type == 'HTTPS_GET' else 'http'}://{host}"
        parsed = urlsplit(url)
        scheme = parsed.scheme.lower()
        if scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("HTTP probes require a valid http(s) URL")
        if (probe_type == "HTTPS_GET" and scheme != "https") or (probe_type == "HTTP_GET" and scheme != "http"):
            raise ValueError(f"{probe_type} requires an {'https' if probe_type == 'HTTPS_GET' else 'http'} URL")
        host = parsed.hostname
        port = parsed.port or (443 if scheme == "https" else 80)
    else:
        _validate_host_syntax(host)
        port = _int_in_range(payload.get("port", 53 if probe_type == "DNS_RESOLVE" else 443), "Port", 0 if probe_type == "ICMP_PING" else 1, 65535) if probe_type != "ICMP_PING" else int(payload.get("port") or 0)
    try:
        if not _is_allowed_ip(str(ipaddress.ip_address(host))):
            raise ValueError("Target address is not allowed")
    except ValueError as exc:
        if str(exc) == "Target address is not allowed":
            raise
    if probe_type == "ICMP_PING":
        port = _int_in_range(payload.get("port") or 0, "Port", 0, 65535)
    elif not 1 <= port <= 65535:
        raise ValueError("Port must be between 1 and 65535")
    timeout_ms = _int_in_range(payload.get("timeout_ms", 2000), "timeout_ms", 100, 10000)
    expected_status = _int_in_range(payload.get("expected_status_code", 200), "expected_status_code", 100, 599, default=200)
    return {
        "id": target_id or payload.get("id") or str(uuid.uuid4()),
        "target_name": name, "host": host, "port": port, "probe_type": probe_type,
        "group_name": group_name, "purpose": purpose,
        "customer_id": str(payload.get("customer_id") or "").strip()[:64] or None,
        "service_id": str(payload.get("service_id") or "").strip()[:64] or None,
        "link_id": str(payload.get("link_id") or "").strip()[:64] or None,
        "url": url, "expected_status_code": expected_status,
        "expected_keyword": str(payload.get("expected_keyword") or "")[:128],
        "timeout_ms": timeout_ms,
        "enabled": bool(payload.get("enabled", payload.get("is_active", True))),
        "updated_at": utc_now_iso(),
    }


def _classify_error(exc: BaseException) -> tuple[str, str]:
    if isinstance(exc, PermissionError) and str(exc) == "SSRF_BLOCKED":
        return "SSRF_BLOCKED", "Target address is not allowed"
    if isinstance(exc, OSError) and str(exc) in {"SOURCE_FAMILY_MISMATCH", "SOURCE_BIND_UNSUPPORTED"}:
        return "SOURCE_BIND_UNSUPPORTED", "The requested source address cannot be bound for this probe path"
    if isinstance(exc, OSError) and str(exc) == "DNS_FAILED":
        return "DNS_FAILED", "Target name could not be resolved"
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "CONNECT_TIMEOUT", "Connection timed out"
    if isinstance(exc, ConnectionRefusedError):
        return "CONNECTION_REFUSED", "Connection refused"
    if isinstance(exc, ssl.SSLError):
        return "TLS_FAILED", "TLS handshake failed"
    if isinstance(exc, OSError) and any(t in str(exc).lower() for t in ("network is unreachable", "no route", "host is down")):
        return "NETWORK_UNREACHABLE", "Network is unreachable"
    return "UNKNOWN", "Probe failed"


def _base_result(target: dict) -> dict:
    return {
        "target_id": target["id"], "target_name": target["target_name"],
        "group": target.get("group_name") or "business",
        "purpose": target.get("purpose") or EGRESS_PURPOSE,
        "probe_type": target.get("probe_type") or "TCP_CONNECT",
        "success": False, "latency_ms": None, "packet_loss_percent": None,
        "packet_loss_source": "unknown", "packet_loss_quality": "unknown",
        "rtt_jitter_ms": None, "error_type": None, "error_message": None,
        "resolved_ip": None, "http_status": None, "dns_answers": [],
        "sent_count": None, "received_count": None,
        "source_ip_requested": "", "source_ip_used": "", "unsupported": False,
    }


def _parse_icmp_quality(output: str) -> tuple[float | None, float | None, float | None]:
    text = str(output or "")
    rtts = [float(v) for v in re.findall(r"time\s*[=<]\s*([0-9]+(?:\.[0-9]+)?)\s*ms", text, re.IGNORECASE)]
    avg_rtt = sum(rtts) / len(rtts) if rtts else None
    if avg_rtt is None:
        m = re.search(r"(?:rtt|round-trip).*?=\s*[0-9.]+/([0-9.]+)/[0-9.]+/[0-9.]+\s*ms", text, re.IGNORECASE) or re.search(r"Average\s*=\s*([0-9.]+)\s*ms", text, re.IGNORECASE)
        if m:
            avg_rtt = float(m.group(1))
    loss_m = re.search(r"([0-9]+(?:\.[0-9]+)?)%\s*packet loss", text, re.IGNORECASE) or re.search(r"\(([0-9]+(?:\.[0-9]+)?)%\s*loss\)", text, re.IGNORECASE)
    jitter = sum(abs(b - a) for a, b in zip(rtts, rtts[1:])) / (len(rtts) - 1) if len(rtts) >= 2 else None
    return avg_rtt, (float(loss_m.group(1)) if loss_m else None), jitter


def _parse_icmp_counts(output: str) -> tuple[int | None, int | None]:
    text = str(output or "")
    m = re.search(r"(?P<sent>\d+)\s+packets?\s+transmitted,\s*(?P<received>\d+)\s+(?:packets?\s+)?received", text, re.IGNORECASE) or re.search(r"Sent\s*=\s*(?P<sent>\d+)\s*,\s*Received\s*=\s*(?P<received>\d+)", text, re.IGNORECASE)
    return (int(m.group("sent")), int(m.group("received"))) if m else (None, None)


def _validated_icmp_count_pair(sent: object, received: object) -> tuple[int | None, int | None]:
    if not isinstance(sent, int) or isinstance(sent, bool) or not isinstance(received, int) or isinstance(received, bool) or sent <= 0 or received < 0 or received > sent:
        return None, None
    return sent, received


def _icmp_count_summary_present(output: str) -> bool:
    text = str(output or "")
    return bool(re.search(r"packets?\s+transmitted|Sent\s*=", text, re.IGNORECASE))


def _icmp_reported_source(output: str) -> str:
    m = re.search(r"^PING(?:ING)?\s+[^\r\n]+?\s+from\s+(\S+)", output, re.IGNORECASE | re.MULTILINE)
    if not m:
        return ""
    cand = m.group(1)
    if "." in cand and cand.count(":") == 1:
        cand = cand.removesuffix(":")
    try:
        return str(ipaddress.ip_address(cand))
    except ValueError:
        return ""


def _socket_family(address: str) -> int:
    return socket.AF_INET6 if ":" in str(address) else socket.AF_INET


def _socket_endpoint(address: str, port: int) -> tuple:
    return (address, port, 0, 0) if _socket_family(address) == socket.AF_INET6 else (address, port)


def _bind_source(sock: socket.socket, source_ip: str | None, family: int) -> None:
    if not source_ip:
        return
    source = str(source_ip).strip()
    ipaddress.ip_address(source)
    if _socket_family(source) != family:
        raise OSError("SOURCE_FAMILY_MISMATCH")
    sock.bind(_socket_endpoint(source, 0))


def _create_connected_socket(address: str, port: int, timeout: float, *, source_ip: str | None = None) -> socket.socket:
    family = _socket_family(address)
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        _bind_source(sock, source_ip, family)
        sock.connect(_socket_endpoint(address, port))
        return sock
    except Exception:
        sock.close()
        raise


def _probe_icmp(target: dict, *, source_ip: str | None = None, vrf_name: str = "", tenant_id: str = "") -> dict:
    from core.subprocess_utils import decode_console_output, run_console_command
    result = {**_base_result(target), "success": None, "source_ip_requested": str(source_ip or "")}
    host, timeout_ms = target["host"], int(target.get("timeout_ms", 2000))
    try:
        if vrf_name:
            from services.wan_vrf import is_linux_vrf, validate_vrf_probe
            try:
                validate_vrf_probe(tenant_id, vrf_name, "ICMP_PING", host)
            except ValueError as exc:
                return {**result, "unsupported": True, "error_type": "VRF_UNSUPPORTED", "error_message": str(exc)}
            if source_ip or not is_linux_vrf(vrf_name):
                return {**result, "unsupported": True, "error_type": "VRF_UNAVAILABLE", "error_message": "The assigned device is not available as a Linux VRF"}
        ip_addr = _resolve_and_validate(host, 80)[0]
        if source_ip:
            source = str(source_ip).strip()
            try:
                ipaddress.ip_address(source)
            except ValueError:
                return {**result, "unsupported": True, "error_type": "SOURCE_BIND_UNSUPPORTED", "error_message": "Source-IP binding requires a valid IP address"}
            if _socket_family(source) != _socket_family(ip_addr):
                return {**result, "unsupported": True, "error_type": "SOURCE_BIND_UNSUPPORTED", "error_message": "Source and destination address families do not match"}
        system = platform.system().lower()
        if system == "windows":
            cmd = ["ping", "-n", str(ICMP_ECHO_COUNT), "-w", str(max(100, int(timeout_ms / ICMP_ECHO_COUNT)))]
            if source_ip:
                cmd.extend(["-S", str(source_ip)])
        else:
            t_sec = str(max(1, int((timeout_ms + 999) / 1000)))
            cmd = ["ping", "-n", "-c", str(ICMP_ECHO_COUNT), "-i", "0.2", "-W", t_sec, "-w", t_sec]
            if source_ip:
                cmd.extend(["-I", str(source_ip)])
            if vrf_name:
                cmd.extend(["-I", vrf_name])
        cmd.append(ip_addr)
        try:
            proc = run_console_command(cmd, timeout=timeout_ms / 1000 + 1)
            output, returncode = f"{proc.stdout}\n{proc.stderr}", proc.returncode
        except FileNotFoundError:
            return {**result, "error_type": "ICMP_TOOL_MISSING", "error_message": "Ping executable is unavailable"}
        except PermissionError:
            return {**result, "error_type": "ICMP_PERMISSION_DENIED", "error_message": "Permission denied when launching ping"}
        except subprocess.TimeoutExpired as exc:
            output, returncode = f"{decode_console_output(exc.stdout)}\n{decode_console_output(exc.stderr)}", None
        msg = output.strip()
        diag = msg.lower()
        for err_type, cond in (
            ("ICMP_PERMISSION_DENIED", any(t in diag for t in ("operation not permitted", "permission denied", "access is denied"))),
            ("SOURCE_BIND_UNSUPPORTED", "cannot assign requested address" in diag),
            ("NETWORK_UNREACHABLE", "network is unreachable" in diag or "no route to host" in diag),
            ("PING_FAILED", system == "windows" and any(t in diag for t in _WIN_UNREACHABLE_TOKENS)),
        ):
            if cond:
                return {**result, "error_type": err_type, "error_message": msg}
        avg_rtt, pkt_loss, jitter = _parse_icmp_quality(output)
        sent, recv = _validated_icmp_count_pair(*_parse_icmp_counts(output))
        result.update(sent_count=sent, received_count=recv, rtt_jitter_ms=jitter)
        if sent is not None and recv is not None:
            pkt_loss = round((sent - recv) / sent * 100, 2)
            result.update(packet_loss_source="packet_counts", packet_loss_quality="measured")
        elif _icmp_count_summary_present(output):
            pkt_loss = None
            result.update(packet_loss_source="invalid_counts", packet_loss_quality="invalid")
        elif pkt_loss is not None:
            result.update(packet_loss_source="summary_percentage", packet_loss_quality="unweighted_legacy")
        result["packet_loss_percent"] = pkt_loss
        echo_ok = system != "windows" or avg_rtt is not None or bool(re.search(r"\bttl\s*=\s*\d+|时间\s*[=<]\s*\d+\s*ms", output, re.IGNORECASE))
        if returncode is None:
            result.update(error_type="ICMP_EXECUTION_TIMEOUT", error_message=msg or "Ping process exceeded its execution deadline")
        elif echo_ok and ((returncode == 0 and recv != 0) or (returncode == 1 and (recv or 0) > 0)):
            result.update(success=True, latency_ms=avg_rtt)
        elif returncode in (0, 1) and sent is not None and recv == 0:
            result.update(success=False, error_type="CONNECT_TIMEOUT", error_message=msg)
        else:
            result.update(error_type="PING_FAILED", error_message=f"Ping exited with code {returncode}: {msg}".rstrip())
        if result["success"] is not None:
            result.update(resolved_ip=ip_addr, source_ip_used=_icmp_reported_source(output) if source_ip else "")
    except Exception as exc:
        result["error_type"], result["error_message"] = _classify_error(exc)
    return result


def _probe_tcp(target: dict, *, source_ip: str | None = None) -> dict:
    result = {**_base_result(target), "source_ip_requested": str(source_ip or "")}
    started = time.perf_counter()
    try:
        addresses = _resolve_and_validate(target["host"], int(target["port"]))
        last_error: BaseException | None = None
        for addr in addresses:
            try:
                sock = _create_connected_socket(addr, int(target["port"]), int(target["timeout_ms"]) / 1000, source_ip=source_ip)
                try:
                    return {**result, "success": True, "latency_ms": round((time.perf_counter() - started) * 1000, 2), "resolved_ip": addr, "source_ip_used": str(source_ip or "")}
                finally:
                    sock.close()
            except BaseException as exc:
                last_error = exc
        raise last_error or OSError("Connection failed")
    except BaseException as exc:
        result["error_type"], result["error_message"] = _classify_error(exc)
        return result


def _probe_dns(target: dict, *, source_ip: str | None = None) -> dict:
    result = {**_base_result(target), "source_ip_requested": str(source_ip or "")}
    started = time.perf_counter()
    try:
        host = _validate_host_syntax(target["host"])
        try:
            ipaddress.ip_address(host)
            is_ip = True
        except ValueError:
            is_ip = False
        if is_ip:
            if not _is_allowed_ip(host):
                raise PermissionError("SSRF_BLOCKED")
            qname = b"".join(struct.pack("B", len(p)) + p for p in (s.encode("utf-8") for s in "www.baidu.com".split(".") if s)) + b"\x00"
            packet = struct.pack("!HHHHHH", 0x1A2B, 0x0100, 1, 0, 0, 0) + qname + struct.pack("!HH", 1, 1)
            family = _socket_family(host)
            sock = socket.socket(family, socket.SOCK_DGRAM)
            sock.settimeout(float(target.get("timeout_ms") or 2000) / 1000.0)
            try:
                _bind_source(sock, source_ip, family)
                sock.sendto(packet, _socket_endpoint(host, int(target.get("port") or 53)))
                data, _ = sock.recvfrom(512)
                if len(data) >= 12 and struct.unpack("!HH", data[:4])[0] == 0x1A2B:
                    return {**result, "success": True, "latency_ms": round((time.perf_counter() - started) * 1000, 2), "resolved_ip": host, "source_ip_used": str(source_ip or "")}
                raise ValueError("Invalid DNS response")
            finally:
                sock.close()
        if source_ip:
            return {**result, "unsupported": True, "error_type": "SOURCE_BIND_UNSUPPORTED", "error_message": "Source-IP binding is unsupported for hostname DNS resolution"}
        answers = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        allowed = [ip for ip in dict.fromkeys(str(i[4][0]) for i in answers if i[4]) if _is_allowed_ip(ip)]
        if not allowed:
            raise PermissionError("SSRF_BLOCKED")
        result.update(success=True, latency_ms=round((time.perf_counter() - started) * 1000, 2), resolved_ip=allowed[0], dns_answers=allowed[:8])
    except BaseException as exc:
        result["error_type"], result["error_message"] = _classify_error(exc)
    return result


def _http_request(target: dict, *, source_ip: str | None = None) -> dict:
    result = {**_base_result(target), "source_ip_requested": str(source_ip or "")}
    started = time.perf_counter()
    parsed = urlsplit(target.get("url") or "")
    try:
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Invalid HTTP URL")
        host, port = parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)
        address = _resolve_and_validate(host, port)[0]
        timeout_s = int(target["timeout_ms"]) / 1000
        raw_sock = _create_connected_socket(address, port, timeout_s, source_ip=source_ip)
        conn = None
        try:
            if parsed.scheme == "https":
                raw_sock = ssl.create_default_context().wrap_socket(raw_sock, server_hostname=host)
            conn = http.client.HTTPConnection(host, port, timeout=timeout_s)
            conn.sock = raw_sock
            path = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
            conn.putrequest("GET", path, skip_host=True, skip_accept_encoding=True)
            conn.putheader("Host", host)
            conn.putheader("User-Agent", "Nexora-NetOps-OutboundProbe/1.0")
            conn.putheader("Accept", "text/plain,text/html;q=0.8,*/*;q=0.1")
            conn.endheaders()
            resp = conn.getresponse()
            body = resp.read(_MAX_BODY_BYTES).decode("utf-8", errors="replace")
            result["http_status"] = int(resp.status)
            expected = int(target.get("expected_status_code") or 200)
            keyword = str(target.get("expected_keyword") or "")
            if resp.status != expected:
                result.update(error_type="HTTP_STATUS_ERROR", error_message=f"Expected HTTP {expected}, received {resp.status}")
            elif keyword and keyword not in body:
                result.update(error_type="HTTP_STATUS_ERROR", error_message="Expected response keyword was not found")
            else:
                result.update(success=True, latency_ms=round((time.perf_counter() - started) * 1000, 2), resolved_ip=address, source_ip_used=str(source_ip or ""))
        finally:
            try:
                (conn or raw_sock).close()
            except Exception:
                try:
                    raw_sock.close()
                except Exception:
                    pass
    except BaseException as exc:
        result["error_type"], result["error_message"] = _classify_error(exc)
    return result


def _probe_target(target: dict, *, source_ip: str | None = None, vrf_name: str = "", tenant_id: str = "") -> dict:
    pt = str(target.get("probe_type") or "TCP_CONNECT").upper()
    if vrf_name:
        if pt != "ICMP_PING":
            return {**_base_result(target), "success": None, "unsupported": True, "error_type": "VRF_UNSUPPORTED"}
        return _probe_icmp(target, source_ip=source_ip, vrf_name=vrf_name, tenant_id=tenant_id)
    fn = {"DNS_RESOLVE": _probe_dns, "HTTP_GET": _http_request, "HTTPS_GET": _http_request, "ICMP_PING": _probe_icmp}.get(pt, _probe_tcp)
    return fn(target, source_ip=source_ip) if source_ip else fn(target)


def _raw_status(success_count: int, total_targets: int) -> str:
    if total_targets <= 0:
        return STATUS_UNKNOWN
    return STATUS_HEALTHY if success_count == total_targets else (STATUS_UNAVAILABLE if success_count == 0 else STATUS_DEGRADED)


def _probe_summary(results: list[dict]) -> tuple[int, int, str, float | None]:
    measured = sum(i["success"] is not None for i in results)
    successes = sum(i["success"] is True for i in results)
    return successes, measured, (_raw_status(successes, measured) if measured == len(results) else STATUS_UNKNOWN), (round(successes / measured * 100, 2) if measured else None)


def _probe_status_reason(successes: int, measured: int, total: int) -> str:
    if not total:
        return "没有探测样本"
    return f"监控覆盖不足，{total - measured} / {total} 个目标未取得有效测量" if measured < total else f"{successes} / {total} 个目标可用"


def _status_with_hysteresis(previous: dict | None, raw_status: str) -> tuple[str, int, int]:
    if not previous:
        return (STATUS_HEALTHY, 0, 1) if raw_status == STATUS_HEALTHY else ((STATUS_UNKNOWN, 0, 0) if raw_status == STATUS_UNKNOWN else (STATUS_UNKNOWN, 1, 0))
    if raw_status == STATUS_UNKNOWN:
        return STATUS_UNKNOWN, 0, 0
    curr = str(previous.get("status") or STATUS_UNKNOWN)
    fails, recs = int(previous.get("consecutive_failure_count") or 0), int(previous.get("consecutive_recovery_count") or 0)
    if raw_status == STATUS_HEALTHY:
        recs += 1
        return (curr if curr in {STATUS_UNAVAILABLE, STATUS_DEGRADED, STATUS_UNKNOWN} and recs < 2 else STATUS_HEALTHY), 0, recs
    fails += 1
    return (curr if curr in {STATUS_HEALTHY, STATUS_DEGRADED, STATUS_UNKNOWN} and fails < 3 else raw_status), fails, 0


def _egress_only(results: list[dict]) -> list[dict]:
    return [i for i in results if (i.get("purpose") or EGRESS_PURPOSE) == EGRESS_PURPOSE]


def _group_statuses(results: list[dict]) -> dict[str, dict]:
    grouped: dict[str, list[dict]] = {}
    for item in results:
        grouped.setdefault(item["group"], []).append(item)
    return {
        g: {"status": raw, "success_count": sc, "total_count": len(items), "availability_percent": avail}
        for g, items in grouped.items()
        for sc, _, raw, avail in (_probe_summary(items),)
    }


def _latest_node(conn) -> dict:
    row = conn.execute(f"SELECT {_NODE_COLS} FROM outbound_probe_nodes WHERE node_name = ? AND enabled IS TRUE LIMIT 1", ("platform-server",)).fetchone()
    if row:
        return dict(row)
    raise RuntimeError("No enabled outbound probe node is configured")


def _latest_run(conn, node_id: str) -> dict | None:
    row = conn.execute(f"SELECT {_RUN_COLS} FROM outbound_probe_runs WHERE node_id = ? ORDER BY finished_at DESC LIMIT 1", (node_id,)).fetchone()
    return dict(row) if row else None


def list_outbound_targets(*, tenant_id: str | None = None) -> list[dict]:
    conn = get_db_connection()
    try:
        scope = str(tenant_id or "").strip()
        where = "WHERE COALESCE(tenant_id, 'tenant-default') = ?" if scope else ""
        rows = conn.execute(f"SELECT {_TARGET_COLS} FROM outbound_probe_targets {where} ORDER BY group_name, target_name", (scope,) if scope else ()).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def upsert_outbound_target(payload: dict, *, target_id: str | None = None, tenant_id: str | None = None) -> dict:
    t = normalize_target_payload(payload, target_id=target_id)
    scope = str(tenant_id or "").strip()
    target_tenant = scope or str(payload.get("tenant_id") or "tenant-default").strip() or "tenant-default"
    conn = get_db_connection()
    try:
        q = "SELECT id FROM outbound_probe_targets WHERE id = ?" + (" AND COALESCE(tenant_id, 'tenant-default') = ?" if scope else "")
        existing = conn.execute(q, (t["id"], scope) if scope else (t["id"],)).fetchone()
        if existing:
            conn.execute(
                """UPDATE outbound_probe_targets
                   SET target_name = ?, host = ?, port = ?, probe_type = ?, group_name = ?, url = ?,
                       expected_status_code = ?, expected_keyword = ?, timeout_ms = ?, enabled = ?,
                       is_active = ?, updated_at = ?, purpose = ?, customer_id = ?, service_id = ?, link_id = ?
                   WHERE id = ?""",
                (t["target_name"], t["host"], t["port"], t["probe_type"], t["group_name"], t["url"],
                 t["expected_status_code"], t["expected_keyword"], t["timeout_ms"], t["enabled"], t["enabled"],
                 t["updated_at"], t["purpose"], t["customer_id"], t["service_id"], t["link_id"], t["id"]),
            )
        else:
            conn.execute(
                """INSERT INTO outbound_probe_targets
                   (id, target_name, host, port, probe_type, is_active, created_at, group_name, url,
                    expected_status_code, expected_keyword, timeout_ms, enabled, updated_at, tenant_id,
                    purpose, customer_id, service_id, link_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (t["id"], t["target_name"], t["host"], t["port"], t["probe_type"], t["enabled"], t["updated_at"],
                 t["group_name"], t["url"], t["expected_status_code"], t["expected_keyword"], t["timeout_ms"],
                 t["enabled"], t["updated_at"], target_tenant, t["purpose"], t["customer_id"], t["service_id"], t["link_id"]),
            )
        conn.commit()
        return dict(conn.execute(f"SELECT {_TARGET_COLS} FROM outbound_probe_targets WHERE id = ?", (t["id"],)).fetchone())
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def delete_outbound_target(target_id: str, *, tenant_id: str | None = None) -> bool:
    scope = str(tenant_id or "").strip()
    suffix = " AND COALESCE(tenant_id, 'tenant-default') = ?" if scope else ""
    params: tuple[Any, ...] = (target_id, scope) if scope else (target_id,)
    conn = get_db_connection()
    try:
        if not conn.execute(f"SELECT id FROM outbound_probe_targets WHERE id = ?{suffix}", params).fetchone():
            return False
        conn.execute(f"DELETE FROM outbound_probe_targets WHERE id = ?{suffix}", params)
        conn.commit()
        return True
    finally:
        conn.close()


_CONFIG_ERRORS: list[str] = []
_CONFIG_VALID = True
_EXPECTED_NETWORKS: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
_EXPECTED_IPS: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
_LAST_EXPECTED_RAW: str | None = None


def validate_expected_egress_ip_config() -> None:
    global _CONFIG_VALID, _CONFIG_ERRORS, _EXPECTED_NETWORKS, _EXPECTED_IPS
    raw = os.environ.get("OUTBOUND_PROBE_EXPECTED_EGRESS_IP", "").strip()
    if not raw:
        _CONFIG_VALID, _CONFIG_ERRORS, _EXPECTED_NETWORKS, _EXPECTED_IPS = True, [], [], []
        return
    errors, nets, ips = [], [], []
    for part in dict.fromkeys(i.strip() for i in raw.split(",") if i.strip()):
        try:
            (nets.append(ipaddress.ip_network(part, strict=False)) if "/" in part else ips.append(ipaddress.ip_address(part)))
        except ValueError as exc:
            errors.append(f"Invalid entry '{part}': {exc}")
    if errors:
        _CONFIG_VALID, _CONFIG_ERRORS, _EXPECTED_NETWORKS, _EXPECTED_IPS = False, errors, [], []
        for err in errors:
            logger.error("[配置错误] OUTBOUND_PROBE_EXPECTED_EGRESS_IP: %s", err)
    else:
        _CONFIG_VALID, _CONFIG_ERRORS, _EXPECTED_NETWORKS, _EXPECTED_IPS = True, [], nets, ips


validate_expected_egress_ip_config()


def _check_ip_matches_expected(detected_ip: str) -> bool:
    global _LAST_EXPECTED_RAW
    raw = os.environ.get("OUTBOUND_PROBE_EXPECTED_EGRESS_IP", "").strip()
    if raw != _LAST_EXPECTED_RAW:
        _LAST_EXPECTED_RAW = raw
        validate_expected_egress_ip_config()
    if not _CONFIG_VALID:
        logger.warning("[警告] 由于配置格式错误，跳过期望出口 IP 校验。")
        return True
    if not raw:
        return True
    if not detected_ip:
        return False
    try:
        addr = ipaddress.ip_address(detected_ip)
    except ValueError:
        return False
    return _ip_in_any(addr, _EXPECTED_NETWORKS) or any(addr.version == ip.version and addr == ip for ip in _EXPECTED_IPS)


def _egress_sources() -> list[str]:
    raw = os.environ.get("OUTBOUND_PROBE_EGRESS_SOURCES", "https://api.ipify.org,https://ifconfig.me/ip")
    return [i.strip() for i in raw.split(",") if i.strip()][:3]


def _egress_confidence(source: str, succeeded: int, consistent: bool) -> str:
    if source == "static_override" or (succeeded >= 2 and consistent):
        return "high"
    return "medium" if succeeded >= 1 else "low"


def detect_egress_ip() -> dict:
    static_ip = os.environ.get("OUTBOUND_PROBE_STATIC_EGRESS_IP", "").strip()
    if static_ip:
        return {
            "confirmed_ip": static_ip, "source_a_ip": static_ip, "source_b_ip": static_ip,
            "consistent": True, "error_message": "", "public_ip_source": "static_override",
            "public_ip_verified": False, "confidence": "high", "providers_succeeded": 0, "providers_total": 0,
        }
    values, errors, sources = [], [], _egress_sources()
    for url in sources:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Nexora-NetOps-OutboundProbe/1.0"})
            with urllib.request.urlopen(req, timeout=2.0) as resp:
                parsed = ipaddress.ip_address(resp.read(128).decode("utf-8", errors="ignore").strip())
            if not parsed.is_global:
                raise ValueError("non-global egress address")
            values.append(str(parsed))
        except Exception as exc:
            errors.append(type(exc).__name__)
    sa, sb = (values[0] if values else ""), (values[1] if len(values) > 1 else "")
    consistent = bool(sa and sb and sa == sb)
    succeeded = len(values)
    src = "detected" if succeeded > 0 else "unknown"
    return {
        "confirmed_ip": sa if consistent else "", "source_a_ip": sa, "source_b_ip": sb,
        "consistent": consistent, "error_message": "; ".join(errors[:2]),
        "public_ip_source": src, "public_ip_verified": succeeded > 0,
        "confidence": _egress_confidence(src, succeeded, consistent),
        "providers_succeeded": succeeded, "providers_total": len(sources),
    }


def _record_egress_event(conn, node_id: str, detected: dict, observed_at: str) -> dict:
    prev_row = conn.execute(
        "SELECT confirmed_ip FROM outbound_egress_ip_events WHERE node_id = ? AND consistent IS TRUE ORDER BY observed_at DESC LIMIT 1",
        (node_id,),
    ).fetchone()
    prev_ip = str(prev_row[0] or "") if prev_row else ""
    conf_ip = str(detected.get("confirmed_ip") or "")
    static_ip = os.environ.get("OUTBOUND_PROBE_STATIC_EGRESS_IP", "").strip()
    expected_raw = os.environ.get("OUTBOUND_PROBE_EXPECTED_EGRESS_IP", "").strip()
    if static_ip:
        changed = False
    elif expected_raw and conf_ip:
        rows = conn.execute("SELECT confirmed_ip FROM outbound_egress_ip_events WHERE node_id = ? ORDER BY observed_at DESC LIMIT 2", (node_id,)).fetchall()
        p1 = str(rows[0][0] or "") if len(rows) > 0 else ""
        p2 = str(rows[1][0] or "") if len(rows) > 1 else ""
        if not p1:
            changed = False
        else:
            c_ok, p1_ok, p2_ok = _check_ip_matches_expected(conf_ip), _check_ip_matches_expected(p1), (_check_ip_matches_expected(p2) if p2 else True)
            changed = (not p1_ok) if not c_ok else (not p1_ok and bool(p2) and not p2_ok)
    else:
        changed = bool(conf_ip and prev_ip and conf_ip != prev_ip)
    conn.execute(
        f"INSERT INTO outbound_egress_ip_events ({_EVENT_COLS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (str(uuid.uuid4()), node_id, observed_at, prev_ip, conf_ip, detected.get("source_a_ip", ""),
         detected.get("source_b_ip", ""), bool(detected.get("consistent")), detected.get("error_message", ""),
         detected.get("public_ip_source", "unknown"), bool(detected.get("public_ip_verified"))),
    )
    return {
        "public_ip": conf_ip or prev_ip, "public_ip_changed": changed,
        "public_ip_source": detected.get("public_ip_source", "unknown"),
        "public_ip_verified": bool(detected.get("public_ip_verified")),
    }


def record_outbound_egress_snapshot() -> None:
    conn = get_db_connection()
    try:
        node, observed_at = _latest_node(conn), utc_now_iso()
        ip_info = _record_egress_event(conn, node["id"], detect_egress_ip(), observed_at)
        conn.execute("UPDATE outbound_probe_nodes SET last_seen_at = ?, updated_at = ? WHERE id = ?", (observed_at, observed_at, node["id"]))
        if latest := _latest_run(conn, node["id"]):
            conn.execute(
                "UPDATE outbound_probe_runs SET public_ip = ?, public_ip_changed = ?, public_ip_source = ?, public_ip_verified = ? WHERE id = ?",
                (ip_info["public_ip"], bool(ip_info["public_ip_changed"]), ip_info.get("public_ip_source", "unknown"), bool(ip_info.get("public_ip_verified")), latest["id"]),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        logger.exception("Outbound egress IP snapshot failed")
    finally:
        conn.close()


def run_outbound_probe_once(*, include_egress_ip: bool = False) -> dict:
    started_at = utc_now_iso()
    conn = get_db_connection()
    try:
        node = _latest_node(conn)
        targets = [dict(r) for r in conn.execute(f"SELECT {_TARGET_COLS} FROM outbound_probe_targets WHERE enabled IS TRUE OR is_active IS TRUE ORDER BY group_name, target_name").fetchall()]
        previous = _latest_run(conn, node["id"])
        egress_info = {"public_ip": "", "public_ip_changed": False, "public_ip_source": "unknown", "public_ip_verified": False}
        if include_egress_ip:
            egress_info = _record_egress_event(conn, node["id"], detect_egress_ip(), started_at)
        else:
            ip_row = conn.execute("SELECT confirmed_ip, public_ip_source, public_ip_verified FROM outbound_egress_ip_events WHERE node_id = ? ORDER BY observed_at DESC LIMIT 1", (node["id"],)).fetchone()
            if ip_row and ip_row[0]:
                egress_info.update(public_ip=str(ip_row[0]), public_ip_source=str(ip_row[1] or "unknown"), public_ip_verified=bool(ip_row[2]))
            else:
                egress_info = _record_egress_event(conn, node["id"], detect_egress_ip(), started_at)
            static_ip = os.environ.get("OUTBOUND_PROBE_STATIC_EGRESS_IP", "").strip()
            expected_raw = os.environ.get("OUTBOUND_PROBE_EXPECTED_EGRESS_IP", "").strip()
            if static_ip:
                egress_info["public_ip_changed"] = False
            elif previous:
                egress_info["public_ip_changed"] = bool(previous.get("public_ip_changed"))
            elif expected_raw and egress_info["public_ip"]:
                egress_info["public_ip_changed"] = not _check_ip_matches_expected(egress_info["public_ip"])
    finally:
        conn.close()

    results: list[dict] = []
    if targets:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(10, len(targets)), thread_name_prefix="outbound-probe") as ex:
            fmap = {ex.submit(_probe_target, t): t for t in targets}
            for fut in concurrent.futures.as_completed(fmap):
                t = fmap[fut]
                try:
                    res = fut.result()
                except BaseException as exc:
                    res = _base_result(t)
                    if res["probe_type"] == "ICMP_PING":
                        res["success"] = None
                    res["error_type"], res["error_message"] = _classify_error(exc)
                results.append(res)
    results.sort(key=lambda i: (i["group"], i["target_name"]))
    egress_results = _egress_only(results)
    sc, mc, raw_status, avail = _probe_summary(egress_results)
    total_targets = len(egress_results)
    status, fail_cnt, rec_cnt = _status_with_hysteresis(previous, raw_status)
    mismatch_affects = os.environ.get("OUTBOUND_PROBE_EGRESS_IP_MISMATCH_AFFECT_HEALTH", "true").lower() == "true"
    if egress_info.get("public_ip_changed"):
        exp_raw = os.environ.get("OUTBOUND_PROBE_EXPECTED_EGRESS_IP", "").strip()
        reason = f"警告：当前公网出口 IP ({egress_info['public_ip']}) 与期望静态 IP ({exp_raw}) 不匹配，可能发生出口切换！" if exp_raw else f"提示：公网出口 IP 发生变更 (当前为 {egress_info['public_ip']})"
        if mismatch_affects and raw_status == STATUS_HEALTHY:
            raw_status = status = STATUS_DEGRADED
        if mc < total_targets:
            reason += f"。{_probe_status_reason(sc, mc, total_targets)}"
    else:
        reason = _probe_status_reason(sc, mc, total_targets)
    finished_at = utc_now_iso()
    latencies = [float(r["latency_ms"]) for r in egress_results if r["success"] and r["latency_ms"] is not None]
    avg_lat = round(sum(latencies) / len(latencies), 2) if latencies else None
    group_statuses = _group_statuses(results)
    run_id = str(uuid.uuid4())
    conn = get_db_connection()
    try:
        node = _latest_node(conn)
        conn.execute(
            f"INSERT INTO outbound_probe_runs ({_RUN_COLS}) VALUES ({', '.join(['?'] * 19)})",
            (run_id, node["id"], started_at, finished_at, status, raw_status, reason, sc, total_targets,
             avail, avg_lat, egress_info["public_ip"], bool(egress_info["public_ip_changed"]), fail_cnt, rec_cnt,
             json.dumps(group_statuses, ensure_ascii=True), finished_at,
             egress_info.get("public_ip_source", "unknown"), bool(egress_info.get("public_ip_verified"))),
        )
        for r in results:
            ps, pr = _validated_icmp_count_pair(r.get("sent_count"), r.get("received_count")) if str(r.get("probe_type") or "").upper() == "ICMP_PING" else (None, None)
            conn.execute(
                f"INSERT INTO outbound_probe_results ({_RESULT_COLS}) VALUES ({', '.join(['?'] * 20)})",
                (str(uuid.uuid4()), run_id, r["target_id"], r["target_name"], r["group"], r["probe_type"],
                 finished_at, r["success"], r["latency_ms"], r["packet_loss_percent"], r["rtt_jitter_ms"],
                 ps, pr, r.get("packet_loss_source") or "unknown", r.get("packet_loss_quality") or "unknown",
                 r["error_type"], r["error_message"], r["resolved_ip"], r["http_status"], json.dumps(r["dns_answers"][:8])),
            )
        if avail is not None:
            conn.execute(
                """INSERT INTO outbound_probe_samples
                   (id, timestamp, success_count, total_targets, success_rate, egress_ip, avg_latency_ms,
                    node_id, status, status_reason, public_ip_changed, consecutive_failure_count, consecutive_recovery_count)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (run_id, finished_at, sc, mc, avail / 100, egress_info["public_ip"], avg_lat or 0,
                 node["id"], status, reason, bool(egress_info["public_ip_changed"]), fail_cnt, rec_cnt),
            )
        retention_days = max(1, int(getattr(settings, "OUTBOUND_PROBE_RETENTION_DAYS", 30) or 30))
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=retention_days * 24)).isoformat()
        for tbl, col in (("outbound_probe_results", "sampled_at"), ("outbound_probe_runs", "finished_at"), ("outbound_probe_samples", "timestamp")):
            conn.execute(f"DELETE FROM {tbl} WHERE {col} < ?", (cutoff,))
        conn.execute("UPDATE outbound_probe_nodes SET last_seen_at = ?, updated_at = ? WHERE id = ?", (finished_at, finished_at, node["id"]))
        conn.commit()
    except Exception:
        conn.rollback()
        logger.exception("Failed to persist outbound probe run")
        raise
    finally:
        conn.close()
    return {
        "run_id": run_id, "node_id": node["id"], "node_name": node["node_name"],
        "status": status, "raw_status": raw_status, "status_reason": reason,
        "success_count": sc, "total_count": total_targets, "availability_percent": avail,
        "average_latency_ms": avg_lat, "public_ip": egress_info["public_ip"],
        "public_ip_changed": bool(egress_info["public_ip_changed"]),
        "consecutive_failure_count": fail_cnt, "consecutive_recovery_count": rec_cnt,
        "checked_at": finished_at, "groups": group_statuses, "targets": results,
    }


def record_outbound_probe_snapshot() -> None:
    run_outbound_probe_once(include_egress_ip=False)


def _decode_result_row(row: Any, recent_avail: dict[str, float] | None = None) -> dict:
    item = dict(row)
    try:
        item["dns_answers"] = json.loads(item.pop("dns_answers_json", "[]") or "[]")
    except (TypeError, ValueError):
        item["dns_answers"] = []
    item["group"] = item.pop("group_name", "business")
    if recent_avail is not None:
        item["recent_availability"] = recent_avail.get(item.get("target_id"))
    return item


def _recent_availability_map(conn, tenant_scope: str | None = None) -> dict[str, float]:
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    if tenant_scope is not None:
        rows = conn.execute(
            """SELECT result.target_id, COUNT(result.success) AS total_count,
                      SUM(CASE WHEN result.success IS TRUE THEN 1 ELSE 0 END) AS success_count
               FROM outbound_probe_results AS result
               JOIN outbound_probe_targets AS target ON target.id = result.target_id
               WHERE result.sampled_at >= ? AND COALESCE(target.tenant_id, 'tenant-default') = ?
               GROUP BY result.target_id""",
            (cutoff, tenant_scope),
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT target_id, COUNT(success) AS total_count,
                      SUM(CASE WHEN success IS TRUE THEN 1 ELSE 0 END) AS success_count
               FROM outbound_probe_results WHERE sampled_at >= ? GROUP BY target_id""",
            (cutoff,),
        ).fetchall()
    return {r["target_id"]: round(int(r["success_count"] or 0) / int(r["total_count"]) * 100, 2) for r in rows if r["total_count"]}


def _scheduler_health(finished_at: Any) -> tuple[str | None, bool, int]:
    next_check_at = None
    try:
        from core.scheduler_manager import scheduler
        job = scheduler.get_job("outbound_probe_sampler")
        if job and job.next_run_time:
            next_check_at = job.next_run_time.isoformat()
    except Exception:
        pass
    is_running, interrupted = True, 0
    if last_dt := _parse_iso_dt(finished_at):
        diff_min = (datetime.now(timezone.utc) - last_dt).total_seconds() / 60
        if diff_min > 3.0:
            is_running, interrupted = False, int(diff_min)
    return next_check_at, is_running, interrupted


def _get_outbound_status_for_tenant(*, history_hours: int, tenant_id: str) -> dict:
    scope = str(tenant_id or "tenant-default").strip() or "tenant-default"
    req_hours = _bounded_history_hours(history_hours)
    targets_cfg = list_outbound_targets(tenant_id=scope)
    conn = get_db_connection()
    try:
        node = _latest_node(conn)
        current = _latest_run(conn, node["id"])
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=req_hours)).isoformat()
        rows = conn.execute(
            """SELECT run.id AS run_id, run.started_at, run.finished_at,
                      result.target_id, result.target_name, result.group_name,
                      result.success, result.latency_ms,
                      COALESCE(target.purpose, 'platform_egress') AS purpose
               FROM outbound_probe_runs AS run
               JOIN outbound_probe_results AS result ON result.run_id = run.id
               JOIN outbound_probe_targets AS target ON target.id = result.target_id
               WHERE run.node_id = ? AND (run.finished_at >= ? OR run.id = ?)
                 AND COALESCE(target.tenant_id, 'tenant-default') = ?
               ORDER BY run.finished_at ASC, result.group_name, result.target_name""",
            (node["id"], cutoff, current["id"] if current else "", scope),
        ).fetchall()
        runs_by_id: dict[str, dict] = {}
        for row in rows:
            item = dict(row)
            b = runs_by_id.setdefault(str(item["run_id"]), {"id": str(item["run_id"]), "started_at": item.get("started_at"), "finished_at": item.get("finished_at"), "targets": [], "latencies": []})
            tr = {"target_id": item.get("target_id"), "target_name": item.get("target_name"), "group": item.get("group_name") or "business", "purpose": item.get("purpose") or EGRESS_PURPOSE, "success": item.get("success"), "latency_ms": item.get("latency_ms")}
            b["targets"].append(tr)
            if tr["success"] and tr.get("latency_ms") is not None and tr["purpose"] == EGRESS_PURPOSE:
                b["latencies"].append(float(tr["latency_ms"]))
        history, prev = [], None
        for b in runs_by_id.values():
            eg = _egress_only(b["targets"])
            sc, _, raw_st, avail = _probe_summary(eg)
            st, fc, rc = _status_with_hysteresis(prev, raw_st)
            history.append({
                "id": b["id"], "finished_at": b["finished_at"], "status": st, "raw_status": raw_st,
                "success_count": sc, "total_targets": len(eg), "availability_percent": avail,
                "average_latency_ms": round(sum(b["latencies"]) / len(b["latencies"]), 2) if b["latencies"] else None,
                "groups": _group_statuses(b["targets"]), "consecutive_failure_count": fc, "consecutive_recovery_count": rc,
            })
            prev = {"status": st, "consecutive_failure_count": fc, "consecutive_recovery_count": rc}
        current_payload = None
        if current:
            recent_avail = _recent_availability_map(conn, scope)
            cur_rows = conn.execute(
                f"""SELECT {_RESULT_JOIN_COLS} FROM outbound_probe_results AS result
                    JOIN outbound_probe_targets AS target ON target.id = result.target_id
                    WHERE result.run_id = ? AND COALESCE(target.tenant_id, 'tenant-default') = ?
                    ORDER BY result.group_name, result.target_name""",
                (current["id"], scope),
            ).fetchall()
            cur_targets = [_decode_result_row(r, recent_avail) for r in cur_rows]
            sc, mc, raw_st, avail = _probe_summary(cur_targets)
            lp = next((i for i in reversed(history) if i["id"] == current["id"]), None)
            st, fc, rc = (lp["status"], lp["consecutive_failure_count"], lp["consecutive_recovery_count"]) if lp else (raw_st, 0, 0)
            lats = [float(i["latency_ms"]) for i in cur_targets if i["success"] and i.get("latency_ms") is not None]
            tp = next((i for i in reversed(history[:-1]) if i["status"] != st), None)
            t_dt = _parse_iso_dt(tp.get("finished_at") if tp else current.get("started_at"))
            dur_s = max(0, int((datetime.now(timezone.utc) - t_dt).total_seconds())) if t_dt else 0
            next_chk, sched_ok, sched_int = _scheduler_health(current.get("finished_at"))
            current_payload = {
                "run_id": current["id"], "node_id": node["id"], "node_name": node["node_name"],
                "status": st, "raw_status": raw_st, "status_reason": _probe_status_reason(sc, mc, len(cur_targets)),
                "success_count": sc, "total_count": len(cur_targets), "availability_percent": avail,
                "average_latency_ms": round(sum(lats) / len(lats), 2) if lats else None,
                "p95_latency_ms": _percentile(lats, 0.95) if lats else None,
                "max_latency_ms": round(max(lats), 2) if lats else None,
                "status_duration_seconds": dur_s, "next_check_at": next_chk,
                "scheduler_is_running": sched_ok, "scheduler_interrupted_minutes": sched_int,
                "public_ip": "", "public_ip_changed": False,
                "consecutive_failure_count": fc, "consecutive_recovery_count": rc,
                "checked_at": current.get("finished_at"), "groups": _group_statuses(cur_targets),
                "targets": cur_targets, "connectivity_status": raw_st, "overall_status": st,
                "egress_ip": None, "status_reasons": [],
            }
        return {"current": current_payload, "history": _downsample_history(history), "history_hours": req_hours, "history_total_points": len(history), "targets": targets_cfg}
    finally:
        conn.close()


def get_outbound_status(*, history_hours: int = 24, tenant_id: str | None = None) -> dict:
    if tenant_id is not None:
        return _get_outbound_status_for_tenant(history_hours=history_hours, tenant_id=tenant_id)
    conn = get_db_connection()
    try:
        node = _latest_node(conn)
        current = _latest_run(conn, node["id"])
        req_hours = _bounded_history_hours(history_hours)
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=req_hours)).isoformat()
        runs = conn.execute(f"SELECT {_RUN_COLS} FROM outbound_probe_runs WHERE node_id = ? AND finished_at >= ? ORDER BY finished_at ASC", (node["id"], cutoff)).fetchall()
        current_payload = None
        if current:
            try:
                groups = json.loads(current.get("group_status_json") or "{}")
            except (TypeError, ValueError):
                groups = {}
            recent_avail = _recent_availability_map(conn)
            res_rows = conn.execute(f"SELECT {_RESULT_COLS} FROM outbound_probe_results WHERE run_id = ? ORDER BY group_name, target_name", (current["id"],)).fetchall()
            targets = [_decode_result_row(r, recent_avail) for r in res_rows]
            if current["status"] == STATUS_DEGRADED and bool(current.get("public_ip_changed")):
                conn_status = STATUS_HEALTHY if int(current["success_count"]) == int(current["total_targets"]) and int(current["total_targets"]) > 0 else STATUS_DEGRADED
            else:
                conn_status = current["status"]
            ev_row = conn.execute(f"SELECT {_EVENT_COLS} FROM outbound_egress_ip_events WHERE node_id = ? ORDER BY observed_at DESC LIMIT 1", (node["id"],)).fetchone()
            ev = dict(ev_row) if ev_row else {}
            prov_ok = sum(1 for ip in (ev.get("source_a_ip"), ev.get("source_b_ip")) if ip)
            exp_raw = os.environ.get("OUTBOUND_PROBE_EXPECTED_EGRESS_IP", "").strip()
            exp_list = [i.strip() for i in exp_raw.split(",") if i.strip()]
            match_ok = _check_ip_matches_expected(current["public_ip"]) if exp_raw and current.get("public_ip") else True
            egress_payload = {
                "address": current.get("public_ip") or "", "source": ev.get("public_ip_source") or "unknown",
                "verified": bool(ev.get("public_ip_verified")),
                "confidence": _egress_confidence(ev.get("public_ip_source") or "", prov_ok, bool(ev.get("consistent"))),
                "expected": exp_list, "match": match_ok,
                "status": ("match" if match_ok else "mismatch") if exp_raw and current.get("public_ip") else "none",
                "providers_succeeded": prov_ok, "providers_total": 2,
            }
            status_reasons = []
            if current.get("public_ip_changed"):
                sev = os.environ.get("OUTBOUND_PROBE_EGRESS_IP_MISMATCH_SEVERITY", "warning").lower()
                sev = sev if sev in ("info", "warning", "critical") else "warning"
                msg = f"当前公网出口 IP ({current.get('public_ip')}) 与期望静态 IP 不匹配，可能发生出口切换！" if exp_raw else f"公网出口 IP 发生变更 (当前为 {current.get('public_ip')})"
                status_reasons.append({"type": "egress_ip_mismatch", "severity": sev, "message": msg})
            if not _CONFIG_VALID and _CONFIG_ERRORS:
                status_reasons.append({"type": "configuration_error", "severity": "critical", "message": f"配置错误：OUTBOUND_PROBE_EXPECTED_EGRESS_IP 格式非法 — {_CONFIG_ERRORS[0]}"})
            lats = [float(i["latency_ms"]) for i in targets if i["success"] and i.get("latency_ms") is not None]
            dur_s = 0
            if current["status"]:
                diff_r = conn.execute("SELECT finished_at FROM outbound_probe_runs WHERE node_id = ? AND status != ? ORDER BY finished_at DESC LIMIT 1", (node["id"], current["status"])).fetchone()
                t_raw = diff_r[0] if diff_r and diff_r[0] else (r[0] if (r := conn.execute("SELECT started_at FROM outbound_probe_runs WHERE node_id = ? ORDER BY finished_at ASC LIMIT 1", (node["id"],)).fetchone()) else None)
                if t_dt := _parse_iso_dt(t_raw):
                    dur_s = max(0, int((datetime.now(timezone.utc) - t_dt).total_seconds()))
            next_chk, sched_ok, sched_int = _scheduler_health(current.get("finished_at"))
            current_payload = {
                "run_id": current["id"], "node_id": node["id"], "node_name": node["node_name"],
                "status": current["status"], "raw_status": current["raw_status"], "status_reason": current["status_reason"],
                "success_count": int(current["success_count"]), "total_count": int(current["total_targets"]),
                "availability_percent": current["availability_percent"], "average_latency_ms": current["average_latency_ms"],
                "p95_latency_ms": _percentile(lats, 0.95) if lats else None, "max_latency_ms": max(lats) if lats else None,
                "status_duration_seconds": dur_s, "next_check_at": next_chk,
                "scheduler_is_running": sched_ok, "scheduler_interrupted_minutes": sched_int,
                "public_ip": current.get("public_ip") or "", "public_ip_changed": bool(current.get("public_ip_changed")),
                "consecutive_failure_count": int(current["consecutive_failure_count"]),
                "consecutive_recovery_count": int(current["consecutive_recovery_count"]),
                "checked_at": current["finished_at"], "groups": groups, "targets": targets,
                "connectivity_status": conn_status, "overall_status": current["status"],
                "egress_ip": egress_payload, "status_reasons": status_reasons,
            }
        history = []
        for row in runs:
            item = dict(row)
            try:
                item["groups"] = json.loads(item.pop("group_status_json", "{}") or "{}")
            except (TypeError, ValueError):
                item["groups"] = {}
            history.append(item)
        return {"current": current_payload, "history": _downsample_history(history), "history_hours": req_hours, "history_total_points": len(history), "targets": list_outbound_targets()}
    finally:
        conn.close()


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    pos = (len(ordered) - 1) * percentile
    lo, hi = int(pos), min(int(pos) + 1, len(ordered) - 1)
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (pos - lo), 2)


def get_outbound_target_history(*, target_id: str, history_hours: int = 24, start_time: str | None = None, end_time: str | None = None, tenant_id: str | None = None) -> dict | None:
    conn = get_db_connection()
    try:
        target_row = conn.execute(
            """SELECT id, target_name, host, port, probe_type, group_name, url, expected_status_code,
                      expected_keyword, timeout_ms, enabled, is_active, created_at, updated_at
               FROM outbound_probe_targets
               WHERE id = ? AND (? IS NULL OR COALESCE(tenant_id, 'tenant-default') = ?)""",
            (target_id, tenant_id, tenant_id),
        ).fetchone()
        if not target_row:
            return None
        base_sql = (
            f"SELECT {_RESULT_JOIN_COLS}, run.status AS run_status, run.public_ip "
            "FROM outbound_probe_results AS result JOIN outbound_probe_runs AS run ON run.id = result.run_id "
            "WHERE result.target_id = ? AND result.sampled_at >= ?"
        )
        if start_time and end_time:
            rows = conn.execute(base_sql + " AND result.sampled_at <= ? ORDER BY result.sampled_at ASC", (target_id, start_time, end_time)).fetchall()
            sdt, edt = _parse_iso_dt(start_time), _parse_iso_dt(end_time)
            req_hours = int((edt - sdt).total_seconds() / 3600) if sdt and edt else 24
        else:
            req_hours = _bounded_history_hours(history_hours)
            cutoff = (datetime.now(timezone.utc) - timedelta(hours=req_hours)).isoformat()
            rows = conn.execute(base_sql + " ORDER BY result.sampled_at ASC", (target_id, cutoff)).fetchall()
        samples, latencies = [], []
        for row in rows:
            item = _decode_result_row(row)
            if item.get("latency_ms") is not None:
                item["latency_ms"] = float(item["latency_ms"])
                if item["success"]:
                    latencies.append(item["latency_ms"])
            for f in ("packet_loss_percent", "rtt_jitter_ms"):
                if item.get(f) is not None:
                    item[f] = float(item[f])
            for f in ("packets_sent", "packets_received"):
                if item.get(f) is not None:
                    item[f] = int(item[f])
            samples.append(item)
        sc, mc, _, avail = _probe_summary(samples)
        return {
            "target": dict(target_row), "history_hours": req_hours, "history_total_points": len(samples),
            "summary": {
                "sample_count": len(samples), "success_count": sc, "failure_count": mc - sc,
                "availability_percent": avail,
                "average_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else None,
                "p50_latency_ms": _percentile(latencies, 0.50), "p95_latency_ms": _percentile(latencies, 0.95),
                "max_latency_ms": round(max(latencies), 2) if latencies else None,
            },
            "latest": samples[-1] if samples else None, "history": _downsample_history(samples),
        }
    finally:
        conn.close()
