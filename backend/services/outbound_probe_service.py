"""Production-grade internet outbound health probes.

The service deliberately keeps the probing policy out of the API layer. It
supports target-level results, grouped status, hysteresis, SSRF protection and
independent egress-IP checks while remaining usable in offline unit tests.
"""

from __future__ import annotations

import concurrent.futures
import http.client
import ipaddress
import json
import logging
import os
import re
import socket
import ssl
import struct
import subprocess
import time
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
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
# Only platform_egress targets decide the platform egress health; customer
# and WAN-path targets are reported per target (a customer refusing ICMP must
# not raise an "egress down" alarm).
PURPOSES = {"platform_egress", "customer_reachability", "wan_path"}
EGRESS_PURPOSE = "platform_egress"
ERROR_TYPES = {
    "DNS_FAILED",
    "CONNECT_TIMEOUT",
    "CONNECTION_REFUSED",
    "NETWORK_UNREACHABLE",
    "TLS_FAILED",
    "HTTP_STATUS_ERROR",
    "SSRF_BLOCKED",
    "UNKNOWN",
}
_HOSTNAME_RE = re.compile(r"^[A-Za-z0-9._:-]{1,253}$")
_MAX_BODY_BYTES = 64 * 1024
# Storage keeps 30 days, but one API/chart query is intentionally limited to
# seven days to keep response size and rendering latency predictable.
OUTBOUND_MAX_HISTORY_HOURS = 7 * 24
OUTBOUND_MAX_HISTORY_POINTS = 1500
ICMP_ECHO_COUNT = 5


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _bounded_history_hours(history_hours: int) -> int:
    return max(1, min(int(history_hours or 24), OUTBOUND_MAX_HISTORY_HOURS))


def _downsample_history(items: list[dict], max_points: int = OUTBOUND_MAX_HISTORY_POINTS) -> list[dict]:
    """Keep chart payloads bounded while preserving the first and last sample."""
    if len(items) <= max_points:
        return items
    if max_points < 2:
        return items[-1:]
    step = (len(items) - 1) / (max_points - 1)
    indexes = [round(index * step) for index in range(max_points)]
    return [items[index] for index in indexes]


def _allow_private_targets() -> bool:
    return os.environ.get("OUTBOUND_PROBE_ALLOW_PRIVATE_NETWORKS", "false").lower() in {"1", "true", "yes"}


def _allowed_private_networks() -> list[ipaddress._BaseNetwork]:
    raw = os.environ.get("OUTBOUND_PROBE_ALLOWED_CIDRS", "")
    networks = []
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        try:
            networks.append(ipaddress.ip_network(item, strict=False))
        except ValueError:
            logger.warning("Ignoring invalid OUTBOUND_PROBE_ALLOWED_CIDRS entry")
    return networks


_POLICY_CACHE_TTL = 30.0
_policy_cache: dict = {"expires": 0.0, "networks": []}


def _approved_policy_networks() -> list[ipaddress._BaseNetwork]:
    """Enabled, unexpired private networks approved in probe_destination_policies."""
    now = time.monotonic()
    if _policy_cache["expires"] > now:
        return list(_policy_cache["networks"])
    networks: list[ipaddress._BaseNetwork] = []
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
                networks.append(ipaddress.ip_network(str(row["network"]), strict=False))
            except ValueError:
                continue
    except Exception:
        # Fail closed: without the policy table only the env allow-list applies.
        logger.warning("Probe destination policies unavailable; using environment allow-list only", exc_info=True)
    _policy_cache.update(expires=now + _POLICY_CACHE_TTL, networks=networks)
    return networks


def reset_policy_cache() -> None:
    _policy_cache.update(expires=0.0, networks=[])


_ALWAYS_DENIED = tuple(ipaddress.ip_network(net) for net in (
    "169.254.0.0/16",   # link-local incl. cloud metadata 169.254.169.254
    "100.100.100.200/32",  # Alibaba Cloud metadata
    "fd00:ec2::254/128",  # AWS IPv6 metadata
))


def _is_allowed_ip(address: str) -> bool:
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return False
    mapped = getattr(parsed, "ipv4_mapped", None)
    if mapped is not None:
        parsed = mapped  # ::ffff:10.0.0.1 is judged as 10.0.0.1
    if parsed.is_loopback or parsed.is_link_local or parsed.is_multicast or parsed.is_unspecified or parsed.is_reserved:
        return False
    if any(parsed.version == net.version and parsed in net for net in _ALWAYS_DENIED):
        return False
    if parsed.version == 4 and parsed == ipaddress.ip_address("255.255.255.255"):
        return False
    if not parsed.is_global:
        # Private, CGNAT (100.64/10), benchmarking and other non-global space:
        # allowed only inside the env limit AND an approved policy (or the
        # legacy explicit CIDR allow-list).
        if not _allow_private_targets():
            return False
        if any(parsed.version == net.version and parsed in net for net in _allowed_private_networks()):
            return True
        return any(parsed.version == net.version and parsed in net for net in _approved_policy_networks())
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
    """Resolve all addresses and reject private/link-local destinations.

    Validation is repeated immediately before connecting to reduce DNS
    rebinding risk. The resulting addresses are used for the connection so a
    second resolver lookup cannot silently change the destination.
    """
    host = _validate_host_syntax(host)
    try:
        literal = ipaddress.ip_address(host)
        addresses = [str(literal)]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            addresses = list(dict.fromkeys(str(item[4][0]) for item in infos if item[4]))
        except socket.gaierror as exc:
            raise OSError("DNS_FAILED") from exc
    if not addresses:
        raise OSError("DNS_FAILED")
    blocked = [address for address in addresses if not _is_allowed_ip(address)]
    if blocked:
        raise PermissionError("SSRF_BLOCKED")
    return addresses


def normalize_target_payload(payload: dict, *, target_id: str | None = None) -> dict:
    """Validate and normalize a target without performing network I/O."""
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
            scheme = "https" if probe_type == "HTTPS_GET" else "http"
            url = f"{scheme}://{host}"
        parsed = urlsplit(url)
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
            raise ValueError("HTTP probes require a valid http(s) URL")
        if probe_type == "HTTPS_GET" and parsed.scheme.lower() != "https":
            raise ValueError("HTTPS_GET requires an https URL")
        if probe_type == "HTTP_GET" and parsed.scheme.lower() != "http":
            raise ValueError("HTTP_GET requires an http URL")
        host = parsed.hostname
        if parsed.port:
            port = parsed.port
        else:
            port = 443 if parsed.scheme.lower() == "https" else 80
    else:
        _validate_host_syntax(host)
        try:
            port = int(payload.get("port", 53 if probe_type == "DNS_RESOLVE" else 443))
        except (TypeError, ValueError) as exc:
            raise ValueError("Port must be an integer") from exc
    try:
        configured_ip = ipaddress.ip_address(host)
        if not _is_allowed_ip(str(configured_ip)):
            raise ValueError("Target address is not allowed")
    except ValueError as exc:
        # Preserve the explicit policy error for IP literals while allowing
        # ordinary DNS names to be validated again immediately before connect.
        if str(exc) == "Target address is not allowed":
            raise
    if probe_type == "ICMP_PING":
        port = int(payload.get("port") or 0)
        if not 0 <= port <= 65535:
            raise ValueError("Port must be between 0 and 65535")
    elif not 1 <= port <= 65535:
        raise ValueError("Port must be between 1 and 65535")
    try:
        timeout_ms = int(payload.get("timeout_ms", 2000))
    except (TypeError, ValueError) as exc:
        raise ValueError("timeout_ms must be an integer") from exc
    if not 100 <= timeout_ms <= 10000:
        raise ValueError("timeout_ms must be between 100 and 10000")
    expected_status = payload.get("expected_status_code", 200)
    try:
        expected_status = int(expected_status) if expected_status is not None else 200
    except (TypeError, ValueError) as exc:
        raise ValueError("expected_status_code must be an integer") from exc
    if not 100 <= expected_status <= 599:
        raise ValueError("expected_status_code must be between 100 and 599")
    keyword = str(payload.get("expected_keyword") or "")[:128]
    return {
        "id": target_id or payload.get("id") or str(uuid.uuid4()),
        "target_name": name,
        "host": host,
        "port": port,
        "probe_type": probe_type,
        "group_name": group_name,
        "purpose": purpose,
        "customer_id": str(payload.get("customer_id") or "").strip()[:64] or None,
        "service_id": str(payload.get("service_id") or "").strip()[:64] or None,
        "link_id": str(payload.get("link_id") or "").strip()[:64] or None,
        "url": url,
        "expected_status_code": expected_status,
        "expected_keyword": keyword,
        "timeout_ms": timeout_ms,
        "enabled": bool(payload.get("enabled", payload.get("is_active", True))),  # BOOLEAN columns in PG
        "updated_at": utc_now_iso(),
    }


