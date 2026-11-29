"""DigiKey enrichment against a fake client. Responses follow the Product Information v4 schema
(Product, ProductVariations, StandardPricing, QuantityAvailableforPackageType...).
Run: uv run --project server pytest extractor"""
import copy
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import recd_digikey as dk  # noqa: E402
import recd_extract as rx  # noqa: E402
from recd.model import Part as ImportPart  # noqa: E402  (the server's import validation)


def variation(pn, package, stock, breaks, marketplace=False, moq=1):
    return {"DigiKeyProductNumber": pn, "PackageType": {"Id": 1, "Name": package}, "MarketPlace": marketplace,
            "QuantityAvailableforPackageType": stock, "MinimumOrderQuantity": moq,
            "StandardPricing": [{"BreakQuantity": q, "UnitPrice": p, "TotalPrice": q * p} for q, p in breaks]}


DRV = {
    "ManufacturerProductNumber": "DRV8874PWPR",
    "Manufacturer": {"Id": 296, "Name": "Texas Instruments"},
    "Description": {"ProductDescription": "IC MTR DRV BIPOLR 4.5-37V 16HTSSOP",
                    "DetailedDescription": "Bipolar Motor Driver Power MOSFET Parallel 16-HTSSOP"},
    "DatasheetUrl": "//www.ti.com/lit/ds/symlink/drv8874.pdf",
    "QuantityAvailable": 12000,
    "ProductStatus": {"Id": 0, "Status": "Active"},
    "ProductVariations": [
        variation("296-DRV8874PWPRTR-ND", "Tape & Reel (TR)", 6000, [(2000, 1.9)]),
        variation("296-DRV8874PWPRCT-ND", "Cut Tape (CT)", 5400, [(10, 3.21), (1, 4.5), (100, 2.4), (10, 3.21)]),
        variation("296-DRV8874PWPRDKR-ND", "Digi-Reel®", 5400, [(1, 4.5)]),
    ],
}


class FakeClient:
    def __init__(self, products=None, searches=None, fail=None):
        self.products, self.searches, self.fail = products or {}, searches or {}, fail
        self.asked = []
        self.calls = 0

    def product(self, number):
        self.asked.append(number)
        if self.fail:
            raise dk.DigiKeyError(self.fail)
        return copy.deepcopy(self.products.get(number.upper()))

    def keyword(self, keywords, limit=10):
        self.asked.append(f"search:{keywords}")
        return copy.deepcopy(self.searches.get(keywords, {}))


def make_part(ref="U1", value="DRV8874PWPR", lib_id="PMIC_MotorDriver:DRV8874PWPR", **kw):
    c = rx.Comp(project="p", ref=ref, value=value, footprint="Package_SO:HTSSOP-16", lib_id=lib_id, datasheet="",
                description=kw.pop("description", "H-Bridge Motor Driver"), fields={}, dnp=False, excluded=False, **kw)
    projects = {"p": rx.Project(id="p", name="P", ref=None, dir="x", schematic="x.kicad_sch")}
    [grouped] = rx.group_parts([c], {"skipped": []})
    return rx.build_part(grouped, projects)


def notes(part):
    return " ".join(t for _, t in part["_notes"])


def test_pick_variation_prefers_cut_tape_and_skips_marketplace():
    prod = {"ProductVariations": [variation("A-ND", "Cut Tape (CT)", 5, [(1, 1)], marketplace=True),
                                  variation("B-ND", "Tape & Reel (TR)", 5, [(1, 1)]),
                                  variation("C-ND", "Cut Tape (CT)", 5, [(1, 1)])]}
    assert dk.pick_variation(prod, None)["DigiKeyProductNumber"] == "C-ND"
    prod = {"ProductVariations": [variation("B-ND", "Tube", 5, [(1, 1)]), variation("D-ND", "Bulk", 5, [(1, 1)])]}
    assert dk.pick_variation(prod, "d-nd")["DigiKeyProductNumber"] == "D-ND"


def test_price_breaks_sorted_without_repeats():
    assert dk.price_breaks(DRV["ProductVariations"][1]) == [[1, 4.5], [10, 3.21], [100, 2.4]]


