import json
from pathlib import Path
from typing import Any

import pytest

from tenerife.domain.reading import InvalidReading, loads_exact, select_reading, to_hungarian

TOKENS = json.loads(
    (Path(__file__).parents[2] / "contracts" / "cases.json").read_text(encoding="utf-8")
)["tokens"]


@pytest.mark.parametrize("case", TOKENS, ids=lambda c: c["body"])
def test_contract_tokens(case: dict[str, Any]) -> None:
    body = loads_exact(case["body"].encode())
    reading = select_reading(body["observation_value"], body["validated_value"], "°C")
    if case["status"] == "missing":
        assert reading is None
        return
    assert reading is not None
    got = (reading.status, reading.value.text, to_hungarian(reading.value))
    assert got == (case["status"], case["selected"], case["hu"])


@pytest.mark.parametrize("token", ["1e999", "0", "-0.0", "12345678901234567890.10"])
def test_number_token_text_is_exact(token: str) -> None:
    reading = select_reading(loads_exact(token.encode()), None, "°C")
    assert reading is not None
    assert reading.value.text == token


@pytest.mark.parametrize("token", ["true", "[]", "{}", "NaN", "-Infinity", '"ERR"', '" 5"'])
def test_non_numbers_are_invalid_not_missing(token: str) -> None:
    bad = loads_exact(token.encode())
    for observation, validated in ((bad, None), ("1.0", bad)):
        with pytest.raises(InvalidReading) as error:
            select_reading(observation, validated, "°C")
        assert error.value.code == "value_not_a_number"


def test_validated_value_without_a_measurement_is_never_shown() -> None:
    with pytest.raises(InvalidReading) as error:
        select_reading("", "40.0", "W/m²")
    assert error.value.code == "validated_without_observation"