def _classify_error(exc: BaseException) -> tuple[str, str]:
    if isinstance(exc, PermissionError) and str(exc) == "SSRF_BLOCKED":
        return "SSRF_BLOCKED", "Target address is not allowed"
    if isinstance(exc, OSError) and str(exc) in {"SOURCE_FAMILY_MISMATCH", "SOURCE_BIND_UNSUPPORTED"}:
        return "SOURCE_BIND_UNSUPPORTED", "The requested source address cannot be bound for this probe path"
    if isinstance(exc, OSError) and str(exc) == "DNS_FAILED":
        return "DNS_FAILED", "Target name could not be resolved"
    if isinstance(exc, socket.timeout) or isinstance(exc, TimeoutError):
        return "CONNECT_TIMEOUT", "Connection timed out"
    if isinstance(exc, ConnectionRefusedError):
        return "CONNECTION_REFUSED", "Connection refused"
    if isinstance(exc, OSError):
        message = str(exc).lower()
        if any(token in message for token in ("network is unreachable", "no route", "host is down")):
            return "NETWORK_UNREACHABLE", "Network is unreachable"
    if isinstance(exc, ssl.SSLError):
        return "TLS_FAILED", "TLS handshake failed"
    return "UNKNOWN", "Probe failed"


def _base_result(target: dict) -> dict:
    return {
        "target_id": target["id"],
        "target_name": target["target_name"],
        "group": target.get("group_name") or "business",
        "purpose": target.get("purpose") or EGRESS_PURPOSE,
        "probe_type": target.get("probe_type") or "TCP_CONNECT",
        "success": False,
        "latency_ms": None,
        "packet_loss_percent": None,
        "packet_loss_source": "unknown",
        "packet_loss_quality": "unknown",
        "rtt_jitter_ms": None,
        "error_type": None,
        "error_message": None,
        "resolved_ip": None,
        "http_status": None,
        "dns_answers": [],
        # ICMP quality consumers must use measured packet counts.  Keep these
        # nullable because DNS/TCP/HTTP probes do not have echo semantics.
        "sent_count": None,
        "received_count": None,
        "source_ip_requested": "",
        "source_ip_used": "",
        "unsupported": False,
    }


def _parse_icmp_quality(output: str) -> tuple[float | None, float | None, float | None]:
    """Extract mean echo RTT, packet loss, and mean absolute RTT change."""

    text = str(output or "")
    echo_rtts = [
        float(value)
        for value in re.findall(r"time\s*[=<]\s*([0-9]+(?:\.[0-9]+)?)\s*ms", text, re.IGNORECASE)
    ]
    average_rtt = sum(echo_rtts) / len(echo_rtts) if echo_rtts else None
    if average_rtt is None:
        summary = re.search(
            r"(?:rtt|round-trip).*?=\s*[0-9.]+/([0-9.]+)/[0-9.]+/[0-9.]+\s*ms",
            text,
            re.IGNORECASE,
        )
        if summary:
            average_rtt = float(summary.group(1))
        else:
            windows_summary = re.search(r"Average\s*=\s*([0-9.]+)\s*ms", text, re.IGNORECASE)
            if windows_summary:
                average_rtt = float(windows_summary.group(1))

    loss_match = re.search(r"([0-9]+(?:\.[0-9]+)?)%\s*packet loss", text, re.IGNORECASE)
    if not loss_match:
        loss_match = re.search(r"\(([0-9]+(?:\.[0-9]+)?)%\s*loss\)", text, re.IGNORECASE)
    packet_loss = float(loss_match.group(1)) if loss_match else None
    jitter = None
    if len(echo_rtts) >= 2:
        jitter = sum(abs(right - left) for left, right in zip(echo_rtts, echo_rtts[1:])) / (len(echo_rtts) - 1)
    return average_rtt, packet_loss, jitter


def _parse_icmp_counts(output: str) -> tuple[int | None, int | None]:
    """Return actual echo request/reply counts from common ping formats.

    Packet loss is intentionally derived from these counts when available;
    the summary percentage is retained only as a compatibility fallback for
    older platform output that omits the two counters.
    """

    text = str(output or "")
    linux = re.search(
        r"(?P<sent>\d+)\s+packets?\s+transmitted,\s*(?P<received>\d+)\s+(?:packets?\s+)?received",
        text,
        re.IGNORECASE,
    )
    if linux:
        return int(linux.group("sent")), int(linux.group("received"))
    windows = re.search(
        r"Sent\s*=\s*(?P<sent>\d+)\s*,\s*Received\s*=\s*(?P<received>\d+)",
        text,
        re.IGNORECASE,
    )
    if windows:
        return int(windows.group("sent")), int(windows.group("received"))
    return None, None


def _validated_icmp_count_pair(sent: object, received: object) -> tuple[int | None, int | None]:
    """Return only a complete, physically possible echo count pair."""
    if (
        not isinstance(sent, int)
        or isinstance(sent, bool)
        or not isinstance(received, int)
        or isinstance(received, bool)
        or sent <= 0
        or received < 0
        or received > sent
    ):
        return None, None
    return sent, received


def _validated_icmp_counts(output: str) -> tuple[int | None, int | None]:
    return _validated_icmp_count_pair(*_parse_icmp_counts(output))


def _icmp_count_summary_present(output: str) -> bool:
    text = str(output or "")
    return bool(
        re.search(r"packets?\s+transmitted", text, re.IGNORECASE)
        or re.search(r"Sent\s*=", text, re.IGNORECASE)
    )


def _icmp_reported_source(output: str) -> str:
    """Read the source from the process header, never from an echo reply."""
    header = re.search(r"^PING(?:ING)?\s+[^\r\n]+?\s+from\s+(\S+)", output, re.IGNORECASE | re.MULTILINE)
    if not header:
        return ""
    candidate = header.group(1)
    if "." in candidate and candidate.count(":") == 1:
        candidate = candidate.removesuffix(":")
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        return ""


def _socket_family_for_address(address: str) -> int:
    return socket.AF_INET6 if ":" in str(address) else socket.AF_INET


def _socket_endpoint(address: str, port: int) -> tuple:
    return (address, port, 0, 0) if _socket_family_for_address(address) == socket.AF_INET6 else (address, port)


def _create_connected_socket(address: str, port: int, timeout: float, *, source_ip: str | None = None):
    """Connect to a validated address, optionally binding the local source.

    The destination has already passed ``_resolve_and_validate``.  Binding is
    performed on the socket before connect, so a requested source cannot be
    silently ignored.  Route verification remains a separate concern owned by
    the WAN line probe service.
    """

    family = _socket_family_for_address(address)
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        if source_ip:
            source = str(source_ip).strip()
            ipaddress.ip_address(source)
            if _socket_family_for_address(source) != family:
                raise OSError("SOURCE_FAMILY_MISMATCH")
            sock.bind(_socket_endpoint(source, 0))
        sock.connect(_socket_endpoint(address, port))
        return sock
    except Exception:
        sock.close()
        raise


def _probe_icmp(target: dict, *, source_ip: str | None = None, vrf_name: str = "", tenant_id: str = "") -> dict:
    import platform
    from core.subprocess_utils import decode_console_output, run_console_command
    result = _base_result(target)
    result["success"] = None
    host = target["host"]
    timeout_ms = int(target.get("timeout_ms", 2000))
    result["source_ip_requested"] = str(source_ip or "")
    try:
        if vrf_name:
            from services.wan_vrf import is_linux_vrf, validate_vrf_probe

            try:
                validate_vrf_probe(tenant_id, vrf_name, "ICMP_PING", host)
            except ValueError as exc:
                return {**result, "unsupported": True, "error_type": "VRF_UNSUPPORTED", "error_message": str(exc)}
            if source_ip or not is_linux_vrf(vrf_name):
                return {**result, "unsupported": True, "error_type": "VRF_UNAVAILABLE", "error_message": "The assigned device is not available as a Linux VRF"}
        # Check SSRF/Allowed destination first (resolve IP)
        addresses = _resolve_and_validate(host, 80)
        ip_addr = addresses[0]
        if source_ip:
            source = str(source_ip).strip()
            try:
                ipaddress.ip_address(source)
            except ValueError:
                result.update(
                    unsupported=True,
                    error_type="SOURCE_BIND_UNSUPPORTED",
                    error_message="Source-IP binding requires a valid IP address",
                )
                return result
            if _socket_family_for_address(source) != _socket_family_for_address(ip_addr):
                result.update(
                    unsupported=True,
                    error_type="SOURCE_BIND_UNSUPPORTED",
                    error_message="Source and destination address families do not match",
                )
                return result
        
        system = platform.system().lower()
        if system == "windows":
            per_echo_timeout_ms = max(100, int(timeout_ms / ICMP_ECHO_COUNT))
            cmd = ["ping", "-n", str(ICMP_ECHO_COUNT), "-w", str(per_echo_timeout_ms)]
            if source_ip:
                cmd.extend(["-S", str(source_ip)])
            cmd.append(ip_addr)
        else:
            timeout_sec = max(1, int((timeout_ms + 999) / 1000))
            cmd = ["ping", "-n", "-c", str(ICMP_ECHO_COUNT), "-i", "0.2", "-W", str(timeout_sec), "-w", str(timeout_sec)]
            if source_ip:
                cmd.extend(["-I", str(source_ip)])
            if vrf_name:
                cmd.extend(["-I", vrf_name])
            cmd.append(ip_addr)

        try:
            proc = run_console_command(cmd, timeout=timeout_ms / 1000 + 1)
        except FileNotFoundError:
            result.update(error_type="ICMP_TOOL_MISSING", error_message="Ping executable is unavailable")
            return result
        except PermissionError:
            result.update(error_type="ICMP_PERMISSION_DENIED", error_message="Permission denied when launching ping")
            return result
        except subprocess.TimeoutExpired as exc:
            output = f"{decode_console_output(exc.stdout)}\n{decode_console_output(exc.stderr)}"
            returncode = None
        else:
            output = f"{proc.stdout}\n{proc.stderr}"
            returncode = proc.returncode

        message = output.strip()
        diagnostic = message.lower()
        if any(token in diagnostic for token in ("operation not permitted", "permission denied", "access is denied")):
            result.update(error_type="ICMP_PERMISSION_DENIED", error_message=message)
            return result
        if "cannot assign requested address" in diagnostic:
            result.update(error_type="SOURCE_BIND_UNSUPPORTED", error_message=message)
            return result
        if "network is unreachable" in diagnostic or "no route to host" in diagnostic:
            result.update(error_type="NETWORK_UNREACHABLE", error_message=message)
            return result
        if system == "windows" and any(token in diagnostic for token in (
            "destination host unreachable", "destination net unreachable", "destination network unreachable",
            "general failure", "无法访问目标主机", "无法访问目标网络", "一般故障",
        )):
            # Windows can count ICMP unreachable messages as received packets.
            result.update(error_type="PING_FAILED", error_message=message)
            return result

        average_rtt, packet_loss, jitter = _parse_icmp_quality(output)
        parsed_counts = _parse_icmp_counts(output)
        sent_count, received_count = _validated_icmp_count_pair(*parsed_counts)
        result["sent_count"] = sent_count
        result["received_count"] = received_count
        if sent_count is not None and received_count is not None:
            packet_loss = round((sent_count - received_count) / sent_count * 100, 2)
            result["packet_loss_source"] = "packet_counts"
            result["packet_loss_quality"] = "measured"
        elif _icmp_count_summary_present(output):
            # An observed but impossible/incomplete count pair must not fall
            # back to the textual percentage: it may be a malformed result.
            packet_loss = None
            result["packet_loss_source"] = "invalid_counts"
            result["packet_loss_quality"] = "invalid"
        elif packet_loss is not None:
            result["packet_loss_source"] = "summary_percentage"
            result["packet_loss_quality"] = "unweighted_legacy"
        result["packet_loss_percent"] = packet_loss
        result["rtt_jitter_ms"] = jitter
        echo_confirmed = system != "windows" or average_rtt is not None or bool(
            re.search(r"\bttl\s*=\s*\d+|时间\s*[=<]\s*\d+\s*ms", output, re.IGNORECASE)
        )
        if returncode is None:
            result.update(
                error_type="ICMP_EXECUTION_TIMEOUT",
                error_message=message or "Ping process exceeded its execution deadline",
            )
        elif echo_confirmed and (
            (returncode == 0 and received_count != 0) or (returncode == 1 and (received_count or 0) > 0)
        ):
            result.update(success=True, latency_ms=average_rtt)
        elif returncode in (0, 1) and sent_count is not None and received_count == 0:
            result.update(success=False, error_type="CONNECT_TIMEOUT", error_message=message)
        else:
            result.update(error_type="PING_FAILED", error_message=f"Ping exited with code {returncode}: {message}".rstrip())
        if result["success"] is not None:
            result.update(resolved_ip=ip_addr, source_ip_used=_icmp_reported_source(output) if source_ip else "")
    except Exception as exc:
        result["error_type"], result["error_message"] = _classify_error(exc)
    return result