def test_value_mpn_is_confirmed_and_tape_and_reel_becomes_cut_tape():
    part = make_part(dk_pn="296-DRV8874PWPRTR-ND")
    assert part["_mpn_source"] == "value in DigiKey PN"
    client = FakeClient({"296-DRV8874PWPRTR-ND": DRV})
    report = {}
    dk.enrich([part], client, report)
    assert report["digikey"]["found"] == [part["id"]]
    assert part["mpn"] == "DRV8874PWPR" and part["manufacturer"] == "Texas Instruments"
    assert part["digikey"]["pn"] == "296-DRV8874PWPRCT-ND" and part["digikey"]["packaging"] == "Cut tape"
    assert part["digikey"]["stock"] == 5400 and part["digikey"]["price_breaks"][0] == [1, 4.5]
    assert part["datasheet"] == "https://www.ti.com/lit/ds/symlink/drv8874.pdf"
    assert "Check the orderable suffix" not in notes(part) and "tape & reel DigiKey PN" not in notes(part)
    assert "The schematic lists 296-DRV8874PWPRTR-ND; this is the Cut tape version." in notes(part)
    # and the result passes the server's import validation
    out = rx.finish(part)
    out.pop("_main")
    out |= {"library": {}, "previews": {}}
    ImportPart.model_validate_json(json.dumps(out))


def test_missing_mpn_comes_from_digikey():
    part = make_part(ref="D6", value="GREEN", lib_id="Device:LED", dk_pn="350-5991180147FCT-ND", description="LED")
    assert part["_mpn_source"] == "" and part["mpn"] == "GREEN"
    led = {"ManufacturerProductNumber": "5991180147F", "Manufacturer": {"Name": "Dialight"},
           "Description": {"DetailedDescription": "Green 565nm LED Indication - Discrete 2V 0805"},
           "ProductStatus": {"Status": "Active"},
           "ProductVariations": [variation("350-5991180147FCT-ND", "Cut Tape (CT)", 900, [(1, 0.5)])]}
    dk.enrich([part], FakeClient({"350-5991180147FCT-ND": led}), {})
    assert part["mpn"] == "5991180147F" and part["manufacturer"] == "Dialight"
    assert part["description"] == "Green 565nm LED Indication - Discrete 2V 0805"   # "LED" was too thin to keep
    assert "No MPN in the schematic" not in notes(part) and "MPN from DigiKey" in notes(part)


def test_schematic_mpn_that_disagrees_with_digikey_is_flagged_not_changed():
    part = make_part(mpn="DRV8873PWPR", dk_pn="296-DRV8874PWPRCT-ND")
    report = {}
    dk.enrich([part], FakeClient({"296-DRV8874PWPRCT-ND": DRV}), report)
    assert part["mpn"] == "DRV8873PWPR"
    assert "DigiKey says 296-DRV8874PWPRCT-ND is DRV8874PWPR, not DRV8873PWPR" in notes(part)
    assert report["digikey"]["mismatch"] == [part["id"]]


def test_config_overrides_win():
    part = make_part(dk_pn="296-DRV8874PWPRCT-ND")
    rx.apply_overrides(part, {"manufacturer": "TI", "description": "My words"})
    dk.enrich([part], FakeClient({"296-DRV8874PWPRCT-ND": DRV}), {})
    assert part["manufacturer"] == "TI" and part["description"] == "My words"


def test_obsolete_parts_get_a_note():
    old = copy.deepcopy(DRV) | {"ProductStatus": {"Id": 4, "Status": "Obsolete"}}
    part = make_part(dk_pn="296-DRV8874PWPRCT-ND")
    report = {}
    dk.enrich([part], FakeClient({"296-DRV8874PWPRCT-ND": old}), report)
    assert "DigiKey status: Obsolete." in notes(part) and report["digikey"]["status"] == [part["id"]]


def test_mpn_without_digikey_pn_uses_exact_keyword_match():
    part = make_part(value="LTC4368CMS-1-PBF", lib_id="LTC4368:LTC4368CMS-1-PBF")
    ltc = {"ManufacturerProductNumber": "LTC4368CMS-1#PBF", "Manufacturer": {"Name": "Analog Devices Inc."},
           "ProductStatus": {"Status": "Active"},
           "ProductVariations": [variation("505-LTC4368CMS-1#PBF-ND", "Tube", 120, [(1, 9.1)])]}
    search = {"ExactMatches": [ltc], "Products": [ltc], "ProductsCount": 1}
    client = FakeClient({"505-LTC4368CMS-1#PBF-ND": ltc}, {"LTC4368CMS-1-PBF": search})
    dk.enrich([part], client, {})
    assert client.asked == ["LTC4368CMS-1-PBF", "search:LTC4368CMS-1-PBF", "505-LTC4368CMS-1#PBF-ND"]
    assert part["mpn"] == "LTC4368CMS-1#PBF" and part["digikey"]["pn"] == "505-LTC4368CMS-1#PBF-ND"
    assert part["digikey"]["packaging"] == "Tube"


