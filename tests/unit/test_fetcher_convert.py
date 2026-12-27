"""Tests for ``heaviside.librarian.fetcher.convert``.

Covers:

* :func:`parse_si_value` — happy path, SI prefixes, strict failure
  modes, blank handling.
* :func:`convert_digikey_to_tas_mosfet` — round-trip against a
  representative Wolfspeed SiC payload, technology resolution,
  required-field gap detection (the six SAS electrical fields plus
  manufacturer/MPN), and schema validation via
  :func:`heaviside.librarian.validate_component`.
* :func:`convert_mouser_to_tas_mosfet` — happy path against Mouser's
  ``ProductAttributes`` shape and strict failure on thin Mouser
  records.
"""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any

import pytest

from heaviside.librarian import validate_component
from heaviside.librarian.datasheet.base import IncompleteDatasheetError
from heaviside.librarian.datasheet.jumper import (
    JumperRating,
    PageGeometry,
    jumper_rating_from_pages,
)
from heaviside.librarian.fetcher.base import IncompleteSourceError
from heaviside.librarian.fetcher.convert import (
    convert_digikey_to_tas_capacitor,
    convert_digikey_to_tas_diode,
    convert_digikey_to_tas_igbt,
    convert_digikey_to_tas_magnetic,
    convert_digikey_to_tas_mosfet,
    convert_digikey_to_tas_resistor,
    convert_mouser_to_tas_capacitor,
    convert_mouser_to_tas_diode,
    convert_mouser_to_tas_igbt,
    convert_mouser_to_tas_mosfet,
    convert_mouser_to_tas_resistor,
    parse_si_value,
)

# ---------------------------------------------------------------------------
# parse_si_value
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("100 V", 100.0),
        ("20 mΩ", 0.020),
        ("230 pF", 230e-12),
        ("51 nC", 51e-9),
        ("1.5 µA", 1.5e-6),
        ("1.5 μA", 1.5e-6),  # GREEK SMALL LETTER MU
        ("4 kΩ", 4000.0),
        ("3.3", 3.3),
        ("1,000 V", 1000.0),  # comma thousands separator
        ("-0.5 V", -0.5),
        ("1e3", 1000.0),
    ],
)
def test_parse_si_value_happy(raw: str, expected: float) -> None:
    assert parse_si_value(raw) == pytest.approx(expected, rel=1e-9)


@pytest.mark.parametrize("raw", ["", "  ", None, "-", "—"])
def test_parse_si_value_blank_raises_by_default(raw: Any) -> None:
    with pytest.raises(ValueError, match="empty or sentinel"):
        parse_si_value(raw)


@pytest.mark.parametrize("raw", ["", "-", None])
def test_parse_si_value_blank_allowed(raw: Any) -> None:
    assert math.isnan(parse_si_value(raw, allow_blank=True))


@pytest.mark.parametrize("raw", ["abc", "V", "...", "no-number"])
def test_parse_si_value_unparseable_raises(raw: str) -> None:
    with pytest.raises(ValueError, match="cannot parse"):
        parse_si_value(raw)


# ---------------------------------------------------------------------------
# Digi-Key MOSFET converter
# ---------------------------------------------------------------------------


def _wolfspeed_digikey_payload(**overrides: Any) -> dict[str, Any]:
    """Synthetic Wolfspeed C3M0020075K payload mirroring Digi-Key v3 shape."""
    base: dict[str, Any] = {
        "ManufacturerPartNumber": "C3M0020075K",
        "Manufacturer": {"Value": "Wolfspeed"},
        "DigiKeyPartNumber": "C3M0020075K-ND",
        "ProductStatus": "Active",
        "UnitPrice": 22.50,
        "QuantityAvailable": 1450,
        "PrimaryDatasheet": "https://www.wolfspeed.com/.../C3M0020075K.pdf",
        "ProductUrl": "https://www.digikey.com/en/products/detail/wolfspeed/C3M0020075K/...",
        "Description": {
            "ProductDescription": "MOSFET N-CH 750V 90A TO247-4 SiC",
        },
        "Parameters": [
            {"Parameter": "Drain to Source Voltage (Vdss)", "Value": "750 V"},
            {"Parameter": "Rds On (Max) @ Id, Vgs", "Value": "20 mΩ"},
            {
                "Parameter": "Current - Continuous Drain (Id) @ 25°C",
                "Value": "90 A",
            },
            {"Parameter": "Vgs(th) (Max) @ Id", "Value": "2.5 V"},
            {
                "Parameter": "Output Capacitance (Coss) @ Vds, Vgs",
                "Value": "230 pF",
            },
            {"Parameter": "Gate Charge (Qg) @ Vgs", "Value": "51 nC"},
            {"Parameter": "Supplier Device Package", "Value": "TO-247-4"},
        ],
    }
    base.update(overrides)
    return base


def test_digikey_mosfet_happy_path_validates_against_schema() -> None:
    payload = _wolfspeed_digikey_payload()
    envelope = convert_digikey_to_tas_mosfet(payload)

    # Top-level shape: {"semiconductor": {"mosfet": {...}}}.
    assert set(envelope.keys()) == {"semiconductor"}
    mosfet = envelope["semiconductor"]["mosfet"]
    assert mosfet["manufacturerInfo"]["name"] == "Wolfspeed"
    assert mosfet["manufacturerInfo"]["reference"] == "C3M0020075K"
    assert mosfet["manufacturerInfo"]["status"] == "production"

    part = mosfet["manufacturerInfo"]["datasheetInfo"]["part"]
    assert part["partNumber"] == "C3M0020075K"
    assert part["technology"] == "SiC"
    assert part["subType"] == "nChannel"
    assert part["case"] == "TO-247-4"
    # Proteus put deviceType in part — SAS forbids it.
    assert "deviceType" not in part

    electrical = mosfet["manufacturerInfo"]["datasheetInfo"]["electrical"]
    assert electrical["drainSourceVoltage"] == pytest.approx(750.0)
    assert electrical["onResistance"] == {"maximum": pytest.approx(0.020)}
    assert electrical["continuousDrainCurrent"] == pytest.approx(90.0)
    assert electrical["outputCapacitance"] == pytest.approx(230e-12)
    assert electrical["totalGateCharge"] == pytest.approx(51e-9)
    assert electrical["gateThresholdVoltage"] == {"maximum": pytest.approx(2.5)}

    # And it must satisfy the live SAS mosfet schema.
    validate_component("mosfets", envelope)


def test_digikey_distributor_block_populated() -> None:
    envelope = convert_digikey_to_tas_mosfet(_wolfspeed_digikey_payload())
    dist = envelope["semiconductor"]["mosfet"]["distributorsInfo"]
    assert len(dist) == 1
    assert dist[0]["name"] == "Digi-Key"
    assert dist[0]["reference"] == "C3M0020075K-ND"
    assert dist[0]["cost"]["value"] == pytest.approx(22.50)
    assert dist[0]["cost"]["currency"] == "USD"
    assert dist[0]["quantity"] == 1450


