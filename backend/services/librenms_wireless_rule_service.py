"""Python execution of narrowly pinned LibreNMS wireless MIB inputs.

LibreNMS bundles vendor MIBs, but not every controller has an upstream PHP OS
wireless collector. This module keeps MIB-derived adapters explicitly labeled
and never executes PHP source.
"""
from __future__ import annotations
import re
from typing import Any, Awaitable, Callable, Mapping
from database import get_db_connection
from services.librenms_source_policy import ( PINNED_LIBRENMS_COMMIT,  verify_librenms_mib_rule,)

def _rule_def( rule_key: str,  source_path: str,  mib_files: list[str],  adapters: list[str] | None = None,) -> dict[str, Any]:
    rule: dict[str, Any] = { "source_type": "librenms_mib_rule",  "rule_key": rule_key,  "source_path": source_path,  "mib_source_files": mib_files,}
    if adapters is not None:
        rule["adapter_source_files"] = adapters
    return rule

def _os_adapters(os_file: str, *extra: str) -> list[str]:
    return ["LibreNMS/Modules/Wireless.php", os_file, *extra]

def _mib_map(vendor_dir: str, *modules: str) -> dict[str, str]:
    prefix = "/".join(("mibs", vendor_dir)) if vendor_dir else "mibs"
    return {m: f"{prefix}/{m}" for m in modules}

def _syms(module: str, mapping: Mapping[str, str]) -> dict[str, tuple[str, str]]:
    return {k: (module, v) for k, v in mapping.items()}

def _sc( oid_or_sym: str,  component_class: str,  sensor_class: str,  unit: str,  name: str,  *,  by_symbol: bool = False,  **kw: Any,) -> dict[str, Any]:
    item: dict[str, Any] = { ("symbol" if by_symbol else "oid"): oid_or_sym,  "component_class": component_class,  "sensor_class": sensor_class,  "unit": unit,  "name": name,}
    item.update(kw)
    return item

def _tb( symbol: str,  component_class: str,  sensor_class: str,  unit: str,  name: str,  **kw: Any,) -> dict[str, Any]:
    return {"symbol": symbol, "component_class": component_class, "sensor_class": sensor_class, "unit": unit, "name": name, **kw}

def _ag( symbol: str,  kind: str,  component_class: str,  sensor_class: str,  unit: str,  name: str,  **kw: Any,) -> dict[str, Any]:
    return {"symbol": symbol, "kind": kind, "component_class": component_class, "sensor_class": sensor_class, "unit": unit, "name": name, **kw}
