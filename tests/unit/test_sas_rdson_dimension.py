"""SAS mosfet onResistance is a PEAS dimensionWithTolerance (SAS rdson-dwt, Alf 2026-12-27).

The printed typical goes in ``nominal``, the guaranteed limit in ``maximum``; an unqualified
value is ``{"maximum": r}`` (D1). Selector and cross-reference resolve the MAXIMUM first (D4),
the testbench stamps a reference-design figure as ``{"nominal": r}``, and an object with no
bound raises naming the part.
"""
from __future__ import annotations

from typing import Any

import pytest

from heaviside.catalogue.selector import Mosfet
from heaviside.librarian import auditor as au
from heaviside.librarian.datasheet.enrich import enrich_from_text
from heaviside.librarian.datasheet.extract import extract_params
from heaviside.librarian.fetcher import convert as cv
from heaviside.librarian.fetcher import from_datasheet as fd
from heaviside.pipeline.crossref_pipeline import _summarize_candidate
from heaviside.pipeline.re_testbench import _override_mosfet_ron

_HEADER = ["Parameter", "Symbol", "Test conditions", "Min", "Typ", "Max", "Unit"]
_RDS = "Drain-Source On-Resistance"


def _table(*rows: list[str | None]) -> list[list[str | None]]:
    return [["Electrical Characteristics"], _HEADER, *rows]


def _rds_table(typ: str | None, maximum: str | None) -> list[list[str | None]]:
    return _table([_RDS, "RDS(on)", "VGS = 10 V, ID = 20 A", None, typ, maximum, "mΩ"])


def _mosfet(rds: Any, *, mpn: str = "M1") -> dict[str, Any]:
    elec: dict[str, Any] = {"drainSourceVoltage": 100.0, "continuousDrainCurrent": 30.0}
    if rds is not None:
        elec["onResistance"] = rds
    return {
        "semiconductor": {
            "mosfet": {
                "manufacturerInfo": {
                    "name": "ACME",
                    "reference": mpn,
                    "status": "production",
                    "datasheetUrl": "https://example.invalid",
                    "datasheetInfo": {
                        "electrical": elec,
                        "part": {"partNumber": mpn, "subType": "nChannel", "case": "TO-220"},
                    },
                }
            }
        }
    }


# Datasheet table extractor


def test_extract_max_only_goes_in_maximum() -> None:
    params = extract_params([_rds_table(None, "4.5 mΩ")], category="mosfets")
    assert params["onResistance"] == {"maximum": pytest.approx(4.5e-3)}


def test_extract_typ_and_max() -> None:
    params = extract_params([_rds_table("3.7 mΩ", "4.5 mΩ")], category="mosfets")
    assert params["onResistance"] == {
        "nominal": pytest.approx(3.7e-3),
        "maximum": pytest.approx(4.5e-3),
    }


def test_extract_typ_only_is_nominal() -> None:
    params = extract_params([_rds_table("3.7 mΩ", None)], category="mosfets")
    assert params["onResistance"] == {"nominal": pytest.approx(3.7e-3)}


def test_extract_unqualified_value_is_maximum() -> None:
    table = [["Electrical Characteristics"], [_RDS, "RDS(on)", "20 mΩ"]]
    params = extract_params([table], category="mosfets")
    assert params["onResistance"] == {"maximum": pytest.approx(0.020)}


def test_enrich_summary_takes_the_maximum() -> None:
    out = enrich_from_text("M1", "mosfet", "", tables=[_rds_table("3.7 mΩ", "4.5 mΩ")])
    assert out["rds_on"] == pytest.approx(4.5e-3)


# Auditor


@pytest.mark.parametrize("bad", [{}, {"nominal": None}])
def test_auditor_empty_object_raises_naming_the_part(bad: dict[str, Any]) -> None:
    # The auditor's mosfet envelope is {"mosfet": ...} (as in test_librarian_auditor).
    component = _mosfet(bad, mpn="MX")["semiconductor"]
    with pytest.raises(au.DimensionWithoutValueError) as exc:
        au.audit_component(component, "mosfets")
    assert exc.value.mpn == "MX"
    assert exc.value.field == "onResistance"


# Catalogue selector and cross-reference


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ({"nominal": 3.7e-3, "maximum": 4.5e-3}, 4.5e-3),
        ({"maximum": 4.5e-3}, 4.5e-3),
        ({"nominal": 3.7e-3}, 3.7e-3),
    ],
)
def test_selector_and_crossref_resolve_maximum_first(
    value: dict[str, float], expected: float
) -> None:
    m = Mosfet.from_envelope(_mosfet(value))
    assert m is not None
    assert m.rds_on == pytest.approx(expected)
    assert _summarize_candidate(_mosfet(value), "mosfet")["rds_on"] == pytest.approx(expected)