@pytest.mark.parametrize(
    "mpn_hint,description,expected",
    [
        ("C3M0020075K", "MOSFET N-CH 750V 90A SiC", "SiC"),
        ("EPC2052", "GaN HEMT 100V 22A", "GaN"),
        ("IPB017N10N5", "MOSFET N-CH 100V 180A", "Si"),
        ("RANDOM", "", "Si"),  # default
    ],
)
def test_digikey_technology_resolution(
    mpn_hint: str,
    description: str,
    expected: str,
) -> None:
    payload = _wolfspeed_digikey_payload(
        ManufacturerPartNumber=mpn_hint,
        Description={"ProductDescription": description},
    )
    envelope = convert_digikey_to_tas_mosfet(payload)
    assert (
        envelope["semiconductor"]["mosfet"]["manufacturerInfo"]["datasheetInfo"]["part"][
            "technology"
        ]
        == expected
    )


def _drop_param(payload: dict[str, Any], name: str) -> dict[str, Any]:
    payload["Parameters"] = [p for p in payload["Parameters"] if p["Parameter"] != name]
    return payload


@pytest.mark.parametrize(
    "param_to_drop,expected_field",
    [
        ("Drain to Source Voltage (Vdss)", "electrical.drainSourceVoltage"),
        ("Rds On (Max) @ Id, Vgs", "electrical.onResistance"),
        (
            "Current - Continuous Drain (Id) @ 25°C",
            "electrical.continuousDrainCurrent",
        ),
        ("Vgs(th) (Max) @ Id", "electrical.gateThresholdVoltage"),
        (
            "Output Capacitance (Coss) @ Vds, Vgs",
            "electrical.outputCapacitance",
        ),
        ("Gate Charge (Qg) @ Vgs", "electrical.totalGateCharge"),
    ],
)
def test_digikey_missing_required_param_raises(
    param_to_drop: str,
    expected_field: str,
) -> None:
    payload = _drop_param(_wolfspeed_digikey_payload(), param_to_drop)
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_digikey_to_tas_mosfet(payload)
    err = excinfo.value
    assert err.missing_field == expected_field
    assert err.source == "digikey"
    assert err.mpn == "C3M0020075K"


def test_digikey_unparseable_numeric_raises() -> None:
    payload = _wolfspeed_digikey_payload()
    # Inject a garbage Rds(on) value.
    for entry in payload["Parameters"]:
        if entry["Parameter"] == "Rds On (Max) @ Id, Vgs":
            entry["Value"] = "TBD"
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_digikey_to_tas_mosfet(payload)
    assert excinfo.value.missing_field == "electrical.onResistance"
    assert "unparseable" in str(excinfo.value)


def test_digikey_missing_manufacturer_raises() -> None:
    payload = _wolfspeed_digikey_payload(Manufacturer={})
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_digikey_to_tas_mosfet(payload)
    assert excinfo.value.missing_field == "manufacturerInfo.name"


def test_digikey_missing_mpn_raises() -> None:
    payload = _wolfspeed_digikey_payload()
    payload["ManufacturerPartNumber"] = ""
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_digikey_to_tas_mosfet(payload)
    assert excinfo.value.missing_field == "ManufacturerPartNumber"


def test_digikey_lifecycle_status_maps_onto_sas_enum() -> None:
    """ProductStatus maps onto the SAS enum (production/nrnd/obsolete/preview).

    The old converter emitted "discontinued" — a value outside the SAS
    enum, so every non-Active part failed schema validation at insert.
    Distributor-only statuses ("Discontinued at DigiKey") say nothing
    about the manufacturer lifecycle, so status is omitted, not guessed.
    """
    payload = _wolfspeed_digikey_payload(ProductStatus="Obsolete")
    envelope = convert_digikey_to_tas_mosfet(payload)
    assert envelope["semiconductor"]["mosfet"]["manufacturerInfo"]["status"] == "obsolete"

    payload = _wolfspeed_digikey_payload(ProductStatus="Not For New Designs")
    envelope = convert_digikey_to_tas_mosfet(payload)
    assert envelope["semiconductor"]["mosfet"]["manufacturerInfo"]["status"] == "nrnd"

    payload = _wolfspeed_digikey_payload(ProductStatus="Discontinued at DigiKey")
    envelope = convert_digikey_to_tas_mosfet(payload)
    assert "status" not in envelope["semiconductor"]["mosfet"]["manufacturerInfo"]


def test_digikey_alternate_param_label_accepted() -> None:
    """Digi-Key occasionally drops ``@ Id, Vgs`` from the Rds(on) label."""
    payload = _wolfspeed_digikey_payload()
    for entry in payload["Parameters"]:
        if entry["Parameter"] == "Rds On (Max) @ Id, Vgs":
            entry["Parameter"] = "Rds On (Max)"  # newer label variant
    envelope = convert_digikey_to_tas_mosfet(payload)
    assert envelope["semiconductor"]["mosfet"]["manufacturerInfo"]["datasheetInfo"]["electrical"][
        "onResistance"
    ] == {"maximum": pytest.approx(0.020)}


# ---------------------------------------------------------------------------
# Mouser MOSFET converter
# ---------------------------------------------------------------------------


def _mouser_payload(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "ManufacturerPartNumber": "C3M0020075K",
        "Manufacturer": "Wolfspeed",
        "MouserPartNumber": "581-C3M0020075K",
        "Description": "750V 90A SiC MOSFET N-CH TO-247-4",
        "DataSheetUrl": "https://www.wolfspeed.com/.../C3M0020075K.pdf",
        "ProductDetailUrl": "https://www.mouser.com/...",
        "AvailabilityInStock": "150",
        "PriceBreaks": [{"Quantity": 1, "Price": "$22.50", "Currency": "USD"}],
        "ProductAttributes": [
            {"AttributeName": "Drain to Source Voltage (Vdss)", "AttributeValue": "750 V"},
            {"AttributeName": "Rds On (Max) @ Id, Vgs", "AttributeValue": "20 mΩ"},
            {
                "AttributeName": "Current - Continuous Drain (Id) @ 25°C",
                "AttributeValue": "90 A",
            },
            {"AttributeName": "Vgs(th) (Max) @ Id", "AttributeValue": "2.5 V"},
            {
                "AttributeName": "Output Capacitance (Coss) @ Vds, Vgs",
                "AttributeValue": "230 pF",
            },
            {"AttributeName": "Gate Charge (Qg) @ Vgs", "AttributeValue": "51 nC"},
        ],
    }
    base.update(overrides)
    return base


def test_mouser_mosfet_happy_path_validates() -> None:
    envelope = convert_mouser_to_tas_mosfet(_mouser_payload())
    validate_component("mosfets", envelope)
    mosfet = envelope["semiconductor"]["mosfet"]
    assert mosfet["distributorsInfo"][0]["name"] == "Mouser"
    assert mosfet["distributorsInfo"][0]["cost"]["value"] == pytest.approx(22.50)
    assert mosfet["distributorsInfo"][0]["cost"]["currency"] == "USD"
    assert mosfet["distributorsInfo"][0]["quantity"] == 150