def _probe_tcp(target: dict, *, source_ip: str | None = None) -> dict:
    result = _base_result(target)
    result["source_ip_requested"] = str(source_ip or "")
    started = time.perf_counter()
    try:
        addresses = _resolve_and_validate(target["host"], int(target["port"]))
        last_error: BaseException | None = None
        for address in addresses:
            try:
                sock = _create_connected_socket(
                    address,
                    int(target["port"]),
                    int(target["timeout_ms"]) / 1000,
                    source_ip=source_ip,
                )
                try:
                    result.update(success=True, latency_ms=round((time.perf_counter() - started) * 1000, 2), resolved_ip=address, source_ip_used=str(source_ip or ""))
                    return result
                finally:
                    sock.close()
            except BaseException as exc:  # one address may fail while another works
                last_error = exc
        raise last_error or OSError("Connection failed")
    except BaseException as exc:
        result["error_type"], result["error_message"] = _classify_error(exc)
        return result


def _probe_dns(target: dict, *, source_ip: str | None = None) -> dict:
    result = _base_result(target)
    result["source_ip_requested"] = str(source_ip or "")
    started = time.perf_counter()
    try:
        host = _validate_host_syntax(target["host"])
        
        is_ip = False
        try:
            ipaddress.ip_address(host)
            is_ip = True
        except ValueError:
            pass
            
        if is_ip:
            if not _is_allowed_ip(host):
                raise PermissionError("SSRF_BLOCKED")
            timeout = float(target.get("timeout_ms") or 2000) / 1000.0
            
            # Send UDP DNS query for www.baidu.com
            domain = "www.baidu.com"
            header = struct.pack("!HHHHHH", 0x1a2b, 0x0100, 1, 0, 0, 0)
            qname = b""
            for part in domain.split("."):
                if not part:
                    continue
                part_bytes = part.encode("utf-8")
                qname += struct.pack("B", len(part_bytes)) + part_bytes
            qname += b"\x00"
            question = qname + struct.pack("!HH", 1, 1)
            packet = header + question
            
            family = _socket_family_for_address(host)
            sock = socket.socket(family, socket.SOCK_DGRAM)
            sock.settimeout(timeout)
            try:
                if source_ip:
                    source = str(source_ip).strip()
                    ipaddress.ip_address(source)
                    if _socket_family_for_address(source) != family:
                        raise OSError("SOURCE_FAMILY_MISMATCH")
                    sock.bind(_socket_endpoint(source, 0))
                destination = _socket_endpoint(host, int(target.get("port") or 53))
                sock.sendto(packet, destination)
                data, _ = sock.recvfrom(512)
                if len(data) >= 12:
                    tx_id, flags = struct.unpack("!HH", data[:4])
                    if tx_id == 0x1a2b:
                        latency = round((time.perf_counter() - started) * 1000, 2)
                        result.update(success=True, latency_ms=latency, resolved_ip=host, source_ip_used=str(source_ip or ""))
                        return result
                raise ValueError("Invalid DNS response")
            finally:
                sock.close()
        else:
            if source_ip:
                # System resolver calls do not expose a local source binding;
                # claiming that a source-specific route was exercised would
                # turn a target DNS answer into false circuit evidence.
                result.update(
                    unsupported=True,
                    error_type="SOURCE_BIND_UNSUPPORTED",
                    error_message="Source-IP binding is unsupported for hostname DNS resolution",
                )
                return result
            answers = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
            ips = list(dict.fromkeys(str(item[4][0]) for item in answers if item[4]))
            allowed = [ip for ip in ips if _is_allowed_ip(ip)]
            if not allowed:
                raise PermissionError("SSRF_BLOCKED")
            result.update(success=True, latency_ms=round((time.perf_counter() - started) * 1000, 2), resolved_ip=allowed[0], dns_answers=allowed[:8])
    except BaseException as exc:
        result["error_type"], result["error_message"] = _classify_error(exc)
    return result


def _http_request(target: dict, *, source_ip: str | None = None) -> dict:
    result = _base_result(target)
    result["source_ip_requested"] = str(source_ip or "")
    started = time.perf_counter()
    parsed = urlsplit(target.get("url") or "")
    try:
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Invalid HTTP URL")
        host = parsed.hostname
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        addresses = _resolve_and_validate(host, port)
        address = addresses[0]
        raw_sock = _create_connected_socket(
            address,
            port,
            int(target["timeout_ms"]) / 1000,
            source_ip=source_ip,
        )
        connection = None
        try:
            if parsed.scheme == "https":
                context = ssl.create_default_context()
                raw_sock = context.wrap_socket(raw_sock, server_hostname=host)
            connection = http.client.HTTPConnection(host, port, timeout=int(target["timeout_ms"]) / 1000)
            connection.sock = raw_sock
            path = parsed.path or "/"
            if parsed.query:
                path += "?" + parsed.query
            connection.putrequest("GET", path, skip_host=True, skip_accept_encoding=True)
            connection.putheader("Host", host)
            connection.putheader("User-Agent", "Nexora-NetOps-OutboundProbe/1.0")
            connection.putheader("Accept", "text/plain,text/html;q=0.8,*/*;q=0.1")
            connection.endheaders()
            response = connection.getresponse()
            body = response.read(_MAX_BODY_BYTES).decode("utf-8", errors="replace")
            result["http_status"] = int(response.status)
            expected = int(target.get("expected_status_code") or 200)
            keyword = str(target.get("expected_keyword") or "")
            if response.status != expected:
                result["error_type"] = "HTTP_STATUS_ERROR"
                result["error_message"] = f"Expected HTTP {expected}, received {response.status}"
            elif keyword and keyword not in body:
                result["error_type"] = "HTTP_STATUS_ERROR"
                result["error_message"] = "Expected response keyword was not found"
            else:
                result.update(success=True, latency_ms=round((time.perf_counter() - started) * 1000, 2), resolved_ip=address, source_ip_used=str(source_ip or ""))
        finally:
            try:
                if connection is not None:
                    connection.close()
            except Exception:
                try:
                    raw_sock.close()
                except Exception:
                    pass
    except BaseException as exc:
        result["error_type"], result["error_message"] = _classify_error(exc)
    return result


