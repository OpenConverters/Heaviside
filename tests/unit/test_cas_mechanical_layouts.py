"""CAS states a capacitor's body in two layouts while the records move (ABT #4419).

The former groups ``mechanical.dimensions`` / ``mechanical.shape`` and the PEAS block directly
under ``mechanical``. Real records, moved here by the table of CAS docs/schema.md, must validate
and give Heaviside the same body size and package either way.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from heaviside.librarian.tas import validate_component
from heaviside.pipeline.crossref_pipeline import (
    _extract_dimensions,
    _extract_package,
    _source_footprint_gap,
)

_RECORDS = [
    json.loads(line)
    for line in (Path(__file__).parents[1] / "fixtures" / "cas_mechanical_layouts.ndjson")
    .read_text(encoding="utf-8")
    .splitlines()
]
_ASSEMBLY = {
    "SMT": "smt",
    "THT": "tht",
    "Screw Type": "screw",
    "Chassis Mount": "chassis",
    "Snap-In": "tht",
}


def _datasheet(env: dict[str, Any]) -> dict[str, Any]:
    return env["capacitor"]["manufacturerInfo"]["datasheetInfo"]


def _moved(env: dict[str, Any]) -> dict[str, Any]:
    env = copy.deepcopy(env)
    mech = _datasheet(env)["mechanical"]
    shape, dims = mech.pop("shape"), mech.pop("dimensions", {})
    assembly = shape.pop("assembly")
    mech["assemblyType"] = _ASSEMBLY[assembly]
    if assembly == "Snap-In":
        mech["terminalStyle"] = "snapIn"
    mech.update({k: v for k, v in {**dims, **shape}.items() if v is not None})
    return env


def _mpn(env: dict[str, Any]) -> str:
    return str(_datasheet(env)["part"]["partNumber"])


@pytest.mark.parametrize("env", _RECORDS, ids=_mpn)
def test_both_layouts_validate_and_read_the_same(env: dict[str, Any]) -> None:
    moved = _moved(env)
    assert not {"shape", "dimensions"} & _datasheet(moved)["mechanical"].keys()
    for layout in (env, moved):
        validate_component("capacitors", layout)
    assert _extract_package(moved, "capacitor") == _extract_package(env, "capacitor")
    assert _extract_dimensions(moved, "capacitor") == _extract_dimensions(env, "capacitor")


def test_the_body_is_read_from_the_new_layout() -> None:
    chip = next(e for e in _RECORDS if _mpn(e) == "CDR04BX184AKUR")
    assert _extract_dimensions(_moved(chip), "capacitor") == (0.00457, 0.00318, None)


def test_the_footprint_gap_names_the_sizes_the_record_states() -> None:
    """A can without a width: the message lists its length in both layouts."""
    can = next(e for e in _RECORDS if _mpn(e) == "ALC10D102DD200")
    for layout in (can, _moved(can)):
        comp = {"component_type": "capacitor", "_source_env": layout}
        assert "has length 40 mm but no width" in _source_footprint_gap(comp)