def test_mouser_thin_payload_raises_incomplete() -> None:
    """A real-world Mouser row often lacks at least one electrical field."""
    payload = _mouser_payload()
    payload["ProductAttributes"] = [
        p
        for p in payload["ProductAttributes"]
        if p["AttributeName"] != "Output Capacitance (Coss) @ Vds, Vgs"
    ]
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_mouser_to_tas_mosfet(payload)
    assert excinfo.value.source == "mouser"
    assert excinfo.value.missing_field == "electrical.outputCapacitance"


def test_mouser_unparseable_price_raises() -> None:
    payload = _mouser_payload(
        PriceBreaks=[{"Quantity": 1, "Price": "TBD", "Currency": "USD"}],
    )
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_mouser_to_tas_mosfet(payload)
    assert excinfo.value.missing_field == "distributorsInfo.cost"


def test_mouser_missing_manufacturer_raises() -> None:
    payload = _mouser_payload(Manufacturer="")
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_mouser_to_tas_mosfet(payload)
    assert excinfo.value.missing_field == "manufacturerInfo.name"


# ===========================================================================
# Diode converters
# ===========================================================================


def _wolfspeed_diode_digikey(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "ManufacturerPartNumber": "C3D04060A",
        "Manufacturer": {"Value": "Wolfspeed"},
        "DigiKeyPartNumber": "C3D04060A-ND",
        "ProductStatus": "Active",
        "UnitPrice": 3.50,
        "QuantityAvailable": 500,
        "PrimaryDatasheet": "https://wolfspeed.com/.../C3D04060A.pdf",
        "ProductUrl": "https://www.digikey.com/...",
        "Description": {
            "ProductDescription": "DIODE SCHOTTKY 600V 4A TO220AC SiC",
        },
        "Parameters": [
            {"Parameter": "Voltage - DC Reverse (Vr) (Max)", "Value": "600 V"},
            {"Parameter": "Voltage - Forward (Vf) (Max) @ If", "Value": "1.5 V"},
            {"Parameter": "Current - Average Rectified (Io)", "Value": "4 A"},
            {"Parameter": "Reverse Recovery Charge (Qrr) (Typ)", "Value": "13 nC"},
            {"Parameter": "Supplier Device Package", "Value": "TO-220AC"},
        ],
    }
    base.update(overrides)
    return base


def test_digikey_diode_happy_path_validates() -> None:
    envelope = convert_digikey_to_tas_diode(_wolfspeed_diode_digikey())
    assert set(envelope.keys()) == {"semiconductor"}
    assert set(envelope["semiconductor"].keys()) == {"diode"}
    diode = envelope["semiconductor"]["diode"]
    part = diode["manufacturerInfo"]["datasheetInfo"]["part"]
    assert part["technology"] == "SiC"
    assert part["subType"] == "sicSchottky"
    assert part["case"] == "TO-220AC"
    assert "deviceType" not in part
    electrical = diode["manufacturerInfo"]["datasheetInfo"]["electrical"]
    assert electrical["reverseVoltage"] == pytest.approx(600.0)
    # Digi-Key's "Voltage - Forward (Vf) (Max) @ If" column is a printed limit: a
    # dimensionWithTolerance maximum since Alf ruling 231, never a bare number.
    assert electrical["forwardVoltage"] == {"maximum": pytest.approx(1.5)}
    assert electrical["forwardCurrent"] == pytest.approx(4.0)
    assert electrical["reverseRecoveryCharge"] == pytest.approx(13e-9)
    validate_component("diodes", envelope)


# What a payload must carry for each subtype, because the converter now asks
# each subtype its own questions (SAS/schemas/diode.json is conditional on
# part.subType, and the converter mirrors it). A TVS payload made of rectifier
# parameters is not a TVS payload, and the fixture says so rather than the
# converter going soft — see test_digikey_diode_subtypes.py, whose payloads are
# real ones captured from the live feed.
_SUPPRESSOR_PARAMS = {
    "tvs": [
        {"Parameter": "Voltage - Reverse Standoff (Typ)", "Value": "33 V"},
        {"Parameter": "Voltage - Clamping (Max) @ Ipp", "Value": "53.3 V"},
        {"Parameter": "Current - Peak Pulse (10/1000\u00b5s)", "Value": "11.3 A"},
    ],
    "zener": [
        {"Parameter": "Voltage - Zener (Nom) (Vz)", "Value": "12 V"},
        {"Parameter": "Power - Max", "Value": "500 mW"},
    ],
}


@pytest.mark.parametrize(
    "description,expected_subtype",
    [
        ("DIODE SCHOTTKY 100V 5A", "schottky"),
        ("DIODE SCHOTTKY SiC 1200V 10A", "sicSchottky"),
        ("DIODE ULTRAFAST 600V 8A", "ultrafast"),
        ("DIODE FAST RECOVERY 200V 3A", "fastRecovery"),
        ("DIODE TVS 33V UNIDIR", "tvs"),
        ("DIODE ZENER 12V 500MW", "zener"),
        ("DIODE GP RECTIFIER 1000V 1A", "standard"),
    ],
)
def test_digikey_diode_subtype_resolution(
    description: str,
    expected_subtype: str,
) -> None:
    payload = _wolfspeed_diode_digikey(
        Description={"ProductDescription": description},
    )
    extra = _SUPPRESSOR_PARAMS.get(expected_subtype)
    if extra:
        payload["Parameters"] = payload["Parameters"] + extra
    env = convert_digikey_to_tas_diode(payload)
    assert (
        env["semiconductor"]["diode"]["manufacturerInfo"]["datasheetInfo"]["part"]["subType"]
        == expected_subtype
    )


@pytest.mark.parametrize(
    "param_to_drop,expected_field",
    [
        # Only the schema-required electrical fields raise on absence.
        # forwardVoltage and reverseRecoveryCharge are OPTIONAL at fetch
        # time (the distributor payload often omits them — Schottky have
        # negligible Qrr; the component-librarian enriches the rest from
        # the datasheet later). Their absence is covered by the positive
        # test below, NOT here.
        ("Voltage - DC Reverse (Vr) (Max)", "electrical.reverseVoltage"),
        ("Current - Average Rectified (Io)", "electrical.forwardCurrent"),
    ],
)
def test_digikey_diode_missing_required_param_raises(
    param_to_drop: str,
    expected_field: str,
) -> None:
    payload = _wolfspeed_diode_digikey()
    payload["Parameters"] = [p for p in payload["Parameters"] if p["Parameter"] != param_to_drop]
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_digikey_to_tas_diode(payload)
    assert excinfo.value.missing_field == expected_field
    assert excinfo.value.source == "digikey"


@pytest.mark.parametrize(
    "param_to_drop,absent_field",
    [
        ("Voltage - Forward (Vf) (Max) @ If", "forwardVoltage"),
        ("Reverse Recovery Charge (Qrr) (Typ)", "reverseRecoveryCharge"),
    ],
)
def test_digikey_diode_optional_param_omitted_not_defaulted(
    param_to_drop: str,
    absent_field: str,
) -> None:
    """An optional electrical field absent from the payload must be
    OMITTED from the converted envelope — never fabricated with a default
    (no-fallback rule)."""
    payload = _wolfspeed_diode_digikey()
    payload["Parameters"] = [p for p in payload["Parameters"] if p["Parameter"] != param_to_drop]
    envelope = convert_digikey_to_tas_diode(payload)
    electrical = envelope["semiconductor"]["diode"]["manufacturerInfo"]["datasheetInfo"][
        "electrical"
    ]
    assert absent_field not in electrical