def _probe_target(target: dict, *, source_ip: str | None = None, vrf_name: str = "", tenant_id: str = "") -> dict:
    probe_type = str(target.get("probe_type") or "TCP_CONNECT").upper()
    if vrf_name:
        if probe_type != "ICMP_PING":
            return {**_base_result(target), "success": None, "unsupported": True, "error_type": "VRF_UNSUPPORTED"}
        return _probe_icmp(target, source_ip=source_ip, vrf_name=vrf_name, tenant_id=tenant_id)
    if probe_type == "DNS_RESOLVE":
        return _probe_dns(target, source_ip=source_ip) if source_ip else _probe_dns(target)
    if probe_type in {"HTTP_GET", "HTTPS_GET"}:
        return _http_request(target, source_ip=source_ip) if source_ip else _http_request(target)
    if probe_type == "ICMP_PING":
        return _probe_icmp(target, source_ip=source_ip) if source_ip else _probe_icmp(target)
    return _probe_tcp(target, source_ip=source_ip) if source_ip else _probe_tcp(target)


def _raw_status(success_count: int, total_targets: int) -> str:
    if total_targets <= 0:
        return STATUS_UNKNOWN
    if success_count == total_targets:
        return STATUS_HEALTHY
    if success_count == 0:
        return STATUS_UNAVAILABLE
    return STATUS_DEGRADED


def _probe_summary(results: list[dict]) -> tuple[int, int, str, float | None]:
    measured = sum(item["success"] is not None for item in results)
    successes = sum(item["success"] is True for item in results)
    status = _raw_status(successes, measured) if measured == len(results) else STATUS_UNKNOWN
    availability = round(successes / measured * 100, 2) if measured else None
    return successes, measured, status, availability


def _probe_status_reason(successes: int, measured: int, total: int) -> str:
    if not total:
        return "没有探测样本"
    if measured < total:
        return f"监控覆盖不足，{total - measured} / {total} 个目标未取得有效测量"
    return f"{successes} / {total} 个目标可用"


def _status_with_hysteresis(previous: dict | None, raw_status: str) -> tuple[str, int, int]:
    if not previous:
        if raw_status == STATUS_HEALTHY:
            return STATUS_HEALTHY, 0, 1
        if raw_status == STATUS_UNKNOWN:
            return STATUS_UNKNOWN, 0, 0
        return STATUS_UNKNOWN, 1, 0
    current = str(previous.get("status") or STATUS_UNKNOWN)
    failures = int(previous.get("consecutive_failure_count") or 0)
    recoveries = int(previous.get("consecutive_recovery_count") or 0)
    if raw_status == STATUS_UNKNOWN:
        return STATUS_UNKNOWN, 0, 0
    if raw_status == STATUS_HEALTHY:
        recoveries += 1
        failures = 0
        if current in {STATUS_UNAVAILABLE, STATUS_DEGRADED, STATUS_UNKNOWN} and recoveries < 2:
            return current, failures, recoveries
        return STATUS_HEALTHY, failures, recoveries
    failures += 1
    recoveries = 0
    if current in {STATUS_HEALTHY, STATUS_DEGRADED, STATUS_UNKNOWN} and failures < 3:
        return current, failures, recoveries
    return raw_status, failures, recoveries


def _egress_only(results: list[dict]) -> list[dict]:
    return [item for item in results if (item.get("purpose") or EGRESS_PURPOSE) == EGRESS_PURPOSE]


def _group_statuses(results: list[dict]) -> dict[str, dict]:
    grouped: dict[str, list[dict]] = {}
    for item in results:
        grouped.setdefault(item["group"], []).append(item)
    output = {}
    for group, items in grouped.items():
        success_count, _, raw, availability = _probe_summary(items)
        output[group] = {
            "status": raw,
            "success_count": success_count,
            "total_count": len(items),
            "availability_percent": availability,
        }
    return output


def _latest_node(conn) -> dict:
    row = conn.execute(
        "SELECT * FROM outbound_probe_nodes WHERE node_name = ? AND enabled IS TRUE LIMIT 1",
        ("platform-server",),
    ).fetchone()
    if row:
        return dict(row)
    raise RuntimeError("No enabled outbound probe node is configured")


def _latest_run(conn, node_id: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM outbound_probe_runs WHERE node_id = ? ORDER BY finished_at DESC LIMIT 1",
        (node_id,),
    ).fetchone()
    return dict(row) if row else None