def test_selector_and_crossref_absent_value_is_absent() -> None:
    assert Mosfet.from_envelope(_mosfet(None)) is None
    assert _summarize_candidate(_mosfet(None), "mosfet")["rds_on"] is None


@pytest.mark.parametrize("bad", [{}, {"nominal": None}, {"maximum": []}])
def test_selector_malformed_object_raises_naming_the_part(bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="BADFET"):
        Mosfet.from_envelope(_mosfet(bad, mpn="BADFET"))


@pytest.mark.parametrize("bad", [{}, {"nominal": None}, {"maximum": []}])
def test_crossref_malformed_object_raises_naming_the_part(bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="BADFET"):
        _summarize_candidate(_mosfet(bad, mpn="BADFET"), "mosfet")


# Writers


def test_testbench_writes_a_nominal_and_drops_the_part_maximum() -> None:
    component = {"data": _mosfet({"nominal": 3.7e-3, "maximum": 4.5e-3})}
    tas = {"topology": {"stages": [{"circuit": {"components": [component]}}]}}
    assert _override_mosfet_ron(tas, 0.012) == 1
    info = component["data"]["semiconductor"]["mosfet"]["manufacturerInfo"]
    assert info["datasheetInfo"]["electrical"]["onResistance"] == {"nominal": 0.012}


_DIGIKEY_PARAMETERS = {
    "Drain to Source Voltage (Vdss)": "100 V",
    "Rds On (Max) @ Id, Vgs": "20 mOhm @ 10A, 10V",
    "Current - Continuous Drain (Id) @ 25°C": "30A",
    "Gate Charge (Qg) @ Vgs": "45 nC",
    "Output Capacitance (Coss) @ Vds, Vgs": "230 pF",
    "Vgs(th) (Max) @ Id": "4 V",
}


def _distributor_payload(key: str) -> dict[str, Any]:
    name_key, value_key = (
        ("Parameter", "Value") if key == "Parameters" else ("AttributeName", "AttributeValue")
    )
    return {
        "ManufacturerPartNumber": "M1",
        "Manufacturer": {"Value": "ACME"} if key == "Parameters" else "ACME",
        "Description": "MOSFET N-CH 100V 30A",
        key: [{name_key: n, value_key: v} for n, v in _DIGIKEY_PARAMETERS.items()],
    }


@pytest.mark.parametrize(
    ("convert", "key"),
    [
        (cv.convert_digikey_to_tas_mosfet, "Parameters"),
        (cv.convert_mouser_to_tas_mosfet, "ProductAttributes"),
    ],
)
def test_distributor_rds_on_max_goes_in_maximum(convert: Any, key: str) -> None:
    env = convert(_distributor_payload(key))
    info = env["semiconductor"]["mosfet"]["manufacturerInfo"]["datasheetInfo"]
    assert info["electrical"]["onResistance"] == {"maximum": pytest.approx(0.020)}


def test_datasheet_reading_record_stores_the_maximum() -> None:
    sheet = "V(BR)DSS 100 V  ID 64 A  RDS(on) max 4.5 mOhm  Qg 117 nC"
    verbatim = {
        "drainSourceVoltage": (100.0, "100 V"),
        "continuousDrainCurrent": (64.0, "64 A"),
        "onResistance": (0.0045, "4.5 mOhm"),
    }
    env, _ = fd._BUILDERS["mosfet"](
        {}, "M1", "Infineon", "https://www.infineon.com/x.pdf", "www.infineon.com",
        sheet, verbatim,
    )
    info = env["semiconductor"]["mosfet"]["manufacturerInfo"]["datasheetInfo"]
    assert info["electrical"]["onResistance"] == {"maximum": 0.0045}
    fd._shape_electrical("mosfets", info["electrical"])
    assert info["electrical"]["onResistance"] == {"maximum": 0.0045}


# Generated types


def test_generated_mosfet_parses_an_rds_on_dimension() -> None:
    from heaviside.types._generated.sas.mosfet import MOSFETElectricalBase

    m = MOSFETElectricalBase.from_dict(
        {"drainSourceVoltage": 100.0, "onResistance": {"nominal": 2.8, "maximum": 3.4}}
    )
    assert m.on_resistance.maximum == 3.4
    assert m.to_dict()["onResistance"] == {"nominal": 2.8, "maximum": 3.4}