def _wolfspeed_diode_mouser(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "ManufacturerPartNumber": "C3D04060A",
        "Manufacturer": "Wolfspeed",
        "MouserPartNumber": "581-C3D04060A",
        "Description": "DIODE SCHOTTKY 600V 4A SiC TO-220AC",
        "DataSheetUrl": "https://wolfspeed.com/.../C3D04060A.pdf",
        "ProductDetailUrl": "https://www.mouser.com/...",
        "AvailabilityInStock": "75",
        "PriceBreaks": [{"Quantity": 1, "Price": "$3.50", "Currency": "USD"}],
        "ProductAttributes": [
            {"AttributeName": "Voltage - DC Reverse (Vr) (Max)", "AttributeValue": "600 V"},
            {"AttributeName": "Voltage - Forward (Vf) (Max) @ If", "AttributeValue": "1.5 V"},
            {"AttributeName": "Current - Average Rectified (Io)", "AttributeValue": "4 A"},
            {"AttributeName": "Reverse Recovery Charge (Qrr) (Typ)", "AttributeValue": "13 nC"},
        ],
    }
    base.update(overrides)
    return base


def test_mouser_diode_happy_path_validates() -> None:
    envelope = convert_mouser_to_tas_diode(_wolfspeed_diode_mouser())
    validate_component("diodes", envelope)
    diode = envelope["semiconductor"]["diode"]
    assert diode["distributorsInfo"][0]["name"] == "Mouser"
    assert diode["distributorsInfo"][0]["cost"]["value"] == pytest.approx(3.50)
    assert diode["distributorsInfo"][0]["cost"]["currency"] == "USD"


def test_mouser_diode_thin_payload_raises() -> None:
    """A required electrical field (reverseVoltage) absent from a thin
    Mouser payload must raise."""
    payload = _wolfspeed_diode_mouser()
    payload["ProductAttributes"] = [
        p
        for p in payload["ProductAttributes"]
        if p["AttributeName"] != "Voltage - DC Reverse (Vr) (Max)"
    ]
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_mouser_to_tas_diode(payload)
    assert excinfo.value.missing_field == "electrical.reverseVoltage"


def test_mouser_diode_optional_qrr_omitted_not_defaulted() -> None:
    """Mouser payload lacking the optional Qrr converts successfully with
    reverseRecoveryCharge omitted — not fabricated."""
    payload = _wolfspeed_diode_mouser()
    payload["ProductAttributes"] = [
        p
        for p in payload["ProductAttributes"]
        if p["AttributeName"] != "Reverse Recovery Charge (Qrr) (Typ)"
    ]
    envelope = convert_mouser_to_tas_diode(payload)
    electrical = envelope["semiconductor"]["diode"]["manufacturerInfo"]["datasheetInfo"][
        "electrical"
    ]
    assert "reverseRecoveryCharge" not in electrical


# ===========================================================================
# IGBT converters
# ===========================================================================


def _infineon_igbt_digikey(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "ManufacturerPartNumber": "IKW40N120H3",
        "Manufacturer": {"Value": "Infineon"},
        "DigiKeyPartNumber": "IKW40N120H3-ND",
        "ProductStatus": "Active",
        "UnitPrice": 12.0,
        "QuantityAvailable": 100,
        "PrimaryDatasheet": "https://infineon.com/...",
        "ProductUrl": "https://www.digikey.com/...",
        "Description": {
            "ProductDescription": "IGBT 1200V 40A 250W TO247",
        },
        "Parameters": [
            {"Parameter": "Voltage - Collector Emitter Breakdown (Max)", "Value": "1200 V"},
            {"Parameter": "Vce(on) (Max) @ Vge, Ic", "Value": "2.05 V"},
            {"Parameter": "Current - Collector (Ic) @ 25°C", "Value": "40 A"},
            {"Parameter": "Supplier Device Package", "Value": "TO-247"},
        ],
    }
    base.update(overrides)
    return base


def test_digikey_igbt_happy_path_validates() -> None:
    envelope = convert_digikey_to_tas_igbt(_infineon_igbt_digikey())
    igbt = envelope["semiconductor"]["igbt"]
    part = igbt["manufacturerInfo"]["datasheetInfo"]["part"]
    assert part["partNumber"] == "IKW40N120H3"
    assert part["technology"] == "Si"
    assert part["subType"] == "nChannel"
    electrical = igbt["manufacturerInfo"]["datasheetInfo"]["electrical"]
    assert electrical["collectorEmitterVoltage"] == pytest.approx(1200.0)
    assert electrical["collectorEmitterSaturation"] == pytest.approx(2.05)
    assert electrical["continuousCollectorCurrent"] == pytest.approx(40.0)
    validate_component("igbts", envelope)


@pytest.mark.parametrize(
    "param_to_drop,expected_field",
    [
        (
            "Voltage - Collector Emitter Breakdown (Max)",
            "electrical.collectorEmitterVoltage",
        ),
        ("Vce(on) (Max) @ Vge, Ic", "electrical.collectorEmitterSaturation"),
        (
            "Current - Collector (Ic) @ 25°C",
            "electrical.continuousCollectorCurrent",
        ),
    ],
)
def test_digikey_igbt_missing_required_param_raises(
    param_to_drop: str,
    expected_field: str,
) -> None:
    payload = _infineon_igbt_digikey()
    payload["Parameters"] = [p for p in payload["Parameters"] if p["Parameter"] != param_to_drop]
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_digikey_to_tas_igbt(payload)
    assert excinfo.value.missing_field == expected_field


@pytest.mark.parametrize(
    "description",
    [
        "IGBT MODULE 1200V 100A HALF BRIDGE",
        "IGBT 6-PACK 600V 30A",
        "IGBT DUAL 1200V 100A",
        "IGBT H-BRIDGE 600V 50A",
    ],
)
def test_digikey_igbt_rejects_modules(description: str) -> None:
    payload = _infineon_igbt_digikey(
        Description={"ProductDescription": description},
    )
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_digikey_to_tas_igbt(payload)
    assert excinfo.value.missing_field == "semiconductor.igbt"


def test_mouser_igbt_happy_path_validates() -> None:
    payload = {
        "ManufacturerPartNumber": "IKW40N120H3",
        "Manufacturer": "Infineon",
        "MouserPartNumber": "726-IKW40N120H3",
        "Description": "IGBT 1200V 40A 250W TO247",
        "DataSheetUrl": "http://x",
        "ProductDetailUrl": "http://y",
        "AvailabilityInStock": "30",
        "PriceBreaks": [{"Quantity": 1, "Price": "$12.00", "Currency": "USD"}],
        "ProductAttributes": [
            {
                "AttributeName": "Voltage - Collector Emitter Breakdown (Max)",
                "AttributeValue": "1200 V",
            },
            {"AttributeName": "Vce(on) (Max) @ Vge, Ic", "AttributeValue": "2.05 V"},
            {"AttributeName": "Current - Collector (Ic) @ 25°C", "AttributeValue": "40 A"},
        ],
    }
    envelope = convert_mouser_to_tas_igbt(payload)
    validate_component("igbts", envelope)


