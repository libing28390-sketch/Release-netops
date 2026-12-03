from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils.cell import range_boundaries

from api import assets
from core.crypto import encrypt_credential
from database import get_db_connection


EXPECTED_VISIBLE_SHEETS = [
    "网络设备",
    "服务器",
    "管理入口",
    "远程桌面",
    "Telemetry采集",
    "填写说明",
]


def _assert_asset_import_field_requirements(workbook):
    visible_sheets = [ws.title for ws in workbook.worksheets if ws.sheet_state == "visible"]
    assert visible_sheets == EXPECTED_VISIBLE_SHEETS
    assert "下拉选项" not in workbook.sheetnames
    assert "参数可选值参考" not in workbook.sheetnames
    assert workbook["_Lists"].sheet_state == "hidden"

    net = workbook["网络设备"]
    assert net["A1"].value == "资产编号 *"
    assert net["B1"].value == "管理IP *"
    assert net["C1"].value == "主机名"
    assert net["P1"].value == "SNMP凭据名称（选填）"
    assert net["Q1"].value == "录入来源 *"
    assert net["R1"].value == "投产状态 *"
    assert net["A1"].fill.start_color.rgb == "001D4ED8"
    assert net["B1"].fill.start_color.rgb == "001D4ED8"
    assert net["C1"].fill.start_color.rgb == "001E293B"
    assert net["A1"].font.color.rgb == "00FFFFFF"
    # Exactly 1 concise example row (row 2)
    assert net.max_row == 2
    assert net['K2'].value in (None, '') and net['L2'].value in (None, '')

    srv = workbook["服务器"]
    assert srv["A1"].value == "资产编号 *"
    assert srv["B1"].value == "管理IP *"
    assert srv["T1"].value == "录入来源 *"
    assert srv["U1"].value == "投产状态 *"
    assert srv.max_row == 2
    assert srv['O2'].value in (None, '') and srv['P2'].value in (None, '')

    # Plain-text example in 管理入口 (no volatile formula cache loss)
    mgmt = workbook["管理入口"]
    assert [cell.value for cell in mgmt[1]] == [
        "资产编号", "主机名", "管理协议（SSH/NETCONF/HTTP/HTTPS/NONE）", "端口（可留空自动默认）",
        "登录路径（Web填写，如 /login）", "是否启用", "凭据模式（默认继承资产）", "绑定凭据（推荐）",
        "绑定特权凭据（推荐）", "备注（填写场景）",
    ]
    assert mgmt.max_row == 2
    assert mgmt["A2"].value == "SRV-DC01-001"
    assert not str(mgmt["A2"].value).startswith("=")

    assert workbook["远程桌面"].max_row == 2
    assert workbook["Telemetry采集"].max_row == 2

    instructions = workbook["填写说明"]
    assert instructions.max_row <= 12


def test_static_asset_import_template_field_requirements_and_structure():
    template_path = Path(__file__).resolve().parents[3] / "public" / "templates" / "asset_import_template.xlsx"
    workbook = load_workbook(template_path, data_only=False)

    _assert_asset_import_field_requirements(workbook)
    assert len(workbook["网络设备"].data_validations.dataValidation) >= 6
    assert len(workbook["服务器"].data_validations.dataValidation) >= 6
    assert "NetworkVendors" in workbook.defined_names
    assert "NetworkPlatforms" in workbook.defined_names