def list_outbound_targets(*, tenant_id: str | None = None) -> list[dict]:
    """Pure read.  Default targets are seeded once by migration m0376, so a
    target the user deleted or disabled is never re-created here."""
    conn = get_db_connection()
    try:
        target_scope = str(tenant_id or '').strip()
        where = "WHERE COALESCE(tenant_id, 'tenant-default') = ?" if target_scope else ""
        rows = conn.execute(
            "SELECT id, target_name, host, port, probe_type, group_name, url, expected_status_code, "
            "expected_keyword, timeout_ms, enabled, is_active, tenant_id, created_at, updated_at, "
            "purpose, customer_id, service_id, link_id "
            f"FROM outbound_probe_targets {where} ORDER BY group_name, target_name",
            (target_scope,) if target_scope else (),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def upsert_outbound_target(payload: dict, *, target_id: str | None = None, tenant_id: str | None = None) -> dict:
    target = normalize_target_payload(payload, target_id=target_id)
    tenant_scope = str(tenant_id or '').strip()
    target_tenant = tenant_scope or str(payload.get('tenant_id') or 'tenant-default').strip() or 'tenant-default'
    conn = get_db_connection()
    try:
        existing_query = "SELECT * FROM outbound_probe_targets WHERE id = ?"
        existing_params: tuple[Any, ...] = (target["id"],)
        if tenant_scope:
            existing_query += " AND COALESCE(tenant_id, 'tenant-default') = ?"
            existing_params = (target["id"], tenant_scope)
        existing = conn.execute(existing_query, existing_params).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE outbound_probe_targets
                SET target_name = ?, host = ?, port = ?, probe_type = ?, group_name = ?, url = ?,
                    expected_status_code = ?, expected_keyword = ?, timeout_ms = ?, enabled = ?,
                    is_active = ?, updated_at = ?, purpose = ?, customer_id = ?, service_id = ?, link_id = ?
                WHERE id = ?
                """,
                (target["target_name"], target["host"], target["port"], target["probe_type"], target["group_name"],
                 target["url"], target["expected_status_code"], target["expected_keyword"], target["timeout_ms"],
                 target["enabled"], target["enabled"], target["updated_at"], target["purpose"],
                 target["customer_id"], target["service_id"], target["link_id"], target["id"]),
            )
        else:
            conn.execute(
                """
                INSERT INTO outbound_probe_targets
                    (id, target_name, host, port, probe_type, is_active, created_at, group_name, url,
                     expected_status_code, expected_keyword, timeout_ms, enabled, updated_at, tenant_id,
                     purpose, customer_id, service_id, link_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (target["id"], target["target_name"], target["host"], target["port"], target["probe_type"],
                 target["enabled"], target["updated_at"], target["group_name"], target["url"],
                 target["expected_status_code"], target["expected_keyword"], target["timeout_ms"],
                 target["enabled"], target["updated_at"], target_tenant,
                 target["purpose"], target["customer_id"], target["service_id"], target["link_id"]),
            )
        conn.commit()
        row = conn.execute("SELECT * FROM outbound_probe_targets WHERE id = ?", (target["id"],)).fetchone()
        return dict(row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def delete_outbound_target(target_id: str, *, tenant_id: str | None = None) -> bool:
    tenant_scope = str(tenant_id or '').strip()
    conn = get_db_connection()
    try:
        query = "SELECT id FROM outbound_probe_targets WHERE id = ?"
        params: tuple[Any, ...] = (target_id,)
        if tenant_scope:
            query += " AND COALESCE(tenant_id, 'tenant-default') = ?"
            params = (target_id, tenant_scope)
        row = conn.execute(query, params).fetchone()
        if not row:
            return False
        delete_query = "DELETE FROM outbound_probe_targets WHERE id = ?"
        delete_params: tuple[Any, ...] = (target_id,)
        if tenant_scope:
            delete_query += " AND COALESCE(tenant_id, 'tenant-default') = ?"
            delete_params = (target_id, tenant_scope)
        conn.execute(delete_query, delete_params)
        conn.commit()
        return True
    finally:
        conn.close()


_CONFIG_ERRORS: list[str] = []
_CONFIG_VALID = True
_EXPECTED_NETWORKS: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
_EXPECTED_IPS: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
_LAST_EXPECTED_RAW = None

def validate_expected_egress_ip_config() -> None:
    global _CONFIG_VALID, _CONFIG_ERRORS, _EXPECTED_NETWORKS, _EXPECTED_IPS
    expected_raw = os.environ.get("OUTBOUND_PROBE_EXPECTED_EGRESS_IP", "").strip()
    if not expected_raw:
        _CONFIG_VALID = True
        _CONFIG_ERRORS = []
        _EXPECTED_NETWORKS = []
        _EXPECTED_IPS = []
        return
    
    errors = []
    networks = []
    ips = []
    
    parts = [item.strip() for item in expected_raw.split(",") if item.strip()]
    seen = set()
    unique_parts = []
    for p in parts:
        if p not in seen:
            seen.add(p)
            unique_parts.append(p)
            
    for part in unique_parts:
        try:
            if "/" in part:
                net = ipaddress.ip_network(part, strict=False)
                networks.append(net)
            else:
                addr = ipaddress.ip_address(part)
                ips.append(addr)
        except ValueError as exc:
            errors.append(f"Invalid entry '{part}': {exc}")
            
    if errors:
        _CONFIG_VALID = False
        _CONFIG_ERRORS = errors
        _EXPECTED_NETWORKS = []
        _EXPECTED_IPS = []
        for err in errors:
            logger.error("[配置错误] OUTBOUND_PROBE_EXPECTED_EGRESS_IP: %s", err)
    else:
        _CONFIG_VALID = True
        _CONFIG_ERRORS = []
        _EXPECTED_NETWORKS = networks
        _EXPECTED_IPS = ips


validate_expected_egress_ip_config()


def _check_ip_matches_expected(detected_ip: str) -> bool:
    global _LAST_EXPECTED_RAW
    expected_raw = os.environ.get("OUTBOUND_PROBE_EXPECTED_EGRESS_IP", "").strip()
    if expected_raw != _LAST_EXPECTED_RAW:
        _LAST_EXPECTED_RAW = expected_raw
        validate_expected_egress_ip_config()
        
    if not _CONFIG_VALID:
        logger.warning("[警告] 由于配置格式错误，跳过期望出口 IP 校验。")
        return True
    
    if not expected_raw:
        return True
        
    if not detected_ip:
        return False
        
    try:
        detected_addr = ipaddress.ip_address(detected_ip)
    except ValueError:
        return False
        
    for net in _EXPECTED_NETWORKS:
        if detected_addr.version == net.version:
            if detected_addr in net:
                return True
    for ip in _EXPECTED_IPS:
        if detected_addr.version == ip.version:
            if detected_addr == ip:
                return True
                
    return False


def _egress_sources() -> list[str]:
    raw = os.environ.get("OUTBOUND_PROBE_EGRESS_SOURCES", "https://api.ipify.org,https://ifconfig.me/ip")
    return [item.strip() for item in raw.split(",") if item.strip()][:3]


def detect_egress_ip() -> dict:
    static_ip = os.environ.get("OUTBOUND_PROBE_STATIC_EGRESS_IP", "").strip()
    if static_ip:
        return {
            "confirmed_ip": static_ip,
            "source_a_ip": static_ip,
            "source_b_ip": static_ip,
            "consistent": True,
            "error_message": "",
            "public_ip_source": "static_override",
            "public_ip_verified": False,
            "confidence": "high",
            "providers_succeeded": 0,
            "providers_total": 0,
        }

    values: list[str] = []
    errors: list[str] = []
    sources = _egress_sources()
    providers_total = len(sources)
    for url in sources:
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Nexora-NetOps-OutboundProbe/1.0"})
            with urllib.request.urlopen(request, timeout=2.0) as response:
                candidate = response.read(128).decode("utf-8", errors="ignore").strip()
            parsed = ipaddress.ip_address(candidate)
            if not parsed.is_global:
                raise ValueError("non-global egress address")
            values.append(str(parsed))
        except Exception as exc:
            errors.append(type(exc).__name__)
            
    source_a = values[0] if values else ""
    source_b = values[1] if len(values) > 1 else ""
    consistent = bool(source_a and source_b and source_a == source_b)
    confirmed_ip = source_a if consistent else ""
    
    providers_succeeded = len(values)
    
    if providers_succeeded > 0:
        public_ip_source = "detected"
        public_ip_verified = True
        if providers_succeeded >= 2 and consistent:
            confidence = "high"
        else:
            confidence = "medium"
    else:
        public_ip_source = "unknown"
        public_ip_verified = False
        confidence = "low"
        
    return {
        "confirmed_ip": confirmed_ip,
        "source_a_ip": source_a,
        "source_b_ip": source_b,
        "consistent": consistent,
        "error_message": "; ".join(errors[:2]),
        "public_ip_source": public_ip_source,
        "public_ip_verified": public_ip_verified,
        "confidence": confidence,
        "providers_succeeded": providers_succeeded,
        "providers_total": providers_total,
    }


def _record_egress_event(conn, node_id: str, detected: dict, observed_at: str) -> dict:
    previous_row = conn.execute(
        "SELECT confirmed_ip FROM outbound_egress_ip_events WHERE node_id = ? AND consistent IS TRUE "
        "ORDER BY observed_at DESC LIMIT 1",
        (node_id,),
    ).fetchone()
    previous_ip = str(previous_row[0] or "") if previous_row else ""
    confirmed_ip = str(detected.get("confirmed_ip") or "")

    static_ip = os.environ.get("OUTBOUND_PROBE_STATIC_EGRESS_IP", "").strip()
    expected_ip_raw = os.environ.get("OUTBOUND_PROBE_EXPECTED_EGRESS_IP", "").strip()
    
    if static_ip:
        # In static override mode, we skip expected IP drift check
        changed = False
    elif expected_ip_raw and confirmed_ip:
        # Look up the last 2 events to execute the continuous confirmation state machine
        rows = conn.execute(
            "SELECT confirmed_ip FROM outbound_egress_ip_events WHERE node_id = ? "
            "ORDER BY observed_at DESC LIMIT 2",
            (node_id,),
        ).fetchall()
        prev_1 = str(rows[0][0] or "") if len(rows) > 0 else ""
        prev_2 = str(rows[1][0] or "") if len(rows) > 1 else ""
        
        curr_match = _check_ip_matches_expected(confirmed_ip)
        if not prev_1:
            changed = False
        else:
            prev_1_match = _check_ip_matches_expected(prev_1)
            prev_2_match = _check_ip_matches_expected(prev_2) if prev_2 else True
            
            if not curr_match:
                if not prev_1_match:
                    # 连续两次不匹配：确认漂移
                    changed = True
                else:
                    # 第一次不匹配：暂不确认，维持健康状态
                    changed = False
            else:
                if prev_1_match:
                    # 连续两次匹配：确认恢复/健康
                    changed = False
                else:
                    # 第一次匹配：暂不确认恢复，如果先前已经是已确认的漂移状态则保持，否则健康
                    if not prev_1_match and prev_2 and not prev_2_match:
                        changed = True
                    else:
                        changed = False
    else:
        changed = bool(confirmed_ip and previous_ip and confirmed_ip != previous_ip)

    conn.execute(
        """
        INSERT INTO outbound_egress_ip_events
            (id, node_id, observed_at, previous_ip, confirmed_ip, source_a_ip, source_b_ip, consistent, error_message, public_ip_source, public_ip_verified)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (str(uuid.uuid4()), node_id, observed_at, previous_ip, confirmed_ip, detected.get("source_a_ip", ""),
         detected.get("source_b_ip", ""), bool(detected.get("consistent")), detected.get("error_message", ""),
         detected.get("public_ip_source", "unknown"), bool(detected.get("public_ip_verified"))),
    )
    return {
        "public_ip": confirmed_ip or previous_ip,
        "public_ip_changed": changed,
        "public_ip_source": detected.get("public_ip_source", "unknown"),
        "public_ip_verified": bool(detected.get("public_ip_verified")),
    }


def record_outbound_egress_snapshot() -> None:
    conn = get_db_connection()
    try:
        node = _latest_node(conn)
        observed_at = utc_now_iso()
        detected = detect_egress_ip()
        ip_info = _record_egress_event(conn, node["id"], detected, observed_at)
        conn.execute("UPDATE outbound_probe_nodes SET last_seen_at = ?, updated_at = ? WHERE id = ?", (observed_at, observed_at, node["id"]))
        latest = _latest_run(conn, node["id"])
        if latest:
            conn.execute(
                """
                UPDATE outbound_probe_runs 
                SET public_ip = ?, public_ip_changed = ?, public_ip_source = ?, public_ip_verified = ? 
                WHERE id = ?
                """,
                (ip_info["public_ip"], bool(ip_info["public_ip_changed"]), 
                 ip_info.get("public_ip_source", "unknown"), bool(ip_info.get("public_ip_verified")), 
                 latest["id"]),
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
        rows = conn.execute(
            "SELECT * FROM outbound_probe_targets WHERE enabled IS TRUE OR is_active IS TRUE ORDER BY group_name, target_name"
        ).fetchall()
        targets = [dict(row) for row in rows]
        previous = _latest_run(conn, node["id"])
        egress_info = {
            "public_ip": "",
            "public_ip_changed": False,
            "public_ip_source": "unknown",
            "public_ip_verified": False,
        }
        if include_egress_ip:
            egress_info = _record_egress_event(conn, node["id"], detect_egress_ip(), started_at)
        else:
            ip_row = conn.execute(
                "SELECT confirmed_ip, public_ip_source, public_ip_verified "
                "FROM outbound_egress_ip_events WHERE node_id = ? "
                "ORDER BY observed_at DESC LIMIT 1",
                (node["id"],),
            ).fetchone()
            if ip_row and ip_row[0]:
                egress_info["public_ip"] = str(ip_row[0])
                egress_info["public_ip_source"] = str(ip_row[1] or "unknown")
                egress_info["public_ip_verified"] = bool(ip_row[2])
            else:
                # Cold start fallback: if no cached IP exists, perform detection immediately
                detected = detect_egress_ip()
                egress_info = _record_egress_event(conn, node["id"], detected, started_at)
                
            static_ip = os.environ.get("OUTBOUND_PROBE_STATIC_EGRESS_IP", "").strip()
            expected_ip_raw = os.environ.get("OUTBOUND_PROBE_EXPECTED_EGRESS_IP", "").strip()
            if static_ip:
                egress_info["public_ip_changed"] = False
            elif expected_ip_raw and egress_info["public_ip"]:
                if previous:
                    egress_info["public_ip_changed"] = bool(previous.get("public_ip_changed"))
                else:
                    egress_info["public_ip_changed"] = not _check_ip_matches_expected(egress_info["public_ip"])
            else:
                if previous:
                    egress_info["public_ip_changed"] = bool(previous.get("public_ip_changed"))
    finally:
        conn.close()

    results: list[dict] = []
    if targets:
        workers = min(10, max(1, len(targets)))
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers, thread_name_prefix="outbound-probe") as executor:
            future_map = {executor.submit(_probe_target, target): target for target in targets}
            for future in concurrent.futures.as_completed(future_map):
                target = future_map[future]
                try:
                    result = future.result()
                except BaseException as exc:
                    result = _base_result(target)
                    if result["probe_type"] == "ICMP_PING":
                        result["success"] = None
                    result["error_type"], result["error_message"] = _classify_error(exc)
                results.append(result)
    results.sort(key=lambda item: (item["group"], item["target_name"]))
    egress_results = _egress_only(results)
    success_count, measured_count, raw_status, availability = _probe_summary(egress_results)
    total_targets = len(egress_results)
    status, failure_count, recovery_count = _status_with_hysteresis(previous, raw_status)
    
    # Check if the mismatch affects overall health
    mismatch_affects_health = os.environ.get("OUTBOUND_PROBE_EGRESS_IP_MISMATCH_AFFECT_HEALTH", "true").lower() == "true"
    
    # If the public IP is mismatched with the expected IP block, degrade status and set custom warning reason
    if egress_info.get("public_ip_changed"):
        expected_raw = os.environ.get("OUTBOUND_PROBE_EXPECTED_EGRESS_IP", "").strip()
        if expected_raw:
            reason = f"警告：当前公网出口 IP ({egress_info['public_ip']}) 与期望静态 IP ({expected_raw}) 不匹配，可能发生出口切换！"
        else:
            reason = f"提示：公网出口 IP 发生变更 (当前为 {egress_info['public_ip']})"
            
        if mismatch_affects_health and raw_status == STATUS_HEALTHY:
            raw_status = STATUS_DEGRADED
            status = STATUS_DEGRADED
    else:
        reason = _probe_status_reason(success_count, measured_count, total_targets)
    if egress_info["public_ip_changed"] and measured_count < total_targets:
        reason += f"。{_probe_status_reason(success_count, measured_count, total_targets)}"

    finished_at = utc_now_iso()
    latencies = [float(result["latency_ms"]) for result in egress_results if result["success"] and result["latency_ms"] is not None]
    group_statuses = _group_statuses(results)
    run_id = str(uuid.uuid4())

    conn = get_db_connection()
    try:
        node = _latest_node(conn)
        conn.execute(
            """
            INSERT INTO outbound_probe_runs (
                id, node_id, started_at, finished_at, status, raw_status, status_reason,
                success_count, total_targets, availability_percent, average_latency_ms,
                public_ip, public_ip_changed, consecutive_failure_count, consecutive_recovery_count,
                group_status_json, created_at, public_ip_source, public_ip_verified
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (run_id, node["id"], started_at, finished_at, status, raw_status, reason, success_count, total_targets,
             availability, round(sum(latencies) / len(latencies), 2) if latencies else None, egress_info["public_ip"],
             bool(egress_info["public_ip_changed"]), failure_count, recovery_count,
             json.dumps(group_statuses, ensure_ascii=True), finished_at,
             egress_info.get("public_ip_source", "unknown"), bool(egress_info.get("public_ip_verified"))),
        )
        for result in results:
            packets_sent, packets_received = (None, None)
            if str(result.get("probe_type") or "").upper() == "ICMP_PING":
                packets_sent, packets_received = _validated_icmp_count_pair(
                    result.get("sent_count"),
                    result.get("received_count"),
                )
            conn.execute(
                """
                INSERT INTO outbound_probe_results (
                    id, run_id, target_id, target_name, group_name, probe_type, sampled_at,
                    success, latency_ms, packet_loss_percent, rtt_jitter_ms,
                    packets_sent, packets_received, packet_loss_source, packet_loss_quality,
                    error_type, error_message,
                    resolved_ip, http_status, dns_answers_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (str(uuid.uuid4()), run_id, result["target_id"], result["target_name"], result["group"], result["probe_type"],
                 finished_at, result["success"], result["latency_ms"], result["packet_loss_percent"],
                 result["rtt_jitter_ms"], packets_sent, packets_received,
                 result.get("packet_loss_source") or "unknown", result.get("packet_loss_quality") or "unknown",
                 result["error_type"],
                 result["error_message"], result["resolved_ip"], result["http_status"], json.dumps(result["dns_answers"][:8])),
            )
        # The legacy aggregate only represents measured results.
        if availability is not None:
            conn.execute(
                """
                INSERT INTO outbound_probe_samples
                    (id, timestamp, success_count, total_targets, success_rate, egress_ip, avg_latency_ms,
                     node_id, status, status_reason, public_ip_changed, consecutive_failure_count, consecutive_recovery_count)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (run_id, finished_at, success_count, measured_count, availability / 100, egress_info["public_ip"],
                 round(sum(latencies) / len(latencies), 2) if latencies else 0, node["id"], status, reason,
                 bool(egress_info["public_ip_changed"]), failure_count, recovery_count),
            )
        retention_days = max(1, int(getattr(settings, "OUTBOUND_PROBE_RETENTION_DAYS", 30) or 30))
        retention_hours = retention_days * 24
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=retention_hours)).isoformat()
        conn.execute("DELETE FROM outbound_probe_results WHERE sampled_at < ?", (cutoff,))
        conn.execute("DELETE FROM outbound_probe_runs WHERE finished_at < ?", (cutoff,))
        conn.execute("DELETE FROM outbound_probe_samples WHERE timestamp < ?", (cutoff,))
        conn.execute("UPDATE outbound_probe_nodes SET last_seen_at = ?, updated_at = ? WHERE id = ?", (finished_at, finished_at, node["id"]))
        conn.commit()
    except Exception:
        conn.rollback()
        logger.exception("Failed to persist outbound probe run")
        raise
    finally:
        conn.close()

    return {
        "run_id": run_id,
        "node_id": node["id"],
        "node_name": node["node_name"],
        "status": status,
        "raw_status": raw_status,
        "status_reason": reason,
        "success_count": success_count,
        "total_count": total_targets,
        "availability_percent": availability,
        "average_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else None,
        "public_ip": egress_info["public_ip"],
        "public_ip_changed": bool(egress_info["public_ip_changed"]),
        "consecutive_failure_count": failure_count,
        "consecutive_recovery_count": recovery_count,
        "checked_at": finished_at,
        "groups": group_statuses,
        "targets": results,
    }


def record_outbound_probe_snapshot() -> None:
    """Backward-compatible scheduler entry point for older deployments."""
    run_outbound_probe_once(include_egress_ip=False)


def _get_outbound_status_for_tenant(*, history_hours: int, tenant_id: str) -> dict:
    """Build status/history from only the caller tenant's target samples."""
    tenant_scope = str(tenant_id or 'tenant-default').strip() or 'tenant-default'
    requested_history_hours = _bounded_history_hours(history_hours)
    targets_config = list_outbound_targets(tenant_id=tenant_scope)
    conn = get_db_connection()
    try:
        node = _latest_node(conn)
        current = _latest_run(conn, node['id'])
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=requested_history_hours)).isoformat()
        history_rows = conn.execute(
            """
            SELECT run.id AS run_id, run.started_at, run.finished_at,
                   result.target_id, result.target_name, result.group_name,
                   result.success, result.latency_ms,
                   COALESCE(target.purpose, 'platform_egress') AS purpose
            FROM outbound_probe_runs AS run
            JOIN outbound_probe_results AS result ON result.run_id = run.id
            JOIN outbound_probe_targets AS target ON target.id = result.target_id
            WHERE run.node_id = ?
              AND (run.finished_at >= ? OR run.id = ?)
              AND COALESCE(target.tenant_id, 'tenant-default') = ?
            ORDER BY run.finished_at ASC, result.group_name, result.target_name
            """,
            (node['id'], cutoff, current['id'] if current else '', tenant_scope),
        ).fetchall()

        runs_by_id: dict[str, dict] = {}
        for row in history_rows:
            item = dict(row)
            run_id = str(item['run_id'])
            bucket = runs_by_id.setdefault(run_id, {
                'id': run_id,
                'started_at': item.get('started_at'),
                'finished_at': item.get('finished_at'),
                'targets': [],
                'latencies': [],
            })
            target_result = {
                'target_id': item.get('target_id'),
                'target_name': item.get('target_name'),
                'group': item.get('group_name') or 'business',
                'purpose': item.get('purpose') or EGRESS_PURPOSE,
                'success': item.get('success'),
                'latency_ms': item.get('latency_ms'),
            }
            bucket['targets'].append(target_result)
            if (target_result['success'] and target_result.get('latency_ms') is not None
                    and target_result['purpose'] == EGRESS_PURPOSE):
                bucket['latencies'].append(float(target_result['latency_ms']))

        history: list[dict] = []
        previous_status: dict | None = None
        for bucket in runs_by_id.values():
            scoped_targets = bucket['targets']
            egress_targets = _egress_only(scoped_targets)
            success_count, _, raw_status, availability = _probe_summary(egress_targets)
            total_count = len(egress_targets)
            status, failure_count, recovery_count = _status_with_hysteresis(previous_status, raw_status)
            point = {
                'id': bucket['id'],
                'finished_at': bucket['finished_at'],
                'status': status,
                'raw_status': raw_status,
                'success_count': success_count,
                'total_targets': total_count,
                'availability_percent': availability,
                'average_latency_ms': round(sum(bucket['latencies']) / len(bucket['latencies']), 2) if bucket['latencies'] else None,
                'groups': _group_statuses(scoped_targets),
                'consecutive_failure_count': failure_count,
                'consecutive_recovery_count': recovery_count,
            }
            history.append(point)
            previous_status = {
                'status': status,
                'consecutive_failure_count': failure_count,
                'consecutive_recovery_count': recovery_count,
            }

        current_payload = None
        if current:
            current_rows = conn.execute(
                """
                SELECT result.*
                FROM outbound_probe_results AS result
                JOIN outbound_probe_targets AS target ON target.id = result.target_id
                WHERE result.run_id = ?
                  AND COALESCE(target.tenant_id, 'tenant-default') = ?
                ORDER BY result.group_name, result.target_name
                """,
                (current['id'], tenant_scope),
            ).fetchall()
            current_targets: list[dict] = []
            recent_cutoff = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
            recent_rows = conn.execute(
                """
                SELECT result.target_id,
                       COUNT(result.success) AS total_count,
                       SUM(CASE WHEN result.success IS TRUE THEN 1 ELSE 0 END) AS success_count
                FROM outbound_probe_results AS result
                JOIN outbound_probe_targets AS target ON target.id = result.target_id
                WHERE result.sampled_at >= ?
                  AND COALESCE(target.tenant_id, 'tenant-default') = ?
                GROUP BY result.target_id
                """,
                (recent_cutoff, tenant_scope),
            ).fetchall()
            recent_availability = {
                row['target_id']: round(int(row['success_count'] or 0) / int(row['total_count']) * 100, 2)
                for row in recent_rows if row['total_count']
            }
            for row in current_rows:
                item = dict(row)
                try:
                    item['dns_answers'] = json.loads(item.pop('dns_answers_json', '[]') or '[]')
                except (TypeError, ValueError):
                    item['dns_answers'] = []
                item['group'] = item.pop('group_name', 'business')
                item['recent_availability'] = recent_availability.get(item.get('target_id'))
                current_targets.append(item)

            success_count, measured_count, raw_status, availability = _probe_summary(current_targets)
            total_count = len(current_targets)
            latest_point = next((item for item in reversed(history) if item['id'] == current['id']), None)
            status = latest_point['status'] if latest_point else raw_status
            failure_count = latest_point['consecutive_failure_count'] if latest_point else 0
            recovery_count = latest_point['consecutive_recovery_count'] if latest_point else 0
            latencies = [
                float(item['latency_ms']) for item in current_targets
                if item['success'] and item.get('latency_ms') is not None
            ]
            status_reason = _probe_status_reason(success_count, measured_count, total_count)

            status_duration_seconds = 0
            transition_point = next(
                (item for item in reversed(history[:-1]) if item['status'] != status),
                None,
            )
            transition_at = transition_point.get('finished_at') if transition_point else current.get('started_at')
            if transition_at:
                try:
                    transition_dt = datetime.fromisoformat(str(transition_at).replace('Z', '+00:00'))
                    status_duration_seconds = max(0, int((datetime.now(timezone.utc) - transition_dt).total_seconds()))
                except ValueError:
                    pass

            next_check_at = None
            try:
                from core.scheduler_manager import scheduler
                job = scheduler.get_job('outbound_probe_sampler')
                if job and job.next_run_time:
                    next_check_at = job.next_run_time.isoformat()
            except Exception:
                pass
            scheduler_is_running = True
            scheduler_interrupted_minutes = 0
            if current.get('finished_at'):
                try:
                    last_checked = datetime.fromisoformat(str(current['finished_at']).replace('Z', '+00:00'))
                    diff_minutes = (datetime.now(timezone.utc) - last_checked).total_seconds() / 60
                    if diff_minutes > 3.0:
                        scheduler_is_running = False
                        scheduler_interrupted_minutes = int(diff_minutes)
                except ValueError:
                    pass

            current_payload = {
                'run_id': current['id'],
                'node_id': node['id'],
                'node_name': node['node_name'],
                'status': status,
                'raw_status': raw_status,
                'status_reason': status_reason,
                'success_count': success_count,
                'total_count': total_count,
                'availability_percent': availability,
                'average_latency_ms': round(sum(latencies) / len(latencies), 2) if latencies else None,
                'p95_latency_ms': _percentile(latencies, 0.95) if latencies else None,
                'max_latency_ms': round(max(latencies), 2) if latencies else None,
                'status_duration_seconds': status_duration_seconds,
                'next_check_at': next_check_at,
                'scheduler_is_running': scheduler_is_running,
                'scheduler_interrupted_minutes': scheduler_interrupted_minutes,
                # Egress IP is platform-wide and is intentionally hidden from tenant viewers.
                'public_ip': '',
                'public_ip_changed': False,
                'consecutive_failure_count': failure_count,
                'consecutive_recovery_count': recovery_count,
                'checked_at': current.get('finished_at'),
                'groups': _group_statuses(current_targets),
                'targets': current_targets,
                'connectivity_status': raw_status,
                'overall_status': status,
                'egress_ip': None,
                'status_reasons': [],
            }

        return {
            'current': current_payload,
            'history': _downsample_history(history),
            'history_hours': requested_history_hours,
            'history_total_points': len(history),
            'targets': targets_config,
        }
    finally:
        conn.close()


