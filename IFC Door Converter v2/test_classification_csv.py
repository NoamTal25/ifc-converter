#!/usr/bin/env python3.11
"""
test_classification_csv.py — regression test for classify_door against FormX's real name→type
library.

``classification_ground_truth.csv`` is FormX's authoritative mapping of real Revit ``IfcRoot.Name``
strings → the FormX door type (columns: Name, Revit Category, door_type). This harness runs
``classify_door.classify`` on every *labelled* name and asserts it reproduces the library type
exactly. Names with a BLANK door_type are FormX-unassigned — they are reported (with whatever the
classifier falls back to) but not asserted.

Teeth / negative control: a constant classifier (always DOOR_SINGLE) MUST score < 100% — proving the
harness can detect a broken classifier.

Run:  python3.11 "IFC Door Converter v2/test_classification_csv.py"
"""
import csv
import os
import sys
import collections

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
import classify_door
import door_types

CSV = os.path.join(_HERE, "classification_ground_truth.csv")


class _Door:
    """Minimal stand-in exposing the Name the classifier reads."""
    def __init__(self, name):
        self.Name = name
        self.ObjectType = None


def _family(name):
    return name.split(":", 1)[0].strip()


def _load():
    labelled, blank = [], []
    with open(CSV, newline="", encoding="utf-8") as f:
        r = csv.reader(f)
        next(r)  # header
        for row in r:
            if not row or not row[0].strip():
                continue
            name = row[0]
            dtype = (row[2] if len(row) > 2 else "").strip()
            (labelled if dtype else blank).append((name, dtype))
    return labelled, blank


def main():
    labelled, blank = _load()
    print("=" * 78)
    print(f"DOOR classification vs ground truth  ({len(labelled)} labelled, {len(blank)} blank)")
    print("=" * 78)

    # every produced type must be a real FormX door type
    bad_type = []
    ok = 0
    mism = collections.Counter()
    for name, want in labelled:
        got = classify_door.classify(_Door(name))["formx_type"]
        if got not in door_types.TYPES:
            bad_type.append((name, got))
        if got == want:
            ok += 1
        else:
            mism[(_family(name), want, got)] += 1
    acc = 100.0 * ok / len(labelled)
    print(f"\n  type accuracy: {ok}/{len(labelled)} = {acc:.1f}%")
    for (fam, want, got), n in mism.most_common():
        print(f"    x{n:<4} {fam:<52} want={want:<28} got={got}")

    # teeth — a constant classifier must NOT reach 100%
    const_ok = sum(1 for _, want in labelled if want == "DOOR_SINGLE")
    teeth = const_ok < len(labelled)

    # informational: what blank (FormX-unassigned) families fall back to
    print(f"\n  blank (FormX-unassigned) families → classifier fallback:")
    seen = {}
    for name, _ in blank:
        fam = _family(name)
        if fam not in seen:
            seen[fam] = classify_door.classify(_Door(name))["formx_type"]
    for fam in sorted(seen):
        print(f"    {fam:<52} → {seen[fam]}")

    fails = []
    if ok != len(labelled):
        fails.append(f"type accuracy {acc:.1f}% != 100%")
    if bad_type:
        fails.append(f"{len(bad_type)} names produced a non-catalog type (e.g. {bad_type[0]})")
    if not teeth:
        fails.append("teeth: constant classifier reached 100% (harness cannot detect a break)")

    print("\n" + "=" * 78)
    if fails:
        print("RESULT: FAIL")
        for f in fails:
            print(f"  - {f}")
        return 1
    print("RESULT: ALL PASS  (100% on labelled names; teeth verified)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
