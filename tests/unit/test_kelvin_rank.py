"""Kelvin as the crossref ranker: the glue that feeds it and reads it back."""

from __future__ import annotations

from types import SimpleNamespace as NS

import pytest

from heaviside.pipeline import kelvin_rank


def test_magnetic_requirements_carry_the_fae_margins() -> None:
    from heaviside.pipeline.crossref_pipeline import _IR_MARGIN, _ISAT_MARGIN

    req = kelvin_rank.stress_requirements("magnetic", NS(v_peak=None, i_peak=3.45, i_rms=3.0,
                                                         i_avg=None))
    assert req["saturation_current"] == pytest.approx(3.45 * _ISAT_MARGIN)
    assert req["rated_current"] == pytest.approx(3.0 * _IR_MARGIN)


def test_no_stress_no_requirements() -> None:
    assert kelvin_rank.stress_requirements("magnetic", None) == {}
    assert kelvin_rank.stress_requirements("resistor", NS(v_peak=5, i_peak=1, i_rms=1,
                                                          i_avg=1)) == {}


def test_unknown_identity_original_gets_no_candidates() -> None:
    # A connector of which nothing is known cannot be matched to anything.
    assert kelvin_rank.rank({"ref_des": "J1"}, "connector", [{"x": 1}]) == ([], {})


def test_summaries_carry_kelvins_rank_and_verdict() -> None:
    from heaviside.pipeline.crossref_pipeline import _candidate_summaries_for_llm

    env = {"capacitor": {"manufacturerInfo": {"reference": "A", "datasheetInfo": {
        "electrical": {"capacitance": 1e-6}, "part": {"case": "0402"}}}}}
    env2 = {"capacitor": {"manufacturerInfo": {"reference": "B", "datasheetInfo": {
        "electrical": {"capacitance": 1e-6}, "part": {"case": "0402"}}}}}
    s = _candidate_summaries_for_llm([env, env2], "capacitor", None, limit=5, kelvin_verdicts={
        "A": {"status": "recommended", "grade": "drop_in"}, "B": {"status": "partial"}})
    assert s[0]["kelvin"] == {"rank": 1, "status": "recommended", "grade": "drop_in"}
    assert s[1]["kelvin"]["rank"] == 2


# ── lifecycle_status: every Kelvin substitute carries its record's stated status ──

def _inductor(mpn: str, **info) -> dict:
    return {"magnetic": {"manufacturerInfo": {"reference": mpn, **info, "datasheetInfo": {
        "electrical": {"inductance": 10e-6}}}}}


def test_spec_carries_the_stated_lifecycle_status() -> None:
    spec = kelvin_rank.kelvin_spec(_inductor("A", status="nrnd"), "magnetic", "0")
    assert spec["lifecycle_status"] == kelvin_rank.LifecycleStatus.NRND


def test_a_record_stating_no_status_is_null_not_production() -> None:
    spec = kelvin_rank.kelvin_spec(_inductor("A"), "magnetic", "0")
    assert "lifecycle_status" in spec and spec["lifecycle_status"] is None


def test_a_status_outside_the_peas_enum_raises() -> None:
    with pytest.raises(kelvin_rank.LifecycleStatusError):
        kelvin_rank.kelvin_spec(_inductor("A", status="active"), "magnetic", "0")


def test_an_envelope_without_manufacturer_info_raises() -> None:
    with pytest.raises(kelvin_rank.LifecycleStatusError):
        kelvin_rank.kelvin_spec({"magnetic": {}}, "magnetic", "0")


def test_kelvin_cross_reference_accepts_kelvin_spec_substitutes() -> None:
    # Kelvin's cross_reference refuses a substitute with no lifecycle_status key; the
    # specs Heaviside builds must pass, and Kelvin must read the stated status from them.
    import PyKelvin

    original = kelvin_rank.kelvin_spec(_inductor("ORIG", status="production"), "magnetic")
    subs = [kelvin_rank.kelvin_spec(_inductor("LIVE", status="production"), "magnetic", "0"),
            kelvin_rank.kelvin_spec(_inductor("GONE", status="obsolete"), "magnetic", "1"),
            kelvin_rank.kelvin_spec(_inductor("UNSTATED"), "magnetic", "2")]
    result = PyKelvin.cross_reference("magnetic", original, subs, {"original_verified": True})
    lifecycle = {c["mpn"]: next(p["verdict"] for p in c["params"] if p["name"] == "lifecycle")
                 for c in result["candidates"] if any(p["name"] == "lifecycle" for p in c["params"])}
    assert lifecycle == {"GONE": "fail", "UNSTATED": "unverified"}
