"""CAS ``electrical.dissipationFactor`` is a PEAS dimensionWithTolerance.

Since CAS a69220b (Alf rulings 193/197, 2026-12-20) the field is no longer a
bare number: a typical (or the only, unqualified) value is ``{"nominal": x}``
and a limit the sheet prints ("tan δ ≤ 0.1", "2.5 % max", a class-1
"Q ≥ 1000") is ``{"maximum": x}`` alone. These tests pin how Heaviside's
librarian writes and reads that shape:

* the datasheet table extractor emits the dimension (with the bound taken
  from an inline qualifier, a Min / Typ / Max column, or the parameter name;
  percentages divided by 100; Q rows converted to DF = 1/Q with the bound
  flipped);
* the auditor reads it through the shared resolver;
* the generated CAS class parses it as a ``DimensionWithTolerance``.
"""

from __future__ import annotations

from typing import Any

import pytest

from heaviside.librarian import auditor as au
from heaviside.librarian.datasheet.extract import (
    column_qualifiers,
    extract_params,
    match_param_name,
    pick_dissipation_factor_from_row,
)

pytestmark = pytest.mark.unit


def _cap_table(*rows: list[str | None]) -> list[list[str | None]]:
    return [
        ["Electrical Characteristics", None, None, None, None, None],
        ["Parameter", "Symbol", "Conditions", "Min", "Typ", "Max"],
        ["Capacitance", "C", "1 kHz", None, "100 nF", None],
        *rows,
    ]


# ---------------------------------------------------------------------------
# Extractor
# ---------------------------------------------------------------------------


def test_tan_delta_name_matches_dissipation_factor() -> None:
    # The pattern used to hold the UTF-8 bytes of δ read as Latin-1, so a
    # "tan δ" row was never recognised.
    assert match_param_name("tan δ", "capacitors") == "dissipationFactor"


def test_max_column_becomes_maximum_and_ignores_condition_column() -> None:
    table = _cap_table(["Dissipation Factor", "tan δ", "120 Hz", None, None, "0.1"])
    params = extract_params([table], category="capacitors")
    assert params["dissipationFactor"] == {"maximum": 0.1}


def test_typ_and_max_columns_fill_both_bounds() -> None:
    table = _cap_table(["Dissipation Factor", "DF", "1 kHz", None, "0.01", "0.025"])
    params = extract_params([table], category="capacitors")
    assert params["dissipationFactor"] == {"nominal": 0.01, "maximum": 0.025}


def test_unqualified_value_is_nominal() -> None:
    table = [
        ["Electrical Characteristics", None],
        ["Dissipation Factor", "0.02"],
    ]
    params = extract_params([table], category="capacitors")
    assert params["dissipationFactor"] == {"nominal": 0.02}


@pytest.mark.parametrize(
    ("cell", "expected"),
    [
        ("2.5 % max", {"maximum": 0.025}),
        ("≤ 0.1", {"maximum": 0.1}),
        ("<= 0.1", {"maximum": 0.1}),
        ("typ. 0.5 %", {"nominal": 0.005}),
        ("1.5 %", {"nominal": 0.015}),
    ],
)
def test_inline_qualifier_and_percent(cell: str, expected: dict[str, float]) -> None:
    assert pick_dissipation_factor_from_row(["Dissipation Factor", cell]) == expected


def test_percent_unit_column_divides_by_100() -> None:
    table = [
        ["Electrical Characteristics", None, None, None],
        ["Parameter", "Max", "Unit", None],
        ["Dissipation Factor", "3.5", "%", None],
    ]
    params = extract_params([table], category="capacitors")
    assert params["dissipationFactor"] == {"maximum": 0.035}


def test_max_in_parameter_name() -> None:
    assert pick_dissipation_factor_from_row(["Dissipation Factor (max)", "0.03"]) == {
        "maximum": 0.03
    }


def test_quality_factor_minimum_is_dissipation_factor_maximum() -> None:
    table = _cap_table(["Q", None, "1 MHz", "1000", None, None])
    params = extract_params([table], category="capacitors")
    assert params["dissipationFactor"] == {"maximum": pytest.approx(0.001)}


def test_inline_quality_factor_limit() -> None:
    row = ["Quality Factor", "Q ≥ 1000"]
    assert pick_dissipation_factor_from_row(row, quality_factor=True) == {
        "maximum": pytest.approx(0.001)
    }