# ===========================================================================
# Resistor converters
# ===========================================================================


def _vishay_resistor_digikey(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "ManufacturerPartNumber": "CRCW08051K00FKEA",
        "Manufacturer": {"Value": "Vishay Dale"},
        "DigiKeyPartNumber": "541-1.00KCCT-ND",
        "ProductStatus": "Active",
        "UnitPrice": 0.10,
        "QuantityAvailable": 100000,
        "PrimaryDatasheet": "http://vishay.com/...",
        "ProductUrl": "http://digikey.com/...",
        "Description": {
            "ProductDescription": "RES SMD 1K OHM 1% 1/8W 0805",
        },
        "Parameters": [
            {"Parameter": "Resistance", "Value": "1 kΩ"},
            {"Parameter": "Tolerance", "Value": "±1%"},
            {"Parameter": "Power (Watts)", "Value": "0.125 W"},
            {"Parameter": "Composition", "Value": "Thick Film"},
            {"Parameter": "Supplier Device Package", "Value": "0805 (2012 Metric)"},
        ],
    }
    base.update(overrides)
    return base


def test_digikey_resistor_happy_path_validates() -> None:
    envelope = convert_digikey_to_tas_resistor(_vishay_resistor_digikey())
    res = envelope["resistor"]
    part = res["manufacturerInfo"]["datasheetInfo"]["part"]
    assert part["technology"] == "thickFilm"
    assert part["case"] == "0805 (2012 Metric)"
    electrical = res["manufacturerInfo"]["datasheetInfo"]["electrical"]
    assert electrical["resistance"] == {"nominal": pytest.approx(1000.0)}
    assert electrical["tolerance"] == pytest.approx(0.01)
    assert electrical["powerRating"] == pytest.approx(0.125)
    validate_component("resistors", envelope)


@pytest.mark.parametrize(
    "raw,expected_fraction",
    [
        ("±1%", 0.01),
        ("5%", 0.05),
        ("0.1%", 0.001),
        ("±0.5%", 0.005),
    ],
)
def test_digikey_resistor_tolerance_parsing(
    raw: str,
    expected_fraction: float,
) -> None:
    payload = _vishay_resistor_digikey()
    for p in payload["Parameters"]:
        if p["Parameter"] == "Tolerance":
            p["Value"] = raw
    envelope = convert_digikey_to_tas_resistor(payload)
    assert envelope["resistor"]["manufacturerInfo"]["datasheetInfo"]["electrical"][
        "tolerance"
    ] == pytest.approx(expected_fraction)


@pytest.mark.parametrize(
    "composition,expected_enum",
    [
        ("Thick Film", "thickFilm"),
        ("Thin Film", "thinFilm"),
        ("Metal Film", "metalFilm"),
        ("Wirewound", "wirewound"),
        ("Wire Wound", "wirewound"),
        ("Carbon Composition", "carbonComposition"),
        ("Current Sense", "currentSenseShunt"),
    ],
)
def test_digikey_resistor_technology_mapping(
    composition: str,
    expected_enum: str,
) -> None:
    payload = _vishay_resistor_digikey()
    for p in payload["Parameters"]:
        if p["Parameter"] == "Composition":
            p["Value"] = composition
    envelope = convert_digikey_to_tas_resistor(payload)
    assert (
        envelope["resistor"]["manufacturerInfo"]["datasheetInfo"]["part"]["technology"]
        == expected_enum
    )


@pytest.mark.parametrize(
    "param_to_drop,expected_field",
    [
        ("Resistance", "electrical.resistance"),
        ("Power (Watts)", "electrical.powerRating"),
        ("Tolerance", "electrical.tolerance"),
        ("Composition", "datasheetInfo.part.technology"),
        ("Supplier Device Package", "datasheetInfo.part.case"),
    ],
)
def test_digikey_resistor_missing_required_param_raises(
    param_to_drop: str,
    expected_field: str,
) -> None:
    payload = _vishay_resistor_digikey()
    payload["Parameters"] = [p for p in payload["Parameters"] if p["Parameter"] != param_to_drop]
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_digikey_to_tas_resistor(payload)
    assert excinfo.value.missing_field == expected_field


def test_digikey_resistor_unknown_composition_raises() -> None:
    payload = _vishay_resistor_digikey()
    for p in payload["Parameters"]:
        if p["Parameter"] == "Composition":
            p["Value"] = "Quantum Vortex Resistor"
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_digikey_to_tas_resistor(payload)
    assert excinfo.value.missing_field == "datasheetInfo.part.technology"
    assert "unknown" in str(excinfo.value)


def test_digikey_resistor_unparseable_tolerance_raises() -> None:
    payload = _vishay_resistor_digikey()
    for p in payload["Parameters"]:
        if p["Parameter"] == "Tolerance":
            p["Value"] = "TBD%"
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_digikey_to_tas_resistor(payload)
    assert excinfo.value.missing_field == "electrical.tolerance"


def test_mouser_resistor_happy_path_validates() -> None:
    payload = {
        "ManufacturerPartNumber": "CRCW08051K00FKEA",
        "Manufacturer": "Vishay Dale",
        "MouserPartNumber": "71-CRCW08051K00FKEA",
        "Description": "RES SMD 1K OHM 1% 1/8W 0805",
        "DataSheetUrl": "http://x",
        "ProductDetailUrl": "http://y",
        "AvailabilityInStock": "50000",
        "PriceBreaks": [{"Quantity": 1, "Price": "$0.10", "Currency": "USD"}],
        "ProductAttributes": [
            {"AttributeName": "Resistance", "AttributeValue": "1 kΩ"},
            {"AttributeName": "Tolerance", "AttributeValue": "±1%"},
            {"AttributeName": "Power (Watts)", "AttributeValue": "0.125 W"},
            {"AttributeName": "Composition", "AttributeValue": "Thick Film"},
            {"AttributeName": "Supplier Device Package", "AttributeValue": "0805"},
        ],
    }
    envelope = convert_mouser_to_tas_resistor(payload)
    validate_component("resistors", envelope)


# ===========================================================================
# Capacitor converters
# ===========================================================================


def _murata_capacitor_digikey(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "ManufacturerPartNumber": "GRM21BR71H104KA01L",
        "Manufacturer": {"Value": "Murata"},
        "DigiKeyPartNumber": "490-3296-1-ND",
        "ProductStatus": "Active",
        "UnitPrice": 0.10,
        "QuantityAvailable": 100000,
        "PrimaryDatasheet": "http://murata.com/...",
        "ProductUrl": "http://digikey.com/...",
        "Description": {
            "ProductDescription": "CAP CER 0.1UF 50V X7R 0805",
        },
        "Parameters": [
            {"Parameter": "Capacitance", "Value": "0.1 µF"},
            {"Parameter": "Voltage - Rated", "Value": "50 V"},
            {"Parameter": "ESR (Equivalent Series Resistance)", "Value": "25 mΩ"},
            {"Parameter": "Ripple Current @ Low Frequency", "Value": "2 A"},
            {"Parameter": "Package / Case", "Value": "0805 (2012 Metric)"},
            {"Parameter": "Family", "Value": "Ceramic Capacitors"},
            {"Parameter": "Series", "Value": "GRM"},
            {"Parameter": "Mounting Type", "Value": "Surface Mount, MLCC"},
        ],
    }
    base.update(overrides)
    return base


