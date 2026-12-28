"""python -m spatial_ml fixture | benchmark | replay | export | capture | delays |
cutoffs"""

import os

# One thread, before numpy starts: repeatable, and it leaves the laptop usable.
for _name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ[_name] = "1"

import argparse  # noqa: E402
import json  # noqa: E402
import sys  # noqa: E402
from datetime import timedelta  # noqa: E402
from pathlib import Path  # noqa: E402

from . import config, cutoffs, fixture, run, snapshot  # noqa: E402
from .delays import delays  # noqa: E402


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m spatial_ml")
    commands = parser.add_subparsers(dest="command", required=True)
    c = commands.add_parser("fixture", help="write an invented input")
    c.add_argument("--out", type=Path, required=True)
    c = commands.add_parser("benchmark", help="hide each site and estimate it")
    c.add_argument("--input", type=Path, required=True)
    c.add_argument("--out", type=Path, required=True)
    c.add_argument("--config", type=Path, help="JSON with what differs from the recipe")
    c.add_argument("--accept-raw", action="store_true", help="also values not validated yet")
    c.add_argument("--open-test", action="store_true", help="look at the closed period, logged")
    c = commands.add_parser("replay", help="compute a run again and compare")
    c.add_argument("--manifest", type=Path, required=True)
    c.add_argument("--input", type=Path, help="when the input was moved")
    c = commands.add_parser("export", help="read-only, looks back. Needs TENERIFE_DATABASE_URL")
    c.add_argument("--from", dest="start", required=True, help="first T, with zone")
    c.add_argument("--to", dest="end", required=True, help="after the last T, with zone")
    c.add_argument("--known", required=True, help='"cutoff" or a time with zone')
    c.add_argument("--out", type=Path, required=True)
    c.add_argument(
        "--cutoff-minutes", type=int, default=5, help="only to compare, with --known cutoff"
    )
    c = commands.add_parser("cutoffs", help="the same targets, estimated from what was known when")
    c.add_argument("--truth", type=Path, required=True, help="export that knows everything")
    c.add_argument("--cut", type=Path, action="append", required=True, help="export per cut-off")
    c.add_argument("--out", type=Path, required=True)
    c = commands.add_parser("capture", help="keep what can be read just before the next cut-off")
    c.add_argument("--out", type=Path, required=True)
    c = commands.add_parser("delays", help="how soon measurements were recorded")
    c.add_argument("--input", type=Path, required=True)
    c.add_argument("--from", dest="start", required=True)
    c.add_argument("--to", dest="end", required=True)
    return parser


def main(arguments: list[str] | None = None) -> int:
    a = _parser().parse_args(arguments)
    try:
        return _do(a)
    except snapshot.SnapshotError as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2


def _do(a: argparse.Namespace) -> int:
    match a.command:
        case "fixture":
            print(json.dumps(fixture.write_fixture(a.out).manifest, indent=1, ensure_ascii=False))
        case "benchmark":
            chosen = config.load(a.config)
            if a.accept_raw:
                chosen = chosen.with_changes(accepted_states=["raw", "validated"])
            print(run.benchmark(a.input, a.out, chosen, a.open_test))
        case "replay":
            found = run.replay(a.manifest, a.input)
            print("\n".join(found[:20]) or "the same result")
            if len(found) > 20:
                print(f"and {len(found) - 20} more")
            return 1 if found else 0
        case "export" | "capture":
            # Only here: the rest works without the backend and its database.
            from . import export

            with export.connect(os.environ["TENERIFE_DATABASE_URL"]) as connection:
                if a.command == "capture":
                    kept = export.as_known(connection, a.out)
                else:
                    times, t = [], snapshot.moment(a.start)
                    while t < snapshot.moment(a.end):
                        times.append(t)
                        t += snapshot.STEP
                    known = a.known if a.known == "cutoff" else snapshot.moment(a.known)
                    cutoff = timedelta(minutes=a.cutoff_minutes)
                    kept = export.retrospective(connection, a.out, times, known, cutoff)
            print(json.dumps(kept.manifest, indent=1, ensure_ascii=False))
        case "cutoffs":
            print(cutoffs.write(a.truth, a.cut, a.out))
        case "delays":
            found_delays = delays(
                snapshot.read(a.input), snapshot.moment(a.start), snapshot.moment(a.end)
            )
            print(json.dumps(found_delays, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
