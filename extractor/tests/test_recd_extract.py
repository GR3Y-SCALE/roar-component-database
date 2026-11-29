"""Tests for the extractor's matching rules. Run: uv run --project server pytest extractor"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import recd_extract as rx  # noqa: E402


@pytest.mark.parametrize("pn, family, packaging", [
    ("296-DRV8874PWPRCT-ND", "296-DRV8874PWPR", "Cut tape"),
    ("296-TCAN3414DDFRTR-ND", "296-TCAN3414DDFR", "Tape & reel"),
    ("AP63203WU-7DIDKR-ND", "AP63203WU-7DI", "Digi-Reel"),
    ("1016-1816-1-ND", "1016-1816", "Cut tape"),
    ("160-1436-2-ND", "160-1436", "Tape & reel"),
    ("609-3819-ND", "609-3819", None),
    ("13-SMD1812B050TF/30TR-ND", "13-SMD1812B050TF/30", "Tape & reel"),
    ("12401610e4#2act-nd", "12401610E4#2A", "Cut tape"),
])
def test_dk_family(pn, family, packaging):
    assert rx.dk_family(pn) == (family, packaging)


def test_cut_tape_and_reel_pns_are_one_family():
    assert rx.dk_family("1655-DSS14UCT-ND")[0] == rx.dk_family("1655-DSS14UTR-ND")[0]
    assert rx.dk_family("497-6632-1-ND")[0] == rx.dk_family("497-6632-2-ND")[0]


@pytest.mark.parametrize("value, expect", [
    ("DRV8874PWPR", True), ("ABM8-272-T3", True), ("SM03B-SRSS-TB", True),
    ("10k", False), ("100nF", False), ("4.7uF", False), ("1k3", False), ("470R", False),
    ("GREEN", False), ("~", False), ("Resistor 10k 0603", False), ("PESD1", True),
])
def test_looks_like_pn(value, expect):
    assert rx.looks_like_pn(value) is expect


def test_compress_refs():
    assert rx.compress_refs(["U3", "U1", "U2", "U7", "U8"]) == "U1–U3, U7, U8"
    assert rx.compress_refs(["C2", "C3", "C6", "C7"]) == "C2, C3, C6, C7"
    assert rx.compress_refs(["3V3_IND1", "CRX1", "VIN_IND1"]) == "3V3_IND1, CRX1, VIN_IND1"


def test_package_of_ignores_pad_variants():
    a = rx.package_of("Resistor_SMD:R_0603_1608Metric_Pad0.98x0.95mm_HandSolder")
    assert a == rx.package_of("Resistor_SMD:R_0603_1608Metric") == "R_0603_1608Metric"
    assert rx.package_of("Capacitor_SMD:C_0402_1005Metric_small") == "C_0402_1005Metric"


def comp(ref, value="", lib_id="", footprint="", **kw):
    return rx.Comp(project="p", ref=ref, value=value, footprint=footprint, lib_id=lib_id, datasheet="",
                   description=kw.pop("description", ""), fields={}, dnp=False, excluded=False, **kw)


@pytest.mark.parametrize("c, expect", [
    (comp("R1", "10k", "Device:R"), ("Passive", "Resistor")),
    (comp("C1", "100n", "Capacitor:C_100n_50V_0603"), ("Passive", "Capacitor")),
    (comp("3V3_IND1", "LTST-C190KRKT", "Device:LED"), ("Discrete", "LED")),
    (comp("STATUS1", "16347", "LED:WS2812B"), ("Active", "Addressable LED")),
    (comp("D8", "SM712_SOT23", "Diode:SM712_SOT23"), ("Discrete", "TVS / ESD")),
    (comp("D4", "DSS14UTR", "Device:D_Schottky"), ("Discrete", "Diode")),
    (comp("Q1", "2N7002", "Transistor_FET:2N7002"), ("Discrete", "MOSFET")),
    (comp("J1", "~", "ComponentLibrary:anytek_plug_terminal", "ConnectorsOther:Tensility_M8_Socket_4P_Shielded_A"),
     ("Connector", "Circular")),
    (comp("J3", "USB_C_Receptacle", "Connector:USB_C_Receptacle", "Connector_USB:USB_C_Receptacle_Amphenol"),
     ("Connector", "USB")),
    (comp("SW1", "219-4LPSTR", "component_library:4_DIP"), ("Electromechanical", "DIP switch")),
    (comp("U3", "AS5600", "component_library:AS5600", description="Magnetic angle sensor"), ("Active", "Sensor")),
    (comp("U2", "TCAN3414", "component_library:TCAN3414DDFR"), ("Active", "Interface")),
    (comp("U1", "DRV8874PWPR", "PMIC_MotorDriver:DRV8874PWPR"), ("Active", "Motor driver")),
])
def test_classify(c, expect):
    assert rx.classify(c) == expect


def test_boards_without_an_mpn_borrow_it_through_the_digikey_family():
    smol = comp("D1", "DSS14UTR", "Device:D_Schottky", mpn="DSS14U", dk_pn="1655-DSS14UTR-ND")
    enc = comp("D4", "DSS14UTR", "Device:D_Schottky", dk_pn="1655-DSS14UCT-ND")
    enc.project = "enc"
    report = {"skipped": []}
    parts = rx.group_parts([smol, enc], report)
    assert len(parts) == 1 and parts[0].mpn == "DSS14U" and len(parts[0].comps) == 2


def test_value_counts_as_mpn_only_when_the_digikey_pn_contains_it():
    report = {"skipped": []}
    parts = rx.group_parts([comp("U1", "DRV8874PWPR", dk_pn="296-DRV8874PWPRCT-ND"),
                            comp("U9", "RP2350A", dk_pn="2648-SC1509-A4CT-ND"),
                            comp("Q1", "2N7002")], report)
    by_key = {p.key: p for p in parts}
    assert by_key["mpn:DRV8874PWPR"].mpn_source == "value in DigiKey PN"
    assert by_key["dk:2648-SC1509-A4"].mpn == ""
    assert [(c.ref, why) for c, why in report["skipped"]] == [("Q1", "no MPN or DigiKey PN")]


@pytest.mark.parametrize("c, expect", [
    (comp("U1", "LTC4368CMS-1-PBF", "LTC4368:LTC4368CMS-1-PBF"), True),
    (comp("Q1", "2N7002", "Transistor_FET:2N7002"), True),
    (comp("J5", "Conn_01x02", "Connector_Generic:Conn_01x02"), False),   # generic symbol
    (comp("SW1", "SW_DIP_x04", "Switch:SW_DIP_x04"), False),
    (comp("J2", "XT30PW-F", "Connector:Conn_01x02_Socket"), False),     # value doesn't match the symbol
])
def test_value_is_part_number(c, expect):
    assert rx.value_is_part_number(c) is expect


def test_fixes_change_components_and_record_what_they_changed():
    crx = comp("CRX1", "LTST-C190GKT", "Device:LED", mpn="LTST-C190KRKT", dk_pn="160-1436-2-ND")
    crx.project = "smol"
    other = comp("CRX1", "x")   # same ref on another board: left alone
    warnings = rx.apply_fixes([crx, other], [
        {"when": {"project": "smol", "refs": ["CRX1"]}, "mpn": "LTST-C190GKT", "digikey": ""},
        {"when": {"digikey": "609-3819-ND"}, "mpn": "OQ0232510000G"},
        {"when": {"project": "smol", "refs": ["CRX1"]}, "mpn": "LTST-C190GKT"},
    ])
    assert (crx.mpn, crx.dk_pn) == ("LTST-C190GKT", "")
    assert crx.fixes == ["CRX1 mpn was LTST-C190KRKT", "CRX1 digikey was 160-1436-2-ND"]
    assert other.mpn == "" and other.fixes == []
    assert len(warnings) == 2 and "matches no components" in warnings[0] and "changes nothing" in warnings[1]