_H3C_RULE = _rule_def(
    "wireless_h3c_comware",
    "mibs/comware/HH3C-DOT11-APMT-MIB",
    ["mibs/comware/HH3C-DOT11-ACMT-MIB", "mibs/comware/HH3C-DOT11-APMT-MIB", "mibs/comware/HH3C-DOT11-STATION-MIB"],
)
_HUAWEI_VRP_RULE = _rule_def(
    "wireless_huawei_vrp",
    "LibreNMS/OS/Vrp.php",
    ["mibs/huawei/HUAWEI-WLAN-GLOBAL-MIB", "mibs/huawei/HUAWEI-WLAN-AP-MIB", "mibs/huawei/HUAWEI-WLAN-AP-RADIO-MIB", "mibs/huawei/HUAWEI-WLAN-VAP-MIB"],
    _os_adapters("LibreNMS/OS/Vrp.php"),
)
_CISCO_CELLULAR_ADAPTERS = ("LibreNMS/OS/Shared/Cisco.php", "LibreNMS/OS/Traits/CiscoCellular.php")
_CISCO_CELLULAR_MIBS = ["mibs/cisco/CISCO-WAN-3G-MIB", "mibs/cisco/CISCO-WAN-CELL-EXT-MIB", "mibs/ENTITY-MIB"]
_CISCO_IOS_RULE = _rule_def(
    "wireless_cisco_ios",
    "LibreNMS/OS/Ios.php",
    ["mibs/cisco/CISCO-DOT11-ASSOCIATION-MIB", *_CISCO_CELLULAR_MIBS],
    _os_adapters("LibreNMS/OS/Ios.php", *_CISCO_CELLULAR_ADAPTERS),
)
_CISCO_IOSXE_CELLULAR_RULE = _rule_def(
    "wireless_cisco_iosxe_cellular",
    "LibreNMS/OS/Iosxe.php",
    list(_CISCO_CELLULAR_MIBS),
    _os_adapters("LibreNMS/OS/Ciscowlc.php", "LibreNMS/OS/Iosxe.php", *_CISCO_CELLULAR_ADAPTERS),
)
_CISCO_CELLULAR_MIB_SOURCES = {
    "CISCO-WAN-3G-MIB": "mibs/cisco/CISCO-WAN-3G-MIB",
    "CISCO-WAN-CELL-EXT-MIB": "mibs/cisco/CISCO-WAN-CELL-EXT-MIB",
    "ENTITY-MIB": "mibs/ENTITY-MIB",
}
_CISCO_CELLULAR_SYMBOLS = {
    **_syms("CISCO-WAN-3G-MIB", {"rssi": "c3gCurrentGsmRssi", "channel": "c3gGsmChannelNumber", "cell": "c3gGsmCurrentCellId"}),
    **_syms("CISCO-WAN-CELL-EXT-MIB", {"rsrp": "cwceLteCurrRsrp", "rsrq": "cwceLteCurrRsrq", "snr": "cwceLteCurrSnr", "apn": "cwceLteProfileApn"}),
    "modem_name": ("ENTITY-MIB", "entPhysicalName"),
}
_STELLAR_OAW_MODULES = (
    "OAW-AP1101", "OAW-AP1201", "OAW-AP1201BG", "OAW-AP1201H", "OAW-AP1201HL",
    "OAW-AP1201L", "OAW-AP1221", "OAW-AP1222", "OAW-AP1231", "OAW-AP1232",
    "OAW-AP1251", "OAW-AP1251D", "OAW-AP1321", "OAW-AP1322", "OAW-AP1361",
    "OAW-AP1361D", "OAW-AP1362",
)
_STELLAR_MODEL_TO_MIB = {m.casefold(): m for m in _STELLAR_OAW_MODULES}
_STELLAR_MIB_SOURCE_FILES = tuple( f"mibs/nokia/stellar/{module}" for module in ("ALCATEL-NGOAW-BASE-MIB", "ALCATEL-NGOAW-DEVICES-MIB", *_STELLAR_OAW_MODULES))
_STELLAR_WIRELESS_RULE = _rule_def( "wireless_stellar", "LibreNMS/OS/Stellar.php", list(_STELLAR_MIB_SOURCE_FILES), _os_adapters("LibreNMS/OS/Stellar.php"),)
_WC, _WR, _WS = "wireless_controller", "wireless_radio", "wireless_ssid"
_PROFILE_WIRELESS_RULES: dict[str, dict[str, Any]] = {
    "aruba-instant": {
        "source_rule": _rule_def("wireless_aruba_instant", "LibreNMS/OS/ArubaInstant.php", ["mibs/arubaos/AI-AP-MIB"], _os_adapters("LibreNMS/OS/ArubaInstant.php")),
        "mib_sources": _mib_map("arubaos", "AI-AP-MIB"),
        "symbols": _syms("AI-AP-MIB", {"ap_serials": "aiAPSerialNum", "client_macs": "aiClientMACAddress", "ssid_clients": "aiSSIDClientNum", "ssid_names": "aiSSID"}),
        "scalars": [],
        "tables": [_tb("ssid_clients", _WS, "clients", "count", "SSID clients", label_symbols={"ssid": "ssid_names"}, minimum_software_version="8.4.0.0")],
        "aggregates": [
            _ag("ap_serials", "table_count", _WC, "ap-count", "count", "Total APs", suffix="total-aps", labels={"group": "access-points"}, emit_on_empty=True),
            _ag("ssid_clients", "table_sum", _WC, "clients", "count", "Total Clients", suffix="total-clients", labels={"group": "clients"}, minimum_software_version="8.4.0.0", emit_on_empty=True),
            _ag("client_macs", "table_count", _WC, "clients", "count", "Total Clients", suffix="total-clients", labels={"group": "clients"}, maximum_software_version_exclusive="8.4.0.0", emit_on_empty=True),
        ],
    },
    "arubaos": {
        "source_rule": _rule_def(
            "wireless_arubaos", "LibreNMS/OS/Arubaos.php",
            ["mibs/arubaos/WLSX-SWITCH-MIB", "mibs/arubaos/WLSX-WLAN-MIB", "mibs/arubaos/AI-AP-MIB"],
            _os_adapters("LibreNMS/OS/Arubaos.php", "includes/polling/aruba-controller.inc.php"),
        ),
        "mib_sources": _mib_map("arubaos", "WLSX-SWITCH-MIB", "WLSX-WLAN-MIB", "AI-AP-MIB"),
        "detail_symbols": _syms("WLSX-WLAN-MIB", {
            "ap_name": "wlanAPRadioAPName", "radio_type": "wlanAPRadioType", "channel": "wlanAPRadioChannel",
            "tx_power_10x": "wlanAPRadioTransmitPower10x", "tx_power": "wlanAPRadioTransmitPower",
            "utilization": "wlanAPRadioUtilization", "associated_clients": "wlanAPRadioNumAssociatedClients",
            "monitored_clients": "wlanAPRadioNumMonitoredClients", "active_bssids": "wlanAPRadioNumActiveBSSIDs",
            "monitored_bssids": "wlanAPRadioNumMonitoredBSSIDs", "interference": "wlanAPChInterferenceIndex",
        }),
        "scalars": [
            _sc("1.3.6.1.4.1.14823.2.2.1.1.3.1.0", _WC, "ap-count", "count", "Connected APs", group="access-points"),
            _sc("1.3.6.1.4.1.14823.2.2.1.1.3.2.0", _WC, "clients", "count", "Associated clients", group="clients"),
        ],
        "symbols": _syms("AI-AP-MIB", {
            "radio_channel": "aiRadioChannel", "radio_noise_floor": "aiRadioNoiseFloor",
            "radio_tx_power": "aiRadioTransmitPower", "radio_utilization": "aiRadioUtilization64",
        }),
        "tables": [
            _tb("radio_channel", _WR, "frequency", "MHz", "Frequency", value_transform="channel_to_frequency"),
            _tb("radio_noise_floor", _WR, "noise-floor", "dBm", "Noise Floor", allow_negative=True),
            _tb("radio_tx_power", _WR, "power", "dBm", "Tx Power", allow_negative=True),
            _tb("radio_utilization", _WR, "utilization", "percent", "Utilization"),
        ],
    },
    "ciscowlc": {
        "source_rule": _rule_def(
            "wireless_cisco_wlc", "LibreNMS/OS/Ciscowlc.php",
            [
                "mibs/cisco/AIRESPACE-SWITCHING-MIB", "mibs/cisco/AIRESPACE-WIRELESS-MIB",
                "mibs/cisco/CISCO-LWAPP-AP-MIB", "mibs/cisco/CISCO-LWAPP-SYS-MIB", "mibs/cisco/CISCO-LWAPP-WLAN-MIB",
                *_CISCO_CELLULAR_MIBS,
            ],
            _os_adapters("LibreNMS/OS/Ciscowlc.php", "LibreNMS/OS/Iosxe.php", *_CISCO_CELLULAR_ADAPTERS),
        ),
        "mib_sources": { **_mib_map("cisco", "AIRESPACE-WIRELESS-MIB", "CISCO-LWAPP-AP-MIB", "CISCO-LWAPP-WLAN-MIB"),  **_CISCO_CELLULAR_MIB_SOURCES,},
        "symbols": {
            **_syms("AIRESPACE-WIRELESS-MIB", {"ssid_clients": "bsnDot11EssNumberOfMobileStations", "ssid_names": "bsnDot11EssSsid"}),
            "lwapp_ssid_names": ("CISCO-LWAPP-WLAN-MIB", "cLWlanSsid"),
            **_CISCO_CELLULAR_SYMBOLS,
        },
        "detail_symbols": {
            **_syms("AIRESPACE-WIRELESS-MIB", {
                "ap_name": "bsnAPName", "radio_type": "bsnAPIfType", "channel": "bsnAPIfPhyChannelNumber",
                "tx_power": "bsnAPIfPhyTxPowerLevel", "utilization": "bsnAPIfLoadChannelUtilization",
                "associated_clients": "bsnApIfNoOfUsers", "interference": "bsnAPIfInterferencePower",
            }),
            "ap_online_duration": ("CISCO-LWAPP-AP-MIB", "cLLwappUpTime"),
        },
        "scalar_groups": [{
            "component_class": _WC, "sensor_class": "ap-count", "unit": "count",
            "name": "Connected APs", "group": "access-points",
            "oids": ["1.3.6.1.4.1.9.9.513.1.3.35.0", "1.3.6.1.4.1.9.9.618.1.8.4.0"],
        }],
        "scalars": [],
        "tables": [_tb("ssid_clients", _WS, "clients", "count", "SSID clients", label_symbols={"ssid": ["ssid_names", "lwapp_ssid_names"]})],
        "aggregates": [_ag("ssid_clients", "table_sum", _WC, "clients", "count", "Clients: Total", suffix="total-clients", labels={"group": "clients"}, minimum_rows=1)],
    },
    "iosxe": {"alias_of": "ciscowlc"},
    "ewc": {
        "source_rule": _rule_def(
            "wireless_extreme_ewc", "LibreNMS/OS/Ewc.php",
            ["mibs/ewc/HIPATH-WIRELESS-HWC-MIB", "mibs/ewc/HIPATH-WIRELESS-DOT11-EXTNS-MIB", "mibs/ewc/HIPATH-WIRELESS-SMI", "mibs/IEEE802dot11-MIB"],
            _os_adapters("LibreNMS/OS/Ewc.php"),
        ),
        "mib_sources": _mib_map("ewc", "HIPATH-WIRELESS-HWC-MIB", "HIPATH-WIRELESS-DOT11-EXTNS-MIB"),
        "scalars": [
            _sc("1.3.6.1.4.1.4329.15.3.5.2.1.0", _WC, "ap-count", "count", "Connected APs", group="access-points"),
            _sc("1.3.6.1.4.1.4329.15.3.5.1.1.0", _WC, "ap-count-configured", "count", "Configured APs", group="access-points"),
            _sc("1.3.6.1.4.1.4329.15.3.6.1.0", _WC, "clients", "count", "Connected clients", group="clients"),
        ],
        "tables": [_tb("wlan_clients", _WS, "clients", "count", "SSID clients", label_symbols={"ssid": "wlan_names"})],
        "symbols": _syms("HIPATH-WIRELESS-HWC-MIB", {"wlan_clients": "wlanStatsAssociatedClients", "wlan_names": "wlanName"}),
    },
    "ruckuswireless": {
        "source_rule": _rule_def("wireless_ruckus_zd", "LibreNMS/OS/Ruckuswireless.php", ["mibs/ruckus/RUCKUS-ZD-SYSTEM-MIB", "mibs/ruckus/RUCKUS-ZD-WLAN-MIB"], _os_adapters("LibreNMS/OS/Ruckuswireless.php")),
        "mib_sources": _mib_map("ruckus", "RUCKUS-ZD-WLAN-MIB"),
        "symbols": _syms("RUCKUS-ZD-WLAN-MIB", {"ssid_clients": "ruckusZDWLANNumSta", "ssid_names": "ruckusZDWLANSSID"}),
        "scalars": [
            _sc("1.3.6.1.4.1.25053.1.2.1.1.1.15.1.0", _WC, "ap-count", "count", "Connected APs", group="access-points", identity_suffix="1"),
            _sc("1.3.6.1.4.1.25053.1.2.1.1.1.15.15.0", _WC, "ap-count", "count", "Total APs", group="access-points", identity_suffix="2"),
        ],
        "tables": [_tb("ssid_clients", _WS, "clients", "count", "SSID clients", label_symbols={"ssid": "ssid_names"}, conditional_total=_sc("1.3.6.1.4.1.25053.1.2.1.1.1.15.2.0", _WC, "clients", "count", "System Total", minimum_rows=2, group="clients", identity_suffix="1"))],
    },
    "ruckuswireless-hotzone": {
        "source_rule": _rule_def("wireless_ruckus_hotzone", "LibreNMS/OS/RuckuswirelessHotzone.php", ["mibs/ruckus/RUCKUS-ZD-SYSTEM-MIB"], _os_adapters("LibreNMS/OS/RuckuswirelessHotzone.php")),
        "mib_sources": {}, "symbols": {}, "tables": [],
        "scalars": [
            _sc("1.3.6.1.4.1.25053.1.1.12.1.1.1.3.1.2.1", _WC, "clients", "count", "2.4 GHz clients", group="clients", identity_suffix="1"),
            _sc("1.3.6.1.4.1.25053.1.1.12.1.1.1.3.1.2.2", _WC, "clients", "count", "5 GHz clients", group="clients", identity_suffix="2"),
            _sc("1.3.6.1.4.1.25053.1.1.12.1.1.1.3.1.50.1", _WR, "utilization-2g", "percent", "2.4 GHz Utilization"),
            _sc("1.3.6.1.4.1.25053.1.1.12.1.1.1.3.1.50.2", _WR, "utilization-5g", "percent", "5 GHz Utilization"),
            _sc("1.3.6.1.4.1.25053.1.1.12.1.1.1.2.1.8.1", _WR, "noise-floor-2g", "dBm", "2.4 GHz Noise Floor", allow_negative=True),
            _sc("1.3.6.1.4.1.25053.1.1.12.1.1.1.2.1.8.2", _WR, "noise-floor-5g", "dBm", "5 GHz Noise Floor", allow_negative=True),
            _sc("1.3.6.1.4.1.25053.1.1.12.1.1.1.3.1.21.1", _WR, "errors-2g", "count", "2.4 GHz Received Errors"),
            _sc("1.3.6.1.4.1.25053.1.1.12.1.1.1.3.1.21.2", _WR, "errors-5g", "count", "5 GHz Received Errors"),
        ],
    },
    "ruckuswireless-sz": {
        "source_rule": _rule_def("wireless_ruckus_sz", "LibreNMS/OS/RuckuswirelessSz.php", ["mibs/ruckus/RUCKUS-CTRL-MIB", "mibs/ruckus/RUCKUS-SZ-SYSTEM-MIB", "mibs/ruckus/RUCKUS-SZ-WLAN-MIB"], _os_adapters("LibreNMS/OS/RuckuswirelessSz.php")),
        "mib_sources": _mib_map("ruckus", "RUCKUS-CTRL-MIB", "RUCKUS-SZ-WLAN-MIB"),
        "symbols": {
            **_syms("RUCKUS-SZ-WLAN-MIB", {"ssid_clients": "ruckusSZWLANNumSta", "ssid_names": "ruckusSZWLANSSID"}),
            **_syms("RUCKUS-CTRL-MIB", {"node_ap_counts": "ruckusCtrlSystemNodeNumApConnected", "node_names": "ruckusCtrlSystemNodeName"}),
        },
        "scalars": [_sc("1.3.6.1.4.1.25053.1.4.1.1.1.15.1.0", _WC, "ap-count", "count", "Total APs", group="access-points", identity_suffix="1", emit_if_value_gt=1)],
        "tables": [
            _tb("ssid_clients", _WS, "clients", "count", "SSID clients", label_symbols={"ssid": "ssid_names"}, conditional_total=_sc("1.3.6.1.4.1.25053.1.4.1.1.1.15.2.0", _WC, "clients", "count", "System Total", minimum_rows=2, group="clients", identity_suffix="1")),
            _tb("node_ap_counts", _WC, "ap-count", "count", "Connected APs", label_symbols={"node": "node_names"}),
        ],
    },
    "ruckuswireless-unleashed": {
        "source_rule": _rule_def("wireless_ruckus_unleashed", "LibreNMS/OS/RuckuswirelessUnleashed.php", ["mibs/ruckus/RUCKUS-UNLEASHED-SYSTEM-MIB"], _os_adapters("LibreNMS/OS/RuckuswirelessUnleashed.php")),
        "mib_sources": _mib_map("ruckus", "RUCKUS-UNLEASHED-SYSTEM-MIB"),
        "symbols": _syms("RUCKUS-UNLEASHED-SYSTEM-MIB", {"ap_count": "ruckusUnleashedSystemStatsNumAP", "clients": "ruckusUnleashedSystemStatsNumSta"}),
        "tables": [],
        "scalars": [
            _sc("ap_count", _WC, "ap-count", "count", "Connected APs", by_symbol=True, group="access-points", identity_suffix="1"),
            _sc("clients", _WC, "clients", "count", "Associated clients", by_symbol=True, group="clients", identity_suffix="1"),
        ],
    },
    "stellar": {"source_rule": _STELLAR_WIRELESS_RULE, "mib_sources": {}, "symbols": {}, "scalars": [], "tables": []},
    "routeros": {
        "source_rule": _rule_def("wireless_mikrotik", "LibreNMS/OS/Routeros.php", ["mibs/mikrotik/MIKROTIK-MIB"], _os_adapters("LibreNMS/OS/Routeros.php")),
        "mib_sources": _mib_map("mikrotik", "MIKROTIK-MIB"),
        "symbols": _syms("MIKROTIK-MIB", {
            "ap_clients": "mtxrWlApClientCount", "ap_ssid": "mtxrWlApSsid", "ap_frequency": "mtxrWlApFreq",
            "ap_ccq": "mtxrWlApOverallTxCCQ", "ap_noise": "mtxrWlApNoiseFloor", "ap_tx_rate": "mtxrWlApTxRate", "ap_rx_rate": "mtxrWlApRxRate",
            "stat_ssid": "mtxrWlStatSsid", "stat_frequency": "mtxrWlStatFreq", "stat_tx_ccq": "mtxrWlStatTxCCQ",
            "stat_rx_ccq": "mtxrWlStatRxCCQ", "stat_tx_rate": "mtxrWlStatTxRate", "stat_rx_rate": "mtxrWlStatRxRate",
            "g60_ssid": "mtxrWl60GSsid", "g60_frequency": "mtxrWl60GFreq", "g60_rssi": "mtxrWl60GRssi",
            "g60_quality": "mtxrWl60GSignal", "g60_rate": "mtxrWl60GPhyRate", "g60_distance": "mtxrWl60GStaDistance", "g60_remote": "mtxrWl60GStaRemote",
            "lte_rsrq": "mtxrLTEModemSignalRSRQ", "lte_rsrp": "mtxrLTEModemSignalRSRP", "lte_sinr": "mtxrLTEModemSignalSINR",
            "interface_names": "mtxrInterfaceStatsName",
        }),
        "scalars": [],
        "tables": [
            _tb("ap_clients", _WR, "clients", "count", "Wireless Interface Clients", label_symbols={"ssid": "ap_ssid", "frequency": "ap_frequency"}),
            _tb("ap_frequency", _WR, "frequency-ap", "MHz", "Frequency", label_symbols={"ssid": "ap_ssid"}, skip_value_strings=["0"]),
            _tb("stat_frequency", _WR, "frequency-station", "MHz", "Frequency", label_symbols={"ssid": "stat_ssid"}, skip_value_strings=["0"]),
            _tb("g60_frequency", _WR, "frequency-60g", "MHz", "60 GHz Frequency", label_symbols={"ssid": "g60_ssid"}),
            _tb("ap_ccq", _WR, "ccq-ap", "percent", "Tx CCQ", label_symbols={"ssid": "ap_ssid", "frequency": "ap_frequency"}, skip_zero_if_positive_symbol="ap_clients"),
            _tb("stat_tx_ccq", _WR, "ccq-tx", "percent", "Tx CCQ", label_symbols={"ssid": "stat_ssid", "frequency": "stat_frequency"}, skip_row_if_all_empty_or_zero_symbols=["stat_tx_ccq", "stat_rx_ccq"]),
            _tb("stat_rx_ccq", _WR, "ccq-rx", "percent", "Rx CCQ", label_symbols={"ssid": "stat_ssid", "frequency": "stat_frequency"}, skip_row_if_all_empty_or_zero_symbols=["stat_tx_ccq", "stat_rx_ccq"]),
            _tb("ap_noise", _WR, "noise-floor", "dBm", "Noise Floor", label_symbols={"ssid": "ap_ssid", "frequency": "ap_frequency"}, allow_negative=True),
            _tb("ap_tx_rate", _WR, "rate-ap-tx", "rate", "Tx Rate", label_symbols={"ssid": "ap_ssid", "frequency": "ap_frequency"}, skip_row_if_all_zero_symbols=["ap_tx_rate", "ap_rx_rate"]),
            _tb("ap_rx_rate", _WR, "rate-ap-rx", "rate", "Rx Rate", label_symbols={"ssid": "ap_ssid", "frequency": "ap_frequency"}, skip_row_if_all_zero_symbols=["ap_tx_rate", "ap_rx_rate"]),
            _tb("stat_tx_rate", _WR, "rate-station-tx", "rate", "Tx Rate", label_symbols={"ssid": "stat_ssid", "frequency": "stat_frequency"}, skip_row_if_all_zero_symbols=["stat_tx_rate", "stat_rx_rate"]),
            _tb("stat_rx_rate", _WR, "rate-station-rx", "rate", "Rx Rate", label_symbols={"ssid": "stat_ssid", "frequency": "stat_frequency"}, skip_row_if_all_zero_symbols=["stat_tx_rate", "stat_rx_rate"]),
            _tb("g60_rate", _WR, "rate-60g", "bps", "60 GHz Phy Rate", value_multiplier=1000000, label_symbols={"ssid": "g60_ssid"}),
            _tb("g60_rssi", _WR, "rssi", "dBm", "60 GHz RSSI", allow_negative=True, label_symbols={"ssid": "g60_ssid"}),
            _tb("g60_quality", _WR, "quality", "percent", "60 GHz Signal Quality", label_symbols={"ssid": "g60_ssid"}),
            _tb("g60_distance", _WR, "distance", "km", "60 GHz Station Distance", value_multiplier=0.00001, label_symbols={"remote": "g60_remote"}),
            _tb("lte_rsrq", _WR, "rsrq", "dB", "LTE RSRQ", allow_negative=True, label_symbols={"interface": "interface_names"}),
            _tb("lte_rsrp", _WR, "rsrp", "dBm", "LTE RSRP", allow_negative=True, label_symbols={"interface": "interface_names"}),
            _tb("lte_sinr", _WR, "sinr", "dB", "LTE SINR", allow_negative=True, label_symbols={"interface": "interface_names"}),
        ],
    },
    "airos": {
        "source_rule": _rule_def("wireless_ubiquiti_airos", "LibreNMS/OS/Airos.php", ["mibs/ubnt/UBNT-AirMAX-MIB"], _os_adapters("LibreNMS/OS/Airos.php")),
        "mib_sources": _mib_map("ubnt", "UBNT-AirMAX-MIB"),
        "symbols": {"rssi_chain": ("UBNT-AirMAX-MIB", "ubntRadioRssi")},
        "scalars": [
            _sc("1.3.6.1.4.1.41112.1.4.1.1.4.1", _WR, "frequency", "MHz", "Radio Frequency"),
            _sc("1.3.6.1.4.1.41112.1.4.6.1.4.1", _WR, "capacity", "percent", "airMAX Capacity"),
            _sc("1.3.6.1.4.1.41112.1.4.5.1.7.1", _WR, "ccq", "percent", "CCQ"),
            _sc("1.3.6.1.4.1.41112.1.4.5.1.15.1", _WR, "clients", "count", "Associated clients", group="clients"),
            _sc("1.3.6.1.4.1.41112.1.4.1.1.7.1", _WR, "distance", "km", "Distance", value_multiplier=0.001),
            _sc("1.3.6.1.4.1.41112.1.4.5.1.8.1", _WR, "noise-floor", "dBm", "Noise Floor", allow_negative=True),
            _sc("1.3.6.1.4.1.41112.1.4.1.1.6.1", _WR, "tx-power", "dBm", "Tx Power", allow_negative=True),
            _sc("1.3.6.1.4.1.41112.1.4.5.1.5.1", _WR, "rx-power", "dBm", "Signal Level", allow_negative=True),
            _sc("1.3.6.1.4.1.41112.1.4.6.1.3.1", _WR, "quality", "percent", "airMAX Quality"),
            _sc("1.3.6.1.4.1.41112.1.4.5.1.9.1", _WR, "tx-rate", "rate", "Tx Rate"),
            _sc("1.3.6.1.4.1.41112.1.4.5.1.10.1", _WR, "rx-rate", "rate", "Rx Rate"),
            _sc("1.3.6.1.4.1.41112.1.4.5.1.6.1", _WR, "rssi", "dBm", "Overall RSSI", allow_negative=True),
            _sc("1.3.6.1.4.1.41112.1.4.6.1.7.1", _WR, "utilization", "percent", "Airtime", value_multiplier=0.1),
        ],
        "tables": [_tb("rssi_chain", _WR, "rssi-chain", "dBm", "RSSI Chain", allow_negative=True)],
    },
    "unifi": {
        "source_rule": _rule_def("wireless_ubiquiti_unifi", "LibreNMS/OS/Unifi.php", ["mibs/ubnt/UBNT-UniFi-MIB"], _os_adapters("LibreNMS/OS/Unifi.php")),
        "mib_sources": _mib_map("ubnt", "UBNT-UniFi-MIB"),
        "symbols": _syms("UBNT-UniFi-MIB", {
            "vif_clients": "unifiVapNumStations", "vif_ccq": "unifiVapCcq", "vif_channel": "unifiVapChannel",
            "vif_ssid": "unifiVapEssId", "vif_radio": "unifiVapRadio", "vif_tx_power": "unifiVapTxPower",
            "radio_names": "unifiRadioRadio", "radio_total_util": "unifiRadioCuTotal", "radio_rx_util": "unifiRadioCuSelfRx",
            "radio_tx_util": "unifiRadioCuSelfTx", "radio_other_util": "unifiRadioOtherBss",
        }),
        "scalars": [],
        "tables": [
            _tb("vif_ccq", _WS, "ccq", "percent", "CCQ", value_multiplier=0.1, value_max=100, label_symbols={"ssid": "vif_ssid", "radio": "vif_radio"}, skip_empty_label="ssid"),
            _tb("vif_channel", _WR, "frequency", "MHz", "Frequency", value_transform="channel_to_frequency", label_symbols={"radio": "vif_radio"}, unique_by_labels=["radio"]),
            _tb("vif_tx_power", _WR, "power", "dBm", "Tx Power", allow_negative=True, label_symbols={"radio": "vif_radio"}, unique_by_labels=["radio"]),
            _tb("radio_total_util", _WR, "utilization-total", "percent", "Total Utilization", label_symbols={"radio": "radio_names"}),
            _tb("radio_rx_util", _WR, "utilization-rx", "percent", "Self Rx Utilization", label_symbols={"radio": "radio_names"}),
            _tb("radio_tx_util", _WR, "utilization-tx", "percent", "Self Tx Utilization", label_symbols={"radio": "radio_names"}),
            _tb("radio_other_util", _WR, "utilization-other", "percent", "Other BSS Utilization", label_symbols={"radio": "radio_names"}),
        ],
        "aggregates": [
            _ag("vif_clients", "table_group_sum", _WR, "clients", "count", "Clients", aggregate_group_label="radio", group_label_symbols={"radio": "vif_radio"}),
            _ag("vif_clients", "table_group_sum", _WS, "clients", "count", "SSID Clients", aggregate_group_label="ssid", group_label_symbols={"ssid": "vif_ssid"}, skip_empty_group=True),
        ],
    },
    "ciscosat": {
        "source_rule": _rule_def("wireless_cisco_satellite", "LibreNMS/OS/Ciscosat.php", ["mibs/cisco/CISCO-DMN-DSG-TUNING-MIB"], _os_adapters("LibreNMS/OS/Ciscosat.php")),
        "mib_sources": _mib_map("cisco", "CISCO-DMN-DSG-TUNING-MIB"),
        "symbols": _syms("CISCO-DMN-DSG-TUNING-MIB", {"uncorrected_errors": "satSignalUncorErrCnt", "rssi": "satSignalLevel", "snr_margin": "satSignalCnMargin", "snr_ratio": "satSignalCndisp"}),
        "scalars": [],
        "tables": [
            _tb("uncorrected_errors", _WR, "errors", "count", "Uncorrected Errors"),
            _tb("rssi", _WR, "rssi", "dBm", "Receive Signal Level", allow_negative=True),
            _tb("snr_margin", _WR, "snr-margin", "dB", "C/N Link Margin", allow_negative=True),
            _tb("snr_ratio", _WR, "snr-ratio", "dB", "C/N Ratio", allow_negative=True),
        ],
    },
    "airos-af": {
        "source_rule": _rule_def("wireless_ubiquiti_airfiber", "LibreNMS/OS/AirosAf.php", ["mibs/ubnt/UBNT-AirFIBER-MIB"], _os_adapters("LibreNMS/OS/AirosAf.php")),
        "mib_sources": {}, "symbols": {}, "tables": [],
        "scalars": [
            _sc("1.3.6.1.4.1.41112.1.3.1.1.5.1", _WR, "tx-frequency", "GHz", "Tx Frequency"),
            _sc("1.3.6.1.4.1.41112.1.3.1.1.6.1", _WR, "rx-frequency", "GHz", "Rx Frequency"),
            _sc("1.3.6.1.4.1.41112.1.3.2.1.4.1", _WR, "distance", "km", "Distance", value_multiplier=0.001),
            _sc("1.3.6.1.4.1.41112.1.3.1.1.9.1", _WR, "tx-power", "dBm", "Tx Power", allow_negative=True),
            _sc("1.3.6.1.4.1.41112.1.3.2.1.11.1", _WR, "rx-power-chain-0", "dBm", "Rx Chain 0 Power", allow_negative=True),
            _sc("1.3.6.1.4.1.41112.1.3.2.1.14.1", _WR, "rx-power-chain-1", "dBm", "Rx Chain 1 Power", allow_negative=True),
            _sc("1.3.6.1.4.1.41112.1.3.2.1.6.1", _WR, "tx-rate", "Mbps", "Tx Capacity"),
            _sc("1.3.6.1.4.1.41112.1.3.2.1.5.1", _WR, "rx-rate", "Mbps", "Rx Capacity"),
        ],
    },
    "airos-af-ltu": {
        "source_rule": _rule_def("wireless_ubiquiti_airfiber_ltu", "LibreNMS/OS/AirosAfLtu.php", ["mibs/ubnt/UBNT-AFLTU-MIB"], _os_adapters("LibreNMS/OS/AirosAfLtu.php")),
        "mib_sources": _mib_map("ubnt", "UBNT-AFLTU-MIB"),
        "symbols": _syms("UBNT-AFLTU-MIB", {
            "remote_distance": "afLTUStaRemoteDistance", "rx_power_0": "afLTUStaRxPower0", "rx_power_1": "afLTUStaRxPower1",
            "ideal_rx_power_0": "afLTUStaIdealRxPower0", "ideal_rx_power_1": "afLTUStaIdealRxPower1",
            "rx_quality_0": "afLTUStaRxPowerLevel0", "rx_quality_1": "afLTUStaRxPowerLevel1",
            "tx_capacity": "afLTUStaTxCapacity", "rx_capacity": "afLTUStaRxCapacity",
        }),
        "scalars": [
            _sc("1.3.6.1.4.1.41112.1.10.1.2.2.0", _WR, "frequency", "Hz", "Radio Frequency"),
            _sc("1.3.6.1.4.1.41112.1.10.1.2.6.0", _WR, "tx-eirp", "dBm", "TX EIRP", allow_negative=True),
        ],
        "tables": [
            _tb("remote_distance", _WR, "distance", "km", "Distance", value_multiplier=0.001, first_row_only=True),
            _tb("rx_power_0", _WR, "rx-power-chain-0", "dBm", "RX Power Chain 0", allow_negative=True, first_row_only=True),
            _tb("rx_power_1", _WR, "rx-power-chain-1", "dBm", "RX Power Chain 1", allow_negative=True, first_row_only=True),
            _tb("ideal_rx_power_0", _WR, "ideal-rx-power-chain-0", "dBm", "RX Ideal Power Chain 0", allow_negative=True, first_row_only=True),
            _tb("ideal_rx_power_1", _WR, "ideal-rx-power-chain-1", "dBm", "RX Ideal Power Chain 1", allow_negative=True, first_row_only=True),
            _tb("rx_quality_0", _WR, "quality-chain-0", "percent", "Signal Level Chain 0", first_row_only=True),
            _tb("rx_quality_1", _WR, "quality-chain-1", "percent", "Signal Level Chain 1", first_row_only=True),
            _tb("tx_capacity", _WR, "tx-rate", "bps", "TX Rate", value_multiplier=1000, first_row_only=True),
            _tb("rx_capacity", _WR, "rx-rate", "bps", "RX Rate", value_multiplier=1000, first_row_only=True),
        ],
    },
    "airos-af60": {
        "source_rule": _rule_def("wireless_ubiquiti_airfiber_60", "LibreNMS/OS/AirosAf60.php", ["mibs/ubnt/UI-AF60-MIB"], _os_adapters("LibreNMS/OS/AirosAf60.php")),
        "mib_sources": _mib_map("ubnt", "UI-AF60-MIB"),
        "symbols": _syms("UI-AF60-MIB", {
            "distance": "af60StaRemoteDistance", "tx_capacity": "af60StaTxCapacity", "rx_capacity": "af60StaRxCapacity",
            "local_rssi": "af60StaRSSI", "remote_rssi": "af60StaRemoteRSSI", "local_snr": "af60StaSNR", "remote_snr": "af60StaRemoteSNR",
        }),
        "scalars": [_sc("1.3.6.1.4.1.41112.1.11.1.1.2.1", _WR, "frequency", "GHz", "Radio Frequency")],
        "tables": [
            _tb("distance", _WR, "distance", "km", "Distance", value_multiplier=0.001),
            _tb("tx_capacity", _WR, "tx-rate", "bps", "Tx Capacity", value_multiplier=1000),
            _tb("rx_capacity", _WR, "rx-rate", "bps", "Rx Capacity", value_multiplier=1000),
            _tb("local_rssi", _WR, "rssi-local", "dBm", "Local RSSI", allow_negative=True),
            _tb("remote_rssi", _WR, "rssi-remote", "dBm", "Remote RSSI", allow_negative=True),
            _tb("local_snr", _WR, "snr-local", "dB", "Local SNR", allow_negative=True),
            _tb("remote_snr", _WR, "snr-remote", "dB", "Remote SNR", allow_negative=True),
        ],
    },
    "timos": {
        "source_rule": _rule_def("wireless_nokia_timos", "LibreNMS/OS/Timos.php", ["mibs/nokia/TIMETRA-CELLULAR-MIB", "mibs/nokia/ALU-MICROWAVE-MIB", "mibs/IF-MIB"], _os_adapters("LibreNMS/OS/Timos.php")),
        "mib_sources": {**_mib_map("nokia", "TIMETRA-CELLULAR-MIB", "ALU-MICROWAVE-MIB"), "IF-MIB": "mibs/IF-MIB"},
        "symbols": {
            "interface_names": ("IF-MIB", "ifName"),
            **_syms("ALU-MICROWAVE-MIB", {"radio_names": "aluMwRadioName", "rx_power": "aluMwRadioLocalRxMainPower", "tx_power": "aluMwRadioLocalTxPower"}),
            **_syms("TIMETRA-CELLULAR-MIB", {"snr": "tmnxCellPortSinr", "rsrq": "tmnxCellPortRsrq", "rssi": "tmnxCellPortRssi", "rsrp": "tmnxCellPortRsrp", "channel": "tmnxCellPortChannelNumber"}),
        },
        "scalars": [],
        "tables": [
            _tb("rx_power", _WR, "power-rx", "dBm", "Rx Power", value_multiplier=0.1, allow_negative=True, label_symbols={"radio": "radio_names"}),
            _tb("tx_power", _WR, "power-tx", "dBm", "Tx Power", value_multiplier=0.1, allow_negative=True, label_symbols={"radio": "radio_names"}),
            _tb("snr", _WR, "snr", "dB", "SNR", value_multiplier=0.1, allow_negative=True, label_symbols={"interface": "interface_names"}),
            _tb("rsrq", _WR, "rsrq", "dB", "RSRQ", allow_negative=True, label_symbols={"interface": "interface_names"}),
            _tb("rssi", _WR, "rssi", "dBm", "RSSI", allow_negative=True, label_symbols={"interface": "interface_names"}),
            _tb("rsrp", _WR, "rsrp", "dBm", "RSRP", allow_negative=True, label_symbols={"interface": "interface_names"}),
            _tb("channel", _WR, "channel", "channel", "Channel", label_symbols={"interface": "interface_names"}),
        ],
    },
}
_WIRELESS_RULELESS_UPSTREAM: dict[str, tuple[str, str]] = {
    "wavence": (
        _WR,
        "Pinned LibreNMS Wavence profile uses YAML radio-power discovery, not the Wireless module's AP/client inventory rules; the hardware YAML poller owns that source.",
    ),
}
WIRELESS_RULE_OS_KEYS = frozenset({"comware", "vrp", "ios", *_PROFILE_WIRELESS_RULES.keys(), *_WIRELESS_RULELESS_UPSTREAM.keys()})
_H3C_STATUS = {
    k: v
    for num, name, gen in (("1", "join", 1), ("2", "joinConfirm", 1), ("3", "download", 1), ("4", "config", 1), ("5", "run", 0))
    for k, v in ((num, (name, gen)), (name.casefold(), (name, gen)), (f"{name.casefold()}({num})", (name, gen)))
}
_H3C_CONNECTION_TYPE = {
    "1": ("master", 0), "master": ("master", 0), "master(1)": ("master", 0),
    "2": ("slave", 0), "slave": ("slave", 0), "slave(2)": ("slave", 0),
    "3": ("disconnected", 2), "notavailable": ("disconnected", 2), "notavailable(3)": ("disconnected", 2),
}

