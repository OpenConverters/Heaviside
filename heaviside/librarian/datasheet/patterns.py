"""Per-category datasheet parameter patterns + required-field sets.

These are the **standardised parameter keys** the extractor emits
and the **regex patterns** it uses to recognise them in the
parameter-name column of a datasheet's Electrical Characteristics
table.

The key set deliberately overlaps the SAS / RAS / CAS electrical
schemas — e.g. a MOSFET datasheet's "RDS(ON)" row produces
``"onResistance"``, matching ``sas.mosfet.electrical.onResistance``.
The extractor itself is schema-agnostic; the *caller* (typically an
``enrich_*`` helper, or the ``component-librarian`` agent) is
responsible for splicing extracted values into a TAS envelope.

Required-field sets
-------------------

``REQUIRED_<CAT>`` mirrors the schema-required electrical fields the
:mod:`heaviside.librarian.fetcher.convert` converters enforce — so
that a datasheet-only enrichment path can fail with the exact same
``IncompleteSourceError.missing_field`` strings as a distributor-only
path.  This makes the auditor → librarian repair-recipe loop coherent
across both enrichment sources.

Why explicit patterns instead of a fuzzy LLM matcher?
-----------------------------------------------------

Regex patterns are deterministic and auditable: when the librarian
agent reports "datasheet missing reverseRecoveryCharge", we can show
exactly which strings *would* have matched.  The Proteus reader used
a similar regex approach; we keep it and tighten the failure path
(strict, no silent ``None``).
"""

from __future__ import annotations

__all__ = [
    "CAPACITOR_QUALITY_FACTOR_PATTERNS",
    "CATEGORY_PATTERNS",
    "DIMENSION_PARAMS_BY_CATEGORY",
    "PARAM_UNITS",
    "REQUIRED_BY_CATEGORY",
    "UNQUALIFIED_BOUND_BY_PARAM",
]


# Parameter name → list of regex patterns matching the *first*
# column ("Parameter" / "Characteristic") of an Electrical
# Characteristics table.  Patterns are tested case-insensitively
# against both the raw cell text and a whitespace-stripped form (so
# "V\nDS" matches "VDS"-style patterns).
#
# Order within each list is significant — the *first* matching
# pattern wins.  We list the most specific patterns first to avoid
# e.g. a bare "Drain Current" row swallowing a "Pulsed Drain
# Current" row.

_MOSFET_PATTERNS: dict[str, list[str]] = {
    "drainSourceVoltage": [
        r"Drain[-\s]?Source\s+Voltage",
        r"V\(BR\)DSS",
        r"VDS\s*\(BR\)",
        r"VDSS",
        r"Breakdown\s+Voltage",
    ],
    "onResistance": [
        r"Static\s+Drain[-\s]?Source\s+On[-\s]?Resistance",
        r"Drain[-\s]?Source\s+On[-\s]?Resistance",
        r"RDS\(ON\)",
        r"Rds\(on\)",
        r"On[-\s]?Resistance",
    ],
    "continuousDrainCurrent": [
        r"Continuous\s+Drain\s+Current",
        r"ID\s*\(Continuous\)",
        r"Drain\s+Current\s+\(Continuous\)",
    ],
    "totalGateCharge": [
        r"Total\s+Gate\s+Charge",
        r"Qg\s*\(total\)",
        r"\bQg\b",
    ],
    "gateThresholdVoltage": [
        r"Gate\s+Threshold\s+Voltage",
        r"VGS\(th\)",
        r"V\(GS\)\(th\)",
        r"\bVTH\b",
    ],
    "outputCapacitance": [
        r"Output\s+Capacitance",
        r"\bCoss\b",
    ],
    "reverseTransferCapacitance": [
        r"Reverse\s+Transfer\s+Capacitance",
        r"\bCrss\b",
    ],
    "inputCapacitance": [
        r"Input\s+Capacitance",
        r"\bCiss\b",
    ],
    "gateDrainCharge": [
        r"Gate[-\s]?Drain\s+Charge",
        r"\bQgd\b",
        r"Miller\s+Charge",
    ],
    "gateSourceCharge": [
        r"Gate[-\s]?Source\s+Charge",
        r"\bQgs\b",
    ],
    "reverseRecoveryCharge": [
        r"Reverse\s+Recovery\s+Charge",
        r"\bQrr\b",
    ],
    "reverseRecoveryTime": [
        r"Reverse\s+Recovery\s+Time",
        r"\btrr\b",
    ],
    "bodyDiodeForwardVoltage": [
        r"Body\s+Diode\s+Forward\s+Voltage",
        r"Source[-\s]?Drain\s+Diode\s+Forward\s+Voltage",
        r"\bVSD\b",
    ],
}


