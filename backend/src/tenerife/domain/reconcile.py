"""Compare what the source says now with what is stored here, time by time.

Equal row counts prove nothing, so this works on the sets of times. Every time
of the window falls into exactly one category.
"""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .decide import decide
from .model import Decision, Fact, ParsedReadings

STEP = timedelta(minutes=10)


@dataclass(slots=True)
class Comparison:
    equal: list[datetime] = field(default_factory=list)
    different: list[datetime] = field(default_factory=list)
    local_missing: list[datetime] = field(default_factory=list)
    local_extra: list[datetime] = field(default_factory=list)  # the source no longer has it
    source_missing: list[datetime] = field(default_factory=list)  # nobody has it
    unknown: list[datetime] = field(default_factory=list)  # hidden by an unreadable row


def compare(
    source: ParsedReadings, local: Mapping[datetime, Decision], start: datetime, end: datetime
) -> Comparison:
    """Compare the half-open window [start, end), which must be over already."""
    facts: defaultdict[datetime, set[Fact]] = defaultdict(set)
    for row in source.rows:
        facts[row.fact.observed_at].add(row.fact)
    empty = {row.observed_at for row in source.missing}
    expected = {start + n * STEP for n in range((end - start) // STEP)}
    result = Comparison()
    for at in sorted(expected | facts.keys() | empty | local.keys()):
        if not start <= at < end:
            continue
        if at in facts:
            if at not in local:
                result.local_missing.append(at)
            elif local[at] == decide(facts[at]):
                result.equal.append(at)
            else:
                result.different.append(at)
        elif source.quarantined and at not in empty:
            result.unknown.append(at)
        elif at in local:
            result.local_extra.append(at)
        else:
            result.source_missing.append(at)
    return result