def _insert_credential(
    credential_id: str,
    name: str,
    credential_type: str,
    community: str = "",
    *,
    username: str = "",
    security_level: str = "authPriv",
    auth_protocol: str = "SHA",
    auth_password: str = "",
    priv_protocol: str = "AES",
    priv_password: str = "",
) -> None:
    with get_db_connection() as conn:
        conn.execute(
            """INSERT INTO credentials (
                   id, credential_name, credential_type, username, snmp_community,
                   snmp_security_level, snmp_auth_protocol, snmp_auth_password,
                   snmp_priv_protocol, snmp_priv_password, created_at
               ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                credential_id,
                name,
                credential_type,
                username,
                encrypt_credential(community) if community else "",
                security_level,
                auth_protocol,
                encrypt_credential(auth_password) if auth_password else "",
                priv_protocol,
                encrypt_credential(priv_password) if priv_password else "",
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        conn.commit()


def test_asset_import_template_lists_complete_snmpv2_and_snmpv3_profiles(isolated_db):
    _insert_credential("cred-template-v2", "template-snmp-v2", "snmpv2", "test-community")
    _insert_credential("cred-template-v2-formula", "=1+1", "snmpv2", "test-community")
    _insert_credential("cred-template-v2-empty", "template-snmp-v2-empty", "snmpv2")
    _insert_credential(
        "cred-template-v3", "template-snmp-v3", "snmpv3",
        username="snmp-user", security_level="authPriv", auth_password="auth-secret", priv_password="priv-secret",
    )
    _insert_credential(
        "cred-template-v3-incomplete", "template-snmp-v3-incomplete", "snmpv3",
        username="snmp-user", security_level="authPriv", auth_password="auth-secret",
    )
    _insert_credential(
        "cred-template-v3-bad-algorithm", "template-snmp-v3-bad-algorithm", "snmpv3",
        username="snmp-user", security_level="authPriv", auth_protocol="SHA-1024",
        auth_password="auth-secret", priv_password="priv-secret",
    )
    _insert_credential("cred-template-ssh", "template-ssh-only", "ssh_password")

    response = assets.download_asset_import_template(_user={"role": "Operator"})

    assert response.media_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert response.headers["Cache-Control"] == "no-store"
    workbook = load_workbook(BytesIO(response.body), data_only=False)
    _assert_asset_import_field_requirements(workbook)

    network = workbook["网络设备"]
    helper = workbook["_SNMPCredentials"]
    assert helper.sheet_state == "hidden"
    names = [helper.cell(row=row, column=1).value for row in range(2, helper.max_row + 1)]
    assert names == sorted(names, key=str.casefold)
    assert "template-snmp-v2" in names
    assert "template-snmp-v2-empty" not in names
    assert "template-snmp-v3" in names
    assert "template-snmp-v3-incomplete" not in names
    assert "template-snmp-v3-bad-algorithm" not in names
    assert "template-ssh-only" not in names

    formula_name = next(cell for cell in helper["A"] if cell.value == "=1+1")
    assert formula_name.data_type == "s"
    assert workbook.defined_names["SNMPCredentialNames"].attr_text == (
        f"'_SNMPCredentials'!$A$2:$A${helper.max_row}"
    )
    validations = network.data_validations.dataValidation
    snmp_validation = next(validation for validation in validations if "P2:P2000" in str(validation.sqref))
    assert snmp_validation.formula1 == f"='_SNMPCredentials'!$A$2:$A${helper.max_row}"
    assert snmp_validation.allow_blank is True
    assert snmp_validation.showErrorMessage is True


def test_asset_import_template_without_snmp_profiles_keeps_optional_column(isolated_db):
    with get_db_connection() as conn:
        conn.execute("DELETE FROM credentials WHERE LOWER(COALESCE(credential_type, '')) IN ('snmpv2', 'snmpv3')")
        conn.commit()

    response = assets.download_asset_import_template(_user={"role": "Operator"})
    workbook = load_workbook(BytesIO(response.body), data_only=False)

    assert "_SNMPCredentials" not in workbook.sheetnames
    assert "SNMPCredentialNames" not in workbook.defined_names
    _assert_asset_import_field_requirements(workbook)
    network = workbook["网络设备"]
    assert network["P1"].value == "SNMP凭据名称（选填）"
    assert not any("P2:P2000" in str(validation.sqref) for validation in network.data_validations.dataValidation)


def test_asset_import_template_excludes_reserved_site_from_sample_and_dropdown(isolated_db):
    with get_db_connection() as conn:
        if not conn.execute("SELECT 1 FROM sites WHERE id = ?", ("site-default",)).fetchone():
            conn.execute(
                """INSERT INTO sites (id, site_code, site_name, status, tenant_id)
                   VALUES (?, ?, ?, ?, ?)""",
                ("site-default", "DEFAULT_SITE", "Default Site", "active", "tenant-default"),
            )
        conn.execute(
            """INSERT INTO sites (id, site_code, site_name, status, tenant_id)
               VALUES (?, ?, ?, ?, ?)""",
            ("site-template-business", "SITE-TEMPLATE-BUSINESS", "WH-DC-01", "active", "tenant-default"),
        )
        conn.commit()

    response = assets.download_asset_import_template(_user={"role": "Operator"})
    workbook = load_workbook(BytesIO(response.body), data_only=False)
    network = workbook["网络设备"]
    server = workbook["服务器"]

    assert network["J2"].value == "WH-DC-01"
    assert server["N2"].value == "WH-DC-01"

    site_validation = next(
        validation for validation in network.data_validations.dataValidation
        if "J2:J2000" in str(validation.sqref)
    )
    site_range = site_validation.formula1.lstrip("=").split("!", 1)[1].replace("$", "")
    min_col, min_row, max_col, max_row = range_boundaries(site_range)
    site_options = [
        workbook["_Lists"].cell(row=row, column=min_col).value
        for row in range(min_row, max_row + 1)
    ]
    assert site_options == ["WH-DC-01"]