_DIODE_PATTERNS: dict[str, list[str]] = {
    "reverseVoltage": [
        r"Repetitive\s+Peak\s+Reverse\s+Voltage",
        r"DC\s+Reverse\s+Voltage",
        r"VRRM",
        r"\bVR\b",
    ],
    "forwardVoltage": [
        r"Forward\s+Voltage",
        r"\bVF\b",
    ],
    "forwardCurrent": [
        r"Average\s+Rectified\s+Forward\s+Current",
        r"Forward\s+Current\s+\(Average\)",
        r"IF\(AV\)",
        r"\bIO\b",
    ],
    "reverseRecoveryCharge": [
        r"Reverse\s+Recovery\s+Charge",
        r"\bQrr\b",
    ],
    "reverseRecoveryTime": [
        r"Reverse\s+Recovery\s+Time",
        r"\btrr\b",
    ],
    "junctionCapacitance": [
        r"Junction\s+Capacitance",
        r"\bCj\b",
        r"\bCt\b",
    ],
}


_IGBT_PATTERNS: dict[str, list[str]] = {
    "collectorEmitterVoltage": [
        r"Collector[-\s]?Emitter\s+Voltage",
        r"VCES",
        r"V\(BR\)CES",
    ],
    "collectorEmitterSaturation": [
        r"Collector[-\s]?Emitter\s+Saturation\s+Voltage",
        r"VCE\(sat\)",
        r"VCE\(on\)",
    ],
    "continuousCollectorCurrent": [
        r"Continuous\s+Collector\s+Current",
        r"IC\s*\(continuous\)",
        r"IC25",  # Ic @ Tc=25°C — common datasheet shorthand
    ],
    "gateEmitterThreshold": [
        r"Gate[-\s]?Emitter\s+Threshold\s+Voltage",
        r"VGE\(th\)",
    ],
    "turnOnEnergy": [
        r"Turn[-\s]?On\s+Switching\s+Energy",
        r"\bEon\b",
    ],
    "turnOffEnergy": [
        r"Turn[-\s]?Off\s+Switching\s+Energy",
        r"\bEoff\b",
    ],
}


_CAPACITOR_PATTERNS: dict[str, list[str]] = {
    "capacitance": [
        r"^Capacitance$",
        r"Nominal\s+Capacitance",
        r"\bCAP\b",
    ],
    "ratedVoltage": [
        r"Rated\s+Voltage",
        r"Working\s+Voltage",
        r"WVDC",
        r"\bUR\b",
    ],
    "esr": [
        r"Equivalent\s+Series\s+Resistance",
        r"\bESR\b",
    ],
    "rippleCurrent": [
        r"Rated\s+Ripple\s+Current",
        r"Ripple\s+Current",
        r"\bIR\b",
    ],
    "leakageCurrent": [
        r"Leakage\s+Current",
        r"\bILC\b",
    ],
    # Extracted as a CAS dimensionWithTolerance, not a float: see
    # :func:`heaviside.librarian.datasheet.extract.pick_dissipation_factor_from_row`.
    "dissipationFactor": [
        r"Dissipation\s+Factor",
        r"\btan\s*δ",  # tan δ (Greek small delta, U+03B4)
        r"\bDF\b",
    ],
}


#: Capacitor rows that state the quality factor Q instead of the dissipation
#: factor (class-1 ceramics: "Q >= 1000"). DF = 1/Q, so a printed Q minimum
#: is a DF maximum. Tested only when no ``dissipationFactor`` pattern matched.
CAPACITOR_QUALITY_FACTOR_PATTERNS: list[str] = [
    r"Quality\s+Factor",
    r"^Q$",
    r"^Q\s*\(",
]


_RESISTOR_PATTERNS: dict[str, list[str]] = {
    "resistance": [
        r"Resistance\s+Value",
        r"^Resistance$",
        r"Nominal\s+Resistance",
    ],
    "tolerance": [
        r"^Tolerance$",
        r"Resistance\s+Tolerance",
    ],
    "powerRating": [
        r"Power\s+Rating",
        r"Rated\s+Power",
        r"^Power$",
    ],
    "temperatureCoefficient": [
        r"Temperature\s+Coefficient",
        r"\bTCR\b",
    ],
    "maximumVoltage": [
        r"Maximum\s+Working\s+Voltage",
        r"Limiting\s+Element\s+Voltage",
    ],
}


CATEGORY_PATTERNS: dict[str, dict[str, list[str]]] = {
    "mosfets": _MOSFET_PATTERNS,
    "diodes": _DIODE_PATTERNS,
    "igbts": _IGBT_PATTERNS,
    "capacitors": _CAPACITOR_PATTERNS,
    "resistors": _RESISTOR_PATTERNS,
}


