"""Diode V_F / I_R and semiconductor R_th are PEAS dimensionWithTolerance values.

Alf ruling 231 (2026-12-26): SAS diode ``forwardVoltage`` and
``reverseLeakageCurrent`` and the PEAS semiconductor thermal resistances
(``thermalResistanceJunctionCase`` / ``...JunctionAmbient`` / ...) hold the
printed typical in ``nominal`` and a MAX-column value as ``{"maximum": x}``.
The TAS migration rewrites every bare typical to ``{"nominal": x}``. Readers
resolve them with the shared resolver, nominal preferred (ruling 233 Q-B), so
a migrated record reads exactly what the bare value read; writers emit the
object, the bound named by the column the number came from.
"""

from __future__ import annotations

from typing import Any

import pytest

from heaviside.catalogue import Diode
from heaviside.catalogue.selector import Mosfet
from heaviside.librarian.fetcher import from_datasheet as fd
from heaviside.librarian.fetcher.convert import convert_digikey_to_tas_diode
from heaviside.pipeline.crossref_pipeline import _summarize_candidate


def _diode(vf: Any, *, ir: Any = None, rja: Any = None, rjc: Any = None,
           mpn: str = "D1") -> dict[str, Any]:
    elec: dict[str, Any] = {"reverseVoltage": 100.0, "forwardCurrent": 1.0}
    if vf is not None:
        elec["forwardVoltage"] = vf
    if ir is not None:
        elec["reverseLeakageCurrent"] = ir
    di: dict[str, Any] = {
        "electrical": elec,
        "part": {"partNumber": mpn, "subType": "fastRecovery", "case": "SOD-123"},
    }
    thermal = {k: v for k, v in (("thermalResistanceJunctionAmbient", rja),
                                 ("thermalResistanceJunctionCase", rjc)) if v is not None}
    if thermal:
        di["thermal"] = thermal
    return {"semiconductor": {"diode": {"manufacturerInfo": {
        "name": "ACME", "reference": mpn, "status": "production",
        "datasheetUrl": "https://example.invalid", "datasheetInfo": di}}}}


def _mosfet(rja: Any, rjc: Any, *, mpn: str = "M1") -> dict[str, Any]:
    return {"semiconductor": {"mosfet": {"manufacturerInfo": {
        "name": "ACME", "reference": mpn, "status": "production",
        "datasheetInfo": {
            "part": {"partNumber": mpn, "subType": "nChannel", "case": "TO-220"},
            "electrical": {"drainSourceVoltage": 100.0, "continuousDrainCurrent": 10.0,
                           "onResistance": 0.01},
            "thermal": {"thermalResistanceJunctionAmbient": rja,
                        "thermalResistanceJunctionCase": rjc},
        }}}}}


# ---------------------------------------------------------------------------
# Catalogue selector
# ---------------------------------------------------------------------------


def test_selector_keeps_a_rectifier_whose_vf_is_migrated() -> None:
    # The isinstance(number) test read {"nominal": 0.9} as absent, and a rectifier
    # without V_F is dropped (None).
    bare = Diode.from_envelope(_diode(0.9, rja=62.0, rjc=4.5))
    mig = Diode.from_envelope(_diode({"nominal": 0.9}, rja={"nominal": 62.0},
                                     rjc={"nominal": 4.5}))
    assert bare is not None
    assert mig is not None
    assert mig.vf_typ == bare.vf_typ == pytest.approx(0.9)
    assert mig.rth_ja == bare.rth_ja == pytest.approx(62.0)
    assert mig.rth_jc == bare.rth_jc == pytest.approx(4.5)


def test_selector_vf_prefers_the_typical_and_reaches_a_lone_maximum() -> None:
    both = Diode.from_envelope(_diode({"nominal": 0.9, "maximum": 1.1}))
    assert both is not None
    assert both.vf_typ == pytest.approx(0.9)
    mx = Diode.from_envelope(_diode({"maximum": 1.1}))
    assert mx is not None
    assert mx.vf_typ == pytest.approx(1.1)


def test_selector_mosfet_rth_reads_migrated_objects() -> None:
    bare = Mosfet.from_envelope(_mosfet(40.0, 0.5))
    mig = Mosfet.from_envelope(_mosfet({"nominal": 40.0}, {"nominal": 0.5}))
    assert bare is not None
    assert mig is not None
    assert mig.rth_ja == bare.rth_ja == pytest.approx(40.0)
    assert mig.rth_jc == bare.rth_jc == pytest.approx(0.5)


@pytest.mark.parametrize("bad", [{}, {"nominal": None}, "0.9 V"])
def test_selector_unresolvable_vf_or_rth_raises_naming_the_part(bad: Any) -> None:
    with pytest.raises(ValueError, match="DBAD"):
        Diode.from_envelope(_diode(bad, mpn="DBAD"))
    with pytest.raises(ValueError, match="MBAD"):
        Mosfet.from_envelope(_mosfet(bad, 0.5, mpn="MBAD"))