def test_digikey_capacitor_happy_path_validates() -> None:
    envelope = convert_digikey_to_tas_capacitor(_murata_capacitor_digikey())
    cap = envelope["capacitor"]
    part = cap["manufacturerInfo"]["datasheetInfo"]["part"]
    assert part["technology"] == "ceramic-class-2"
    assert part["dielectricCode"] == "X7R"
    assert part["series"] == "GRM"
    assert part["case"] == "0805 (2012 Metric)"
    electrical = cap["manufacturerInfo"]["datasheetInfo"]["electrical"]
    assert electrical["capacitance"] == {"nominal": pytest.approx(0.1e-6)}
    assert electrical["ratedVoltage"] == pytest.approx(50.0)
    assert electrical["esr"] == pytest.approx(0.025)
    assert electrical["rippleCurrent"] == pytest.approx(2.0)
    mech = cap["manufacturerInfo"]["datasheetInfo"]["mechanical"]
    assert mech["shape"] == {"assembly": "SMT", "shapeType": "rectangular"}
    # We do NOT invent dimensions when the distributor doesn't publish them.
    assert mech["dimensions"] == {}
    validate_component("capacitors", envelope)


@pytest.mark.parametrize(
    "family,expected_tech",
    [
        # The fixture's description carries "X7R", so the ceramic family
        # resolves to class 2 with that dielectric code.
        ("Ceramic Capacitors", "ceramic-class-2"),
        ("Aluminum Electrolytic Capacitors", "aluminum-electrolytic-wet"),
        ("Aluminum Polymer Capacitors", "aluminum-electrolytic-polymer"),
        ("Tantalum Capacitors", "tantalum-mno2"),
        ("Tantalum Polymer Capacitors", "tantalum-polymer"),
        ("Film Capacitors", "film-polypropylene"),
    ],
)
def test_digikey_capacitor_technology_mapping(
    family: str,
    expected_tech: str,
) -> None:
    payload = _murata_capacitor_digikey()
    for p in payload["Parameters"]:
        if p["Parameter"] == "Family":
            p["Value"] = family
    # Film chemistry comes from the Dielectric Material parameter —
    # without it the converter refuses to pick a film-* value.
    if expected_tech.startswith("film-"):
        payload["Parameters"].append(
            {"Parameter": "Dielectric Material", "Value": "Polypropylene (PP), Metallized"}
        )
    # Aluminum/Tantalum bulk caps don't validate as SMT MLCCs — adjust
    # mounting so the shape resolver doesn't trip while we test only
    # the technology mapping.
    if expected_tech.startswith(("aluminum-", "supercapacitor-")):
        for p in payload["Parameters"]:
            if p["Parameter"] == "Mounting Type":
                p["Value"] = "Through Hole"
    envelope = convert_digikey_to_tas_capacitor(payload)
    assert (
        envelope["capacitor"]["manufacturerInfo"]["datasheetInfo"]["part"]["technology"]
        == expected_tech
    )


@pytest.mark.parametrize(
    "param_to_drop,expected_field",
    [
        # esr and rippleCurrent are OPTIONAL (MLCCs commonly omit them in
        # distributor data; not every cap chemistry specs them the same
        # way). Their absence is covered by the positive test below.
        ("Capacitance", "electrical.capacitance"),
        ("Voltage - Rated", "electrical.ratedVoltage"),
        ("Package / Case", "datasheetInfo.part.case"),
        ("Family", "datasheetInfo.part.technology"),
        ("Series", "datasheetInfo.part.series"),
        ("Mounting Type", "datasheetInfo.mechanical.shape.assembly"),
    ],
)
def test_digikey_capacitor_missing_required_param_raises(
    param_to_drop: str,
    expected_field: str,
) -> None:
    payload = _murata_capacitor_digikey()
    payload["Parameters"] = [p for p in payload["Parameters"] if p["Parameter"] != param_to_drop]
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_digikey_to_tas_capacitor(payload)
    assert excinfo.value.missing_field == expected_field


@pytest.mark.parametrize(
    "param_to_drop,absent_field",
    [
        ("ESR (Equivalent Series Resistance)", "esr"),
        ("Ripple Current @ Low Frequency", "rippleCurrent"),
    ],
)
def test_digikey_capacitor_optional_param_omitted_not_defaulted(
    param_to_drop: str,
    absent_field: str,
) -> None:
    """An optional capacitor electrical field absent from the payload is
    OMITTED from the envelope, never fabricated (no-fallback rule)."""
    payload = _murata_capacitor_digikey()
    payload["Parameters"] = [p for p in payload["Parameters"] if p["Parameter"] != param_to_drop]
    envelope = convert_digikey_to_tas_capacitor(payload)
    electrical = envelope["capacitor"]["manufacturerInfo"]["datasheetInfo"]["electrical"]
    assert absent_field not in electrical


def test_digikey_capacitor_unrecognised_assembly_raises() -> None:
    payload = _murata_capacitor_digikey()
    for p in payload["Parameters"]:
        if p["Parameter"] == "Mounting Type":
            p["Value"] = "Magnetic Levitation"
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_digikey_to_tas_capacitor(payload)
    assert excinfo.value.missing_field == "datasheetInfo.mechanical.shape.assembly"


def test_digikey_capacitor_smt_aluminum_refuses_to_guess_shape() -> None:
    """SMT + AluminumElectrolytic is not in the safe-mapping table —
    rather than guessing 'rectangular' (which would be wrong for SMT
    can caps) the converter raises."""
    payload = _murata_capacitor_digikey()
    for p in payload["Parameters"]:
        if p["Parameter"] == "Family":
            p["Value"] = "Aluminum Electrolytic Capacitors"
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_digikey_to_tas_capacitor(payload)
    assert excinfo.value.missing_field == "datasheetInfo.mechanical.shape.shapeType"