# Extracted keys whose schema type is a PEAS dimensionWithTolerance, per category.
# The extractor reads these rows into {nominal / minimum / maximum} from the
# Min / Typ / Max column a number sits in, so a value printed only as a maximum is
# never stored as a typical. SAS 1573f57 (Alf ruling 218): mosfet body-diode and
# diode reverseRecoveryTime; SAS cj-dwt (Alf 2026-12-27): diode junctionCapacitance, so
# a C_j printed in the MAX column only is stored {"maximum": c}, never as a typical.
# (CAS dissipationFactor has its own reader, with the Q -> 1/Q and percent handling,
# see extract.pick_dissipation_factor_from_row.) SAS rdson-dwt (Alf 2026-12-27):
# mosfet onResistance, typical in nominal and limit in maximum.
DIMENSION_PARAMS_BY_CATEGORY: dict[str, frozenset[str]] = {
    "mosfets": frozenset({"reverseRecoveryTime", "onResistance"}),
    "diodes": frozenset({"reverseRecoveryTime", "junctionCapacitance"}),
}

# The bound a number with no Min / Typ / Max column and no "typ"/"max" wording fills,
# where it is not "nominal" (ruling 193): an unqualified RDS(on) is read as the
# guaranteed limit (Alf 2026-12-27, D1).
UNQUALIFIED_BOUND_BY_PARAM: dict[str, str] = {"onResistance": "maximum"}


# Schema-required electrical fields per category — mirrors the
# tightened SAS / RAS / CAS schemas (May 2026 audit; see AGENTS.md
# "Schema Validation Status").  These are the fields the
# converters in :mod:`heaviside.librarian.fetcher.convert` refuse to
# default and the auditor flags as critical gaps.
REQUIRED_BY_CATEGORY: dict[str, frozenset[str]] = {
    "mosfets": frozenset(
        {
            "drainSourceVoltage",
            "onResistance",
            "continuousDrainCurrent",
            "gateThresholdVoltage",
            "outputCapacitance",
            "totalGateCharge",
        }
    ),
    "diodes": frozenset(
        {
            "reverseVoltage",
            "forwardVoltage",
            "forwardCurrent",
            "reverseRecoveryCharge",
        }
    ),
    "igbts": frozenset(
        {
            "collectorEmitterVoltage",
            "collectorEmitterSaturation",
            "continuousCollectorCurrent",
        }
    ),
    "capacitors": frozenset(
        {
            "capacitance",
            "ratedVoltage",
            "esr",
            "rippleCurrent",
        }
    ),
    "resistors": frozenset(
        {
            "resistance",
            "tolerance",
            "powerRating",
        }
    ),
}


# SI unit hint per extracted parameter — used by the extractor to
# disambiguate units when the value cell omits them (rare but
# happens, e.g. when the unit is in the column header instead of
# inline with the value).
#
# Values are the *target* SI unit; the extractor doesn't apply a
# conversion when the cell already carries an SI-prefixed unit
# (``"230 pF"`` → 230e-12), it only uses this hint when the cell is
# a bare number and the unit must be inferred from the parameter
# semantic.
PARAM_UNITS: dict[str, str] = {
    # Voltage
    "drainSourceVoltage": "V",
    "gateThresholdVoltage": "V",
    "bodyDiodeForwardVoltage": "V",
    "reverseVoltage": "V",
    "forwardVoltage": "V",
    "collectorEmitterVoltage": "V",
    "collectorEmitterSaturation": "V",
    "gateEmitterThreshold": "V",
    "ratedVoltage": "V",
    "maximumVoltage": "V",
    # Resistance
    "onResistance": "Ω",  # a dimensionWithTolerance, see DIMENSION_PARAMS_BY_CATEGORY
    "resistance": "Ω",
    "esr": "Ω",
    # Current
    "continuousDrainCurrent": "A",
    "forwardCurrent": "A",
    "continuousCollectorCurrent": "A",
    "rippleCurrent": "A",
    "leakageCurrent": "A",
    "reverseLeakageCurrent": "A",
    # Charge
    "totalGateCharge": "C",
    "gateDrainCharge": "C",
    "gateSourceCharge": "C",
    "reverseRecoveryCharge": "C",
    # Capacitance
    "outputCapacitance": "F",
    "reverseTransferCapacitance": "F",
    "inputCapacitance": "F",
    "junctionCapacitance": "F",  # a dimensionWithTolerance for diodes, see DIMENSION_PARAMS_BY_CATEGORY
    "capacitance": "F",
    # Time (a dimensionWithTolerance in SAS, see DIMENSION_PARAMS_BY_CATEGORY)
    "reverseRecoveryTime": "s",
    # Power / energy
    "powerRating": "W",
    "turnOnEnergy": "J",
    "turnOffEnergy": "J",
    # Dimensionless
    "tolerance": "",
    # Fraction (0.025 = 2.5 %); the value is a dimensionWithTolerance.
    "dissipationFactor": "",
    "temperatureCoefficient": "ppm/K",
}