def _row_map(result: Any) -> dict[str, str]:
    return {str(idx).strip().strip("."): str(val) for idx, val in (getattr(result, "rows", []) or [])}

def _walk_complete(reads: Mapping[str, Any], oid: str | None) -> bool:
    r = reads.get(oid or "")
    return bool(r and r.complete and not r.reason)

def _status_for(count: int, complete: bool) -> str:
    return "success" if count and complete else "partial" if count else "not_found" if complete else "failed"

def _decode_octet_string_index(suffix: Any) -> str | None:
    text = str(suffix or "").strip().strip(".")
    if not text:
        return None
    try:
        parts = [int(item) for item in text.split(".")]
    except ValueError:
        return None
    length = parts[0]
    if length < 0 or len(parts) != length + 1 or any(b < 0 or b > 255 for b in parts[1:]):
        return None
    try:
        decoded = bytes(parts[1:]).decode("utf-8").strip("\x00")
    except UnicodeDecodeError:
        return None
    return decoded or None

def _indexed_octet_rows(rows: Mapping[str, str]) -> tuple[dict[str, str], int]:
    result: dict[str, str] = {}
    invalid = 0
    for suffix, value in rows.items():
        index = _decode_octet_string_index(suffix)
        if index is None:
            invalid += 1
        else:
            result[index] = value
    return result, invalid

def _format_mac_address(value: Any, octets: Any = None) -> str:
    if isinstance(octets, (bytes, bytearray)) and len(octets) == 6:
        return ":".join(f"{p:02x}" for p in octets)
    text = str(value or "").strip()
    compact = re.sub(r"[.:-]", "", text)
    if len(compact) == 12 and all(c in "0123456789abcdefABCDEF" for c in compact):
        return ":".join(compact[i:i + 2].lower() for i in range(0, 12, 2))
    return "" if "\ufffd" in text else text[:64]

def _oid_index_parts(suffix: Any) -> list[int] | None:
    text = str(suffix or "").strip().strip(".")
    if not text:
        return None
    try:
        parts = [int(item) for item in text.split(".")]
    except ValueError:
        return None
    return parts if all(item >= 0 for item in parts) else None

def _decode_mac_index(suffix: Any, *, trailing_parts: int = 0) -> tuple[str, tuple[int, ...]] | None:
    parts = _oid_index_parts(suffix)
    if parts is None:
        return None
    if len(parts) == 6 + trailing_parts:
        mac_parts, tail = parts[:6], parts[6:]
    elif len(parts) == 7 + trailing_parts and parts[0] == 6:
        mac_parts, tail = parts[1:7], parts[7:]
    else:
        return None
    if any(item > 255 for item in mac_parts):
        return None
    return ":".join(f"{item:02x}" for item in mac_parts), tuple(tail)

def _number(value: Any) -> float | None:
    try:
        n = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return n if n == n and abs(n) != float("inf") else None

def _numeric_enum(value: Any) -> float | None:
    n = _number(value)
    if n is not None:
        return n
    m = re.search(r"\((-?\d+(?:\.\d+)?)\)\s*$", str(value or "").strip())
    return _number(m.group(1)) if m else None

def _channel_to_frequency(value: Any) -> float | None:
    ch = _numeric_enum(value)
    if ch is None or ch <= 0 or not ch.is_integer():
        return None
    c = int(ch) & 0xFF
    if c == 14:
        return 2484.0
    if 1 <= c <= 13:
        return float(2407 + 5 * c)
    if 32 <= c <= 196:
        return float(5000 + 5 * c)
    return None