def test_quality_factor_never_read_outside_capacitors() -> None:
    table = [
        ["Electrical Characteristics", None],
        ["Q", "1000"],
    ]
    assert "dissipationFactor" not in extract_params([table], category="resistors")


@pytest.mark.parametrize(
    ("row", "kwargs"),
    [
        (["Dissipation Factor", "n/a"], {}),
        (["Q", "0"], {"quality_factor": True}),
        (["Q", "10 %"], {"quality_factor": True}),
    ],
)
def test_unreadable_rows_raise(row: list[str], kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        pick_dissipation_factor_from_row(row, **kwargs)


def test_two_values_for_one_bound_raise() -> None:
    row = ["Dissipation Factor", "0.1 max", "0.2 max"]
    quals = {1: "maximum", 2: "maximum"}
    with pytest.raises(ValueError, match="two maximum"):
        pick_dissipation_factor_from_row(row, qualifiers=quals)


def test_column_qualifiers_reads_header_row() -> None:
    table = _cap_table()
    assert column_qualifiers(table) == {3: "minimum", 4: "nominal", 5: "maximum"}


def test_other_params_stay_floats() -> None:
    table = _cap_table(["Dissipation Factor", "tan δ", "120 Hz", None, None, "0.1"])
    params = extract_params([table], category="capacitors")
    # Only dissipationFactor changed shape; every other key is still a float.
    assert isinstance(params["capacitance"], float)


# ---------------------------------------------------------------------------
# Auditor
# ---------------------------------------------------------------------------


def _capacitor(df: Any) -> dict[str, Any]:
    return {
        "capacitor": {
            "manufacturerInfo": {
                "reference": "TC1",
                "datasheetInfo": {
                    "part": {"partNumber": "TC1", "technology": "ceramic-class-2"},
                    "electrical": {
                        "capacitance": {"nominal": 1e-6},
                        "ratedVoltage": 50,
                        "esr": 0.05,
                        "rippleCurrent": 1.5,
                        "lifetimeHours": 2000,
                        "dissipationFactor": df,
                    },
                },
            }
        }
    }


def _df_gaps(df: Any) -> dict[str, str]:
    audit = au.audit_component(_capacitor(df), "capacitors")
    return {gap.field: gap.status for gap in audit.required_failures}


@pytest.mark.parametrize("df", [{"nominal": 0.025}, {"maximum": 0.1}])
def test_auditor_dimension_is_present(df: dict[str, float]) -> None:
    assert "dissipationFactor" not in _df_gaps(df)


def test_auditor_zero_dimension_is_zero() -> None:
    assert _df_gaps({"maximum": 0.0})["dissipationFactor"] == au.FieldStatus.ZERO


@pytest.mark.parametrize("df", [{"excludeMaximum": True}, {}, {"nominal": None}])
def test_auditor_empty_dimension_raises_naming_the_part(df: dict[str, Any]) -> None:
    # Alf ruling 193 (2026-12-21): no fallback to a NULL gap; a typed error
    # carrying the part and the field.
    with pytest.raises(au.DimensionWithoutValueError) as exc:
        au.audit_component(_capacitor(df), "capacitors")
    assert exc.value.mpn == "TC1"
    assert exc.value.field == "dissipationFactor"
    assert exc.value.category == "capacitors"
    assert "TC1" in str(exc.value)


def test_auditor_resolves_dimension_with_shared_rule() -> None:
    # nominal -> mid-point of minimum and maximum -> maximum -> minimum; the old
    # hand-read took the minimum first and so called {0, 0.1} a zero field.
    elec = au._extract_electrical(_capacitor({"minimum": 0.0, "maximum": 0.1}), "capacitors")
    assert elec["dissipationFactor"] == pytest.approx(0.05)


# ---------------------------------------------------------------------------
# Generated CAS class
# ---------------------------------------------------------------------------


def test_generated_capacitor_parses_dimension() -> None:
    try:
        from heaviside.types._generated.cas.capacitor import (
            CapacitorElectrical,
            DimensionWithTolerance,
        )
    except ImportError:
        pytest.skip("generated types absent — run `make types`")
    elec = CapacitorElectrical.from_dict(
        {"capacitance": {"nominal": 1e-6}, "dissipationFactor": {"maximum": 0.1}}
    )
    assert isinstance(elec.dissipation_factor, DimensionWithTolerance)
    assert elec.dissipation_factor.maximum == 0.1
    assert elec.to_dict()["dissipationFactor"] == {"maximum": 0.1}