def test_mouser_capacitor_happy_path_validates() -> None:
    payload = {
        "ManufacturerPartNumber": "GRM21BR71H104KA01L",
        "Manufacturer": "Murata",
        "MouserPartNumber": "81-GRM21BR71H104KA01L",
        "Description": "CAP CER 0.1UF 50V X7R 0805",
        "DataSheetUrl": "http://x",
        "ProductDetailUrl": "http://y",
        "AvailabilityInStock": "20000",
        "PriceBreaks": [{"Quantity": 1, "Price": "$0.10", "Currency": "USD"}],
        "ProductAttributes": [
            {"AttributeName": "Capacitance", "AttributeValue": "0.1 µF"},
            {"AttributeName": "Voltage - Rated", "AttributeValue": "50 V"},
            {"AttributeName": "ESR (Equivalent Series Resistance)", "AttributeValue": "25 mΩ"},
            {"AttributeName": "Ripple Current @ Low Frequency", "AttributeValue": "2 A"},
            {"AttributeName": "Package / Case", "AttributeValue": "0805"},
            {"AttributeName": "Family", "AttributeValue": "Ceramic Capacitors"},
            {"AttributeName": "Series", "AttributeValue": "GRM"},
            {"AttributeName": "Mounting Type", "AttributeValue": "Surface Mount, MLCC"},
        ],
    }
    envelope = convert_mouser_to_tas_capacitor(payload)
    validate_component("capacitors", envelope)


# ---------------------------------------------------------------------------
# Jumpers. A 0 ohm link has no tolerance — RAS specifies it by a maximum
# resistance and a rated current, both required when resistance.nominal is 0 —
# and Digi-Key states neither: its record says "Tolerance: Jumper". The values
# are read off the manufacturer's datasheet (heaviside.librarian.datasheet.jumper)
# and handed to the converter as ``jumper_rating``.
#
# Fixtures, both real:
# * tests/fixtures/digikey/jumper_payloads.json — the Digi-Key v3 product
#   records for RC0603FR-070RL and RC0603JR-070RL, fetched 2026-12-10
#   (GET https://api.digikey.com/Search/v3/Products/<mpn>, HTTP 200), cut down
#   to the fields the converter reads; ``_fetch`` keeps the fetch provenance.
# * tests/fixtures/datasheets/yageo_rc_l_v14_table2_page5.json — the word
#   geometry of Table 2 on page 5 of YAGEO's RC_L datasheet (Nov. 14, 2025
#   V.14), fetched 2026-12-10 from the PrimaryDatasheet URL in those records;
#   ``_provenance`` holds the URL, date and sha256. RC0603 (1/10 W row):
#   Jumper<50mΩ, Rated Current 1.0A, Maximum Current 2.0A, no rated-current
#   temperature printed.
# ---------------------------------------------------------------------------
_FIXTURES = Path(__file__).parent.parent / "fixtures"
_YAGEO_RC_L_URL = "https://yageogroup.com/content/datasheet/asset/file/PYU-RC_GROUP_51_ROHS_L"


def _real_jumper_digikey(mpn: str) -> dict[str, Any]:
    records = json.loads((_FIXTURES / "digikey" / "jumper_payloads.json").read_text())
    return copy.deepcopy(records[mpn]["response"])


def _yageo_rc_l_table2_page5() -> PageGeometry:
    raw = json.loads(
        (_FIXTURES / "datasheets" / "yageo_rc_l_v14_table2_page5.json").read_text()
    )
    assert raw["_provenance"]["url"] == _YAGEO_RC_L_URL
    return PageGeometry(number=raw["page"], words=tuple(raw["words"]), rules=tuple(raw["rules"]))


def _rating(mpn: str, page: PageGeometry | None = None) -> JumperRating:
    return jumper_rating_from_pages(
        [page or _yageo_rc_l_table2_page5()],
        mpn=mpn,
        source_url=_YAGEO_RC_L_URL,
        retrieved_date="2026-12-10",
    )


def _yageo_jumper_digikey(mpn: str = "RC0603FR-070RL") -> dict[str, Any]:
    return _vishay_resistor_digikey(
        ManufacturerPartNumber=mpn,
        Manufacturer={"Value": "YAGEO"},
        Description={"ProductDescription": "RES SMD 0 OHM JUMPER 1/10W 0603"},
        Parameters=[
            {"Parameter": "Resistance", "Value": "0 Ω"},
            {"Parameter": "Tolerance", "Value": "Jumper"},
            {"Parameter": "Power (Watts)", "Value": "0.1 W"},
            {"Parameter": "Composition", "Value": "Thick Film"},
            {"Parameter": "Supplier Device Package", "Value": "0603 (1608 Metric)"},
        ],
    )


@pytest.mark.parametrize("mpn", ["RC0603FR-070RL", "RC0603JR-070RL"])
def test_digikey_jumper_takes_its_ratings_from_the_datasheet(mpn: str) -> None:
    envelope = convert_digikey_to_tas_resistor(
        _real_jumper_digikey(mpn), jumper_rating=_rating(mpn)
    )
    info = envelope["resistor"]["manufacturerInfo"]["datasheetInfo"]
    elec = info["electrical"]
    assert elec["resistance"] == {"nominal": 0.0}
    # YAGEO RC_L V.14, Table 2, RC0603: "Jumper<50mΩ", "Rated Current 1.0A"
    assert elec["maximumResistance"] == pytest.approx(0.050)
    assert elec["ratedCurrent"] == pytest.approx(1.0)
    # The datasheet prints no reference temperature for the jumper rating.
    assert "ratedCurrentTemperature" not in elec
    # A jumper has no tolerance: none is read from the F/J code, none written.
    assert "tolerance" not in elec
    # Digi-Key states 0.1 W and RAS allows it on a jumper; kept as stated.
    assert elec["powerRating"] == pytest.approx(0.1)
    (entry,) = info["provenance"]
    assert entry["source"] == "manufacturerDatasheet"
    assert entry["sourceUrl"] == _YAGEO_RC_L_URL
    assert entry["verification"] == "valuesReadFromSource"
    assert set(entry["fields"]) == {"electrical.maximumResistance", "electrical.ratedCurrent"}
    validate_component("resistors", envelope)


def test_digikey_jumper_without_a_datasheet_rating_is_refused() -> None:
    # The real Digi-Key record alone states no maximum resistance and no rated
    # current, and nothing is inferred: the converter asks for the datasheet.
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_digikey_to_tas_resistor(_real_jumper_digikey("RC0603FR-070RL"))
    assert type(excinfo.value) is IncompleteSourceError
    assert excinfo.value.source == "digikey"
    assert excinfo.value.missing_field == "electrical.maximumResistance"


def test_datasheet_reader_picks_the_part_s_own_size_row() -> None:
    page = _yageo_rc_l_table2_page5()
    # Same table, other sizes: RC0201 is rated 0.5 A and RC0805 2.0 A, so a
    # reader that drifted into a neighbouring row group would show here.
    assert _rating("RC0603JR-070RL", page).size_label == "RC0603"
    assert _rating("RC0201JR-070RL", page).rated_current == pytest.approx(0.5)
    assert _rating("RC0805JR-070RL", page).rated_current == pytest.approx(2.0)


def _without(page: PageGeometry, drop) -> PageGeometry:
    return PageGeometry(
        number=page.number,
        words=tuple(w for w in page.words if not drop(w)),
        rules=page.rules,
    )


def _in_rc0603_group(w: dict[str, Any]) -> bool:
    # RC0603's row group on page 5 lies between the rules at top 401 and 539.
    return 401 <= float(w["top"]) <= 539


