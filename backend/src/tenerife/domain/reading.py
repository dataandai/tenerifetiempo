"""Read source numbers without floats and choose the value a row states."""

import json
from dataclasses import dataclass
from typing import Any

from .model import FactStatus, ReportedValue


class JsonNumber(str):
    """The exact text of a JSON number token."""


class JsonConstant(str):
    """NaN or Infinity: not valid JSON, kept so that only its own row fails."""


class InvalidReading(ValueError):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code


@dataclass(frozen=True, slots=True)
class Reading:
    status: FactStatus
    value: ReportedValue


def loads_exact(body: bytes, encoding: str = "utf-8") -> Any:
    return json.loads(
        body.decode(encoding),
        parse_float=JsonNumber,
        parse_int=JsonNumber,
        parse_constant=JsonConstant,
    )


def select_reading(observation: object, validated: object, unit: str) -> Reading | None:
    """Return the stated value, or None when the source states no value.

    Zero is a value. Absence is null, "" or a missing field (pass None).
    """
    raw = _value(observation, unit)
    checked = _value(validated, unit)
    if checked is None:
        return None if raw is None else Reading(FactStatus.RAW, raw)
    if raw is None:
        # Seen live: the provider fills gaps with the mean of the neighbours.
        raise InvalidReading("validated_without_observation", checked.text)
    return Reading(FactStatus.VALIDATED, checked)


def to_hungarian(value: ReportedValue) -> str:
    """Swap the decimal separator only. Never rounds or pads."""
    return value.text.replace(".", ",")


def _value(token: object, unit: str) -> ReportedValue | None:
    if token is None or token == "":
        return None
    if not isinstance(token, str):  # bool, list, object
        raise InvalidReading("value_not_a_number", repr(token))
    try:
        return ReportedValue(str(token), unit)
    except ValueError as error:
        raise InvalidReading("value_not_a_number", repr(token)) from error