def _profile_detail_sensor(
    *,
    source_rule: Mapping[str, Any],
    os_key: str,
    source_id: str,
    component_class: str,
    sensor_class: str,
    oid: str,
    suffix: str,
    raw_value: Any,
    value: float,
    unit: str,
    name: str,
    labels: Mapping[str, Any],
    states: Mapping[str, Any] | None = None,
    poll_factor: float = 1.0,
    poll_offset: float = 0.0,
    poll_index: str | None = None,
    poll_plan: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    planned = dict(poll_plan or {"kind": "direct", "oid": oid, "index": poll_index or suffix, "factor": poll_factor, "offset": poll_offset})
    return _sensor(
        source_id=source_id, component_class=component_class,
        measurement_type="component_state" if states is not None else "wireless_sensor_value",
        oid=oid, suffix=suffix, raw_value=raw_value, value=value, unit=unit, name=name, labels=labels,
        metadata={
            **dict(source_rule), "source_commit": PINNED_LIBRENMS_COMMIT, "collection_engine": "python",
            "rule_implementation": "Python equivalent of pinned LibreNMS AP/radio polling",
            "identity_os_key": os_key, "wireless_sensor_class": sensor_class,
        },
        states=states, poll_plan=planned,
    )

def _category_result( component_class: str, *, status: str, complete: bool, reason_code: str, reason: str,) -> dict[str, Any]:
    return {
        "source_type": "librenms_mib_rule",
        "component_class": component_class,
        "status": status,
        "coverage_complete": bool(complete and status in {"success", "not_found"}),
        "reason_code": reason_code,
        "reason": reason,
    }

def _combine_wireless_results( *results: Mapping[str, Any],  ignore_unsupported_reason_codes: frozenset[str] = frozenset(),) -> dict[str, Any]:
    sensors = [s for r in results for s in (r.get("sensors") or []) if isinstance(s, Mapping)]
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for r in results:
        for item in r.get("category_results") or []:
            cls = str(item.get("component_class") or "") if isinstance(item, Mapping) else ""
            if cls:
                grouped.setdefault(cls, []).append(item)
    category_results: list[dict[str, Any]] = []
    for cls, entries in grouped.items():
        is_ignored = lambda it: str(it.get("status") or "") == "unsupported" and str(it.get("reason_code") or "") in ignore_unsupported_reason_codes
        applicable = [it for it in entries if not is_ignored(it)]
        class_sensors = [s for s in sensors if str(s.get("component_class") or "") == cls]
        if not applicable:
            status, complete = "unsupported", False
        else:
            complete = all(bool(it.get("coverage_complete")) for it in applicable)
            ignored = any(is_ignored(it) for it in entries)
            status = ("success" if class_sensors else "unsupported" if ignored else "not_found") if complete else ("partial" if class_sensors else "failed")
            if ignored and not class_sensors and complete:
                complete = False
        reasons = list(dict.fromkeys(str(it.get("reason") or "").strip() for it in entries if str(it.get("reason") or "").strip()))
        category_results.append(_category_result(cls, status=status, complete=complete, reason_code="combined_wireless_source_coverage", reason=" ".join(reasons)))
    return {"sensors": sensors, "category_results": category_results}

def _sensor(
    *,
    source_id: str,
    component_class: str,
    measurement_type: str,
    oid: str,
    suffix: str,
    raw_value: Any,
    value: float,
    unit: str,
    name: str,
    labels: Mapping[str, Any],
    metadata: Mapping[str, Any],
    states: Mapping[str, Any] | None = None,
    poll_plan: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    from services.snmp_hardware_probe_service import _sensor as make_hardware_sensor
    sensor = make_hardware_sensor(
        source_type="librenms_mib_rule", source_id=source_id, component_class=component_class,
        measurement_type=measurement_type, oid=oid, suffix=suffix, raw_value=raw_value,
        value=value, unit=unit, sensor_name=name, entity_name=str(labels.get("ap_name") or ""),
        group_name="wireless", quality="good", states=states, metadata=metadata,
        poll_plan=dict(poll_plan or {"kind": "direct", "oid": oid, "index": suffix}),
    )
    if sensor:
        sensor["index_labels"].update(dict(labels))
        parts = [str(metadata.get("wireless_sensor_class") or "").strip()]
        for lbl in ("radio_band", "group"):
            v = str(labels.get(lbl) or "").strip()
            if v:
                parts.append(f"{lbl}:{v}")
        variant = ":".join(p for p in parts if p)
        if variant:
            sensor["series_variant"] = variant
    return sensor

def _resolve_pinned_symbols( requests: Mapping[str, tuple[str, str]],  mib_sources: Mapping[str, str],) -> tuple[dict[str, str], list[str]]:
    from services import snmp_hardware_probe_service as probe
    symbols: dict[str, str] = {}
    missing: list[str] = []
    try:
        conn = get_db_connection()
    except Exception:
        conn = None
    try:
        cache: dict[tuple[str, str], str] = {}
        if conn is not None and requests and hasattr(probe, "_prefetch_pinned_librenms_mib_symbols"):
            probe._prefetch_pinned_librenms_mib_symbols( conn, [(mib_sources[m], s) for m, s in requests.values()], cache=cache,)
        for key, (module, symbol) in requests.items():
            mib_path = mib_sources[module]
            oid = probe._resolve_pinned_librenms_mib_symbol(conn, mib_path, symbol, cache=cache)
            if oid:
                symbols[key] = oid
            else:
                missing.append(f"{mib_path}::{symbol}")
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return symbols, missing

async def _probe_h3c_wireless(
    ip: str, community: str | Mapping[str, Any], port: int, *,
    version: str, walk_func: Callable[..., Awaitable[list[tuple[str, str]]]] | None,
) -> dict[str, Any]:
    from services import snmp_hardware_probe_service as probe
    from services.snmp_service import parse_snmp_uptime_seconds
    mib_sources = _mib_map("comware", "HH3C-DOT11-ACMT-MIB", "HH3C-DOT11-APMT-MIB", "HH3C-DOT11-STATION-MIB")
    requests = {
        **_syms("HH3C-DOT11-ACMT-MIB", {"ap_count": "hh3cDot11TotalAPconnected", "client_count": "hh3cDot11StationCurAssocSum"}),
        **_syms("HH3C-DOT11-APMT-MIB", {
            "ap_status": "hh3cDot11APOperationStatus", "ap_connection_type": "hh3cDot11APConnectionType",
            "ap_name": "hh3cDot11CurrAPName", "ap_model": "hh3cDot11CurrAPModelName",
            "ap_ip": "hh3cDot11APIPAddress", "ap_mac": "hh3cDot11APMacAddress",
            "ap_clients": "hh3cDot11CurrAPStationAssocCount", "ap_online_duration": "hh3cDot11APSysUpTime2",
            "ap_cpu": "hh3cDot11APCpuUsage", "radio_admin_status": "hh3cDot11AdminStatus",
            "radio_oper_status": "hh3cDot11OperStatus", "radio_channel": "hh3cDot11Channel",
            "radio_tx_power": "hh3cDot11TxPowerLevel", "radio_ifindex": "hh3cDot11APRadioIfIndex",
            "radio_resource_usage": "hh3cDot11ResourceUseRatio", "radio_signal_strength": "hh3cDot11AvgRxSignalStrength",
            "radio_utilization": "hh3cDot11AirPrimChnlBusy", "radio_tx_busy": "hh3cDot11AirPrimChnlTxBusy",
            "radio_rx_busy": "hh3cDot11AirPrimChnlRxBusy", "radio_ext_busy": "hh3cDot11AirExtChnlBusy",
        }),
    }
    symbols, missing = _resolve_pinned_symbols(requests, mib_sources)
    if not symbols:
        return {"sensors": [], "category_results": [_category_result("wireless_access_point", status="failed", complete=False, reason_code="pinned_mib_symbols_unavailable", reason="The exact pinned H3C wireless MIB symbols are not indexed in the active LibreNMS MIB database.")]}
    reads = await probe._walk_many(ip, community, set(symbols.values()), port, version, walk_func=walk_func)
    rows = {k: _row_map(reads.get(oid)) for k, oid in symbols.items()}
    complete = {k: _walk_complete(reads, oid) for k, oid in symbols.items()}
    sensors: list[dict[str, Any]] = []
    lineage = {**_H3C_RULE, "source_commit": PINNED_LIBRENMS_COMMIT, "collection_engine": "python", "rule_implementation": "Nexora Python MIB adapter", "identity_os_key": "comware"}
    for key, scls, label in (("ap_count", "ap-count", "Connected APs"), ("client_count", "clients", "Associated clients")):
        oid = symbols.get(key)
        for suffix, raw in sorted(rows.get(key, {}).items()):
            val = _number(raw)
            if not oid or val is None or suffix not in {"0", ""} or val < 0:
                continue
            s = _sensor(source_id=f"h3c:wireless:{scls}:controller", component_class=_WC, measurement_type="wireless_sensor_value", oid=oid, suffix=suffix or "0", raw_value=raw, value=val, unit="count", name=label, labels={}, metadata={**lineage, "wireless_sensor_class": scls})
            if s:
                sensors.append(s)
    def indexed_ap(key: str) -> tuple[dict[str, str], dict[str, str], int]:
        vals, sfxs, bad = {}, {}, 0
        for sfx, raw in rows.get(key, {}).items():
            ser = _decode_octet_string_index(sfx)
            if ser is None or not ser.strip():
                bad += 1
                continue
            ser = ser.strip()
            vals[ser], sfxs[ser] = raw, sfx
        return vals, sfxs, bad
    ap_op, op_sfx, bad_ap = indexed_ap("ap_status")
    ap_conn, conn_sfx, bad_conn = indexed_ap("ap_connection_type")
    ap_clients, cli_sfx, bad_cli = indexed_ap("ap_clients")
    ap_cpus, cpu_sfx, bad_cpu = indexed_ap("ap_cpu")
    ap_names, bad_name = _indexed_octet_rows(rows.get("ap_name", {}))
    ap_models, bad_mod = _indexed_octet_rows(rows.get("ap_model", {}))
    ap_ips, bad_ip = _indexed_octet_rows(rows.get("ap_ip", {}))
    ap_macs, bad_mac = _indexed_octet_rows(rows.get("ap_mac", {}))
    for sfx, octets in (getattr(reads.get(symbols.get("ap_mac", "")), "octet_values", {}) or {}).items():
        aid = _decode_octet_string_index(sfx)
        if aid is not None:
            ap_macs[aid] = _format_mac_address(ap_macs.get(aid), octets)
    ap_macs = {aid: _format_mac_address(mac) for aid, mac in ap_macs.items()}
    bad_ap += bad_conn + bad_name + bad_mod + bad_ip + bad_mac + bad_cli + bad_cpu
    base_states = {
        **{r: {"generic": g, "descr": "online" if d == "run" else d} for r, (d, g) in _H3C_STATUS.items()},
        **{r: {"generic": g, "descr": d} for r, (d, g) in _H3C_CONNECTION_TYPE.items()},
    }
    ap_sfx = {**op_sfx, **conn_sfx}
    unknown_ap_states = 0
    for ap_id in sorted(set(ap_op) | set(ap_conn)):
        raw_op, raw_conn = ap_op.get(ap_id), ap_conn.get(ap_id)
        op_st = _H3C_STATUS.get(str(raw_op or "").strip().casefold())
        conn_st = _H3C_CONNECTION_TYPE.get(str(raw_conn or "").strip().casefold())
        if op_st and op_st[0] != "run":
            state_desc, state_val, raw_state = op_st[0], op_st[1], str(raw_op)
        elif conn_st and conn_st[0] == "disconnected":
            state_desc, state_val, raw_state = "disconnected", 2, str(raw_conn)
        elif op_st:
            if op_st[0] == "run":
                if conn_st and conn_st[0] in {"master", "slave"}:
                    state_desc, state_val, raw_state = "online", op_st[1], str(raw_op)
                else:
                    state_desc, state_val, raw_state = "unknown", 3, str(raw_conn or raw_op)
                    unknown_ap_states += 1
            else:
                state_desc, state_val, raw_state = op_st[0], op_st[1], str(raw_op)
        else:
            state_desc, state_val, raw_state = "unknown", 3, str(raw_conn or raw_op or "unknown")
            unknown_ap_states += 1
        ap_name = str(ap_names.get(ap_id) or f"AP {ap_id}")[:120]
        labels = {"ap_id": ap_id, "ap_serial": ap_id, "ap_name": ap_name, "ap_model": str(ap_models.get(ap_id) or "")[:120], "ap_ip": str(ap_ips.get(ap_id) or "")[:64], "ap_mac": str(ap_macs.get(ap_id) or "")[:64]}
        states = {**base_states, raw_state: {"generic": state_val, "descr": state_desc}}
        s = _sensor(
            source_id=f"h3c:wireless:ap-state:{ap_id}", component_class="wireless_access_point", measurement_type="component_state",
            oid=symbols.get("ap_connection_type") or symbols.get("ap_status", ""), suffix=ap_sfx[ap_id],
            raw_value=raw_state, value=float(state_val), unit="state", name=ap_name, labels=labels,
            metadata={**lineage, "wireless_sensor_class": "ap-state", "ap_state_source": "hh3cDot11APConnectionType+hh3cDot11APOperationStatus", "ap_name_enriched": bool(str(ap_names.get(ap_id) or "").strip()), "ap_model_enriched": bool(str(ap_models.get(ap_id) or "").strip())},
            states=states, poll_plan={"kind": "snapshot_only"},
        )
        if s:
            sensors.append(s)
        raw_up = rows.get("ap_online_duration", {}).get(ap_sfx[ap_id])
        up_sec = parse_snmp_uptime_seconds(raw_up)
        if up_sec is not None and up_sec >= 0:
            u = _sensor(source_id=f"h3c:wireless:ap:online-duration:{ap_id}", component_class="wireless_access_point", measurement_type="wireless_sensor_value", oid=symbols.get("ap_online_duration", ""), suffix=ap_sfx[ap_id], raw_value=raw_up, value=up_sec, unit="seconds", name=f"{ap_name} AP uptime", labels=labels, metadata={**lineage, "wireless_sensor_class": "ap-online-duration", "duration_semantics": "ap_powered_on_time"}, poll_plan={"kind": "snapshot_only"})
            if u:
                sensors.append(u)
        for key, scls, unit, vals, sfxs in (("ap_clients", "clients", "count", ap_clients, cli_sfx), ("ap_cpu", "cpu", "percent", ap_cpus, cpu_sfx)):
            raw, oid = vals.get(ap_id), symbols.get(key)
            val = _number(raw)
            if raw is None or val is None or val < 0 or not oid:
                continue
            m = _sensor(source_id=f"h3c:wireless:ap:{scls}:{ap_id}", component_class="wireless_access_point", measurement_type="wireless_sensor_value", oid=oid, suffix=sfxs.get(ap_id, ap_sfx[ap_id]), raw_value=raw, value=val, unit=unit, name=f"{ap_name} {scls}", labels=labels, metadata={**lineage, "wireless_sensor_class": scls})
            if m:
                sensors.append(m)
    ap_keys = {"ap_status", "ap_connection_type", "ap_name", "ap_model", "ap_ip", "ap_mac", "ap_clients", "ap_cpu"}
    missing_conn = set(ap_op) - set(ap_conn)
    ap_complete = all(complete.get(k, False) for k in ap_keys) and bad_ap == 0 and not missing_conn and not any(it.split("::", 1)[-1] in {requests[k][1] for k in ap_keys} for it in missing)
    ap_cnt = sum(1 for s in sensors if s.get("component_class") == "wireless_access_point" and s.get("measurement_type") == "component_state")
    ap_result = _category_result(
        "wireless_access_point", status=_status_for(ap_cnt, ap_complete), complete=ap_complete,
        reason_code="unrecognized_h3c_ap_status" if unknown_ap_states else "h3c_ap_connection_type_missing" if missing_conn else "h3c_wireless_ap_table" if ap_cnt and ap_complete else "invalid_h3c_ap_index" if bad_ap else "no_h3c_wireless_ap_rows" if ap_complete else "h3c_wireless_ap_walk_incomplete",
        reason=(f"Pinned H3C wireless MIB walks returned {ap_cnt} AP row(s), including {unknown_ap_states} unknown state(s)." if unknown_ap_states else f"Pinned H3C operation status contained {len(missing_conn)} AP row(s) without a connection-type row." if missing_conn else f"Pinned H3C wireless MIB walks returned {ap_cnt} AP row(s)." if ap_cnt and ap_complete else f"H3C AP tables included {bad_ap} row(s) with an unrecognized index." if bad_ap else "No H3C AP rows were returned by the pinned MIB table." if ap_complete else "One or more H3C AP table walks or symbol lookups did not complete.") + (f" Missing MIB symbol(s): {len(missing)}." if missing else ""),
    )
    ctrl_complete = complete.get("ap_count", False) and complete.get("client_count", False)
    ctrl_cnt = sum(1 for s in sensors if s.get("component_class") == _WC)
    ctrl_result = _category_result(
        _WC, status=_status_for(ctrl_cnt, ctrl_complete), complete=ctrl_complete,
        reason_code="h3c_wireless_controller_counts" if ctrl_cnt else "no_h3c_wireless_controller_counts" if ctrl_complete else "h3c_wireless_controller_walk_incomplete",
        reason=f"Pinned H3C wireless MIB scalars returned {ctrl_cnt} aggregate sensor(s)." if ctrl_cnt else "No H3C wireless AP/client count was returned by the pinned MIB scalars." if ctrl_complete else "The H3C wireless AP/client count walks did not complete.",
    )
    def radio_index(sfx: str) -> tuple[str, str] | None:
        parts = sfx.split(".")
        if not parts or not all(p.isdigit() for p in parts):
            return None
        nums = [int(p) for p in parts]
        if nums[0] < 0 or len(nums) != nums[0] + 2 or any(b > 255 for b in nums[1:-1]):
            return None
        try:
            aid = bytes(nums[1:-1]).decode("utf-8").strip("\x00")
        except UnicodeDecodeError:
            return None
        return (aid[:120], str(nums[-1])) if aid else None
    ap_name_by_id = {str(k): str(v) for k, v in ap_names.items() if str(v).strip()}
    radio_oper, radio_admin = rows.get("radio_oper_status", {}), rows.get("radio_admin_status", {})
    parsed_radios = [(sfx, radio_index(sfx)) for sfx in sorted(radio_oper)]
    bad_radio = sum(1 for _, p in parsed_radios if p is None)
    radio_start = len(sensors)
    h3c_radio_metrics = (
        ("radio_channel", "channel", "channel", False), ("radio_tx_power", "tx-power", "dbm", False),
        ("radio_resource_usage", "radio-resource-usage", "percent", True), ("radio_signal_strength", "signal-strength", "dbm", False),
        ("radio_utilization", "utilization", "percent", True), ("radio_tx_busy", "utilization-tx", "percent", True),
        ("radio_rx_busy", "utilization-rx", "percent", True), ("radio_ext_busy", "ext-channel-utilization", "percent", True),
    )
    for sfx, parsed in parsed_radios:
        if parsed is None:
            continue
        ap_id, radio_id = parsed
        ap_name = ap_name_by_id.get(ap_id, f"AP {ap_id}")[:120]
        rlabels = {"ap_id": ap_id, "ap_name": ap_name, "ap_model": str(ap_models.get(ap_id) or "")[:120], "radio_id": radio_id}
        raw_st = radio_oper[sfx]
        tok = str(raw_st).strip().casefold()
        if tok in {"1", "true", "true(1)", "2", "false", "false(2)"}:
            s = _sensor(source_id=f"h3c:wireless:radio-state:{ap_id}:{radio_id}", component_class=_WR, measurement_type="component_state", oid=symbols["radio_oper_status"], suffix=sfx, raw_value=raw_st, value=0.0 if tok in {"1", "true", "true(1)"} else 2.0, unit="state", name=f"{ap_name} Radio {radio_id}", labels=rlabels, metadata={**lineage, "wireless_sensor_class": "radio-state"}, states={"1": {"generic": "ok", "descr": "up"}, "true(1)": {"generic": "ok", "descr": "up"}, "2": {"generic": "down", "descr": "down"}, "false(2)": {"generic": "down", "descr": "down"}})
            if s:
                sensors.append(s)
        adm_raw = radio_admin.get(sfx)
        if adm_raw is not None:
            atok = str(adm_raw).strip().casefold()
            aval = 1.0 if atok in {"1", "true", "true(1)"} else 0.0 if atok in {"2", "false", "false(2)"} else None
            if aval is not None:
                s = _sensor(source_id=f"h3c:wireless:radio-admin-status:{ap_id}:{radio_id}", component_class=_WR, measurement_type="wireless_sensor_value", oid=symbols["radio_admin_status"], suffix=sfx, raw_value=adm_raw, value=aval, unit="boolean", name=f"{ap_name} Radio {radio_id} Admin Status", labels=rlabels, metadata={**lineage, "wireless_sensor_class": "admin-status"}, poll_plan={"kind": "direct", "oid": symbols["radio_admin_status"], "index": sfx, "value_map": {"1": 1, "true": 1, "true(1)": 1, "2": 0, "false": 0, "false(2)": 0}})
                if s:
                    sensors.append(s)
        for key, scls, unit, pct in h3c_radio_metrics:
            raw, oid = rows.get(key, {}).get(sfx), symbols.get(key)
            val = _number(raw)
            if raw is None or val is None or not oid or (pct and (val == 255 or val < 0 or val > 100)) or (key == "radio_channel" and val <= 0):
                continue
            s = _sensor(source_id=f"h3c:wireless:radio:{scls}:{ap_id}:{radio_id}", component_class=_WR, measurement_type="wireless_sensor_value", oid=oid, suffix=sfx, raw_value=raw, value=val, unit=unit, name=f"{ap_name} Radio {radio_id} {scls}", labels=rlabels, metadata={**lineage, "wireless_sensor_class": scls})
            if s:
                sensors.append(s)
        ifidx = _number(rows.get("radio_ifindex", {}).get(sfx))
        if ifidx is not None and ifidx >= 0:
            s = _sensor(source_id=f"h3c:wireless:radio:interface-index:{ap_id}:{radio_id}", component_class=_WR, measurement_type="wireless_sensor_value", oid=symbols["radio_ifindex"], suffix=sfx, raw_value=rows["radio_ifindex"][sfx], value=ifidx, unit="ifindex", name=f"{ap_name} Radio {radio_id} Interface Index", labels=rlabels, metadata={**lineage, "wireless_sensor_class": "interface-index"})
            if s:
                sensors.append(s)
    r_keys = {k for k in requests if k.startswith("radio_")}
    r_complete = all(complete.get(k, False) for k in r_keys) and bad_radio == 0 and not any(it.split("::", 1)[-1] in {requests[k][1] for k in r_keys} for it in missing)
    r_cnt = sum(1 for s in sensors[radio_start:] if s.get("measurement_type") == "component_state")
    radio_result = _category_result(
        _WR, status=_status_for(r_cnt, r_complete), complete=r_complete,
        reason_code="h3c_wireless_radio_table" if r_cnt and r_complete else "invalid_h3c_radio_index" if bad_radio else "no_h3c_wireless_radio_rows" if r_complete else "h3c_wireless_radio_walk_incomplete",
        reason=f"Pinned H3C wireless MIB walks returned {r_cnt} radio state row(s)." if r_cnt and r_complete else f"H3C radio table included {bad_radio} row(s) with an unrecognized index." if bad_radio else "No H3C radio rows were returned by the pinned MIB table." if r_complete else "One or more H3C radio table walks or symbol lookups did not complete.",
    )
    return {"sensors": sensors, "category_results": [ctrl_result, ap_result, radio_result]}

async def _probe_huawei_wireless(
    ip: str, community: str | Mapping[str, Any], port: int, *,
    rule: Mapping[str, Any], version: str, walk_func: Callable[..., Awaitable[list[tuple[str, str]]]] | None,
) -> dict[str, Any]:
    from services import snmp_hardware_probe_service as probe
    mib_sources = _mib_map("huawei", "HUAWEI-WLAN-GLOBAL-MIB", "HUAWEI-WLAN-AP-MIB", "HUAWEI-WLAN-AP-RADIO-MIB", "HUAWEI-WLAN-VAP-MIB")
    requests = {
        "ap_count": ("HUAWEI-WLAN-GLOBAL-MIB", "hwWlanCurJointApNum"),
        **_syms("HUAWEI-WLAN-AP-MIB", {"ap_name": "hwWlanApName", "ap_serial": "hwWlanApSn", "ap_model": "hwWlanApTypeInfo"}),
        **_syms("HUAWEI-WLAN-AP-RADIO-MIB", {
            "radio_mac": "hwWlanRadioMac", "radio_utilization": "hwWlanRadioChUtilizationRate",
            "radio_interference": "hwWlanRadioChInterferenceRate", "radio_eirp": "hwWlanRadioActualEIRP",
            "radio_type": "hwWlanRadioType", "radio_channel": "hwWlanRadioWorkingChannel",
        }),
        **_syms("HUAWEI-WLAN-VAP-MIB", {"radio_clients": "hwWlanVapStaOnlineCnt", "clients_2g": "hwWlanSsid2gStaCnt", "clients_5g": "hwWlanSsid5gStaCnt"}),
    }
    symbols, missing = _resolve_pinned_symbols(requests, mib_sources)
    if not symbols:
        return {"sensors": [], "category_results": [_category_result(_WC, status="failed", complete=False, reason_code="pinned_mib_symbols_unavailable", reason="The exact pinned Huawei VRP wireless MIB symbols are not indexed in the active LibreNMS MIB database.")]}
    reads = await probe._walk_many(ip, community, set(symbols.values()), port, version, walk_func=walk_func)
    rows = {k: _row_map(reads.get(oid)) for k, oid in symbols.items()}
    complete = {k: _walk_complete(reads, oid) for k, oid in symbols.items()}
    lineage = {**_HUAWEI_VRP_RULE, "source_commit": PINNED_LIBRENMS_COMMIT, "collection_engine": "python", "rule_implementation": "Python equivalent of pinned LibreNMS VRP wireless discovery", "identity_os_key": str(rule.get("os_key") or "vrp")}
    sensors: list[dict[str, Any]] = []
    ap_count = 0
    for suffix, raw in sorted(rows.get("ap_count", {}).items()):
        val = _number(raw)
        if not symbols.get("ap_count") or suffix not in {"0", ""} or val is None or val < 0:
            continue
        s = _sensor(source_id="huawei:wireless:ap-count:controller", component_class=_WC, measurement_type="wireless_sensor_value", oid=symbols["ap_count"], suffix=suffix or "0", raw_value=raw, value=val, unit="count", name="AP Count", labels={}, metadata={**lineage, "wireless_sensor_class": "ap-count"})
        if s:
            sensors.append(s)
            ap_count += 1
    bad_ssid_idx = bad_cli_val = ssid_cnt = 0
    ssid_totals: dict[str, float] = {}
    ssid_sfxs: dict[str, str] = {}
    for key, band in (("clients_2g", "2.4 GHz"), ("clients_5g", "5 GHz")):
        raw_rows = rows.get(key, {})
        decoded_rows, inv = _indexed_octet_rows(raw_rows)
        bad_ssid_idx += inv
        sfxs = {ssid: sfx for sfx in raw_rows if (ssid := _decode_octet_string_index(sfx)) is not None}
        oid = symbols.get(key)
        for ssid, raw in sorted(decoded_rows.items()):
            val = _number(raw)
            if val is None or val < 0 or not oid:
                bad_cli_val += 1
                continue
            s = _sensor(source_id=f"huawei:wireless:ssid:{band}:{ssid}", component_class=_WS, measurement_type="wireless_sensor_value", oid=oid, suffix=sfxs.get(ssid, "0"), raw_value=raw, value=val, unit="count", name=f"SSID: {ssid} ({band})", labels={"ssid": ssid, "radio_band": band}, metadata={**lineage, "wireless_sensor_class": "clients"})
            if s:
                sensors.append(s)
                ssid_cnt += 1
                ssid_totals[ssid] = ssid_totals.get(ssid, 0.0) + val
                ssid_sfxs.setdefault(ssid, sfxs.get(ssid, ""))
    clients_complete = complete.get("clients_2g", False) and complete.get("clients_5g", False) and bad_ssid_idx == 0 and bad_cli_val == 0
    if clients_complete and ssid_cnt:
        oids = [symbols["clients_2g"], symbols["clients_5g"]]
        for ssid, val in sorted(ssid_totals.items()):
            sfx = ssid_sfxs.get(ssid, "")
            s = _sensor(source_id=f"huawei:wireless:ssid:total:{ssid}", component_class=_WS, measurement_type="wireless_sensor_value", oid=symbols["clients_2g"], suffix=sfx, raw_value=val, value=val, unit="count", name=f"SSID: {ssid}", labels={"ssid": ssid, "radio_band": "all", "group": "clients"}, metadata={**lineage, "wireless_sensor_class": "clients"}, poll_plan={"kind": "table_multi_sum", "oids": oids, "index": sfx})
            if s:
                sensors.append(s)
        tot = sum(ssid_totals.values())
        ct = _sensor(source_id="huawei:wireless:clients:controller", component_class=_WC, measurement_type="wireless_sensor_value", oid=symbols["clients_2g"], suffix="0", raw_value=tot, value=tot, unit="count", name="Total Clients", labels={}, metadata={**lineage, "wireless_sensor_class": "clients"}, poll_plan={"kind": "table_multi_sum", "oids": oids, "index": ""})
        if ct:
            sensors.append(ct)
    ap_names: dict[str, str] = {}
    ap_labels_by_mac: dict[str, dict[str, Any]] = {}
    bad_ap_idx = bad_ap_id = 0
    for sfx, raw_name in sorted(rows.get("ap_name", {}).items()):
        dec = _decode_mac_index(sfx)
        if dec is None:
            bad_ap_idx += 1
            continue
        mac = dec[0]
        name = str(raw_name or "").strip()[:160]
        if not name:
            bad_ap_id += 1
            name = f"AP {mac}"
        labels: dict[str, Any] = {"ap_mac": mac, "ap_name": name}
        for lk, rk in (("ap_serial", "ap_serial"), ("ap_model", "ap_model")):
            v = str(rows.get(rk, {}).get(sfx) or "").strip()[:120]
            if v:
                labels[lk] = v
        ap_names[mac], ap_labels_by_mac[mac] = name, labels
        s = _sensor(source_id=f"huawei:wireless:ap:presence:{mac}", component_class="wireless_access_point", measurement_type="component_state", oid=symbols.get("ap_name", ""), suffix=sfx, raw_value="present", value=1, unit="state", name=f"{name} inventory presence", labels=labels, states={"1": "present"}, metadata={**lineage, "wireless_sensor_class": "inventory-presence", "state_semantics": "AP row exists in the pinned LibreNMS VRP inventory; this is not an AP or radio operational state."})
        if s:
            sensors.append(s)
    radio_client_counts: dict[tuple[str, int], float] = {}
    bad_radio_idx = radio_emitted = 0
    for sfx, raw_c in sorted(rows.get("radio_clients", {}).items()):
        dec, val = _decode_mac_index(sfx, trailing_parts=2), _number(raw_c)
        if dec is None or val is None or val < 0:
            bad_radio_idx += 1
            continue
        radio_client_counts[(dec[0], dec[1][0])] = radio_client_counts.get((dec[0], dec[1][0]), 0.0) + val
    radio_sfxs = set().union(*(set(rows.get(k, {})) for k in ("radio_mac", "radio_utilization", "radio_interference", "radio_eirp", "radio_type", "radio_channel")))
    for sfx in sorted(radio_sfxs):
        dec = _decode_mac_index(sfx, trailing_parts=1)
        if dec is None:
            bad_radio_idx += 1
            continue
        mac, (radio_id,) = dec
        ap_name = ap_names.get(mac, f"AP {mac}")
        labels = {**ap_labels_by_mac.get(mac, {"ap_mac": mac, "ap_name": ap_name}), "radio_id": radio_id}
        rtype = _numeric_enum(rows.get("radio_type", {}).get(sfx))
        if rtype is not None:
            labels["radio_type"] = "dot11" + "".join(n for b, n in ((1, "b"), (2, "a"), (4, "g"), (8, "n"), (16, "ac"), (32, "ax")) if int(rtype) & b)
        rmac = _format_mac_address(rows.get("radio_mac", {}).get(sfx))
        if rmac:
            labels["radio_mac"] = rmac
        rname, rsfx = f"{ap_name} Radio {radio_id}", f"{mac}.{radio_id}"
        for key, scls, unit, title, cap in (
            ("radio_channel", "channel", "channel", "Channel", None),
            ("radio_eirp", "tx-power", "dBm", "EIRP", "eirp"),
            ("radio_utilization", "utilization", "percent", "Channel Utilization", 100),
            ("radio_interference", "interference", "percent", "Channel Interference", None),
        ):
            raw = rows.get(key, {}).get(sfx)
            val = _numeric_enum(raw)
            if val is None or val < 0 or (isinstance(cap, int) and val > cap):
                continue
            if cap == "eirp" and val > 127:
                val = 0
            s = _sensor(source_id=f"huawei:wireless:radio:{scls}:{rsfx}", component_class=_WR, measurement_type="wireless_sensor_value", oid=symbols.get(key, ""), suffix=sfx, raw_value=raw, value=val, unit=unit, name=f"{rname} {title}", labels=labels, metadata={**lineage, "wireless_sensor_class": scls})
            if s:
                sensors.append(s)
                if key == "radio_channel":
                    radio_emitted += 1
        if complete.get("radio_clients"):
            cc = radio_client_counts.get((mac, radio_id), 0.0)
            s = _sensor(source_id=f"huawei:wireless:radio:clients:{rsfx}", component_class=_WR, measurement_type="wireless_sensor_value", oid=symbols.get("radio_clients", ""), suffix=sfx, raw_value=cc, value=cc, unit="count", name=f"{rname} Associated Clients", labels=labels, metadata={**lineage, "wireless_sensor_class": "clients"})
            if s:
                sensors.append(s)
    ctrl_ok = complete.get("ap_count", False) and not any(it.endswith("::hwWlanCurJointApNum") for it in missing)
    ctrl_cnt = sum(1 for s in sensors if s.get("component_class") == _WC)
    ctrl_res = _category_result(_WC, status="success" if ap_count and ctrl_ok else "partial" if ctrl_cnt else "not_found" if ctrl_ok else "failed", complete=ctrl_ok, reason_code="huawei_vrp_wireless_ap_count" if ap_count and ctrl_ok else "no_huawei_vrp_ap_count" if ctrl_ok else "huawei_vrp_wireless_walk_incomplete", reason=f"Pinned LibreNMS VRP discovery returned AP count and {1 if clients_complete and ssid_cnt else 0} complete client total." if ap_count and ctrl_ok else "No Huawei VRP AP count was returned." if ctrl_ok else "The Huawei VRP AP-count walk or exact symbol lookup did not complete.")
    ssid_ok = clients_complete and not any(it.endswith(("::hwWlanSsid2gStaCnt", "::hwWlanSsid5gStaCnt")) for it in missing)
    ssid_res = _category_result(_WS, status=_status_for(ssid_cnt, ssid_ok), complete=ssid_ok, reason_code="huawei_vrp_ssid_client_counts" if ssid_cnt and ssid_ok else "invalid_huawei_ssid_index_or_value" if bad_ssid_idx or bad_cli_val else "no_huawei_vrp_ssid_rows" if ssid_ok else "huawei_vrp_ssid_walk_incomplete", reason=f"Pinned LibreNMS VRP discovery returned {ssid_cnt} SSID/band count row(s)." if ssid_cnt and ssid_ok else f"Huawei SSID tables included {bad_ssid_idx + bad_cli_val} invalid index/value row(s)." if bad_ssid_idx or bad_cli_val else "No Huawei VRP SSID client rows were returned." if ssid_ok else "One or more Huawei VRP SSID count walks or exact symbol lookups did not complete.")
    ap_ok = all(complete.get(k, False) for k in ("ap_name", "ap_serial", "ap_model")) and bad_ap_idx == 0 and bad_ap_id == 0 and not any("::hwWlanAp" in it for it in missing)
    ap_sc = sum(1 for s in sensors if s.get("component_class") == "wireless_access_point")
    ap_res = _category_result("wireless_access_point", status=_status_for(ap_sc, ap_ok), complete=ap_ok, reason_code="huawei_vrp_ap_inventory" if ap_sc and ap_ok else "invalid_huawei_ap_index" if bad_ap_idx else "huawei_vrp_ap_name_missing" if bad_ap_id else "no_huawei_vrp_ap_rows" if ap_ok else "huawei_vrp_ap_walk_incomplete", reason=f"Pinned LibreNMS VRP AP table returned {ap_sc} inventory row(s); presence does not assert AP operational state." if ap_sc and ap_ok else f"Huawei AP table contained {bad_ap_idx + bad_ap_id} invalid identity row(s)." if bad_ap_idx or bad_ap_id else "No Huawei VRP AP rows were returned." if ap_ok else "One or more pinned Huawei VRP AP identity walks or MIB symbols did not complete.")
    rad_ok = all(complete.get(k, False) for k in ("radio_mac", "radio_utilization", "radio_interference", "radio_eirp", "radio_type", "radio_channel", "radio_clients")) and bad_radio_idx == 0 and not missing
    rad_res = _category_result(_WR, status=_status_for(radio_emitted, rad_ok), complete=rad_ok, reason_code="huawei_vrp_ap_radio_rows" if radio_emitted and rad_ok else "invalid_huawei_radio_index_or_value" if bad_radio_idx else "no_huawei_vrp_radio_rows" if rad_ok else "huawei_vrp_radio_walk_incomplete", reason=f"Pinned LibreNMS VRP polling returned {radio_emitted} radio channel row(s), utilization, interference, EIRP, and per-radio client counts." if radio_emitted and rad_ok else f"Huawei radio/VAP tables contained {bad_radio_idx} invalid index/value row(s)." if bad_radio_idx else "No Huawei VRP radio rows were returned." if rad_ok else "One or more pinned Huawei VRP radio/VAP walks or MIB symbols did not complete.")
    return {"sensors": sensors, "category_results": [ctrl_res, ssid_res, ap_res, rad_res]}

async def _probe_cisco_ios_wireless(
    ip: str, community: str | Mapping[str, Any], port: int, *,
    identity: Mapping[str, Any], rule: Mapping[str, Any], version: str,
    walk_func: Callable[..., Awaitable[list[tuple[str, str]]]] | None,
) -> dict[str, Any]:
    from services import snmp_hardware_probe_service as probe
    model = str(identity.get("model") or identity.get("hardware") or "").strip()
    if not (model.casefold().startswith("air-") or "ciscoair" in model.casefold()):
        return {"sensors": [], "category_results": [_category_result(_WR, status="unsupported", complete=False, reason_code="librenms_ios_wireless_model_not_supported", reason="Pinned LibreNMS IOS wireless-client discovery only supports AIR/ciscoAIR hardware models.")]}
    symbols, missing = _resolve_pinned_symbols(
        {"radio_clients": ("CISCO-DOT11-ASSOCIATION-MIB", "cDot11ActiveWirelessClients"), "entity_description": ("ENTITY-MIB", "entPhysicalDescr")},
        {"CISCO-DOT11-ASSOCIATION-MIB": "mibs/cisco/CISCO-DOT11-ASSOCIATION-MIB", "ENTITY-MIB": "mibs/ENTITY-MIB"},
    )
    if "radio_clients" not in symbols:
        return {"sensors": [], "category_results": [_category_result(_WR, status="failed", complete=False, reason_code="pinned_mib_symbols_unavailable", reason="The exact pinned Cisco IOS wireless MIB symbol is not indexed in the active LibreNMS MIB database.")]}
    reads = await probe._walk_many(ip, community, set(symbols.values()), port, version, walk_func=walk_func)
    radio_rows = _row_map(reads.get(symbols["radio_clients"]))
    entity_rows = _row_map(reads.get(symbols.get("entity_description", ""))) if symbols.get("entity_description") else {}
    sort_key = lambda it: (0, int(str(it[0]))) if str(it[0]).isdigit() else (1, str(it[0]))
    entity_names = [v.strip() for _, v in sorted(entity_rows.items(), key=sort_key) if v.strip().casefold().endswith("radio")]
    lineage = {**_CISCO_IOS_RULE, "source_commit": PINNED_LIBRENMS_COMMIT, "collection_engine": "python", "rule_implementation": "Python equivalent of pinned LibreNMS IOS AIR wireless-client discovery", "identity_os_key": str(rule.get("os_key") or "ios")}
    sensors: list[dict[str, Any]] = []
    bad = 0
    for pos, (sfx, raw) in enumerate(sorted(radio_rows.items(), key=sort_key)):
        val = _number(raw)
        if not sfx.isdigit() or int(sfx) <= 0 or val is None or val < 0:
            bad += 1
            continue
        idx = int(sfx)
        rname = entity_names[pos] if pos < len(entity_names) else f"Radio {idx}"
        s = _sensor(source_id=f"cisco:wireless:clients:{idx}", component_class=_WR, measurement_type="wireless_sensor_value", oid=symbols["radio_clients"], suffix=sfx, raw_value=raw, value=val, unit="count", name=f"{model} {rname} Clients", labels={"radio_ifindex": idx}, metadata={**lineage, "wireless_sensor_class": "clients"})
        if s:
            sensors.append(s)
    ok = _walk_complete(reads, symbols["radio_clients"]) and bad == 0 and not any(it.endswith("::cDot11ActiveWirelessClients") for it in missing)
    res = _category_result(_WR, status=_status_for(len(sensors), ok), complete=ok, reason_code="cisco_ios_wireless_client_rows" if sensors and ok else "invalid_cisco_wireless_client_index" if bad else "no_cisco_ios_wireless_client_rows" if ok else "cisco_ios_wireless_client_walk_incomplete", reason=f"Pinned LibreNMS IOS AIR discovery returned {len(sensors)} radio/client row(s)." if sensors and ok else f"Cisco wireless-client table included {bad} invalid row(s)." if bad else "No Cisco IOS wireless-client rows were returned." if ok else "The Cisco IOS wireless-client walk or exact symbol lookup did not complete.")
    return {"sensors": sensors, "category_results": [res]}

def _profile_label(value: Any, suffix: str) -> str:
    text = str(value or "").strip()
    return text[:160] if text else (_decode_octet_string_index(suffix) or suffix)

def _software_version_tuple(value: Any) -> tuple[int, ...] | None:
    m = re.search(r"\d+(?:\.\d+)+", str(value or ""))
    if not m:
        return None
    try:
        return tuple(int(p) for p in m.group(0).split("."))
    except ValueError:
        return None

def _profile_version_enabled(item: Mapping[str, Any], software_version: str) -> bool | None:
    lo_s, hi_s = str(item.get("minimum_software_version") or "").strip(), str(item.get("maximum_software_version_exclusive") or "").strip()
    if not lo_s and not hi_s:
        return True
    actual = _software_version_tuple(software_version)
    if actual is None:
        return None
    pad = lambda v, w: v + (0,) * (w - len(v))
    lo = _software_version_tuple(lo_s) if lo_s else None
    hi = _software_version_tuple(hi_s) if hi_s else None
    if (lo_s and lo is None) or (hi_s and hi is None):
        return None
    if lo is not None and pad(actual, max(len(actual), len(lo))) < pad(lo, max(len(actual), len(lo))):
        return False
    if hi is not None and pad(actual, max(len(actual), len(hi))) >= pad(hi, max(len(actual), len(hi))):
        return False
    return True

async def _probe_controller_ap_radio_detail(
    ip: str, community: str | Mapping[str, Any], port: int, *,
    os_key: str, profile: Mapping[str, Any], version: str,
    walk_func: Callable[..., Awaitable[list[tuple[str, str]]]] | None,
) -> dict[str, Any]:
    from services import snmp_hardware_probe_service as probe
    source_rule = profile["source_rule"]
    symbols, missing = _resolve_pinned_symbols(profile.get("detail_symbols") or {}, profile.get("mib_sources") or {})
    reads = await probe._walk_many(ip, community, set(symbols.values()), port, version, walk_func=walk_func)
    rows = {k: _row_map(reads.get(oid)) for k, oid in symbols.items()}
    complete = {k: _walk_complete(reads, oid) for k, oid in symbols.items()}
    sensors: list[dict[str, Any]] = []
    def emit(*, suffix: str, oid_key: str, component_class: str, sensor_class: str, raw: Any, value: float, unit: str, name: str, labels: Mapping[str, Any], source_suffix: str | None = None, poll_factor: float = 1.0, poll_offset: float = 0.0, poll_plan: Mapping[str, Any] | None = None) -> bool:
        oid = symbols.get(oid_key, "")
        if not oid:
            return False
        s = _profile_detail_sensor(source_rule=source_rule, os_key=os_key, source_id=f"{source_rule['rule_key']}:{component_class}:{sensor_class}:{suffix}", component_class=component_class, sensor_class=sensor_class, oid=oid, suffix=source_suffix or suffix, raw_value=raw, value=value, unit=unit, name=name, labels=labels, poll_factor=poll_factor, poll_offset=poll_offset, poll_index=source_suffix or suffix, poll_plan=poll_plan)
        if not s:
            return False
        sensors.append(s)
        return True
    def emit_presence(*, mac: str, suffix: str, name: str, labels: Mapping[str, Any]) -> bool:
        oid = symbols.get("ap_name", "")
        if not oid:
            return False
        s = _profile_detail_sensor(source_rule=source_rule, os_key=os_key, source_id=f"{source_rule['rule_key']}:wireless_access_point:presence:{mac}", component_class="wireless_access_point", sensor_class="inventory-presence", oid=oid, suffix=suffix, raw_value="present", value=1, unit="state", name=f"{name} inventory presence", labels=labels, states={"1": "present"})
        if not s:
            return False
        s["metadata"]["state_semantics"] = "AP row exists in the pinned LibreNMS controller inventory; this is not an AP or radio operational state."
        sensors.append(s)
        return True
    bad_ap = bad_rad = miss_names = rad_cnt = 0
    if os_key in {"ciscowlc", "iosxe"}:
        from services.snmp_service import parse_snmp_uptime_seconds
        ap_names: dict[str, tuple[str, str]] = {}
        for sfx, raw_name in sorted(rows.get("ap_name", {}).items()):
            dec = _decode_mac_index(sfx)
            if dec is None:
                bad_ap += 1
                continue
            mac = dec[0]
            name = str(raw_name or "").strip()[:160]
            if not name:
                miss_names += 1
                name = f"AP {mac}"
            ap_names[mac] = (name, sfx)
            labels = {"ap_mac": mac, "ap_name": name}
            emit_presence(mac=mac, suffix=sfx, name=name, labels=labels)
            raw_up = rows.get("ap_online_duration", {}).get(sfx)
            up_sec = parse_snmp_uptime_seconds(raw_up)
            if up_sec is not None and up_sec >= 0:
                emit(suffix=mac, source_suffix=sfx, oid_key="ap_online_duration", component_class="wireless_access_point", sensor_class="ap-online-duration", raw=raw_up, value=up_sec, unit="seconds", name=f"{name} AP association duration", labels=labels, poll_plan={"kind": "snapshot_only"})
        req_rad = ("radio_type", "channel", "tx_power", "utilization", "associated_clients", "interference")
        for sfx in sorted(set().union(*(set(rows.get(k, {})) for k in req_rad))):
            dec = _decode_mac_index(sfx, trailing_parts=1)
            if dec is None:
                bad_rad += 1
                continue
            mac, (rid,) = dec
            raw_ch = rows.get("channel", {}).get(sfx)
            ch = _number(str(raw_ch or "").strip().casefold().replace("ch", "", 1).strip())
            if ch is None:
                bad_rad += 1
                continue
            ap_name = ap_names.get(mac, (f"AP {mac}", ""))[0]
            if mac not in ap_names:
                miss_names += 1
            labels = {"ap_name": ap_name, "ap_mac": mac, "radio_id": rid}
            rt = str(rows.get("radio_type", {}).get(sfx) or "").strip()
            if rt:
                labels["radio_type"] = rt[:80]
            sid, rname = f"{mac}.{rid}", f"{ap_name} Radio {rid}"
            if emit(suffix=sid, source_suffix=sfx, oid_key="channel", component_class=_WR, sensor_class="channel", raw=raw_ch, value=ch, unit="channel", name=f"{rname} Channel", labels=labels):
                rad_cnt += 1
            for k, scls, unit, title in (("tx_power", "tx-power-level", "level", "Tx Power Level"), ("utilization", "utilization", "percent", "Channel Utilization"), ("associated_clients", "clients", "count", "Associated Clients")):
                raw = rows.get(k, {}).get(sfx)
                val = _numeric_enum(raw)
                if val is not None and val >= 0:
                    emit(suffix=sid, source_suffix=sfx, oid_key=k, component_class=_WR, sensor_class=scls, raw=raw, value=val, unit=unit, name=f"{rname} {title}", labels=labels)
            i_idx = f"{sfx}.{int(ch)}"
            i_raw = rows.get("interference", {}).get(i_idx)
            if i_raw is None and complete.get("interference"):
                i_raw = -128
            i_val = _numeric_enum(i_raw)
            if i_val is not None:
                emit(suffix=sid, source_suffix=sfx, oid_key="interference", component_class=_WR, sensor_class="interference", raw=i_raw, value=128 + i_val, unit="index", name=f"{rname} Interference", labels=labels, poll_plan={"kind": "table_value", "oid": symbols["interference"], "index": i_idx, "factor": 1.0, "offset": 128.0, "fallback_value": -128.0})
        ap_cnt = sum(1 for it in sensors if it.get("component_class") == "wireless_access_point")
        ap_ok = complete.get("ap_name", False) and bad_ap == 0 and miss_names == 0
        rad_ok = all(complete.get(k, False) for k in req_rad) and bad_rad == 0 and miss_names == 0 and not missing
        return {"sensors": sensors, "category_results": [
            _category_result("wireless_access_point", status=_status_for(ap_cnt, ap_ok), complete=ap_ok, reason_code="cisco_wlc_ap_inventory" if ap_cnt and ap_ok else "invalid_cisco_wlc_ap_index" if bad_ap else "cisco_wlc_ap_name_missing" if miss_names else "no_cisco_wlc_ap_rows" if ap_ok else "cisco_wlc_ap_walk_incomplete", reason=f"Pinned LibreNMS Cisco WLC AP table returned {ap_cnt} AP inventory row(s); presence does not assert operational state." if ap_cnt and ap_ok else "Cisco WLC AP inventory rows contained invalid indexes or missing names." if bad_ap or miss_names else "No Cisco WLC AP inventory rows were returned." if ap_ok else "The pinned Cisco WLC AP inventory walk or MIB symbol lookup did not complete."),
            _category_result(_WR, status=_status_for(rad_cnt, rad_ok), complete=rad_ok, reason_code="cisco_wlc_ap_radio_rows" if rad_cnt and rad_ok else "invalid_cisco_wlc_radio_index_or_channel" if bad_rad else "no_cisco_wlc_radio_rows" if rad_ok else "cisco_wlc_radio_walk_incomplete", reason=f"Pinned LibreNMS Cisco WLC polling returned {rad_cnt} AP/radio channel row(s) and its radio metrics." if rad_cnt and rad_ok else f"Cisco WLC radio table contained {bad_rad} invalid index/channel row(s)." if bad_rad else "No Cisco WLC radio rows were returned." if rad_ok else "One or more pinned Cisco WLC radio walks or MIB symbols did not complete."),
        ]}
    req_rad = ("ap_name", "radio_type", "channel", "tx_power_10x", "tx_power", "utilization", "associated_clients", "monitored_clients", "active_bssids", "monitored_bssids", "interference")
    ap_rows: dict[str, tuple[str, str, Mapping[str, Any]]] = {}
    for sfx in sorted(set().union(*(set(rows.get(k, {})) for k in req_rad))):
        dec = _decode_mac_index(sfx, trailing_parts=1)
        if dec is None:
            bad_rad += 1
            continue
        mac, (rid,) = dec
        raw_ch = rows.get("channel", {}).get(sfx)
        ch = _numeric_enum(raw_ch)
        if ch is None:
            bad_rad += 1
            continue
        ap_name = str(rows.get("ap_name", {}).get(sfx) or "").strip()[:160]
        if not ap_name:
            miss_names += 1
            ap_name = f"AP {mac}"
        labels = {"ap_name": ap_name, "ap_mac": mac, "radio_id": rid}
        rt = str(rows.get("radio_type", {}).get(sfx) or "").strip()
        if rt:
            labels["radio_type"] = rt[:80]
        ap_rows.setdefault(mac, (ap_name, sfx, labels))
        sid, rname = f"{mac}.{rid}", f"{ap_name} Radio {rid}"
        rad_cnt += int(emit(suffix=sid, source_suffix=sfx, oid_key="channel", component_class=_WR, sensor_class="channel", raw=raw_ch, value=ch, unit="channel", name=f"{rname} Channel", labels=labels))
        tx_raw = rows.get("tx_power_10x", {}).get(sfx)
        tx_val, tx_key, tx_fac = _number(tx_raw), "tx_power_10x", 0.1
        if tx_val is not None:
            tx_val /= 10
        else:
            tx_raw = rows.get("tx_power", {}).get(sfx)
            tx_val, tx_key, tx_fac = _number(tx_raw), "tx_power", 0.5
            if tx_val is not None:
                tx_val /= 2
        if tx_val is not None:
            emit(suffix=sid, source_suffix=sfx, oid_key=tx_key, component_class=_WR, sensor_class="tx-power", raw=tx_raw, value=tx_val, unit="dBm", name=f"{rname} Tx Power", labels=labels, poll_factor=tx_fac)
        for k, scls, unit, title, mult in (("utilization", "utilization", "percent", "Utilization", 1.0), ("associated_clients", "associated-clients", "count", "Associated Clients", 1.0), ("monitored_clients", "monitored-clients", "count", "Monitored Clients", 1.0), ("active_bssids", "active-bssids", "count", "Active BSSIDs", 1.0), ("monitored_bssids", "monitored-bssids", "count", "Monitored BSSIDs", 1.0), ("interference", "interference", "index", "Interference", 1 / 600)):
            vsfx = f"{sfx}.{int(ch)}" if k == "interference" else sfx
            raw = rows.get(k, {}).get(vsfx)
            num = _numeric_enum(raw)
            if num is None and k == "interference" and complete.get(k):
                num, raw = 0, 0
            if num is not None and num >= 0:
                pp = {"kind": "table_value", "oid": symbols[k], "index": vsfx, "factor": mult, "fallback_value": 0.0} if k == "interference" else None
                emit(suffix=sid, source_suffix=sfx, oid_key=k, component_class=_WR, sensor_class=scls, raw=raw, value=num * mult, unit=unit, name=f"{rname} {title}", labels=labels, poll_factor=mult, poll_plan=pp)
    for mac, (ap_name, sfx, labels) in sorted(ap_rows.items()):
        emit_presence(mac=mac, suffix=sfx, name=ap_name, labels={k: v for k, v in labels.items() if k != "radio_id"})
    ap_cnt = len(ap_rows)
    ap_ok = all(complete.get(k, False) for k in ("ap_name", "channel")) and bad_rad == 0 and miss_names == 0 and not missing
    rad_ok = all(complete.get(k, False) for k in req_rad) and bad_rad == 0 and miss_names == 0 and not missing
    return {"sensors": sensors, "category_results": [
        _category_result("wireless_access_point", status=_status_for(ap_cnt, ap_ok), complete=ap_ok, reason_code="arubaos_ap_inventory" if ap_cnt and ap_ok else "invalid_arubaos_radio_index" if bad_rad else "arubaos_ap_name_missing" if miss_names else "no_arubaos_ap_rows" if ap_ok else "arubaos_ap_radio_walk_incomplete", reason=f"Pinned LibreNMS ArubaOS radio table returned {ap_cnt} AP inventory row(s); presence does not assert operational state." if ap_cnt and ap_ok else f"ArubaOS radio table contained {bad_rad} invalid index/channel row(s)." if bad_rad else "No ArubaOS AP/radio rows were returned." if ap_ok else "The pinned ArubaOS AP/radio walks or MIB symbol lookup did not complete."),
        _category_result(_WR, status=_status_for(rad_cnt, rad_ok), complete=rad_ok, reason_code="arubaos_ap_radio_rows" if rad_cnt and rad_ok else "invalid_arubaos_radio_index_or_channel" if bad_rad else "no_arubaos_radio_rows" if rad_ok else "arubaos_ap_radio_walk_incomplete", reason=f"Pinned LibreNMS ArubaOS polling returned {rad_cnt} AP/radio channel row(s) and its radio metrics." if rad_cnt and rad_ok else f"ArubaOS radio table contained {bad_rad} invalid index/channel row(s)." if bad_rad else "No ArubaOS radio rows were returned." if rad_ok else "One or more pinned ArubaOS radio walks or MIB symbols did not complete."),
    ]}

async def _probe_profile_wireless(
    ip: str, community: str | Mapping[str, Any], port: int, *,
    os_key: str, profile: Mapping[str, Any], version: str, software_version: str,
    walk_func: Callable[..., Awaitable[list[tuple[str, str]]]] | None,
) -> dict[str, Any]:
    from services import snmp_hardware_probe_service as probe
    source_rule = profile["source_rule"]
    mib_sources = profile.get("mib_sources") if isinstance(profile.get("mib_sources"), Mapping) else {}
    all_syms = profile.get("symbols") if isinstance(profile.get("symbols"), Mapping) else {}
    scalar_specs = [dict(x) for x in profile.get("scalars", []) if isinstance(x, Mapping)]
    scalar_groups = [dict(x) for x in profile.get("scalar_groups", []) if isinstance(x, Mapping)]
    version_unknown: set[str] = set()
    def enabled_specs(name: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for raw in profile.get(name, []):
            if not isinstance(raw, Mapping):
                continue
            it = dict(raw)
            res = _profile_version_enabled(it, software_version)
            if res is True:
                out.append(it)
            elif res is None:
                version_unknown.add(str(it.get("component_class") or _WC))
        return out
    table_specs, agg_specs = enabled_specs("tables"), enabled_specs("aggregates")
    req_keys: set[str] = set()
    for it in scalar_specs + scalar_groups + table_specs + agg_specs:
        if it.get("symbol"):
            req_keys.add(str(it["symbol"]))
        for ln in ("label_symbols", "group_label_symbols"):
            for sv in (it.get(ln) or {}).values() if isinstance(it.get(ln), Mapping) else ():
                req_keys.update(str(c) for c in (sv if isinstance(sv, list) else [sv]) if str(c))
        for cn in ("skip_zero_if_positive_symbol", "skip_row_if_all_zero_symbols", "skip_row_if_all_empty_or_zero_symbols"):
            cv = it.get(cn)
            if cv:
                req_keys.update(str(c) for c in (cv if isinstance(cv, list) else [cv]) if str(c))
    sym_specs = {k: v for k, v in all_syms.items() if k in req_keys}
    symbols, missing = _resolve_pinned_symbols(sym_specs, mib_sources)
    def scalar_oid(it: Mapping[str, Any]) -> str:
        sk = str(it.get("symbol") or "")
        if sk:
            base, inst = str(symbols.get(sk) or "").strip().strip("."), str(it.get("instance", "0") or "").strip().strip(".")
            return f"{base}.{inst}" if base and inst else base
        return str(it.get("oid") or "").strip().strip(".")
    get_oids = {scalar_oid(it) for it in scalar_specs} | {str(o or "").strip().strip(".") for g in scalar_groups for o in g.get("oids", [])}
    get_oids.discard("")
    scalar_values = await probe._get_many(ip, community, get_oids, port, version)
    needed_walks = {symbols[str(it["symbol"])] for it in table_specs + agg_specs if str(it.get("symbol") or "") in symbols}
    for specs, ln in ((table_specs, "label_symbols"), (agg_specs, "group_label_symbols")):
        for it in specs:
            for sv in (it.get(ln) or {}).values() if isinstance(it.get(ln), Mapping) else ():
                needed_walks.update(symbols[str(c)] for c in (sv if isinstance(sv, list) else [sv]) if str(c) in symbols)
    reads = await probe._walk_many(ip, community, needed_walks, port, version, walk_func=walk_func)
    rows_by_sym = {k: _row_map(reads.get(oid)) for k, oid in symbols.items()}
    walk_ok = {k: _walk_complete(reads, oid) for k, oid in symbols.items()}
    cond_oids = {
        str(ct.get("oid") or "").strip().strip(".")
        for it in table_specs
        if isinstance(ct := it.get("conditional_total"), Mapping)
        and str(it.get("symbol") or "") in symbols
        and len(rows_by_sym.get(str(it.get("symbol") or ""), {})) >= max(1, int(ct.get("minimum_rows", 2)))
    }
    cond_oids.discard("")
    if cond_oids:
        scalar_values.update(await probe._get_many(ip, community, cond_oids, port, version))
    lineage = {**dict(source_rule), "source_commit": PINNED_LIBRENMS_COMMIT, "collection_engine": "python", "rule_implementation": "Nexora Python adapter for pinned LibreNMS wireless MIB definitions", "identity_os_key": os_key}
    sensors: list[dict[str, Any]] = []
    class_state: dict[str, dict[str, Any]] = {}
    def track(cls: str, *, complete: bool, sensor_count: int) -> None:
        st = class_state.setdefault(cls, {"complete": True, "sensors": 0})
        st["complete"] = bool(st["complete"] and complete)
        st["sensors"] += sensor_count
    def emit(*, oid: str, suffix: str, raw: Any, component_class: str, sensor_class: str, unit: str, name: str, labels: Mapping[str, Any] | None = None, get_mode: bool = False, value_multiplier: float = 1.0, allow_negative: bool = False, value_transform: str = "", value_max: float | None = None, poll_plan: Mapping[str, Any] | None = None) -> bool:
        val = _channel_to_frequency(raw) if value_transform == "channel_to_frequency" else _number(raw)
        if val is None or (val < 0 and not allow_negative):
            return False
        val = min(val * value_multiplier, value_max) if value_max is not None else val * value_multiplier
        if _number(val) is None:
            return False
        s = _sensor(source_id=f"{source_rule['rule_key']}:{component_class}:{sensor_class}:{suffix or '0'}", component_class=component_class, measurement_type="wireless_sensor_value", oid=oid, suffix=suffix or "0", raw_value=raw, value=val, unit=unit, name=name, labels=labels or {}, metadata={**lineage, "wireless_sensor_class": sensor_class})
        if not s:
            return False
        if poll_plan is not None:
            s["metadata"]["poll_plan"] = dict(poll_plan)
        else:
            p: dict[str, Any] = {"kind": "get" if get_mode else "direct", "oid": oid}
            if value_multiplier != 1.0:
                p["factor"] = value_multiplier
            if not get_mode:
                p["index"] = suffix or "0"
            if value_transform:
                p["value_transform"] = value_transform
            if value_max is not None:
                p["value_max"] = value_max
            s["metadata"]["poll_plan"] = p
        s["index_labels"].update(dict(labels or {}))
        sensors.append(s)
        return True
    for it in scalar_specs:
        oid = scalar_oid(it)
        raw, cls = scalar_values.get(oid), str(it.get("component_class") or _WC)
        num, gt = _number(raw), _number(it.get("emit_if_value_gt"))
        cond = gt is None or (num is not None and num > gt)
        emitted = bool(oid and raw is not None and cond and emit(oid=oid, suffix=str(it.get("identity_suffix") or "0"), raw=raw, component_class=cls, sensor_class=str(it.get("sensor_class") or "value"), unit=str(it.get("unit") or "count"), name=str(it.get("name") or "Wireless metric"), labels={"group": str(it.get("group") or "")}, get_mode=True, value_multiplier=float(it.get("value_multiplier", 1.0)), allow_negative=bool(it.get("allow_negative", False)), value_max=_number(it.get("value_max"))))
        track(cls, complete=raw is not None and num is not None and (num >= 0 or bool(it.get("allow_negative", False))), sensor_count=int(emitted))
    for g in scalar_groups:
        cls = str(g.get("component_class") or _WC)
        chosen = next((o for o in (str(x or "").strip().strip(".") for x in g.get("oids", [])) if scalar_values.get(o) is not None), "")
        emitted = bool(chosen and emit(oid=chosen, suffix="0", raw=scalar_values.get(chosen), component_class=cls, sensor_class=str(g.get("sensor_class") or "value"), unit=str(g.get("unit") or "count"), name=str(g.get("name") or "Wireless metric"), labels={"group": str(g.get("group") or "")}, get_mode=True))
        track(cls, complete=bool(chosen and emitted), sensor_count=int(emitted))
    for it in table_specs:
        sk, cls = str(it.get("symbol") or ""), str(it.get("component_class") or _WR)
        oid, trows = symbols.get(sk, ""), rows_by_sym.get(sk, {})
        lsyms = it.get("label_symbols") if isinstance(it.get("label_symbols"), Mapping) else {}
        bad_rows = emitted_cnt = 0
        cond_keys = {str(k) for k in it.get("skip_row_if_all_zero_symbols", [])} | {str(k) for k in it.get("skip_row_if_all_empty_or_zero_symbols", [])}
        if it.get("skip_zero_if_positive_symbol"):
            cond_keys.add(str(it["skip_zero_if_positive_symbol"]))
        req_ok = bool(oid and walk_ok.get(sk, False)) and all(walk_ok.get(k, False) for k in cond_keys)
        entries = list(trows.items())[:1] if it.get("first_row_only") else sorted(trows.items(), key=lambda e: e[0])
        seen_unique: set[tuple[str, ...]] = set()
        for sfx, raw in entries:
            if not sfx or (_decode_octet_string_index(sfx) is None and not sfx.replace(".", "").isdigit()):
                bad_rows += 1
                continue
            svs = it.get("skip_value_strings")
            if isinstance(svs, (list, tuple, set)) and str(raw).strip() in {str(v).strip() for v in svs}:
                continue
            zsyms = it.get("skip_row_if_all_zero_symbols")
            if isinstance(zsyms, (list, tuple)) and zsyms and all((v := rows_by_sym.get(str(k), {}).get(sfx)) is not None and str(v).strip() == "0" for k in zsyms):
                continue
            ezsyms = it.get("skip_row_if_all_empty_or_zero_symbols")
            if isinstance(ezsyms, (list, tuple)) and ezsyms and all((v := rows_by_sym.get(str(k), {}).get(sfx)) is None or not str(v).strip() or _number(v) == 0 for k in ezsyms):
                continue
            sel_empty = str(it.get("skip_empty_label") or "")
            if sel_empty:
                cands = lsyms.get(sel_empty)
                cands = cands if isinstance(cands, list) else [cands]
                lk = next((str(c) for c in cands if str(c) in rows_by_sym), "")
                lraw = rows_by_sym.get(lk, {}).get(sfx) if lk else None
                if lraw is None or not str(lraw).strip():
                    continue
            labels: dict[str, Any] = {}
            for lname, sv in lsyms.items():
                cands = sv if isinstance(sv, list) else [sv]
                match = next((str(c) for c in cands if str(c) in rows_by_sym), "")
                lraw = rows_by_sym.get(match, {}).get(sfx) if match else None
                if lraw is not None:
                    labels[str(lname)] = _profile_label(lraw, sfx)
                elif len(cands) == 1:
                    req_ok = False
            ulabels = it.get("unique_by_labels")
            if isinstance(ulabels, (list, tuple)) and ulabels:
                ukey = tuple(str(labels.get(str(l)) or "").strip() for l in ulabels)
                if all(ukey) and ukey in seen_unique:
                    continue
                if all(ukey):
                    seen_unique.add(ukey)
            if not labels.get("ssid") and cls == _WS:
                labels["ssid"] = _profile_label(None, sfx)
            szs = str(it.get("skip_zero_if_positive_symbol") or "")
            if szs and _number(raw) == 0 and (_number(rows_by_sym.get(szs, {}).get(sfx)) or 0) > 0:
                continue
            ltext = ", ".join(f"{k}: {v}" for k, v in labels.items() if v)
            sname = f"{it.get('name') or 'Wireless metric'} ({ltext or sfx})"
            ok_e = emit(oid=oid, suffix=sfx, raw=raw, component_class=cls, sensor_class=str(it.get("sensor_class") or "value"), unit=str(it.get("unit") or "count"), name=sname, labels=labels, value_multiplier=float(it.get("value_multiplier", 1.0)), allow_negative=bool(it.get("allow_negative", False)), value_transform=str(it.get("value_transform") or ""), value_max=_number(it.get("value_max")))
            emitted_cnt += int(ok_e)
            if not ok_e:
                bad_rows += 1
        track(cls, complete=req_ok and bad_rows == 0, sensor_count=emitted_cnt)
        ct = it.get("conditional_total")
        if isinstance(ct, Mapping) and len(trows) >= max(1, int(ct.get("minimum_rows", 2))):
            toid = str(ct.get("oid") or "").strip().strip(".")
            traw, tcls = scalar_values.get(toid), str(ct.get("component_class") or _WC)
            tem = bool(toid and traw is not None and emit(oid=toid, suffix=str(ct.get("identity_suffix") or "1"), raw=traw, component_class=tcls, sensor_class=str(ct.get("sensor_class") or "clients"), unit=str(ct.get("unit") or "count"), name=str(ct.get("name") or "System Total"), labels={"group": str(ct.get("group") or "")}, get_mode=True))
            tnum = _number(traw)
            track(tcls, complete=bool(walk_ok.get(sk, False) and toid and tnum is not None and tnum >= 0), sensor_count=int(tem))
    for it in agg_specs:
        sk, cls, scls, kind = str(it.get("symbol") or ""), str(it.get("component_class") or _WC), str(it.get("sensor_class") or "value"), str(it.get("kind") or "")
        oid, trows, min_rows = symbols.get(sk, ""), rows_by_sym.get(sk, {}), max(0, int(it.get("minimum_rows", 0)))
        lsyms = it.get("group_label_symbols") if isinstance(it.get("group_label_symbols"), Mapping) else {}
        lkeys = {str(ln): str(ls) for ln, ls in lsyms.items() if symbols.get(str(ls or ""))}
        ok = bool(oid and walk_ok.get(sk, False)) and len(lkeys) == len(lsyms)
        emissions: list[tuple[str, float, dict[str, Any], dict[str, Any]]] = []
        mult = float(it.get("value_multiplier", 1.0))
        if kind == "table_count":
            if len(trows) >= min_rows or (not trows and it.get("emit_on_empty") and ok):
                emissions.append(("1", float(len(trows)), dict(it.get("labels") or {}), {"kind": "table_count", "oid": oid}))
        elif kind == "table_sum":
            nums = [_number(r) for r in trows.values()]
            if (len(trows) >= min_rows or (not trows and it.get("emit_on_empty") and ok)) and all(v is not None for v in nums):
                emissions.append(("1", sum(v for v in nums if v is not None) * mult, dict(it.get("labels") or {}), {"kind": "table_sum", "oid": oid, "factor": mult}))
            elif trows:
                ok = False
        elif kind == "table_group_sum":
            groups: dict[tuple[tuple[str, str], ...], tuple[dict[str, Any], float, int]] = {}
            if len(trows) < min_rows:
                ok = ok and not trows
            for rsfx, raw in trows.items():
                num = _number(raw)
                if num is None:
                    ok = False
                    continue
                rlbl = {ln: (str(v).strip() if (v := rows_by_sym.get(sn, {}).get(rsfx)) is not None else rsfx) for ln, sn in lkeys.items()}
                if it.get("skip_empty_group") and not str(rlbl.get(str(it.get("aggregate_group_label") or "")) or "").strip():
                    continue
                gkey = tuple(sorted((str(k), str(v)) for k, v in rlbl.items()))
                cur = groups.get(gkey)
                groups[gkey] = (rlbl, num + (cur[1] if cur else 0.0), 1 + (cur[2] if cur else 0))
            for idx, gkey in enumerate(sorted(groups), start=1):
                rlbl, total, cnt = groups[gkey]
                if cnt >= min_rows:
                    emissions.append((str(idx), total * mult, rlbl, {"kind": "table_group_sum", "oid": oid, "label_oids": {ln: symbols[sn] for ln, sn in lkeys.items()}, "group_labels": rlbl, "factor": mult}))
        else:
            ok = False
        if not ok:
            track(cls, complete=False, sensor_count=0)
        elif not emissions and ((trows and kind == "table_group_sum" and min_rows) or (not trows and not it.get("emit_on_empty") and kind in {"table_count", "table_sum"})):
            track(cls, complete=True, sensor_count=0)
        emitted_cnt = 0
        for sfx, val, labels, pp in emissions:
            if val < 0 and not bool(it.get("allow_negative", False)):
                ok = False
                continue
            if it.get("value_max") is not None:
                val, pp = min(val, float(it["value_max"])), {**pp, "value_max": float(it["value_max"])}
            ok_e = emit(oid=oid, suffix=sfx, raw=val, component_class=cls, sensor_class=scls, unit=str(it.get("unit") or "count"), name=str(it.get("name") or "Wireless metric"), labels=labels, allow_negative=bool(it.get("allow_negative", False)), poll_plan=pp)
            emitted_cnt += int(ok_e)
            if not ok_e:
                ok = False
        track(cls, complete=ok, sensor_count=emitted_cnt)
    expected = set(class_state) | {str(it.get("component_class") or _WC) for it in scalar_specs + scalar_groups + table_specs + agg_specs} | version_unknown
    for cls in version_unknown:
        class_state.setdefault(cls, {"complete": False, "sensors": 0})["complete"] = False
    category_results: list[dict[str, Any]] = []
    for cls in sorted(expected):
        st = class_state.get(cls, {"complete": False, "sensors": 0})
        ok, cnt = bool(st["complete"]), int(st["sensors"])
        if missing and any(str(it.get("symbol") or "") in sym_specs and symbols.get(str(it.get("symbol") or "")) is None and str(it.get("component_class") or _WC) == cls for it in table_specs + agg_specs):
            ok = False
        reason = (f"Pinned LibreNMS wireless inputs returned {cnt} pollable {cls} metric(s)." if cnt else f"No pollable {cls} metrics were returned by this pinned LibreNMS profile." if ok else f"The pinned {cls} source table or scalar did not resolve or complete.") + (f" Unresolved MIB symbol(s): {len(missing)}." if missing else "")
        category_results.append(_category_result(cls, status=_status_for(cnt, ok), complete=ok, reason_code=f"{source_rule['rule_key']}_{cls}_metrics", reason=reason))
    return {"sensors": sensors, "category_results": category_results}

async def _probe_stellar_wireless(
    ip: str, community: str | Mapping[str, Any], port: int, *,
    identity: Mapping[str, Any], source_rule: Mapping[str, Any], version: str,
    walk_func: Callable[..., Awaitable[list[tuple[str, str]]]] | None,
) -> dict[str, Any]:
    from services import snmp_hardware_probe_service as probe
    module = _STELLAR_MODEL_TO_MIB.get(str(identity.get("model") or identity.get("hardware") or "").strip().casefold())
    if not module:
        return {"sensors": [], "category_results": [_category_result(c, status="unsupported", complete=False, reason_code="unsupported_stellar_hardware_mib", reason="The Stellar hardware identity does not map to one of the pinned OAW model MIBs.") for c in (_WC, _WS)]}
    mib_path = f"mibs/nokia/stellar/{module}"
    symbols, missing = _resolve_pinned_symbols({"ssid_names": (module, "apWlanEssid"), "client_services": (module, "apClientWlanService")}, {module: mib_path})
    if missing or not all(k in symbols for k in ("ssid_names", "client_services")):
        return {"sensors": [], "category_results": [_category_result(c, status="unsupported", complete=False, reason_code="pinned_stellar_mib_symbols_unavailable", reason="The pinned OAW MIB does not provide both required Stellar wireless client tables.") for c in (_WC, _WS)]}
    reads = await probe._walk_many(ip, community, {symbols["ssid_names"], symbols["client_services"]}, port, version, walk_func=walk_func)
    if not all(_walk_complete(reads, symbols[k]) for k in ("ssid_names", "client_services")):
        return {"sensors": [], "category_results": [_category_result(c, status="failed", complete=False, reason_code="stellar_wireless_walk_incomplete", reason="One or more pinned Stellar wireless client table walks did not complete.") for c in (_WC, _WS)]}
    ssid_rows, client_rows = _row_map(reads[symbols["ssid_names"]]), _row_map(reads[symbols["client_services"]])
    client_counts: dict[str, int] = {}
    for raw_ssid in client_rows.values():
        k = str(raw_ssid).strip()
        client_counts[k] = client_counts.get(k, 0) + 1
    lineage = {**dict(source_rule), "source_commit": PINNED_LIBRENMS_COMMIT, "collection_engine": "python", "rule_implementation": "Nexora Python adapter for pinned LibreNMS Stellar wireless client discovery and polling", "identity_os_key": "stellar", "identity_model": module, "resolved_mib_source_file": mib_path}
    sensors: list[dict[str, Any]] = []
    seen: set[str] = set()
    bad_idx = 0
    for sfx, raw_ssid in ssid_rows.items():
        if not re.fullmatch(r"\d+(?:\.\d+)*", sfx):
            bad_idx += 1
            continue
        ssid = str(raw_ssid).strip()
        if ssid == "athmon2" or ssid in seen:
            continue
        seen.add(ssid)
        val = client_counts.get(ssid, 0)
        s = _sensor(source_id=f"wireless_stellar:wireless_ssid:clients:{sfx}", component_class=_WS, measurement_type="wireless_sensor_value", oid=symbols["client_services"], suffix=sfx, raw_value=val, value=float(val), unit="count", name=f"SSID {ssid} Clients", labels={"ssid": ssid, "group": "clients"}, metadata={**lineage, "wireless_sensor_class": "clients"}, poll_plan={"kind": "table_group_count", "oid": symbols["client_services"], "group_value": ssid})
        if s:
            sensors.append(s)
    total = len(client_rows)
    tot_s = _sensor(source_id="wireless_stellar:wireless_controller:clients:0", component_class=_WC, measurement_type="wireless_sensor_value", oid=symbols["client_services"], suffix="0", raw_value=total, value=float(total), unit="count", name="Total Clients", labels={"group": "clients"}, metadata={**lineage, "wireless_sensor_class": "clients"}, poll_plan={"kind": "table_count", "oid": symbols["client_services"]})
    if tot_s:
        sensors.append(tot_s)
    ok = bad_idx == 0
    return {"sensors": sensors, "category_results": [
        _category_result(_WS, status=_status_for(len(seen), ok), complete=ok, reason_code="stellar_ssid_client_counts" if seen and ok else "invalid_stellar_ssid_index" if bad_idx else "no_stellar_ssid_rows", reason=f"Pinned LibreNMS Stellar discovery returned client counts for {len(seen)} SSID(s)." if seen and ok else f"Stellar SSID table contained {bad_idx} row(s) with invalid indexes." if bad_idx else "No non-monitoring Stellar SSID rows were returned."),
        _category_result(_WC, status="success" if tot_s else "failed", complete=bool(tot_s), reason_code="stellar_total_client_count" if tot_s else "stellar_total_client_sensor_unavailable", reason=f"Pinned LibreNMS Stellar discovery counted {total} client table row(s)." if tot_s else "Could not create the Stellar total client sensor."),
    ]}

async def _probe_cisco_cellular_wireless(
    ip: str, community: str | Mapping[str, Any], port: int, *,
    os_key: str, source_rule: Mapping[str, Any], version: str,
    walk_func: Callable[..., Awaitable[list[tuple[str, str]]]] | None,
) -> dict[str, Any]:
    from services import snmp_hardware_probe_service as probe
    symbols, missing = _resolve_pinned_symbols(_CISCO_CELLULAR_SYMBOLS, _CISCO_CELLULAR_MIB_SOURCES)
    reads = await probe._walk_many(ip, community, set(symbols.values()), port, version, walk_func=walk_func)
    rows = {k: _row_map(reads.get(oid)) for k, oid in symbols.items()}
    specs = (("rssi", "rssi", "dBm", "RSSI", 1.0, True), ("channel", "channel", "channel", "Channel", 1.0, False), ("cell", "cell", "cell", "Cell ID", 1.0, False), ("rsrp", "rsrp", "dBm", "RSRP", 1.0, True), ("rsrq", "rsrq", "dB", "RSRQ", 0.1, True), ("snr", "snr", "dB", "SNR", 0.1, True))
    required = tuple(s[0] for s in specs)
    indexes = set().union(*(set(rows.get(k, {})) for k in required))
    sensors: list[dict[str, Any]] = []
    bad = 0
    for key, scls, unit, title, mult, neg in specs:
        oid = symbols.get(key, "")
        if not oid:
            continue
        for sfx, raw in sorted(rows.get(key, {}).items()):
            num = _number(raw)
            if num is None or (num < 0 and not neg):
                bad += 1
                continue
            apn, mname = rows.get("apn", {}).get(f"{sfx}.1", ""), rows.get("modem_name", {}).get(sfx, "")
            label = str(apn or mname or f"Cellular {sfx}").strip()[:160]
            s = _profile_detail_sensor(source_rule=source_rule, os_key=os_key, source_id=f"{source_rule['rule_key']}:wireless_radio:{scls}:{sfx}", component_class=_WR, sensor_class=scls, oid=oid, suffix=sfx, raw_value=raw, value=num * mult, unit=unit, name=f"{title}: {label}", labels={"modem_index": sfx, "modem_name": str(mname or "").strip()[:160], "apn": str(apn or "").strip()[:160]}, poll_factor=mult)
            if s:
                sensors.append(s)
    ok = all(k in symbols and k not in missing and _walk_complete(reads, symbols[k]) for k in required) and bad == 0
    cnt = len(sensors)
    return {"sensors": sensors, "category_results": [_category_result(_WR, status=_status_for(cnt, ok), complete=ok, reason_code="cisco_cellular_wireless_rows" if cnt and ok else "invalid_cisco_cellular_value" if bad else "no_cisco_cellular_wireless_rows" if ok else "cisco_cellular_wireless_walk_incomplete", reason=f"Pinned LibreNMS CiscoCellular discovery returned {cnt} cellular radio metric row(s) across {len(indexes)} index(es)." if cnt and ok else f"Cisco cellular tables contained {bad} invalid value(s)." if bad else "No Cisco cellular wireless rows were returned." if ok else "One or more pinned Cisco cellular MIB symbols or walks did not complete.")]}

def _verify_rule(rule: Mapping[str, Any] | None) -> bool:
    return isinstance(rule, Mapping) and verify_librenms_mib_rule({**dict(rule), "source_type": "librenms_mib_rule", "source_commit": PINNED_LIBRENMS_COMMIT})

async def probe_librenms_wireless_hardware(
    ip: str, community: str | Mapping[str, Any], port: int, *,
    rule: Mapping[str, Any], identity: Mapping[str, Any], version: str = "2c",
    walk_func: Callable[..., Awaitable[list[tuple[str, str]]]] | None = None,
) -> dict[str, Any]:
    """Collect wireless metrics in Python from exact pinned LibreNMS sources."""
    os_key = str(rule.get("os_key") or "").strip().casefold()
    profile = _PROFILE_WIRELESS_RULES.get(os_key)
    if profile and profile.get("alias_of"):
        profile = _PROFILE_WIRELESS_RULES.get(str(profile.get("alias_of") or ""))
    if profile:
        source_rule = profile.get("source_rule")
        if not _verify_rule(source_rule):
            expected = sorted(
                {str(it.get("component_class") or _WC) for it in [*(profile.get("scalars") or []), *(profile.get("scalar_groups") or []), *(profile.get("tables") or [])] if isinstance(it, Mapping)}
                | ({"wireless_access_point", _WR} if profile.get("detail_symbols") or os_key in {"aruba-instant", "ewc"} else set())
                | ({_WC, _WS} if os_key == "stellar" else set())
                or {_WC}
            )
            return {"sensors": [], "category_results": [_category_result(c, status="unsupported", complete=False, reason_code="unverified_librenms_mib_rule", reason="The exact pinned LibreNMS wireless class and MIB source set do not match the local manifest.") for c in expected]}
        if os_key == "stellar":
            return await _probe_stellar_wireless(ip, community, port, identity=identity, source_rule=source_rule, version=version, walk_func=walk_func)
        sw = str(identity.get("software_version") or identity.get("version") or "")
        base = await _probe_profile_wireless(ip, community, port, os_key=os_key, profile=profile, version=version, software_version=sw, walk_func=walk_func)
        detail: dict[str, Any] = {"sensors": [], "category_results": []}
        if profile.get("detail_symbols"):
            detail = await _probe_controller_ap_radio_detail(ip, community, port, os_key=os_key, profile=profile, version=version, walk_func=walk_func)
        elif os_key in {"aruba-instant", "ewc"}:
            from services.librenms_wireless_detail_adapters import probe_wireless_profile_details
            detail = await probe_wireless_profile_details(os_key, ip, community, port, source_rule=source_rule, version=version, software_version=sw, walk_func=walk_func)
        extras: list[Mapping[str, Any]] = [base, detail]
        if os_key == "iosxe":
            if _verify_rule(_CISCO_IOSXE_CELLULAR_RULE):
                extras.append(await _probe_cisco_cellular_wireless(ip, community, port, os_key=os_key, source_rule=_CISCO_IOSXE_CELLULAR_RULE, version=version, walk_func=walk_func))
            else:
                extras.append({"sensors": [], "category_results": [_category_result(_WR, status="unsupported", complete=False, reason_code="unverified_librenms_cisco_iosxe_cellular_rule", reason="The pinned IOS-XE CiscoCellular trait and MIB sources do not match the local LibreNMS manifest.")]})
        return _combine_wireless_results(*extras)
    if os_key in _WIRELESS_RULELESS_UPSTREAM:
        cls, reason = _WIRELESS_RULELESS_UPSTREAM[os_key]
        return {"sensors": [], "category_results": [_category_result(cls, status="unsupported", complete=False, reason_code="upstream_wireless_rule_has_no_pollable_ap_inventory", reason=reason)]}
    direct = {"comware": (_H3C_RULE, "wireless_access_point", "H3C"), "vrp": (_HUAWEI_VRP_RULE, _WC, "Huawei VRP"), "ios": (_CISCO_IOS_RULE, _WR, "Cisco IOS")}.get(os_key)
    if direct is None:
        return {"sensors": [], "category_results": []}
    source_rule, fail_cls, vendor = direct
    if not _verify_rule(source_rule):
        return {"sensors": [], "category_results": [_category_result(fail_cls, status="unsupported", complete=False, reason_code="unverified_librenms_mib_rule", reason=f"The pinned {vendor} wireless source set does not match the LibreNMS manifest.")]}
    if os_key == "comware":
        return await _probe_h3c_wireless(ip, community, port, version=version, walk_func=walk_func)
    if os_key == "vrp":
        return await _probe_huawei_wireless(ip, community, port, rule=rule, version=version, walk_func=walk_func)
    cisco_res = await _probe_cisco_ios_wireless(ip, community, port, identity=identity, rule=rule, version=version, walk_func=walk_func)
    cell_res = await _probe_cisco_cellular_wireless(ip, community, port, os_key=os_key, source_rule=_CISCO_IOS_RULE, version=version, walk_func=walk_func)
    return _combine_wireless_results(cisco_res, cell_res, ignore_unsupported_reason_codes=frozenset({"librenms_ios_wireless_model_not_supported"}))
__all__ = ["probe_librenms_wireless_hardware"]