# ---------------------------------------------------------------------------
# Cross-reference summary
# ---------------------------------------------------------------------------


def test_crossref_summary_resolves_vf_and_reads_rth_from_thermal() -> None:
    s = _summarize_candidate(_diode({"nominal": 0.9}), "diode")
    assert s["vf"] == pytest.approx(0.9)
    m = _summarize_candidate(_mosfet({"nominal": 40.0}, {"nominal": 0.5}), "mosfet")
    assert m["rth_jc"] == pytest.approx(0.5)
    assert _summarize_candidate(_diode(None), "diode")["vf"] is None


# ---------------------------------------------------------------------------
# Writers
# ---------------------------------------------------------------------------


def test_digikey_max_vf_is_a_maximum_and_leakage_a_nominal() -> None:
    from heaviside.librarian.tas import validate_component

    payload = {
        "ManufacturerPartNumber": "C3D04060A",
        "Manufacturer": {"Value": "Wolfspeed"},
        "DigiKeyPartNumber": "C3D04060A-ND",
        "ProductStatus": "Active",
        "PrimaryDatasheet": "https://wolfspeed.com/C3D04060A.pdf",
        "Description": {"ProductDescription": "DIODE SCHOTTKY 600V 4A TO220AC SiC"},
        "Parameters": [
            {"Parameter": "Voltage - DC Reverse (Vr) (Max)", "Value": "600 V"},
            {"Parameter": "Voltage - Forward (Vf) (Max) @ If", "Value": "1.5 V"},
            {"Parameter": "Current - Average Rectified (Io)", "Value": "4 A"},
            {"Parameter": "Current - Reverse Leakage @ Vr", "Value": "50 \u00b5A"},
            {"Parameter": "Supplier Device Package", "Value": "TO-220AC"},
        ],
    }
    env = convert_digikey_to_tas_diode(payload)
    e = env["semiconductor"]["diode"]["manufacturerInfo"]["datasheetInfo"]["electrical"]
    assert e["forwardVoltage"] == {"maximum": pytest.approx(1.5)}
    assert e["reverseLeakageCurrent"] == {"nominal": pytest.approx(50e-6)}
    validate_component("diodes", env)


_VF_TEXT = "Forward voltage VF IF=1A Typ 0.85 V Max 1.0 V"


def test_builder_verbatim_vf_is_the_maximum_it_asked_for() -> None:
    vf, _ = fd._forward_voltage({"forwardVoltage": (1.0, "1.0 V")}, {}, _VF_TEXT)
    assert vf == {"maximum": pytest.approx(1.0)}


def test_builder_seeker_vf_is_unqualified_nominal() -> None:
    vf, _ = fd._forward_voltage({}, {"vf_V": 0.85}, _VF_TEXT)
    assert vf == {"nominal": pytest.approx(0.85)}


def test_builder_disagreed_vf_is_dropped() -> None:
    vf, why = fd._forward_voltage({"forwardVoltage": (1.0, "1.0 V")}, {"vf_V": 0.85},
                                  _VF_TEXT, frozenset({"forwardVoltage"}))
    assert vf is None
    assert why


def test_builder_diode_envelope_validates_against_the_sas_schema() -> None:
    from heaviside.librarian.tas import validate_component

    env, _ = fd._diode({"vrrm_V": 100.0, "if_A": 1.0}, "D1", "ACME",
                       "https://example.invalid", "example.invalid",
                       text=_VF_TEXT + " 100 V 1 A",
                       verbatim={"forwardVoltage": (1.0, "1.0 V")})
    assert env is not None
    e = env["semiconductor"]["diode"]["manufacturerInfo"]["datasheetInfo"]["electrical"]
    assert e["forwardVoltage"] == {"maximum": pytest.approx(1.0)}
    validate_component("diodes", env)


# ---------------------------------------------------------------------------
# Generated classes (scripts/gen_types.py from the ruling-231 schemas)
# ---------------------------------------------------------------------------


def test_generated_diode_parses_vf_and_leakage_objects() -> None:
    from heaviside.types._generated.sas.diode import DiodeElectrical

    d = DiodeElectrical.from_dict({"forwardVoltage": {"nominal": 0.9, "maximum": 1.1},
                                   "reverseLeakageCurrent": {"maximum": 5e-6}})
    assert d.forward_voltage.nominal == 0.9
    assert d.forward_voltage.maximum == 1.1
    assert d.reverse_leakage_current.maximum == 5e-6
    assert d.to_dict()["forwardVoltage"] == {"nominal": 0.9, "maximum": 1.1}