def test_generic_mpn_with_several_makers_is_left_alone():
    part = make_part(ref="Q1", value="2N7002", lib_id="Transistor_FET:2N7002")
    search = {"Products": [{"ManufacturerProductNumber": "2N7002", "Manufacturer": {"Name": m}}
                           for m in ("onsemi", "Nexperia USA Inc.", "Diodes Incorporated")]}
    report = {}
    dk.enrich([part], FakeClient(searches={"2N7002": search}), report)
    assert part["digikey"] is None and report["digikey"]["ambiguous"] == [part["id"]]
    assert "DigiKey has 3 makers of 2N7002, e.g. 2N7002 (onsemi); 2N7002 (Nexperia USA Inc.); 2N7002 (Diodes Incorporated)" in notes(part)
    assert "orderable suffix" not in notes(part)


def test_near_matches_are_listed_when_there_is_no_exact_mpn():
    part = make_part(ref="U2", value="INA238", lib_id="Sensor_Energy:INA238")
    search = {"Products": [{"ManufacturerProductNumber": m, "Manufacturer": {"Name": "Texas Instruments"}}
                           for m in ("INA238AIDGSR", "INA238AIDGST", "INA228AIDGSR")]}
    report = {}
    dk.enrich([part], FakeClient(searches={"INA238": search}), report)
    assert report["digikey"]["not_found"] == [part["id"]]
    assert "Close matches: INA238AIDGSR, INA238AIDGST (Texas Instruments)." in notes(part)


def test_out_of_stock_note_gives_the_lead_time():
    gone = copy.deepcopy(DRV) | {"ManufacturerLeadWeeks": "26"}
    for v in gone["ProductVariations"]:
        v["QuantityAvailableforPackageType"] = 0
    part = make_part(dk_pn="296-DRV8874PWPRCT-ND")
    dk.enrich([part], FakeClient({"296-DRV8874PWPRCT-ND": gone}), {})
    assert part["digikey"]["stock"] == 0
    assert "Out of stock at DigiKey; manufacturer lead time 26 weeks." in notes(part)


def test_not_found_and_errors():
    part = make_part(dk_pn="NOPE-ND")
    report = {}
    dk.enrich([part], FakeClient(), report)
    assert report["digikey"]["not_found"] == [part["id"]] and "Not found at DigiKey (NOPE-ND)." in notes(part)
    part = make_part(dk_pn="296-DRV8874PWPRCT-ND")
    report = {}
    dk.enrich([part], FakeClient(fail="403 not subscribed"), report)
    assert report["digikey"]["error"] == "403 not subscribed" and part["digikey"].get("stock") is None


def test_credentials_file(tmp_path, monkeypatch):
    monkeypatch.delenv("DIGIKEY_CLIENT_ID", raising=False)
    monkeypatch.delenv("DIGIKEY_CLIENT_SECRET", raising=False)
    f = tmp_path / "dk.env"
    f.write_text("# comment\nDIGIKEY_CLIENT_ID=abc\nDIGIKEY_CLIENT_SECRET='xyz'\n")
    assert dk.load_credentials(str(f)) == ("abc", "xyz")
    assert dk.load_credentials(str(tmp_path / "missing.env")) is None
    monkeypatch.setenv("DIGIKEY_CLIENT_ID", "env-id")
    monkeypatch.setenv("DIGIKEY_CLIENT_SECRET", "env-secret")
    assert dk.load_credentials(str(f)) == ("env-id", "env-secret")


def test_parts_marked_digikey_false_are_left_as_the_schematic_has_them():
    part = make_part(ref="Q1", value="2N7002", lib_id="Transistor_FET:2N7002")
    rx.apply_overrides(part, {"digikey": False})
    client = FakeClient()
    report = {}
    dk.enrich([part], client, report)
    assert client.asked == [] and part["mpn"] == "2N7002" and part["digikey"] is None
    assert notes(part) == "" and report["digikey"]["not_found"] == []
