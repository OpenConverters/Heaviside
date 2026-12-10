"""Read a zero-ohm jumper's ratings off its manufacturer's datasheet.

A 0 ohm link has no tolerance and no meaningful power rating. RAS states
what a jumper IS specified by instead: a maximum resistance and a rated
current (``electrical.maximumResistance`` / ``electrical.ratedCurrent``,
required when ``resistance.nominal`` is 0). Distributors do not carry either:
Digi-Key's v3 record for RC0603FR-070RL says ``Tolerance: Jumper`` and nothing
more. The values are printed in the manufacturer's electrical table, so this
module reads them there, and the converter refuses the jumper until it has
them (:func:`heaviside.librarian.fetcher.convert.convert_digikey_to_tas_resistor`
raises :class:`IncompleteSourceError` on ``electrical.maximumResistance``).

The table it reads
------------------

Chip-resistor series datasheets (Yageo RC_L, Table 2 "Electrical
characteristics") lay the electrical table out one SIZE per row group: the
size label (``RC0603``) in the first column, ``Jumper<50mΩ`` among the
resistance ranges, and a ``JUMPER CRITERIA`` column holding
``Rated Current 1.0A / Maximum Current 2.0A``. pdfplumber cannot grid it (the
rules are cell-wide rectangles, not table lines), so the reader works on word
geometry:

* the page must carry a ``JUMPER`` / ``CRITERIA`` column header;
* the size label is the one the ordering code begins with (``RC0603FR-070RL``
  starts with ``RC0603``) — read from the part number, never guessed;
* the label's row group is bounded by the horizontal rules that cross the
  label column directly above and below it;
* inside that group, the rated current is read from the jumper-criteria
  column and the maximum resistance from the ``Jumper<…Ω`` cell.

Strict mode: a value that is not printed is not returned. Anything missing or
ambiguous (two different jumper ratings in one size group, e.g. one per power
variant) raises :class:`IncompleteDatasheetError` naming the RAS field, so the
librarian's repair loop sees the same ``missing_field`` either way.
``ratedCurrentTemperature`` is only returned when the jumper-criteria cell
prints one; RC_L does not, so it stays absent there.
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from heaviside.librarian.datasheet.base import IncompleteDatasheetError, MissingDependencyError

__all__ = [
    "JumperRating",
    "PageGeometry",
    "jumper_rating_from_pages",
    "read_jumper_rating",
]


@dataclass(frozen=True)
class JumperRating:
    """A jumper's ratings, as printed in its datasheet, plus where they were read.

    Units are SI: ohms, amperes, degrees Celsius.
    """

    mpn: str
    maximum_resistance: float
    rated_current: float
    rated_current_temperature: float | None
    source_url: str
    retrieved_date: str  # YYYY-MM-DD the datasheet bytes were fetched
    page: int  # 1-based page the values were read from
    size_label: str  # the row-group label matched against the part number
    printed: str  # the printed cells, verbatim, for provenance.verificationMethod

    def provenance_entry(self, fields: Sequence[str]) -> dict[str, Any]:
        """The PEAS provenance entry for the fields this rating fills."""
        return {
            "source": "manufacturerDatasheet",
            "sourceName": "manufacturer datasheet",
            "sourceUrl": self.source_url,
            "retrievedDate": self.retrieved_date,
            "verification": "valuesReadFromSource",
            "verificationDate": self.retrieved_date,
            "verificationMethod": self.printed,
            "fields": list(fields),
        }


@dataclass(frozen=True)
class PageGeometry:
    """The words and horizontal rules of one PDF page.

    ``words``: dicts with ``text``, ``x0``, ``x1``, ``top``, ``bottom``
    (pdfplumber's ``extract_words`` shape). ``rules``: dicts with ``top``,
    ``x0``, ``x1`` for every thin horizontal rectangle or line.
    """

    number: int  # 1-based
    words: tuple[dict[str, Any], ...]
    rules: tuple[dict[str, Any], ...]


_LABEL_RE = re.compile(r"^[A-Z]{1,6}\d{3,4}[A-Z]?$")
# "Jumper<50mΩ", "Jumper ≤ 50 mΩ", "Jumper＜50mΩ" — read after whitespace is removed.
_MAX_RES_RE = re.compile(r"Jumper[<≤＜](\d+(?:\.\d+)?)(m|µ|μ|u)?(?:Ω|Ohm|ohm)")
_RATED_RE = re.compile(r"RatedCurrent(\d+(?:\.\d+)?)A")
_RATED_TEMP_RE = re.compile(r"RatedCurrent\d+(?:\.\d+)?A(?:at|@)(-?\d+(?:\.\d+)?)(?:°C|℃)")
_PREFIX = {None: 1.0, "m": 1e-3, "µ": 1e-6, "μ": 1e-6, "u": 1e-6}
# A rule closer than this to another is the same rule (pdfplumber reports the
# two edges of a 1 pt rectangle separately).
_RULE_MERGE_PT = 2.0


def _squash(words: Sequence[dict[str, Any]]) -> str:
    """Words in reading order, with every space removed ("R a t e d" -> "Rated")."""
    ordered = sorted(words, key=lambda w: (round(float(w["top"])), float(w["x0"])))
    return "".join(str(w["text"]) for w in ordered).replace(" ", "")


def _header(words: Sequence[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """The ``JUMPER`` header word and the ``CRITERIA`` word under it, if present."""
    for j in words:
        if j["text"] != "JUMPER":
            continue
        for c in words:
            if (
                c["text"] == "CRITERIA"
                and 0 < float(c["top"]) - float(j["top"]) < 20
                and float(c["x0"]) < float(j["x1"])
                and float(c["x1"]) > float(j["x0"])
            ):
                return j, c
    return None


def _group_bounds(
    label: dict[str, Any], rules: Sequence[dict[str, Any]], below: float
) -> tuple[float, float] | None:
    """Tops of the rules crossing the label column just above and below the label."""
    cx = (float(label["x0"]) + float(label["x1"])) / 2
    tops = sorted(
        float(r["top"])
        for r in rules
        if float(r["x0"]) <= cx <= float(r["x1"]) and float(r["top"]) > below
    )
    merged: list[float] = []
    for t in tops:
        if not merged or t - merged[-1] > _RULE_MERGE_PT:
            merged.append(t)
    above = [t for t in merged if t <= float(label["top"])]
    under = [t for t in merged if t >= float(label["bottom"])]
    if not above or not under:
        return None
    return above[-1], under[0]


def _readings_on_page(page: PageGeometry, mpn: str) -> list[tuple[str, str, str]]:
    """``(label, group text, jumper-column text)`` for each matching row group."""
    hdr = _header(page.words)
    if hdr is None:
        return []
    jumper, criteria = hdr
    header_top = float(jumper["top"])
    column_x0 = min(float(jumper["x0"]), float(criteria["x0"])) - 15.0
    squashed_mpn = re.sub(r"[^A-Z0-9]", "", mpn.upper())

    labels = [
        w for w in page.words
        if float(w["top"]) > header_top
        and float(w["x1"]) < column_x0
        and _LABEL_RE.match(str(w["text"]).replace(" ", ""))
        and squashed_mpn.startswith(str(w["text"]).replace(" ", ""))
    ]
    if not labels:
        return []
    # The most specific label the ordering code starts with (RC0603 over RC06).
    best_len = max(len(str(w["text"]).replace(" ", "")) for w in labels)
    labels = [w for w in labels if len(str(w["text"]).replace(" ", "")) == best_len]

    out: list[tuple[str, str, str]] = []
    for label in labels:
        bounds = _group_bounds(label, page.rules, header_top)
        if bounds is None:
            continue
        top, bottom = bounds
        in_group = [
            w for w in page.words
            if top <= float(w["top"]) and float(w["bottom"]) <= bottom
        ]
        column = [w for w in in_group if float(w["x0"]) >= column_x0]
        out.append((str(label["text"]).replace(" ", ""), _squash(in_group), _squash(column)))
    return out


def jumper_rating_from_pages(
    pages: Sequence[PageGeometry],
    *,
    mpn: str,
    source_url: str,
    retrieved_date: str,
) -> JumperRating:
    """Read ``mpn``'s jumper ratings from page geometry. Pure: no IO.

    Raises
    ------
    IncompleteDatasheetError
        ``missing_field`` names the RAS field the datasheet does not state
        (``electrical.maximumResistance`` / ``electrical.ratedCurrent``), or
        states twice with different values within the part's row group.
    """
    found: list[tuple[int, str, str, str]] = []
    for page in pages:
        for label, group, column in _readings_on_page(page, mpn):
            found.append((page.number, label, group, column))
    if not found:
        raise IncompleteDatasheetError(
            mpn,
            "electrical.maximumResistance",
            detail="no jumper-criteria row group whose size label the part number starts with",
        )

    max_res: set[float] = set()
    rated: set[float] = set()
    rated_temp: set[float] = set()
    where: tuple[int, str] | None = None
    printed_res: list[str] = []
    printed_rated: list[str] = []
    for number, label, group, column in found:
        for value, prefix in _MAX_RES_RE.findall(group):
            max_res.add(float(value) * _PREFIX[prefix or None])
            printed_res.append(f"Jumper<{value}{prefix}Ω")
        for value in _RATED_RE.findall(column):
            rated.add(float(value))
            printed_rated.append(f"Rated Current {value}A")
        for value in _RATED_TEMP_RE.findall(column):
            rated_temp.add(float(value))
        where = where or (number, label)

    if len(max_res) != 1:
        raise IncompleteDatasheetError(
            mpn,
            "electrical.maximumResistance",
            detail=(
                "the part's row group prints no jumper maximum resistance"
                if not max_res
                else f"the part's row group prints conflicting jumper maxima {sorted(max_res)}"
            ),
        )
    if len(rated) != 1:
        raise IncompleteDatasheetError(
            mpn,
            "electrical.ratedCurrent",
            detail=(
                "the part's row group prints no jumper rated current"
                if not rated
                else f"the part's row group prints conflicting jumper rated currents {sorted(rated)}"
            ),
        )
    if len(rated_temp) > 1:
        raise IncompleteDatasheetError(
            mpn,
            "electrical.ratedCurrentTemperature",
            detail=f"conflicting rated-current temperatures {sorted(rated_temp)}",
        )
    assert where is not None
    page_number, label = where
    return JumperRating(
        mpn=mpn,
        maximum_resistance=max_res.pop(),
        rated_current=rated.pop(),
        rated_current_temperature=rated_temp.pop() if rated_temp else None,
        source_url=source_url,
        retrieved_date=retrieved_date,
        page=page_number,
        size_label=label,
        printed=f"{label}: {printed_res[0]} (maximum); {printed_rated[0]}",
    )


def _page_geometry(pdf_path: Path | str) -> list[PageGeometry]:
    try:
        import pdfplumber
    except ImportError as exc:  # pragma: no cover - dependency is declared
        raise MissingDependencyError("pdfplumber") from exc

    pages: list[PageGeometry] = []
    with pdfplumber.open(str(pdf_path)) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            words = tuple(
                {k: w[k] for k in ("text", "x0", "x1", "top", "bottom")}
                for w in page.extract_words()
            )
            rules = tuple(
                {"top": r["top"], "x0": r["x0"], "x1": r["x1"]}
                for r in list(page.rects) + list(page.lines)
                if float(r["bottom"]) - float(r["top"]) <= 2.0
            )
            pages.append(PageGeometry(number=i, words=words, rules=rules))
    return pages


def read_jumper_rating(pdf_path: Path | str, *, mpn: str, source_url: str) -> JumperRating:
    """Read ``mpn``'s jumper ratings from a local datasheet PDF.

    ``retrieved_date`` is the date the PDF bytes on disk were written (the
    cache's download date), not today's date.
    """
    path = Path(pdf_path)
    retrieved = datetime.datetime.fromtimestamp(path.stat().st_mtime, tz=datetime.UTC)
    return jumper_rating_from_pages(
        _page_geometry(path),
        mpn=mpn,
        source_url=source_url,
        retrieved_date=retrieved.date().isoformat(),
    )
