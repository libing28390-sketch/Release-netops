"""P2-01: physical/logical/unknown interface classification (doc ch.2.4).

classify_interface_category() is additive: interface_type() itself (and its
historical "physical" default for unrecognized names, which many callers
depend on) is intentionally left untouched.
"""

from __future__ import annotations

import pytest

from services.normalizers.common import classify_interface_category, interface_type


@pytest.mark.parametrize(
    "name,expected",
    [
        ("GigabitEthernet0/0/1", "physical"),
        ("TenGigE0/1", "physical"),
        ("Eth1/1", "physical"),
        ("FastEthernet0/1", "physical"),
        ("Serial0/0/0", "physical"),
        ("Loopback0", "logical"),
        ("Vlanif100", "logical"),
        ("Tunnel0", "logical"),
        ("Eth-Trunk1", "logical"),
        ("GigabitEthernet0/0/1.100", "logical"),  # sub_interface
    ],
)
def test_classify_interface_category_known_names(name, expected):
    assert classify_interface_category(name) == expected


@pytest.mark.parametrize("name", ["Foo0/1", "WeirdVendorPort3", "xyz-port-7"])
def test_classify_interface_category_unrecognized_name_is_unknown_not_physical(name):
    """The doc's core P2-01 requirement: an unrecognized name must never be
    silently reported as physical."""
    assert classify_interface_category(name) == "unknown"


def test_interface_type_default_behavior_is_unchanged():
    """classify_interface_category() must be purely additive -- the existing
    interface_type() default for unmatched names stays 'physical' so every
    caller that already depends on it keeps today's exact behavior."""
    assert interface_type("WeirdVendorPort3") == "physical"
