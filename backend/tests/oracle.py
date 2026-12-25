"""Independent oracle: plain tuples and pairwise comparison, no production code.

A fact is (at, status, text, revision). A fact survives if no other fact of the
same time beats it. One surviving claim is the answer, several are a conflict.
"""

type RawFact = tuple[str, str, str | None, int | None]


def _beats(a: RawFact, b: RawFact) -> bool:
    if (a[1] == "raw") != (b[1] == "raw"):
        return b[1] == "raw"
    return a[3] is not None and b[3] is not None and a[3] > b[3]


def oracle(deliveries: list[tuple[str, RawFact]]) -> dict[str, object]:
    facts: list[RawFact] = []
    for _, fact in deliveries:
        if fact not in facts:
            facts.append(fact)
    by_time: dict[str, tuple[str, str | None]] = {}
    for at in sorted({f[0] for f in facts}):
        same = [f for f in facts if f[0] == at]
        alive = [f for f in same if not any(_beats(g, f) for g in same)]
        mixed = any(f[3] is None for f in same) and any(f[3] is not None for f in same)
        first = alive[0]
        agree = all(f[1:3] == first[1:3] for f in alive)
        by_time[at] = (first[1], first[2]) if agree and not mixed else ("conflict", None)
    return {
        "by_time": by_time,
        "latest_at": sorted(by_time)[-1] if by_time else None,
        "facts": len(facts),
        "source_rows": len({event_id for event_id, _ in deliveries}),
    }
