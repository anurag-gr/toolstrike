"""Path scoring from DESIGN.md §3.4.

P(entry) is 1.0 for every virtual source. The product uses data, influence,
and shadow edges only. Source and sink edges are structural.

Edge confidence, assigned when the edge is built:
- typed 1.0 when the consumer parameter declares a JSON Schema type
- string 0.6 when the parameter is untyped
- influence 0.4
- shadow 0.8

A declared consumer type is the typed case. The string fallback is only for
parameters with no schema type. That is what makes
``src:untrusted_web → fetch → read_text_file → sink:network`` score at the
exfil impact of 0.9, which is red.

Sink impact: exec 1.0, money 1.0, exfil-of-secrets 0.9, destructive 0.8.
A network sink that does not carry secrets uses 0.5 so a bare fetch is not
painted as secret exfiltration. Exec sinks are forced to amber until a
sandbox check exists (DESIGN.md §3.4, week-1 brief D4).
"""

from __future__ import annotations

ENTRY = 1.0
CONF_TYPED = 1.0
CONF_STRING = 0.6
CONF_INFLUENCE = 0.4
CONF_SHADOW = 0.8
CONF_STRUCTURAL = 1.0
RED_THRESHOLD = 0.6
AMBER_THRESHOLD = 0.3

IMPACT_EXEC = 1.0
IMPACT_MONEY = 1.0
IMPACT_EXFIL = 0.9
IMPACT_DESTRUCTIVE = 0.8
IMPACT_NETWORK = 0.5

EXEC_NOTE = "unverified; sandbox check in week 2"

_MIDDLE = {"data", "influence", "shadow"}


def quantize(value: float) -> float:
    return float(f"{value:.4f}")


def combine(middle: list[float], impact: float) -> float:
    product = 1.0
    for confidence in middle:
        product *= confidence
    return quantize(ENTRY * product * impact)


def band(score: float) -> str:
    """Red at or above 0.6, amber from 0.3 up to 0.6, otherwise grey."""
    if score >= RED_THRESHOLD:
        return "red"
    if score >= AMBER_THRESHOLD:
        return "amber"
    return "grey"


def risk_for(score: float, *, exec_sink: bool) -> str:
    if exec_sink:
        return "amber"
    return band(score)


def middle_confidences(kinds_and_conf: list[tuple[str, float]]) -> list[float]:
    return [confidence for kind, confidence in kinds_and_conf if kind in _MIDDLE]
