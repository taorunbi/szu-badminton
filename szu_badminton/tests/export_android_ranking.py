"""Export deterministic, synthetic JVM ranking fixtures from the real Python policy.

Run from szu_badminton with .venv Python. No school/network/config data is read.
The TSV is the cross-language oracle, not a second ranking implementation.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
import random
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from booking.models import CourtSlot
from booking.ranking import build_candidates


SEED = 20261112
DEFAULT_OUTPUT = Path(__file__).resolve().parents[2] / "android/app/src/test/resources/ranking-golden.tsv"
T1, T2, GAP = "18:00-19:00", "19:00-20:00", "21:00-22:00"
COURTS = ["A1", "A4", "A6", "B2", "B7", "C8", "D3", "D8"]


@dataclass
class Scenario:
    name: str
    available: dict[str, list[str]]
    targets: tuple[str, ...] = (T1, T2)
    order: tuple[str, ...] = tuple(COURTS)
    different: bool = True
    single: bool = True
    tiers: dict[str, int] | None = None
    excluded: set[str] | None = None


def scenarios() -> list[Scenario]:
    mixed = {T1: ["A6", "B7", "A1", "B2", "A4"], T2: ["A6", "B7", "A1", "B2", "A4"]}
    fixed = [
        Scenario("all-six-categories", mixed),
        Scenario("same-normal-before-two-high", {T1: ["A1", "A6"], T2: ["A1", "B7"]}),
        Scenario("same-low-pair-before-high-single-fallback", {T1: ["A6", "A4"], T2: ["B7", "A4"]}, different=False),
        Scenario("different-courts-enabled", {T1: ["A6"], T2: ["B7"]}),
        Scenario("different-disabled-single-enabled", {T1: ["A6"], T2: ["B7"]}, different=False),
        Scenario("different-disabled-single-disabled", {T1: ["A6"], T2: ["B7"]}, different=False, single=False),
        Scenario("single-target-fallback-disabled-still-ranks", {T1: ["A4", "A1", "A6"]}, targets=(T1,), single=False),
        Scenario("no-second-slot-single-fallback", {T1: ["A4", "A6"]}),
        Scenario("no-first-slot-single-fallback", {T2: ["B7", "A1"]}),
        Scenario("no-second-slot-no-fallback", {T1: ["A6"]}, single=False),
        Scenario("all-empty", {}),
        Scenario("excluded-single-path", {T1: ["A6", "A1"]}, targets=(T1,), excluded={"a6"}),
        Scenario("excluded-dual-path", mixed, excluded={"a6", "b7", "a4"}),
        Scenario("excluded-fallback-path", {T1: ["A6", "A4"]}, excluded={"a6"}),
        Scenario("all-excluded", {T1: ["A6"], T2: ["A6"]}, excluded={"a6"}),
        Scenario("cross-group-single-move", {T1: ["B7", "D8"]}, targets=(T1,), order=("D8", "B7"), tiers={"D8": 0, "B7": 2}),
        Scenario("cross-group-dual-move", {T1: ["B7", "D8"], T2: ["B7", "D8"]}, tiers={"D8": 0, "B7": 2}),
        Scenario("noncontiguous-same-high-description", {T1: ["A6"], GAP: ["A6"]}, targets=(T1, GAP)),
        Scenario("noncontiguous-same-normal-description", {T1: ["A1"], GAP: ["A1"]}, targets=(T1, GAP)),
        Scenario("reversed-contiguous-slots", mixed, targets=(T2, T1)),
        Scenario("first-two-targets-only", mixed | {GAP: ["D8"]}, targets=(T1, T2, GAP)),
        Scenario("stable-ties-duplicate-court-rows", {T1: ["A6", "A6", "X6", "Y6"], T2: ["A6", "X6", "Y6"]}, order=()),
        Scenario("priority-first-duplicate-and-ascii-spaces", {T1: [" a1 ", "B6  ", "unknown"]}, targets=(T1,), order=("A1", "B6", " a1 "), tiers={"A1": 0}),
        Scenario("same-court-comparison-remains-case-sensitive", {T1: ["a6"], T2: ["A6"]}, different=False),
        Scenario("exclusion-does-not-strip-spaces", {T1: [" a1 ", "A1"]}, targets=(T1,), excluded={"a1"}),
        Scenario("unicode-trailing-whitespace-suffix", {T1: ["B6\u2003", "unknown"]}, targets=(T1,)),
    ]
    rng = random.Random(SEED)
    for index in range(240):
        times = (T1,) if index % 5 == 0 else ((T1, GAP) if index % 3 == 0 else (T1, T2))
        if index % 7 == 0:
            times = tuple(reversed(times))
        available = {time: rng.sample(COURTS, rng.randrange(0, 7)) for time in (T1, T2, GAP)}
        order = tuple(rng.sample(COURTS, rng.randrange(0, len(COURTS) + 1)))
        if index % 11 == 0 and order:
            order = order + order[:1]
        fixed.append(Scenario(
            f"seed-{SEED}-{index:03d}", available, targets=times, order=order,
            different=bool(rng.getrandbits(1)), single=bool(rng.getrandbits(1)),
            tiers={court: rng.randrange(3) for court in rng.sample(COURTS, rng.randrange(len(COURTS) + 1))},
            excluded=set(rng.sample(COURTS, rng.randrange(4))),
        ))
    return fixed


def render() -> tuple[bytes, int, int]:
    lines = ["# ranking-golden-v1; source=booking.ranking.build_candidates; seed=20261112; synthetic-only",
             "# CASE name allowDifferent allowSingle selectedTimes courtOrder tierOverrides excluded; SLOT timeKey wid timeSlot start end court venue venueCode; EXPECT category score orderedWids description; END"]
    candidate_count = 0
    cases = scenarios()
    for case in cases:
        tiers = ",".join(f"{court}={tier}" for court, tier in sorted((case.tiers or {}).items()))
        lines.append("\t".join(("CASE", case.name, str(case.different).lower(), str(case.single).lower(),
                                "|".join(case.targets), "|".join(case.order), tiers, "|".join(sorted(case.excluded or set())))))
        slots = {}
        slot_index = 0
        for time, courts in case.available.items():
            slots[time] = []
            for court in courts:
                slot_index += 1
                start, end = time.split("-")
                slot = CourtSlot(f"{case.name}-{slot_index}", time, start, end, court, "synthetic-venue", "offline-venue")
                slots[time].append(slot)
                lines.append("\t".join(("SLOT", time, slot.wid, slot.time_slot, slot.start_time, slot.end_time,
                                        slot.court_name, slot.venue_name, slot.venue_code)))
        plans = build_candidates(slots, case.targets, list(case.order), case.different, case.single, case.tiers, case.excluded)
        candidate_count += len(plans)
        for plan in plans:
            lines.append("\t".join(("EXPECT", str(plan.category), ",".join(map(str, plan.score)),
                                    "|".join(slot.wid for slot in plan.slots), plan.description)))
        lines.append("END")
    return ("\n".join(lines) + "\n").encode("utf-8"), len(cases), candidate_count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--check", action="store_true", help="Compare with current Python policy without rewriting the fixture")
    args = parser.parse_args()
    content, count, candidates = render()
    if args.check:
        if not args.output.is_file() or args.output.read_bytes() != content:
            raise SystemExit("Golden fixture differs from current Python ranking; regenerate and review policy changes.")
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(content)
    print(f"{'CHECKED' if args.check else 'EXPORTED'} {count} scenarios, {candidates} candidates; seed={SEED}")


if __name__ == "__main__":
    main()
