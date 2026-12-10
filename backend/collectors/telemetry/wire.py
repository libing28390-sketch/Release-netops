"""Pure-Python protobuf wire reader/writer for Huawei, H3C, and Cisco MDT Dial-out.

The collector decodes vendor gRPC Dial-out envelopes and self-describing /
schema-mapped GPB payloads directly from the protobuf wire format without
generated-code drift or extra pip dependencies.
"""

from __future__ import annotations

import base64
import json
import struct
from dataclasses import dataclass
from typing import Any, Iterator


_MAX_MESSAGE_BYTES = 4 * 1024 * 1024
_MAX_RECURSION_DEPTH = 24


class ProtobufWireError(ValueError):
    pass


@dataclass(frozen=True)
class WireField:
    number: int
    wire_type: int
    value: int | bytes


def _varint(data: bytes, offset: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while offset < len(data) and shift < 70:
        byte = data[offset]
        offset += 1
        value |= (byte & 0x7F) << shift
        if byte < 0x80:
            return value, offset
        shift += 7
    raise ProtobufWireError("invalid protobuf varint")


def _encode_varint(value: int) -> bytes:
    v = int(value)
    if v < 0:
        v &= (1 << 64) - 1
    encoded = bytearray()
    while v > 0x7F:
        encoded.append((v & 0x7F) | 0x80)
        v >>= 7
    encoded.append(v)
    return bytes(encoded)


def _decode_zigzag(value: int) -> int:
    return (value >> 1) ^ -(value & 1)


def _to_signed_int(value: int, bits: int = 64) -> int:
    mask = (1 << bits) - 1
    v = value & mask
    sign_bit = 1 << (bits - 1)
    return v - (1 << bits) if (v & sign_bit) else v


def fields(data: bytes, *, maximum_bytes: int = _MAX_MESSAGE_BYTES) -> Iterator[WireField]:
    """Yield protobuf scalar and length-delimited fields with strict bounds."""
    if not isinstance(data, bytes) or len(data) > maximum_bytes:
        raise ProtobufWireError("protobuf envelope exceeds the configured size limit")
    offset = 0
    while offset < len(data):
        tag, offset = _varint(data, offset)
        number, wire_type = tag >> 3, tag & 7
        if number <= 0:
            raise ProtobufWireError("protobuf field number must be positive")
        if wire_type == 0:
            value, offset = _varint(data, offset)
        elif wire_type == 1:
            end = offset + 8
            if end > len(data):
                raise ProtobufWireError("truncated fixed64 protobuf field")
            value, offset = data[offset:end], end
        elif wire_type == 2:
            size, offset = _varint(data, offset)
            end = offset + size
            if end > len(data):
                raise ProtobufWireError("truncated length-delimited protobuf field")
            value, offset = data[offset:end], end
        elif wire_type == 5:
            end = offset + 4
            if end > len(data):
                raise ProtobufWireError("truncated fixed32 protobuf field")
            value, offset = data[offset:end], end
        else:
            raise ProtobufWireError(f"unsupported protobuf wire type {wire_type}")
        yield WireField(number=number, wire_type=wire_type, value=value)


def _decode_utf8(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProtobufWireError("protobuf string field is not valid UTF-8") from exc


def _first_text(data: bytes, field_number: int, *, maximum: int = 4096) -> str:
    for field in fields(data, maximum_bytes=maximum):
        if field.number == field_number and field.wire_type == 2:
            return _decode_utf8(bytes(field.value)).strip()
    return ""


def _all_bytes(data: bytes, field_number: int, *, maximum: int = _MAX_MESSAGE_BYTES) -> list[bytes]:
    return [
        bytes(field.value)
        for field in fields(data, maximum_bytes=maximum)
        if field.number == field_number and field.wire_type == 2
    ]


# ---------------------------------------------------------------------------
# Huawei Dial-out (huawei_dialout.gRPCDataservice/dataPublish) — JSON + GPB
# ---------------------------------------------------------------------------

def decode_huawei_service_args_with_req_id(data: bytes) -> tuple[int, str, bytes]:
    """Decode Huawei ``serviceArgs`` and return ``(req_id, encoding, payload)``."""
    req_id = 0
    selected_encoding = ""
    selected_payload: bytes | None = None
    for field in fields(data):
        if field.number == 1 and field.wire_type == 0:
            req_id = _to_signed_int(int(field.value), 64)
        elif field.number == 4 and field.wire_type == 2:
            selected_encoding = "data_json"
            selected_payload = bytes(field.value)
        elif field.number == 6 and field.wire_type == 2:
            selected_encoding = "packed_data_json"
            selected_payload = bytes(field.value)
        elif field.number == 2 and field.wire_type == 2:
            selected_encoding = "data"
            selected_payload = bytes(field.value)
        elif field.number == 5 and field.wire_type == 2:
            selected_encoding = "packed_data"
            selected_payload = bytes(field.value)
    if not selected_encoding or selected_payload is None:
        raise ProtobufWireError(
            "Huawei serviceArgs does not contain data_json, packed_data_json, data, or packed_data"
        )
    return req_id, selected_encoding, selected_payload


def decode_huawei_service_args(data: bytes) -> tuple[str, bytes]:
    """Return ``(encoding, payload)`` from Huawei ``serviceArgs`` oneof."""
    _req_id, encoding, payload = decode_huawei_service_args_with_req_id(data)
    return encoding, payload


def encode_huawei_service_args(req_id: int = 0, message: str = "") -> bytes:
    """Encode Huawei ``serviceArgs`` acknowledgement echoing ``ReqId``."""
    if isinstance(req_id, str):
        # Backwards compatibility when a legacy caller passes a status text positionally.
        return b""
    del message
    if not req_id:
        return b""
    return b"\x08" + _encode_varint(int(req_id))


# Clean pure-Python field-number maps for core Huawei GPB YANG tables.
# Each leaf spec is (field_name, field_kind) where field_kind is one of:
#   "str", "uint", "int", "sint", "float", "double", "num" (accepts str/float/int),
#   or a nested dict[int, tuple[str, Any]] for sub-messages.
_HW_IF_STATISTICS_SCHEMA: dict[int, tuple[str, Any]] = {
    1: ("receiveByte", "uint"),
    2: ("sendByte", "uint"),
    3: ("receivePacket", "uint"),
    4: ("sendPacket", "uint"),
    5: ("receiveErrorPacket", "uint"),
    6: ("sendDropPacket", "uint"),
    7: ("receiveDropPacket", "uint"),
    8: ("sendErrorPacket", "uint"),
    9: ("ifName", "str"),
}

_HW_V600_COMMON_STATISTICS_SCHEMA: dict[int, tuple[str, Any]] = {
    1: ("receive-byte", "uint"),
    2: ("send-byte", "uint"),
    3: ("receive-packet", "uint"),
    4: ("send-packet", "uint"),
    5: ("receive-error-packet", "uint"),
    6: ("send-drop-packet", "uint"),
    7: ("in-octets", "uint"),
    8: ("out-octets", "uint"),
}

_HW_V600_MIB_STATISTICS_SCHEMA: dict[int, tuple[str, Any]] = {
    1: ("receive-byte", "uint"),
    2: ("send-byte", "uint"),
    3: ("receive-error-packet", "uint"),
    4: ("send-drop-packet", "uint"),
    5: ("receive-drop-packet", "uint"),
    6: ("send-error-packet", "uint"),
}

_HW_OPTICAL_INFO_SCHEMA: dict[int, tuple[str, Any]] = {
    1: ("rxPower", "num"),
    2: ("txPower", "num"),
    3: ("temperature", "num"),
    4: ("voltage", "num"),
    5: ("biasCurrent", "num"),
    6: ("position", "str"),
}

_HW_V600_OPTICAL_INFO_SCHEMA: dict[int, tuple[str, Any]] = {
    1: ("rx-power", "num"),
    2: ("tx-power", "num"),
    3: ("temperature", "num"),
    4: ("voltage", "num"),
    5: ("bias-current", "num"),
    6: ("position", "str"),
}

HUAWEI_GPB_SCHEMAS: dict[str, dict[str, Any]] = {
    "huawei-devm:devm/cpuinfos/cpuinfo": {
        "container": "cpuInfos",
        "list_key": "cpuInfo",
        "fields": {
            1: ("entIndex", "uint"),
            2: ("interval", "uint"),
            3: ("ovloadThreshold", "uint"),
            4: ("position", "str"),
            5: ("systemCpuUsage", "uint"),
            6: ("unovloadThreshold", "uint"),
        },
    },
    "huawei-devm:devm/memoryinfos/memoryinfo": {
        "container": "memoryInfos",
        "list_key": "memoryInfo",
        "fields": {
            1: ("doMemoryFree", "uint"),
            2: ("doMemoryTotal", "uint"),
            3: ("doMemoryUsage", "uint"),
            4: ("doMemoryUse", "uint"),
            5: ("entIndex", "uint"),
            6: ("osMemoryFree", "uint"),
            7: ("osMemoryTotal", "uint"),
            8: ("osMemoryUsage", "uint"),
            9: ("osMemoryUse", "uint"),
            10: ("ovloadThreshold", "uint"),
            11: ("position", "str"),
            12: ("simpleMemoryFree", "uint"),
            13: ("simpleMemoryTotal", "uint"),
            14: ("simpleMemoryUsage", "uint"),
            15: ("simpleMemoryUse", "uint"),
            16: ("unovloadThreshold", "uint"),
        },
    },
    "huawei-devm:devm/temperatureinfos/temperatureinfo": {
        "container": "temperatureInfos",
        "list_key": "temperatureInfo",
        "fields": {
            1: ("address", "uint"),
            2: ("channel", "uint"),
            3: ("currentTemperature", "int"),
            4: ("entIndex", "uint"),
            5: ("fatalAlarmThreshold", "int"),
            6: ("i2c", "uint"),
            7: ("majorAlarmThreshold", "int"),
            8: ("minorAlarmThreshold", "int"),
            9: ("pcbName", "str"),
            10: ("position", "str"),
            11: ("sensorName", "str"),
            12: ("state", "str"),
        },
    },
    "huawei-devm:devm/temperature-infos/temperature-info": {
        "container": "temperature-infos",
        "list_key": "temperature-info",
        "fields": {
            1: ("address", "uint"),
            2: ("channel", "uint"),
            3: ("current-temperature", "int"),
            4: ("ent-index", "uint"),
            10: ("position", "str"),
            11: ("sensor-name", "str"),
        },
    },
    "huawei-devm:devm/fans/fan": {
        "container": "fans",
        "list_key": "fan",
        "fields": {
            1: ("entIndex", "uint"),
            2: ("position", "str"),
            3: ("present", "str"),
            4: ("register", "str"),
            5: ("rotate", "uint"),
            6: ("speed", "uint"),
            7: ("workmode", "str"),
        },
    },
    "huawei-devm:devm/ports/port/opticalinfo": {
        "container": "ports",
        "list_key": "port",
        "nested_key": "opticalInfo",
        "fields": {
            1: ("entIndex", "uint"),
            2: ("position", "str"),
            3: ("opticalInfo", _HW_OPTICAL_INFO_SCHEMA),
        },
        "flat_fields": _HW_OPTICAL_INFO_SCHEMA,
    },
    "huawei-devm:devm/ports/port/optical-info": {
        "container": "ports",
        "list_key": "port",
        "nested_key": "optical-info",
        "fields": {
            1: ("ent-index", "uint"),
            2: ("position", "str"),
            3: ("optical-info", _HW_V600_OPTICAL_INFO_SCHEMA),
        },
        "flat_fields": _HW_V600_OPTICAL_INFO_SCHEMA,
    },
    "huawei-ifm:ifm/interfaces/interface/ifstatistics": {
        "container": "interfaces",
        "list_key": "interface",
        "nested_key": "ifStatistics",
        "fields": {
            1: ("ifIndex", "uint"),
            2: ("ifName", "str"),
            3: ("ifAdminStatus", "str"),
            4: ("ifOperStatus", "str"),
            5: ("ifSpeed", "uint"),
            6: ("ifStatistics", _HW_IF_STATISTICS_SCHEMA),
        },
        "flat_fields": _HW_IF_STATISTICS_SCHEMA,
    },
    "huawei-ifm:ifm/interfaces/interface": {
        "container": "interfaces",
        "list_key": "interface",
        "fields": {
            1: ("ifIndex", "uint"),
            2: ("ifName", "str"),
            3: ("ifAdminStatus", "str"),
            4: ("ifOperStatus", "str"),
            5: ("ifSpeed", "uint"),
            6: ("ifStatistics", _HW_IF_STATISTICS_SCHEMA),
            7: ("name", "str"),
            8: ("bandwidth", "uint"),
        },
    },
    "huawei-ifm:ifm/interfaces/interface/common-statistics": {
        "container": "interfaces",
        "list_key": "interface",
        "nested_key": "common-statistics",
        "fields": {
            1: ("index", "uint"),
            2: ("name", "str"),
            3: ("common-statistics", _HW_V600_COMMON_STATISTICS_SCHEMA),
        },
        "flat_fields": _HW_V600_COMMON_STATISTICS_SCHEMA,
    },
    "huawei-ifm:ifm/interfaces/interface/mib-statistics": {
        "container": "interfaces",
        "list_key": "interface",
        "nested_key": "mib-statistics",
        "fields": {
            1: ("index", "uint"),
            2: ("name", "str"),
            3: ("mib-statistics", _HW_V600_MIB_STATISTICS_SCHEMA),
        },
        "flat_fields": _HW_V600_MIB_STATISTICS_SCHEMA,
    },
    "huawei-cpu-memory:cpu-memory/board-cpu-infos/board-cpu-info": {
        "container": "board-cpu-infos",
        "list_key": "board-cpu-info",
        "fields": {
            1: ("slot-id", "str"),
            2: ("cpu-id", "str"),
            3: ("position", "str"),
            4: ("system-cpu-usage", "uint"),
            5: ("monitor-number", "uint"),
            6: ("monitor-cycle", "uint"),
            7: ("overload-threshold", "uint"),
            8: ("unoverload-threshold", "uint"),
        },
    },
    "huawei-cpu-memory:cpu-memory/board-memory-infos/board-memory-info": {
        "container": "board-memory-infos",
        "list_key": "board-memory-info",
        "fields": {
            1: ("slot-id", "str"),
            2: ("cpu-id", "str"),
            3: ("position", "str"),
            4: ("os-memory-total", "uint"),
            5: ("os-memory-use", "uint"),
            6: ("os-memory-free", "uint"),
            7: ("os-memory-usage", "uint"),
            8: ("overload-threshold", "uint"),
        },
    },
    "huawei-qos:qos/qosportqueuestatinfos/qosportqueuestatinfo": {
        "container": "qosPortQueueStatInfos",
        "list_key": "qosPortQueueStatInfo",
        "fields": {
            1: ("ifName", "str"),
            2: ("queueId", "uint"),
            3: ("passPackets", "uint"),
            4: ("passBytes", "uint"),
            5: ("discardedPackets", "uint"),
            6: ("discardedBytes", "uint"),
        },
    },
    "huawei-dcb:dcb/pfcportstatistics/pfcportstatistic": {
        "container": "pfcPortStatistics",
        "list_key": "pfcPortStatistic",
        "fields": {
            1: ("ifName", "str"),
            2: ("priority", "uint"),
            3: ("rxPauseFrames", "uint"),
            4: ("txPauseFrames", "uint"),
        },
    },
}


def _decode_schema_scalar(field: WireField, kind: str) -> Any:
    if kind == "str":
        if field.wire_type == 2:
            return _decode_utf8(bytes(field.value)).strip()
        if field.wire_type == 0:
            return str(int(field.value))
        return None
    if kind == "uint":
        if field.wire_type == 0:
            return int(field.value)
        if field.wire_type == 2:
            return _decode_utf8(bytes(field.value)).strip()
        return None
    if kind == "int":
        if field.wire_type == 0:
            return _to_signed_int(int(field.value), 64)
        if field.wire_type == 2:
            return _decode_utf8(bytes(field.value)).strip()
        return None
    if kind == "sint":
        if field.wire_type == 0:
            return _decode_zigzag(int(field.value))
        return None
    if kind == "float":
        if field.wire_type == 5:
            return struct.unpack("<f", bytes(field.value))[0]
        if field.wire_type == 1:
            return struct.unpack("<d", bytes(field.value))[0]
        if field.wire_type == 0:
            return float(_to_signed_int(int(field.value), 64))
        return None
    if kind == "double":
        if field.wire_type == 1:
            return struct.unpack("<d", bytes(field.value))[0]
        if field.wire_type == 5:
            return struct.unpack("<f", bytes(field.value))[0]
        if field.wire_type == 0:
            return float(_to_signed_int(int(field.value), 64))
        return None
    if kind == "num":
        if field.wire_type == 2:
            text = _decode_utf8(bytes(field.value)).strip()
            try:
                return float(text)
            except ValueError:
                return text
        if field.wire_type == 1:
            return struct.unpack("<d", bytes(field.value))[0]
        if field.wire_type == 5:
            return struct.unpack("<f", bytes(field.value))[0]
        if field.wire_type == 0:
            return _to_signed_int(int(field.value), 64)
        return None
    return None


def _decode_by_field_map(data: bytes, field_map: dict[int, tuple[str, Any]], depth: int = 0) -> dict[str, Any]:
    if depth > _MAX_RECURSION_DEPTH:
        raise ProtobufWireError("Huawei GPB message exceeds maximum nesting depth")
    result: dict[str, Any] = {}
    for wf in fields(data):
        spec = field_map.get(wf.number)
        if spec is None:
            continue
        name, kind = spec
        if isinstance(kind, dict):
            if wf.wire_type == 2:
                val = _decode_by_field_map(bytes(wf.value), kind, depth + 1)
            else:
                continue
        else:
            val = _decode_schema_scalar(wf, kind)
        if val is None:
            continue
        result[name] = val
    return result


def decode_huawei_gpb_row(sensor_path: str, content: bytes) -> list[dict[str, Any]]:
    """Decode one Huawei ``TelemetryRowGPB.content`` bytes blob into row dicts."""
    stripped = content.lstrip()
    if stripped.startswith((b"{", b"[")):
        try:
            parsed = json.loads(content.decode("utf-8"))
            if isinstance(parsed, dict):
                return [parsed]
            if isinstance(parsed, list):
                return [item for item in parsed if isinstance(item, dict)]
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass

    key = str(sensor_path or "").strip().strip("/").casefold()
    schema = HUAWEI_GPB_SCHEMAS.get(key)
    if schema is None:
        return []

    field_map: dict[int, tuple[str, Any]] = schema["fields"]
    raw_fields = list(fields(content))
    if not raw_fields:
        return []

    # Huawei GPB row content may wrap repeated rows inside a container message
    # (field 1 repeated length-delimited) OR encode one row message directly.
    container_items: list[dict[str, Any]] = []
    if all(wf.number == 1 and wf.wire_type == 2 for wf in raw_fields):
        # Field 1 in row schemas is never a nested sub-message; all-field-1 bytes indicates container wrapper.
        spec_1 = field_map.get(1)
        if spec_1 is None or spec_1[1] != "str":
            for wf in raw_fields:
                try:
                    decoded = _decode_by_field_map(bytes(wf.value), field_map)
                    if decoded:
                        container_items.append(decoded)
                except ProtobufWireError:
                    container_items = []
                    break
            if container_items:
                return container_items

    # Try decoding directly as the row message (e.g. Interface / Port / CpuInfo).
    row = _decode_by_field_map(content, field_map)
    nested_key = schema.get("nested_key")
    flat_fields = schema.get("flat_fields")
    if nested_key and nested_key not in row and isinstance(flat_fields, dict):
        # Some Huawei versions encode the leaf container (e.g. IfStatistics / OpticalInfo) directly.
        flat_decoded = _decode_by_field_map(content, flat_fields)
        if flat_decoded:
            label_key = "ifName" if "ifName" in flat_decoded else ("position" if "position" in flat_decoded else None)
            wrapped: dict[str, Any] = {}
            if label_key:
                wrapped[label_key] = flat_decoded.pop(label_key)
            if flat_decoded:
                wrapped[nested_key] = flat_decoded
                return [wrapped]
    return [row] if row else []


def _decode_single_huawei_telemetry_gpb(data: bytes) -> list[dict[str, Any]]:
    """Decode one ``huawei-telemetry.proto`` ``Telemetry`` GPB message into JSON-ready docs."""
    node_id = ""
    sensor_path = ""
    proto_path = ""
    msg_timestamp: int | None = None
    data_str_bytes: bytes | None = None
    gpb_tables: list[bytes] = []

    for wf in fields(data):
        if wf.number == 1 and wf.wire_type == 2:
            node_id = _decode_utf8(bytes(wf.value)).strip()
        elif wf.number == 3 and wf.wire_type == 2:
            sensor_path = _decode_utf8(bytes(wf.value)).strip()
        elif wf.number == 13 and wf.wire_type == 2:
            proto_path = _decode_utf8(bytes(wf.value)).strip()
        elif wf.number == 6 and wf.wire_type == 0:
            msg_timestamp = int(wf.value)
        elif wf.number == 7 and wf.wire_type == 2:
            gpb_tables.append(bytes(wf.value))
        elif wf.number in (12, 14) and wf.wire_type == 2:
            # Older VRP8 puts JSON data_str in field 12 (bytes); newer VRP8/V600 puts
            # encoding enum (varint) in field 12 and data_str in field 14 (bytes).
            data_str_bytes = bytes(wf.value)

    effective_path = sensor_path or proto_path
    if not effective_path:
        raise ProtobufWireError("Huawei GPB Telemetry envelope is missing sensor_path")

    results: list[dict[str, Any]] = []
    if data_str_bytes:
        try:
            parsed = json.loads(data_str_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ProtobufWireError("Huawei GPB data_str is not valid UTF-8 JSON") from exc
        if isinstance(parsed, dict):
            doc = dict(parsed)
            doc.setdefault("sensor_path", effective_path)
            if msg_timestamp is not None:
                doc.setdefault("msg_timestamp", msg_timestamp)
            if node_id:
                doc.setdefault("node_id_str", node_id)
            results.append(doc)
        return results

    schema = HUAWEI_GPB_SCHEMAS.get(effective_path.strip().strip("/").casefold())
    decoded_rows: list[dict[str, Any]] = []
    json_docs: list[dict[str, Any]] = []
    row_timestamp: int | None = None

    for table_bytes in gpb_tables:
        for row_bytes in _all_bytes(table_bytes, 1):
            ts_val: int | None = None
            content_bytes = b""
            for rwf in fields(row_bytes):
                if rwf.number == 1 and rwf.wire_type == 0:
                    ts_val = int(rwf.value)
                elif rwf.number == 11 and rwf.wire_type == 2:
                    content_bytes = bytes(rwf.value)
                elif rwf.number == 2 and rwf.wire_type == 2 and not content_bytes:
                    content_bytes = bytes(rwf.value)
            if ts_val is not None and row_timestamp is None:
                row_timestamp = ts_val
            if not content_bytes:
                continue
            # Check hybrid JSON inside data_gpb.row[*].content first.
            stripped = content_bytes.lstrip()
            if stripped.startswith(b"{"):
                try:
                    parsed_row = json.loads(content_bytes.decode("utf-8"))
                    if isinstance(parsed_row, dict):
                        doc = dict(parsed_row)
                        doc.setdefault("sensor_path", effective_path)
                        doc.setdefault("msg_timestamp", ts_val or msg_timestamp)
                        if node_id:
                            doc.setdefault("node_id_str", node_id)
                        json_docs.append(doc)
                        continue
                except (UnicodeDecodeError, json.JSONDecodeError):
                    pass
            decoded_rows.extend(decode_huawei_gpb_row(effective_path, content_bytes))

    if json_docs:
        results.extend(json_docs)

    if decoded_rows and schema is not None:
        container = schema["container"]
        list_key = schema["list_key"]
        doc: dict[str, Any] = {
            "sensor_path": effective_path,
            "msg_timestamp": row_timestamp or msg_timestamp,
            container: {list_key: decoded_rows},
        }
        if node_id:
            doc["node_id_str"] = node_id
        results.append(doc)
    elif not results:
        # Valid GPB envelope with unknown/empty table: return empty skeleton so server
        # records NO_MATCHING_FIELDS rather than crashing the gRPC stream.
        doc = {"sensor_path": effective_path, "msg_timestamp": row_timestamp or msg_timestamp}
        if node_id:
            doc["node_id_str"] = node_id
        results.append(doc)

    return results


def decode_huawei_gpb_payload(payload: bytes, *, packed: bool = False) -> list[dict[str, Any]]:
    """Decode Huawei ``serviceArgs.data`` (field 2) or ``packed_data`` (field 5)."""
    if not payload:
        raise ProtobufWireError("Huawei GPB payload is empty")
    if packed:
        raw_fields = list(fields(payload))
        # TelemetryPacked carries repeated Telemetry messages in field 1 (no field 3/6/7 at outer level).
        if raw_fields and all(wf.number == 1 and wf.wire_type == 2 for wf in raw_fields):
            records: list[dict[str, Any]] = []
            for wf in raw_fields:
                records.extend(_decode_single_huawei_telemetry_gpb(bytes(wf.value)))
            return records
    return _decode_single_huawei_telemetry_gpb(payload)


# ---------------------------------------------------------------------------
# H3C Comware V7 Dial-out (v2 and v3)
# ---------------------------------------------------------------------------

def decode_h3c_v2_dialout(data: bytes) -> tuple[str, str, str, bytes]:
    """Decode H3C ``grpc_dialout.DialoutMsg`` and return identity/path/JSON."""
    device_message = next(
        (bytes(field.value) for field in fields(data) if field.number == 1 and field.wire_type == 2),
        b"",
    )
    path = _first_text(data, 2)
    body = next(
        (bytes(field.value) for field in fields(data) if field.number == 3 and field.wire_type == 2),
        b"",
    )
    producer = _first_text(device_message, 1)
    device_name = _first_text(device_message, 2)
    if not path or not body:
        raise ProtobufWireError("H3C DialoutMsg is missing sensorPath or jsonData")
    return producer, device_name, path, body


def decode_h3c_v3_payload(data: bytes) -> list[tuple[str, bytes]]:
    """Return opaque Telemetry records from H3C ``DialoutV3Args.data``."""
    packed = next(
        (bytes(field.value) for field in fields(data) if field.number == 2 and field.wire_type == 2),
        b"",
    )
    if not packed:
        raise ProtobufWireError("H3C DialoutV3Args has no telemetry data")
    if len(packed) > _MAX_MESSAGE_BYTES:
        raise ProtobufWireError("H3C three-layer payload exceeds the message limit")
    records = _all_bytes(packed, 1)
    if not records:
        records = [packed]
    return [("telemetry-v3-unmapped", record) for record in records]


def decode_h3c_v3_envelope(data: bytes) -> tuple[int, int, bytes]:
    """Decode one bounded gRPC v3 frame before optional message reassembly."""
    request_id = 0
    total_size = 0
    packed = b""
    for field in fields(data):
        if field.number == 1 and field.wire_type == 0:
            request_id = int(field.value)
        elif field.number == 2 and field.wire_type == 2:
            packed = bytes(field.value)
        elif field.number == 4 and field.wire_type == 0:
            total_size = int(field.value)
    if not packed:
        raise ProtobufWireError("H3C v3 data field is missing")
    return request_id, total_size, packed


def decode_h3c_v3_data(packed: bytes) -> list[tuple[str, Any, bytes]]:
    """Decode a complete telemetry.TelemetryPacked JSON data payload."""
    telemetry_records = _all_bytes(packed, 1)
    if not telemetry_records:
        telemetry_records = [packed]
    result: list[tuple[str, Any, bytes]] = []
    for record in telemetry_records:
        path = _first_text(record, 16)
        timestamp = next(
            (int(field.value) for field in fields(record) if field.number == 19 and field.wire_type == 0),
            None,
        )
        data_json = next(
            (bytes(field.value) for field in fields(record) if field.number == 24 and field.wire_type == 2),
            b"",
        )
        if not data_json:
            raise ProtobufWireError("H3C v3 Telemetry record has no JSON data_str")
        if not path:
            raise ProtobufWireError("H3C v3 Telemetry record has no sensor_path")
        result.append((path, timestamp, data_json))
    return result


def decode_h3c_v3_json(data: bytes) -> tuple[int, int, list[tuple[str, Any, bytes]]]:
    request_id, total_size, packed = decode_h3c_v3_envelope(data)
    return request_id, total_size, decode_h3c_v3_data(packed)


def encode_h3c_v2_response(message: str = "accepted") -> bytes:
    """Encode H3C ``DialoutResponse`` with proper protobuf varint length."""
    encoded = message.encode("utf-8")
    return b"\x0A" + _encode_varint(len(encoded)) + encoded


def encode_h3c_v3_response(request_id: int) -> bytes:
    if not request_id:
        return b""
    return b"\x08" + _encode_varint(int(request_id))


# ---------------------------------------------------------------------------
# Cisco MDT gRPC Dial-out (mdt_grpc_dialout.gRPCMdtDialout/MdtDialout)
# ---------------------------------------------------------------------------

def decode_cisco_mdt_dialout_args(data: bytes) -> tuple[int, bytes, str]:
    """Decode Cisco ``MdtDialoutArgs`` and return ``(req_id, data, errors)``."""
    req_id = 0
    payload = b""
    errors = ""
    for wf in fields(data):
        if wf.number == 1 and wf.wire_type == 0:
            req_id = _to_signed_int(int(wf.value), 64)
        elif wf.number == 2 and wf.wire_type == 2:
            payload = bytes(wf.value)
        elif wf.number == 3 and wf.wire_type == 2:
            errors = _decode_utf8(bytes(wf.value)).strip()
    if not payload and not errors:
        raise ProtobufWireError("Cisco MdtDialoutArgs is missing data")
    return req_id, payload, errors


def encode_cisco_mdt_response(req_id: int = 0) -> bytes:
    """Encode Cisco ``MdtDialoutArgs`` acknowledgement echoing ``ReqId``."""
    if not req_id:
        return b""
    return b"\x08" + _encode_varint(int(req_id))


def _insert_kv_field(target: dict[str, Any], name: str, value: Any) -> None:
    if name in target:
        existing = target[name]
        if isinstance(existing, list):
            existing.append(value)
        else:
            target[name] = [existing, value]
    else:
        target[name] = value


def _decode_cisco_telemetry_field(data: bytes, depth: int = 0) -> tuple[str, int | None, Any, bool]:
    """Decode one recursive Cisco ``telemetry.TelemetryField``.

    Returns ``(name, timestamp, value, has_children)``.
    """
    if depth > _MAX_RECURSION_DEPTH:
        raise ProtobufWireError("Cisco kvGPB TelemetryField exceeds maximum nesting depth")
    name = ""
    timestamp: int | None = None
    scalar_value: Any = None
    has_scalar = False
    child_blobs: list[bytes] = []

    for wf in fields(data):
        if wf.number == 1 and wf.wire_type == 0:
            timestamp = int(wf.value)
        elif wf.number == 2 and wf.wire_type == 2:
            name = _decode_utf8(bytes(wf.value)).strip()
        elif wf.number == 4 and wf.wire_type == 2:
            raw = bytes(wf.value)
            try:
                scalar_value = raw.decode("utf-8")
            except UnicodeDecodeError:
                scalar_value = base64.b64encode(raw).decode("ascii")
            has_scalar = True
        elif wf.number == 5 and wf.wire_type == 2:
            scalar_value = _decode_utf8(bytes(wf.value))
            has_scalar = True
        elif wf.number == 6 and wf.wire_type == 0:
            scalar_value = bool(int(wf.value))
            has_scalar = True
        elif wf.number in (7, 8) and wf.wire_type == 0:
            scalar_value = int(wf.value)
            has_scalar = True
        elif wf.number in (9, 10) and wf.wire_type == 0:
            scalar_value = _decode_zigzag(int(wf.value))
            has_scalar = True
        elif wf.number == 11 and wf.wire_type == 1:
            scalar_value = struct.unpack("<d", bytes(wf.value))[0]
            has_scalar = True
        elif wf.number == 12 and wf.wire_type == 5:
            scalar_value = struct.unpack("<f", bytes(wf.value))[0]
            has_scalar = True
        elif wf.number == 15 and wf.wire_type == 2:
            child_blobs.append(bytes(wf.value))

    if child_blobs:
        nested: dict[str, Any] = {}
        anonymous_items: list[Any] = []
        for blob in child_blobs:
            c_name, _c_ts, c_val, _c_has_children = _decode_cisco_telemetry_field(blob, depth + 1)
            if c_name:
                _insert_kv_field(nested, c_name, c_val)
            elif isinstance(c_val, dict):
                anonymous_items.append(c_val)
            elif c_val is not None:
                anonymous_items.append(c_val)
        if anonymous_items and not nested:
            return name, timestamp, anonymous_items, True
        if anonymous_items:
            nested["items"] = anonymous_items
        return name, timestamp, nested, True

    return name, timestamp, scalar_value if has_scalar else None, False


def decode_cisco_telemetry_gpbkv(data: bytes) -> dict[str, Any]:
    """Decode Cisco self-describing ``telemetry.Telemetry`` (encode-kvgpb) to a canonical dict.

    Field numbers follow Cisco's published ``telemetry.proto``
    (bigmuddy-network-telemetry-proto)::

        string node_id_str          = 1;   (oneof node_id)
        string subscription_id_str  = 3;   (oneof subscription)
        string encoding_path        = 6;
        uint64 collection_id        = 8;
        uint64 collection_start_time= 9;
        uint64 msg_timestamp        = 10;
        repeated TelemetryField data_gpbkv = 11;
        uint64 collection_end_time  = 13;

    Review #19: the previous decoder read subscription=2, encoding_path=3 and
    msg_timestamp=6, so every real IOS-XR/XE/NX-OS kvGPB message was rejected
    as "missing encoding_path".
    """
    node_id = ""
    subscription_id = ""
    encoding_path = ""
    msg_timestamp: int | None = None
    collection_start_time: int | None = None
    kv_entries: list[bytes] = []

    for wf in fields(data):
        if wf.number == 1 and wf.wire_type == 2:
            node_id = _decode_utf8(bytes(wf.value)).strip()
        elif wf.number == 3 and wf.wire_type == 2:
            subscription_id = _decode_utf8(bytes(wf.value)).strip()
        elif wf.number == 6 and wf.wire_type == 2:
            encoding_path = _decode_utf8(bytes(wf.value)).strip()
        elif wf.number == 9 and wf.wire_type == 0:
            collection_start_time = int(wf.value)
        elif wf.number == 10 and wf.wire_type == 0:
            msg_timestamp = int(wf.value)
        elif wf.number == 11 and wf.wire_type == 2:
            kv_entries.append(bytes(wf.value))

    if msg_timestamp is None:
        msg_timestamp = collection_start_time

    if not encoding_path:
        raise ProtobufWireError("Cisco telemetry.Telemetry message is missing encoding_path")

    rows: list[dict[str, Any]] = []
    for entry_blob in kv_entries:
        entry_name, entry_ts, entry_val, _ = _decode_cisco_telemetry_field(entry_blob)
        row_ts = entry_ts or msg_timestamp
        if isinstance(entry_val, dict):
            if "keys" in entry_val or "content" in entry_val:
                keys_obj = entry_val.get("keys") if isinstance(entry_val.get("keys"), dict) else {}
                content_obj = entry_val.get("content") if isinstance(entry_val.get("content"), dict) else {}
                rows.append({"timestamp": row_ts, "keys": keys_obj, "content": content_obj})
            else:
                rows.append({"timestamp": row_ts, "keys": {}, "content": entry_val})
        elif entry_name:
            rows.append({"timestamp": row_ts, "keys": {}, "content": {entry_name: entry_val}})

    return {
        "node_id_str": node_id,
        "subscription_id_str": subscription_id,
        "encoding_path": encoding_path,
        "msg_timestamp": msg_timestamp,
        "rows": rows,
    }
