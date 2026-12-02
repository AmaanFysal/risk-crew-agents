"""Check that every figure in a finding comes from the evidence it cites.

Dates and clock times are not figures and are skipped. A figure matches when some
number in the cited evidence, rounded to the figure's own decimal places, equals it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from riskcrew.analyst.models import Evidence, Finding

_DATE_OR_TIME = re.compile(
    r"\d{4}-\d{2}-\d{2}(T[\d:]+Z?)?"  # ISO dates and timestamps
    r"|\b\d{1,2}:\d{2}\b"  # clock times
    r"|\b(\d{1,2} )?(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*( \d{4})?"  # 5 Nov 2026
    r"|\b(PM2\.5|PM10|PM1|CO2)\b",  # parameter names
    re.IGNORECASE,
)
_NUMBER = re.compile(r"(?<![\w.])-?\d[\d,]*(\.\d+)?")


def figures(text: str) -> list[str]:
    """The numbers in `text` that are figures, as written."""
    return [m.group(0) for m in _NUMBER.finditer(_DATE_OR_TIME.sub(" ", text))]


def _numbers(value: object) -> Iterable[float]:
    if isinstance(value, bool):
        return
    if isinstance(value, int | float):
        yield float(value)
    elif isinstance(value, dict):
        for v in value.values():
            yield from _numbers(v)
    elif isinstance(value, list | tuple):
        for v in value:
            yield from _numbers(v)


def _matches(figure: str, values: list[float]) -> bool:
    plain = figure.replace(",", "")
    decimals = len(plain.split(".")[1]) if "." in plain else 0
    target = float(plain)
    return any(round(v, decimals) == target for v in values)


def check_finding(
    finding: Finding, evidence: dict[str, Evidence], known: Iterable[float] = ()
) -> list[str]:
    """Problems with one finding; empty when every figure is backed.

    `known` holds figures that need no evidence: the thresholds and rule lengths
    the analysis is told to use.
    """
    problems = [f"cites unknown evidence {e}" for e in finding.evidence if e not in evidence]
    values = [*known] + [
        n
        for e in finding.evidence
        if e in evidence
        for n in _numbers([evidence[e].args, evidence[e].result])
    ]
    for figure in figures(finding.claim):
        if not _matches(figure, values):
            problems.append(f"figure {figure} is not in the cited evidence")
    return problems


def check_findings(
    findings: list[Finding], evidence: list[Evidence], known: Iterable[float] = ()
) -> dict[int, list[str]]:
    """Problems keyed by finding index, only for findings that have any."""
    by_id = {e.id: e for e in evidence}
    known = list(known)
    out = {}
    for i, f in enumerate(findings):
        problems = check_finding(f, by_id, known)
        if problems:
            out[i] = problems
    return out


def check_text(text: str, evidence: list[Evidence], known: Iterable[float] = ()) -> list[str]:
    """Problems with free text, such as the answer: its figures may come from any evidence."""
    values = [*known] + [n for e in evidence for n in _numbers([e.args, e.result])]
    return [f"figure {f} is not in any evidence" for f in figures(text) if not _matches(f, values)]
