"""Decision rule for sources without revisions (docs/DATA.md, section 3).

The outcome depends only on the set of facts. Arrival order, repetition and
event identifiers never pick a winner.
"""

from collections import defaultdict
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from datetime import datetime

from .model import Decision, DecisionState, Fact, FactStatus, Projection, SourceRow

_RANK = {FactStatus.RAW: 0, FactStatus.VALIDATED: 1}


class DeliveryIntegrityError(Exception):
    """The same event_id arrived with different content."""


def decide(facts: AbstractSet[Fact]) -> Decision:
    """Decide one measurement time from all of its unique facts."""
    if not facts:
        raise ValueError("a decision needs at least one fact")
    if len({fact.observed_at for fact in facts}) != 1:
        raise ValueError("all facts must share one observed_at")
    status = max((fact.status for fact in facts), key=_RANK.__getitem__)
    values = {fact.value for fact in facts if fact.status is status}
    if len(values) > 1:
        return Decision(DecisionState.CONFLICT, None)
    return Decision(DecisionState(status), values.pop())


def project(deliveries: Iterable[SourceRow]) -> Projection:
    """Rebuild the full projection of one stream from its deliveries."""
    rows: dict[str, SourceRow] = {}
    for row in deliveries:
        if rows.setdefault(row.event_id, row) != row:
            raise DeliveryIntegrityError(row.event_id)

    facts_by_time: defaultdict[datetime, set[Fact]] = defaultdict(set)
    for row in rows.values():
        facts_by_time[row.fact.observed_at].add(row.fact)

    return Projection(
        by_time={at: decide(facts) for at, facts in facts_by_time.items()},
        latest_at=max(facts_by_time, default=None),
        fact_count=sum(len(facts) for facts in facts_by_time.values()),
        source_row_count=len(rows),
    )
