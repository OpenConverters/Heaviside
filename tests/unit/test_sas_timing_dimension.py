"""SAS switching and recovery times are PEAS dimensionWithTolerance values.

SAS 1573f57 (Alf ruling 218, 2026-12-23, ABT #3049): mosfet turnOnDelay /
riseTime / turnOffDelay / fallTime / reverseRecoveryTime, diode
reverseRecoveryTime and thyristor tgt / tq hold the printed typical in
``nominal`` and a value printed only in the MAX column as ``{"maximum": x}``
alone. Readers resolve them with the shared resolver (nominal -> mid-point ->
maximum -> minimum); writers emit objects; nothing defaults.
"""

from __future__ import annotations

from typing import Any

import pytest

from heaviside.catalogue import Diode
from heaviside.librarian import auditor as au
from heaviside.librarian.datasheet.enrich import enrich_from_text
from heaviside.librarian.datasheet.extract import (
    column_qualifiers,
    extract_params,
    pick_dimension_from_row,
)
from heaviside.librarian.fetcher import from_datasheet as fd
from heaviside.pipeline.crossref_pipeline import _summarize_candidate


def _diode(trr: Any, *, mpn: str = "D1") -> dict[str, Any]:
    elec: dict[str, Any] = {
        "reverseVoltage": 100.0,
        "forwardCurrent": 1.0,
        "forwardVoltage": 0.9,
    }
    if trr is not None:
        elec["reverseRecoveryTime"] = trr
    return {
        "semiconductor": {
            "diode": {
                "manufacturerInfo": {
                    "name": "ACME",
                    "reference": mpn,
                    "status": "production",
                    "datasheetUrl": "https://example.invalid",
                    "datasheetInfo": {
                        "electrical": elec,
                        "part": {"partNumber": mpn, "subType": "fastRecovery", "case": "SOD-123"},
                    },
                }
            }
        }
    }


# ---------------------------------------------------------------------------
# Catalogue selector (catalogue/selector.py Diode.from_envelope)
# ---------------------------------------------------------------------------


def test_selector_reads_a_max_only_trr() -> None:
    # 1N4148W prints t_rr 4 ns max only. The old isinstance(number) test read
    # every migrated object as absent.
    d = Diode.from_envelope(_diode({"maximum": 4e-9}))
    assert d is not None
    assert d.trr == pytest.approx(4e-9)


def test_selector_prefers_the_typical() -> None:
    d = Diode.from_envelope(_diode({"nominal": 3.5e-8, "maximum": 5e-8}))
    assert d is not None
    assert d.trr == pytest.approx(3.5e-8)


def test_selector_absent_trr_stays_none() -> None:
    d = Diode.from_envelope(_diode(None))
    assert d is not None
    assert d.trr is None


@pytest.mark.parametrize("bad", [{}, {"nominal": None}, "35 ns"])
def test_selector_unresolvable_trr_raises_naming_the_part(bad: Any) -> None:
    with pytest.raises(ValueError, match="DBAD"):
        Diode.from_envelope(_diode(bad, mpn="DBAD"))


# ---------------------------------------------------------------------------
# Cross-reference summary (pipeline/crossref_pipeline.py)
# ---------------------------------------------------------------------------


def test_crossref_summary_resolves_trr_to_a_float() -> None:
    summary = _summarize_candidate(_diode({"maximum": 7.5e-8}), "diode")
    assert summary["trr"] == pytest.approx(7.5e-8)


def test_crossref_summary_absent_trr_is_none() -> None:
    assert _summarize_candidate(_diode(None), "diode")["trr"] is None


# ---------------------------------------------------------------------------
# Datasheet table extractor (librarian/datasheet/extract.py, patterns.py)
# ---------------------------------------------------------------------------

_HEADER = ["Parameter", "Symbol", "Test conditions", "Min", "Typ", "Max", "Unit"]


def _diode_table(*rows: list[str | None]) -> list[list[str | None]]:
    return [["Electrical Characteristics"], _HEADER, *rows]


def test_extract_max_only_trr_goes_in_maximum() -> None:
    table = _diode_table(
        ["Reverse Voltage", "VR", None, "100 V", None, None, "V"],
        ["Reverse Recovery Time", "trr", "IF = 10 mA", None, None, "4 ns", "ns"],
    )
    params = extract_params([table], category="diodes")
    assert params["reverseRecoveryTime"] == {"maximum": pytest.approx(4e-9)}


def test_extract_typ_and_max_trr() -> None:
    table = _diode_table(
        ["Reverse Recovery Time", "trr", "IF = 0.5 A", None, "35 ns", "50 ns", "ns"],
    )
    params = extract_params([table], category="diodes")
    assert params["reverseRecoveryTime"] == {
        "nominal": pytest.approx(3.5e-8),
        "maximum": pytest.approx(5e-8),
    }


def test_pick_dimension_inline_and_unqualified() -> None:
    assert pick_dimension_from_row(["trr", "4 ns max"], "reverseRecoveryTime") == {
        "maximum": pytest.approx(4e-9)
    }
    assert pick_dimension_from_row(["Reverse recovery time (max)", "75 ns"],
                                   "reverseRecoveryTime") == {"maximum": pytest.approx(7.5e-8)}
    # No qualifier anywhere: the unqualified value is the nominal (ruling 193).
    assert pick_dimension_from_row(["Reverse recovery time", "35 ns"],
                                   "reverseRecoveryTime") == {"nominal": pytest.approx(3.5e-8)}
    q = column_qualifiers([_HEADER])
    assert q == {3: "minimum", 4: "nominal", 5: "maximum"}