def get_outbound_status(*, history_hours: int = 24, tenant_id: str | None = None) -> dict:
    if tenant_id is not None:
        return _get_outbound_status_for_tenant(history_hours=history_hours, tenant_id=tenant_id)
    conn = get_db_connection()
    try:
        node = _latest_node(conn)
        current = _latest_run(conn, node["id"])
        requested_history_hours = _bounded_history_hours(history_hours)
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=requested_history_hours)).isoformat()
        runs = conn.execute(
            "SELECT * FROM outbound_probe_runs WHERE node_id = ? AND finished_at >= ? ORDER BY finished_at ASC",
            (node["id"], cutoff),
        ).fetchall()
        current_payload = None
        if current:
            try:
                groups = json.loads(current.get("group_status_json") or "{}")
            except (TypeError, ValueError):
                groups = {}
            recent_cutoff = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
            recent_stats = conn.execute(
                """
                SELECT target_id, 
                       COUNT(success) as total_count,
                       SUM(CASE WHEN success IS TRUE THEN 1 ELSE 0 END) as success_count
                FROM outbound_probe_results
                WHERE sampled_at >= ?
                GROUP BY target_id
                """,
                (recent_cutoff,)
            ).fetchall()
            recent_avail_map = {}
            for row in recent_stats:
                total_cnt = int(row["total_count"])
                success_cnt = int(row["success_count"])
                if total_cnt:
                    recent_avail_map[row["target_id"]] = round(success_cnt / total_cnt * 100, 2)

            result_rows = conn.execute(
                "SELECT * FROM outbound_probe_results WHERE run_id = ? ORDER BY group_name, target_name",
                (current["id"],),
            ).fetchall()
            targets = []
            for row in result_rows:
                item = dict(row)
                try:
                    item["dns_answers"] = json.loads(item.pop("dns_answers_json", "[]") or "[]")
                except (TypeError, ValueError):
                    item["dns_answers"] = []
                item["group"] = item.pop("group_name", "business")
                tid = item.get("target_id")
                item["recent_availability"] = recent_avail_map.get(tid)
                targets.append(item)
            # connectivity_status calculation:
            if current["status"] == STATUS_DEGRADED and bool(current.get("public_ip_changed")):
                if int(current["success_count"]) == int(current["total_targets"]) and int(current["total_targets"]) > 0:
                    connectivity_status = STATUS_HEALTHY
                else:
                    connectivity_status = STATUS_DEGRADED
            else:
                connectivity_status = current["status"]

            # Load the latest event to fetch detailed egress IP source / verified / confidence
            latest_event_row = conn.execute(
                "SELECT * FROM outbound_egress_ip_events WHERE node_id = ? "
                "ORDER BY observed_at DESC LIMIT 1",
                (node["id"],),
            ).fetchone()
            latest_event = dict(latest_event_row) if latest_event_row else {}
            
            source_a = latest_event.get("source_a_ip") or ""
            source_b = latest_event.get("source_b_ip") or ""
            consistent = bool(latest_event.get("consistent"))
            
            providers_succeeded = sum(1 for ip in (source_a, source_b) if ip)
            if latest_event.get("public_ip_source") == "static_override":
                confidence = "high"
            elif providers_succeeded >= 2 and consistent:
                confidence = "high"
            elif providers_succeeded >= 1:
                confidence = "medium"
            else:
                confidence = "low"
                
            expected_raw = os.environ.get("OUTBOUND_PROBE_EXPECTED_EGRESS_IP", "").strip()
            expected_list = [item.strip() for item in expected_raw.split(",") if item.strip()]
            
            match_ok = True
            mismatch_status = "none"
            if expected_raw and current.get("public_ip"):
                match_ok = _check_ip_matches_expected(current["public_ip"])
                mismatch_status = "match" if match_ok else "mismatch"
                
            egress_payload = {
                "address": current.get("public_ip") or "",
                "source": latest_event.get("public_ip_source") or "unknown",
                "verified": bool(latest_event.get("public_ip_verified")),
                "confidence": confidence,
                "expected": expected_list,
                "match": match_ok,
                "status": mismatch_status,
                "providers_succeeded": providers_succeeded,
                "providers_total": 2,
            }
            
            status_reasons = []
            if current.get("public_ip_changed"):
                severity = os.environ.get("OUTBOUND_PROBE_EGRESS_IP_MISMATCH_SEVERITY", "warning").lower()
                if severity not in ("info", "warning", "critical"):
                    severity = "warning"
                if expected_raw:
                    msg = f"当前公网出口 IP ({current.get('public_ip')}) 与期望静态 IP 不匹配，可能发生出口切换！"
                else:
                    msg = f"公网出口 IP 发生变更 (当前为 {current.get('public_ip')})"
                status_reasons.append({
                    "type": "egress_ip_mismatch",
                    "severity": severity,
                    "message": msg
                })
            
            if not _CONFIG_VALID and _CONFIG_ERRORS:
                status_reasons.append({
                    "type": "configuration_error",
                    "severity": "critical",
                    "message": f"配置错误：OUTBOUND_PROBE_EXPECTED_EGRESS_IP 格式非法 — {_CONFIG_ERRORS[0]}"
                })
                
            # Calculate P95 and Max latency dynamically
            latencies = [float(item["latency_ms"]) for item in targets if item["success"] and item.get("latency_ms") is not None]
            p95_latency = _percentile(latencies, 0.95) if latencies else None
            max_latency = max(latencies) if latencies else None

            # Calculate overall status duration
            status_duration_seconds = 0
            current_status = current["status"]
            if current_status:
                diff_row = conn.execute(
                    "SELECT finished_at FROM outbound_probe_runs WHERE node_id = ? AND status != ? "
                    "ORDER BY finished_at DESC LIMIT 1",
                    (node["id"], current_status),
                ).fetchone()
                if diff_row and diff_row[0]:
                    transition_time = datetime.fromisoformat(diff_row[0].replace('Z', '+00:00'))
                else:
                    earliest_row = conn.execute(
                        "SELECT started_at FROM outbound_probe_runs WHERE node_id = ? "
                        "ORDER BY finished_at ASC LIMIT 1",
                        (node["id"],),
                    ).fetchone()
                    if earliest_row and earliest_row[0]:
                        transition_time = datetime.fromisoformat(earliest_row[0].replace('Z', '+00:00'))
                    else:
                        transition_time = None
                
                if transition_time:
                    now = datetime.now(timezone.utc)
                    status_duration_seconds = max(0, int((now - transition_time).total_seconds()))

            # Scheduler next check time and watchdog
            next_check_at = None
            try:
                from core.scheduler_manager import scheduler
                job = scheduler.get_job('outbound_probe_sampler')
                if job and job.next_run_time:
                    next_check_at = job.next_run_time.isoformat()
            except Exception:
                pass

            scheduler_is_running = True
            scheduler_interrupted_minutes = 0
            if current.get("finished_at"):
                last_checked = datetime.fromisoformat(current["finished_at"].replace('Z', '+00:00'))
                now = datetime.now(timezone.utc)
                diff_minutes = (now - last_checked).total_seconds() / 60
                if diff_minutes > 3.0:
                    scheduler_is_running = False
                    scheduler_interrupted_minutes = int(diff_minutes)

            current_payload = {
                "run_id": current["id"],
                "node_id": node["id"],
                "node_name": node["node_name"],
                "status": current["status"],
                "raw_status": current["raw_status"],
                "status_reason": current["status_reason"],
                "success_count": int(current["success_count"]),
                "total_count": int(current["total_targets"]),
                "availability_percent": current["availability_percent"],
                "average_latency_ms": current["average_latency_ms"],
                "p95_latency_ms": p95_latency,
                "max_latency_ms": max_latency,
                "status_duration_seconds": status_duration_seconds,
                "next_check_at": next_check_at,
                "scheduler_is_running": scheduler_is_running,
                "scheduler_interrupted_minutes": scheduler_interrupted_minutes,
                "public_ip": current.get("public_ip") or "",
                "public_ip_changed": bool(current.get("public_ip_changed")),
                "consecutive_failure_count": int(current["consecutive_failure_count"]),
                "consecutive_recovery_count": int(current["consecutive_recovery_count"]),
                "checked_at": current["finished_at"],
                "groups": groups,
                "targets": targets,
                "connectivity_status": connectivity_status,
                "overall_status": current["status"],
                "egress_ip": egress_payload,
                "status_reasons": status_reasons,
            }
        history = []
        for row in runs:
            item = dict(row)
            try:
                item["groups"] = json.loads(item.pop("group_status_json", "{}") or "{}")
            except (TypeError, ValueError):
                item["groups"] = {}
            history.append(item)
        return {
            "current": current_payload,
            "history": _downsample_history(history),
            "history_hours": requested_history_hours,
            "history_total_points": len(history),
            "targets": list_outbound_targets(),
        }
    finally:
        conn.close()


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * percentile
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    weight = position - lower
    return round(ordered[lower] + (ordered[upper] - ordered[lower]) * weight, 2)


