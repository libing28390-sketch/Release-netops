"""Allow H3C Comware ICMP bindings in the WAN NQA collector."""

VERSION = 369
NAME = "wan_nqa_h3c_adapter"


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("WAN NQA results require PostgreSQL")
    cursor.execute("ALTER TABLE wan_nqa_bindings DROP CONSTRAINT IF EXISTS wan_nqa_bindings_adapter_check")
    cursor.execute("""
        ALTER TABLE wan_nqa_bindings ADD CONSTRAINT wan_nqa_bindings_adapter_check
            CHECK (adapter IN ('huawei_icmp', 'h3c_icmp', 'cisco_echo'))
    """)
