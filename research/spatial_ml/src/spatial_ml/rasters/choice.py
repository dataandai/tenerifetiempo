"""Which version of a product may be used at T. The order of arrival never decides."""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from ..snapshot import AS_KNOWN, CUTOFF, stamp
from .catalogue import Version


@dataclass(frozen=True, slots=True)
class Choice:
    version: Version | None
    age: timedelta | None
    reason: str  # why this one, or why none
    passed_over: tuple[str, ...] = ()  # newer ones that could not be used


def choose(
    versions: Iterable[Version], t: datetime, mode: str, max_age: timedelta | None
) -> Choice:
    """The newest finished scan. ``as_known``: only what was readable here by the cut-off.

    Without a documented greatest age nothing is chosen: that limit is measured first.
    """
    if max_age is None:
        return Choice(None, None, "no_age_limit_set")
    by_end: defaultdict[datetime, list[Version]] = defaultdict(list)
    seen: set[str] = set()
    for v in versions:
        if v.use != "model_candidate":
            seen.add("not_for_models")
        elif v.scan_end is None:
            seen.add("time_unknown")
        elif v.scan_end > t:
            seen.add("ends_after_t")
        elif v.local_ready_at is None or (mode == AS_KNOWN and v.local_ready_at > t + CUTOFF):
            seen.add("not_ready_by_cutoff")
        elif t - v.scan_end > max_age:
            seen.add("too_old")
        else:
            by_end[v.scan_end].append(v)
    passed: list[str] = []
    for end in sorted(by_end, reverse=True):
        winner, why = settle(by_end[end])
        if winner is not None:
            return Choice(winner, t - end, "newest_usable", tuple(passed))
        passed.append(f"{why} at {stamp(end)}")
    return Choice(None, None, "+".join(sorted(seen)) or "none", tuple(passed))


def settle(same_scan: Sequence[Version]) -> tuple[Version | None, str]:
    """The provider's highest revision. None when its files disagree without an order.

    Every version names what was offered beside it (``candidates``). While one of those is not
    here to be compared, nothing is chosen.
    """
    here = {v.sha256 for v in same_scan}
    offered = {c["sha256"] for v in same_scan for c in v.meta.get("candidates", [])}
    if offered - here:
        return None, "incomplete"
    if len(here) > 1:
        revisions = [v.revision for v in same_scan]
        if None in revisions:
            return None, "conflict"
        newest = max(r for r in revisions if r is not None)
        same_scan = [v for v in same_scan if v.revision == newest]
        if len({v.sha256 for v in same_scan}) > 1:
            return None, "conflict"
    return min(same_scan, key=lambda v: v.version_id), ""