def get_outbound_target_history(*, target_id: str, history_hours: int = 24, start_time: str | None = None, end_time: str | None = None, tenant_id: str | None = None) -> dict | None:
    """Return per-target samples and latency/availability summary."""
    conn = get_db_connection()
    try:
        target_row = conn.execute(
            """
            SELECT id, target_name, host, port, probe_type, group_name, url, expected_status_code,
                   expected_keyword, timeout_ms, enabled, is_active, created_at, updated_at
            FROM outbound_probe_targets
            WHERE id = ? AND (? IS NULL OR COALESCE(tenant_id, 'tenant-default') = ?)
            """,
            (target_id, tenant_id, tenant_id),
        ).fetchone()
        if not target_row:
            return None

        if start_time and end_time:
            rows = conn.execute(
                """
                SELECT result.id, result.run_id, result.target_id, result.target_name, result.group_name,
                       result.probe_type, result.sampled_at, result.success, result.latency_ms,
                       result.packet_loss_percent, result.rtt_jitter_ms,
                       result.packets_sent, result.packets_received,
                       result.packet_loss_source, result.packet_loss_quality,
                       result.error_type, result.error_message, result.resolved_ip, result.http_status,
                       result.dns_answers_json, run.status AS run_status, run.public_ip
                FROM outbound_probe_results AS result
                JOIN outbound_probe_runs AS run ON run.id = result.run_id
                WHERE result.target_id = ? AND result.sampled_at >= ? AND result.sampled_at <= ?
                ORDER BY result.sampled_at ASC
                """,
                (target_id, start_time, end_time),
            ).fetchall()
            try:
                start_dt = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
                end_dt = datetime.fromisoformat(end_time.replace("Z", "+00:00"))
                requested_history_hours = int((end_dt - start_dt).total_seconds() / 3600)
            except Exception:
                requested_history_hours = 24
        else:
            requested_history_hours = _bounded_history_hours(history_hours)
            cutoff = (datetime.now(timezone.utc) - timedelta(hours=requested_history_hours)).isoformat()
            rows = conn.execute(
                """
                SELECT result.id, result.run_id, result.target_id, result.target_name, result.group_name,
                       result.probe_type, result.sampled_at, result.success, result.latency_ms,
                       result.packet_loss_percent, result.rtt_jitter_ms,
                       result.packets_sent, result.packets_received,
                       result.packet_loss_source, result.packet_loss_quality,
                       result.error_type, result.error_message, result.resolved_ip, result.http_status,
                       result.dns_answers_json, run.status AS run_status, run.public_ip
                FROM outbound_probe_results AS result
                JOIN outbound_probe_runs AS run ON run.id = result.run_id
                WHERE result.target_id = ? AND result.sampled_at >= ?
                ORDER BY result.sampled_at ASC
                """,
                (target_id, cutoff),
            ).fetchall()

        samples: list[dict] = []
        latencies: list[float] = []
        for row in rows:
            item = dict(row)
            if item.get("latency_ms") is not None:
                item["latency_ms"] = float(item["latency_ms"])
                if item["success"]:
                    latencies.append(item["latency_ms"])
            for quality_field in ("packet_loss_percent", "rtt_jitter_ms"):
                if item.get(quality_field) is not None:
                    item[quality_field] = float(item[quality_field])
            for count_field in ("packets_sent", "packets_received"):
                if item.get(count_field) is not None:
                    item[count_field] = int(item[count_field])
            try:
                item["dns_answers"] = json.loads(item.pop("dns_answers_json", "[]") or "[]")
            except (TypeError, ValueError):
                item["dns_answers"] = []
            item["group"] = item.pop("group_name", "business")
            samples.append(item)

        total = len(samples)
        success_count, measured_count, _, availability = _probe_summary(samples)
        return {
            "target": dict(target_row),
            "history_hours": requested_history_hours,
            "history_total_points": len(samples),
            "summary": {
                "sample_count": total,
                "success_count": success_count,
                "failure_count": measured_count - success_count,
                "availability_percent": availability,
                "average_latency_ms": round(sum(latencies) / len(latencies), 2) if latencies else None,
                "p50_latency_ms": _percentile(latencies, 0.50),
                "p95_latency_ms": _percentile(latencies, 0.95),
                "max_latency_ms": round(max(latencies), 2) if latencies else None,
            },
            "latest": samples[-1] if samples else None,
            "history": _downsample_history(samples),
        }
    finally:
        conn.close()