def test_extract_other_diode_params_stay_floats() -> None:
    # "DC Reverse Voltage": a bare "Reverse Voltage" label matches no diode pattern.
    table = _diode_table(
        ["DC Reverse Voltage", "VR", None, "100 V", None, None, "V"],
        ["Reverse Recovery Time", "trr", None, None, None, "4 ns", "ns"],
    )
    assert isinstance(extract_params([table], category="diodes")["reverseVoltage"], float)


def test_enrich_summary_carries_a_float_trr() -> None:
    table = _diode_table(
        ["Reverse Recovery Time", "trr", "IF = 10 mA", None, None, "4 ns", "ns"],
    )
    out = enrich_from_text("D1", "diode", "", tables=[table])
    assert out["trr"] == pytest.approx(4e-9)


# ---------------------------------------------------------------------------
# LLM datasheet builder (librarian/fetcher/from_datasheet.py)
# ---------------------------------------------------------------------------

_TEXT = "Reverse recovery time trr IF=0.5A Typ 35 ns Max 50 ns"


def test_builder_max_only_trr_is_maximum() -> None:
    trr, _ = fd._recovery_time({"reverseRecoveryTime": (5e-8, "50 ns")}, {}, _TEXT)
    assert trr == {"maximum": pytest.approx(5e-8)}


def test_builder_typ_and_max_trr() -> None:
    trr, _ = fd._recovery_time(
        {"reverseRecoveryTime": (5e-8, "50 ns"), "reverseRecoveryTimeTypical": (3.5e-8, "35 ns")},
        {}, _TEXT)
    assert trr == {"nominal": pytest.approx(3.5e-8), "maximum": pytest.approx(5e-8)}


def test_builder_identical_typ_and_max_is_dropped() -> None:
    trr, why = fd._recovery_time(
        {"reverseRecoveryTime": (5e-8, "50 ns"), "reverseRecoveryTimeTypical": (5e-8, "50 ns")},
        {}, _TEXT)
    assert trr is None
    assert why  # the reason is reported, not swallowed


def test_builder_seeker_scalar_is_unqualified_nominal() -> None:
    trr, _ = fd._recovery_time({}, {"trr_s": 3.5e-8}, _TEXT)
    assert trr == {"nominal": pytest.approx(3.5e-8)}


def test_builder_disagreed_trr_is_dropped() -> None:
    trr, _ = fd._recovery_time({"reverseRecoveryTime": (5e-8, "50 ns")}, {}, _TEXT,
                               frozenset({"reverseRecoveryTimeTypical"}))
    assert trr is None


def test_diode_envelope_validates_against_the_sas_schema() -> None:
    from heaviside.librarian.tas import validate_component

    # forwardVoltage is required by the SAS diode schema, so the fixture prints one.
    env, _ = fd._diode({"vrrm_V": 100.0, "if_A": 1.0, "vf_V": 0.9}, "D1", "ACME",
                       "https://example.invalid", "example.invalid",
                       text=_TEXT + " 100 V 1 A 0.9 V",
                       verbatim={"reverseRecoveryTime": (5e-8, "50 ns")})
    assert env is not None
    trr = env["semiconductor"]["diode"]["manufacturerInfo"]["datasheetInfo"]["electrical"][
        "reverseRecoveryTime"]
    assert trr == {"maximum": pytest.approx(5e-8)}
    validate_component("diodes", env)


# ---------------------------------------------------------------------------
# Librarian auditor
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad", [{}, {"nominal": None}])
def test_auditor_empty_trr_raises_naming_the_part(bad: dict[str, Any]) -> None:
    with pytest.raises(au.DimensionWithoutValueError) as exc:
        au.audit_component(_diode(bad, mpn="DX"), "diodes")
    assert exc.value.mpn == "DX"
    assert exc.value.field == "reverseRecoveryTime"


# ---------------------------------------------------------------------------
# Generated SAS classes (scripts/gen_types.py from SAS 1573f57)
# ---------------------------------------------------------------------------


def test_generated_mosfet_and_diode_parse_dimensions() -> None:
    from heaviside.types._generated.sas.diode import DiodeElectrical
    from heaviside.types._generated.sas.mosfet import MOSFETElectricalBase

    # drainSourceVoltage and onResistance are required by the SAS mosfet base.
    m = MOSFETElectricalBase.from_dict({"drainSourceVoltage": 100.0, "onResistance": {"maximum": 0.01},
                                        "fallTime": {"maximum": 2.1e-8},
                                        "riseTime": {"nominal": 2.5e-9, "maximum": 4e-9}})
    assert m.fall_time.maximum == 2.1e-8
    assert m.to_dict()["fallTime"] == {"maximum": 2.1e-8}
    d = DiodeElectrical.from_dict({"reverseRecoveryTime": {"maximum": 4e-9}})
    assert d.reverse_recovery_time.maximum == 4e-9