def test_a_jumper_whose_datasheet_states_no_maximum_resistance_is_refused() -> None:
    page = _without(
        _yageo_rc_l_table2_page5(),
        lambda w: _in_rc0603_group(w) and w["text"].startswith("Jumper"),
    )
    with pytest.raises(IncompleteDatasheetError) as excinfo:
        _rating("RC0603FR-070RL", page)
    assert excinfo.value.source == "datasheet"
    assert excinfo.value.missing_field == "electrical.maximumResistance"


def test_a_jumper_whose_datasheet_states_no_rated_current_is_refused() -> None:
    page = _without(
        _yageo_rc_l_table2_page5(),
        lambda w: _in_rc0603_group(w) and float(w["x0"]) >= 490,
    )
    with pytest.raises(IncompleteDatasheetError) as excinfo:
        _rating("RC0603FR-070RL", page)
    assert excinfo.value.source == "datasheet"
    assert excinfo.value.missing_field == "electrical.ratedCurrent"


def test_a_datasheet_without_the_part_s_size_row_is_refused() -> None:
    with pytest.raises(IncompleteDatasheetError) as excinfo:
        _rating("CRCW06030000Z0EA")
    assert excinfo.value.missing_field == "electrical.maximumResistance"


def test_a_jumper_whose_part_number_names_no_code_is_still_refused() -> None:
    # No invented number: if the ordering code says nothing, neither do we.
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_digikey_to_tas_resistor(_yageo_jumper_digikey("SHORTING-LINK-0603"))
    assert type(excinfo.value) is IncompleteSourceError
    assert excinfo.value.source == "digikey"
    assert excinfo.value.missing_field == "electrical.maximumResistance"


def test_a_real_resistor_still_needs_a_real_tolerance() -> None:
    # The jumper path must not become a way in for any unparseable tolerance.
    bad = _vishay_resistor_digikey(
        Parameters=[
            {"Parameter": "Resistance", "Value": "1 kΩ"},
            {"Parameter": "Tolerance", "Value": "Jumper"},
            {"Parameter": "Power (Watts)", "Value": "0.125 W"},
            {"Parameter": "Composition", "Value": "Thick Film"},
            {"Parameter": "Supplier Device Package", "Value": "0805 (2012 Metric)"},
        ],
    )
    with pytest.raises(IncompleteSourceError):
        convert_digikey_to_tas_resistor(bad)


# ---------------------------------------------------------------------------
# Magnetics. Two separate things the converter used to get wrong.
#
# `subtype` is the ONE field MAS requires of a magnetic, and it was hardcoded to
# "inductor" — harmless only while the DCR requirement happened to bar every
# transformer from reaching it. And DCR itself: a transformer's is PER WINDING,
# so 4,450 of 4,450 transformers in the catalogue carry none, as do all 2,980
# common-mode chokes. 9,386 ordinary inductors have none either.
# ---------------------------------------------------------------------------
def _magnetic_digikey(mpn: str, category: str, family: str, desc: str,
                      params: list[dict[str, str]]) -> dict[str, Any]:
    return {
        "ManufacturerPartNumber": mpn,
        "Manufacturer": {"Value": "Würth Elektronik"},
        "DigiKeyPartNumber": "732-CT-ND",
        "ProductStatus": "Active",
        "UnitPrice": 3.50,
        "QuantityAvailable": 500,
        "PrimaryDatasheet": "https://we-online.com/...",
        "ProductUrl": "https://digikey.com/...",
        "Category": {"Value": category},
        "Family": {"Value": family},
        "Description": {"ProductDescription": desc},
        "Parameters": params,
    }


def _inductor(mpn: str, params: list[dict[str, str]]) -> dict[str, Any]:
    return _magnetic_digikey(mpn, "Inductors, Coils, Chokes",
                             "Fixed Inductors", "FIXED IND 22UH 4.6A", params)


def test_digikey_inductor_without_dcr_converts() -> None:
    # 9,386 of the catalogue's 71,286 inductors carry no DCR. Absent, not
    # invented: nothing claims a figure the source never stated.
    envelope = convert_digikey_to_tas_magnetic(_inductor("744770122", [
        {"Parameter": "Inductance", "Value": "22 µH"},
        {"Parameter": "Current Rating (Amps)", "Value": "4.6 A"},
    ]))
    elec = envelope["magnetic"]["manufacturerInfo"]["datasheetInfo"]["electrical"]
    assert isinstance(elec, list) and len(elec) == 1
    assert elec[0]["subtype"] == "inductor"
    assert "dcResistance" not in elec[0]
    assert elec[0]["inductance"]["nominal"] == pytest.approx(22e-6)
    validate_component("magnetics", envelope)


def test_digikey_inductor_keeps_a_dcr_when_the_source_has_one() -> None:
    envelope = convert_digikey_to_tas_magnetic(_inductor("744770122", [
        {"Parameter": "Inductance", "Value": "22 µH"},
        {"Parameter": "DC Resistance (DCR)", "Value": "35 mOhm"},
        {"Parameter": "Current Rating (Amps)", "Value": "4.6 A"},
    ]))
    elec = envelope["magnetic"]["manufacturerInfo"]["datasheetInfo"]["electrical"][0]
    assert elec["dcResistance"]["maximum"] == pytest.approx(0.035)
    validate_component("magnetics", envelope)


def test_digikey_transformer_is_refused_rather_than_filed_as_an_inductor() -> None:
    # MAS gives a transformer dcResistances (plural), turnsRatios and
    # leakageInductance, and closes the object to anything else — so an
    # inductor's single inductance and DCR is not thin, it is a different part.
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_digikey_to_tas_magnetic(_magnetic_digikey(
            "750311320", "Transformers", "Power Transformers",
            "XFRMR FLYBACK 100UH",
            [{"Parameter": "Inductance", "Value": "100 µH"}],
        ))
    assert "PER WINDING" in str(excinfo.value)


def test_digikey_common_mode_choke_is_refused_too() -> None:
    # "common mode choke" contains "choke": the marker order has to put the
    # more specific one first, or this files as an inductor.
    with pytest.raises(IncompleteSourceError):
        convert_digikey_to_tas_magnetic(_magnetic_digikey(
            "744232222", "Inductors, Coils, Chokes", "Common Mode Chokes",
            "CMC 2.2MH 2LN 800MA",
            [{"Parameter": "Inductance", "Value": "2.2 mH"}],
        ))


def test_digikey_magnetic_of_no_stated_kind_is_refused() -> None:
    # The schema would accept "inductor" for anything without complaint, so a
    # part whose kind we cannot read is refused rather than assumed.
    with pytest.raises(IncompleteSourceError) as excinfo:
        convert_digikey_to_tas_magnetic(_magnetic_digikey(
            "MYSTERY-1", "Magnetics", "", "SOME WOUND THING",
            [{"Parameter": "Inductance", "Value": "10 µH"}],
        ))
    assert "no kind of magnetic" in str(excinfo.value)


def test_digikey_magnetic_still_needs_an_inductance() -> None:
    # Loosening DCR must not loosen the field that says what the part IS.
    with pytest.raises(IncompleteSourceError):
        convert_digikey_to_tas_magnetic(_inductor("744770122", [
            {"Parameter": "Current Rating (Amps)", "Value": "4.6 A"},
        ]))
