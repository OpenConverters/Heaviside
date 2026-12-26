"""SAS diode junctionCapacitance is a PEAS dimensionWithTolerance (SAS cj-dwt, Alf 2026-12-27, D0/D2).

The printed typical goes in ``nominal``, a value printed in the MAX column only is ``{"maximum": c}``
alone, both when the sheet prints both. The librarian table extractor must write that shape (a bare
float would fail the SAS schema, and a MAX-only C_j must never be stored as a typical); the auditor
refuses an object with no bound naming the part; the web UI maps the object to its Min/Typ/Max cells.
"""
from __future__ import annotations

from typing import Any

import pytest

from heaviside.librarian import auditor as au
from heaviside.librarian.datasheet.extract import extract_params

_HEADER = ["Parameter", "Symbol", "Test conditions", "Min", "Typ", "Max", "Unit"]


def _diode_table(*rows: list[str | None]) -> list[list[str | None]]:
    return [["Electrical Characteristics"], _HEADER, *rows]


def _diode(cj: Any, *, mpn: str = "D1") -> dict[str, Any]:
    return {
        "semiconductor": {
            "diode": {
                "manufacturerInfo": {
                    "name": "ACME",
                    "reference": mpn,
                    "status": "production",
                    "datasheetUrl": "https://example.invalid",
                    "datasheetInfo": {
                        "electrical": {"reverseVoltage": 100.0, "forwardCurrent": 0.2,
                                       "forwardVoltage": 1.0, "junctionCapacitance": cj},
                        "part": {"partNumber": mpn, "subType": "switching", "case": "SOD-123"},
                    },
                }
            }
        }
    }


def test_extract_max_only_cj_goes_in_maximum() -> None:
    # 1N4148-style row: "Junction Capacitance  Cj  VR = 0 V, f = 1 MHz  -  -  4  pF".
    table = _diode_table(
        ["Junction Capacitance", "Cj", "VR = 0 V, f = 1 MHz", None, None, "4 pF", "pF"],
    )
    params = extract_params([table], category="diodes")
    assert params["junctionCapacitance"] == {"maximum": pytest.approx(4e-12)}


def test_extract_typ_and_max_cj() -> None:
    table = _diode_table(
        ["Junction Capacitance", "Cj", "VR = 0 V, f = 1 MHz", None, "4.0 pF", "5.0 pF", "pF"],
    )
    params = extract_params([table], category="diodes")
    assert params["junctionCapacitance"] == {
        "nominal": pytest.approx(4e-12),
        "maximum": pytest.approx(5e-12),
    }


def test_extract_typ_only_cj_is_nominal() -> None:
    # Nexperia PESD5V0L2BT-Q: C_d printed in the TYP column only.
    table = _diode_table(
        ["Junction Capacitance", "Cj", "VR = 0 V, f = 1 MHz", None, "75 pF", None, "pF"],
    )
    params = extract_params([table], category="diodes")
    assert params["junctionCapacitance"] == {"nominal": pytest.approx(7.5e-11)}


@pytest.mark.parametrize("bad", [{}, {"nominal": None}])
def test_auditor_empty_cj_raises_naming_the_part(bad: dict[str, Any]) -> None:
    with pytest.raises(au.DimensionWithoutValueError) as exc:
        au.audit_component(_diode(bad, mpn="DX"), "diodes")
    assert exc.value.mpn == "DX"
    assert exc.value.field == "junctionCapacitance"


def test_generated_diode_parses_a_cj_dimension() -> None:
    from heaviside.types._generated.sas.diode import DiodeElectrical

    d = DiodeElectrical.from_dict({"junctionCapacitance": {"maximum": 4e-12}})
    assert d.junction_capacitance.maximum == 4e-12
    assert d.to_dict()["junctionCapacitance"] == {"maximum": 4e-12}
