"""What the text of a METAR or SPECI itself says about temperature and wind.

By WMO-No. 306, FM 15/16 and ICAO Annex 3: day and time in UTC, wind as dddff(Gfmfm) with
its unit, temperature in whole degrees with M for minus. Only the observation is read, not
the trend (NOSIG, BECMG, TEMPO). A remark (RMK) may hold the temperature in tenths.
"""

import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

_HEAD = re.compile(
    r"(?:(?:METAR|SPECI) )?(?:COR )?([A-Z][A-Z0-9]{3}) ([0-9]{6})Z(?: (?:AUTO|COR|NIL))*(?= |$)"
)
_TREND = re.compile(r" (?:NOSIG|BECMG|TEMPO|RMK)(?= |$)")
_WIND = re.compile(
    r"(?<= )([0-9]{3}|VRB|///)([0-9]{2,3}|//)(?:G([0-9]{2,3}|//))?(KT|MPS|KMH)(?= |$)"
)
_TEMPERATURE = re.compile(r"(?<= )(M?[0-9]{2}|//)/(?:M?[0-9]{2}|//)?(?= |$)")
_TENTHS = re.compile(r" RMK.* T([01])([0-9]{3})[01][0-9]{3}(?= |$)")
# Knots in one of the unit, for reports the service has converted to whole knots.
_KNOTS = {
    "KT": Decimal(1),
    "MPS": Decimal(3600) / Decimal(1852),
    "KMH": Decimal(1000) / Decimal(1852),
}

type Claim = frozenset[Decimal | str]  # every faithful way to write it; empty: not stated


@dataclass(frozen=True, slots=True)
class Said:
    station: str
    day_time: str  # ddhhmm
    temperature: Claim
    direction: Claim
    speed: Claim
    gust: Claim


def read_report(text: str) -> Said | None:
    """None: this is not one report of the known form."""
    text = " ".join(text.removesuffix("=").split())
    head = _HEAD.match(text)
    if head is None:
        return None
    rest = text[head.end() :]
    trend = _TREND.search(rest)
    body = rest[: trend.start()] if trend else rest
    winds, temperatures = _WIND.findall(body), _TEMPERATURE.findall(body)
    if len(winds) > 1 or len(temperatures) > 1:
        return None
    temperature: set[Decimal | str] = set()
    if temperatures and temperatures[0] != "//":
        temperature.add(_degrees(temperatures[0]))
        if (tenths := _TENTHS.search(rest)) is not None:
            sign = -1 if tenths[1] == "1" else 1
            temperature.add(sign * Decimal(tenths[2]) / 10)
    direction, speed, gust, unit = winds[0] if winds else ("///", "//", "", "KT")
    return Said(
        station=head[1],
        day_time=head[2],
        temperature=frozenset(temperature),
        direction=frozenset(
            () if direction == "///" else ["VRB"] if direction == "VRB" else [Decimal(direction)]
        ),
        speed=_knots(speed, unit),
        gust=_knots(gust, unit),
    )


def _degrees(text: str) -> Decimal:
    # M00 is between -0.5 and 0. As a number it is 0.
    return -Decimal(text[1:]) if text.startswith("M") else Decimal(text)


def _knots(text: str, unit: str) -> Claim:
    if not text or text == "//":
        return frozenset()
    exact = Decimal(text) * _KNOTS[unit]
    return frozenset({exact.quantize(Decimal(1), ROUND_HALF_UP)})
