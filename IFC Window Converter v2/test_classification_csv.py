#!/usr/bin/env python3.11
"""
test_classification_csv.py — regression test for classify_window against FormX's real name→type
library.

``classification_ground_truth.csv`` is FormX's authoritative mapping of real Revit ``IfcRoot.Name``
strings → FormX window type + panel type (columns: Name, window_type, panel_type). This harness runs
``classify_window.classify`` on every *labelled* name and asserts:
  * window_type reproduces the library exactly (TRAPEZOID_WINDOW included — it is now a built,
    non-gated type; any classifier that still gates by name reports formx_type on the gate dict, so
    it still scores as a type hit);
  * panel_type reproduces the library exactly on every NON-gated window (a name-gated window authors
    no panel, so it is excluded from the panel assertion — currently no window type gates by name).
Names with a BLANK window_type are FormX-unassigned — reported, not asserted.

Teeth / negative control: a constant classifier (always FIXED single) MUST score < 100% on type.

Run:  python3.11 "IFC Window Converter v2/test_classification_csv.py"
"""
import csv
import os
import sys
import collections

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)
import classify_window

CSV = os.path.join(_HERE, "classification_ground_truth.csv")


class _Win:
    def __init__(self, name):
        self.Name = name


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
            wtype = (row[1] if len(row) > 1 else "").strip()
            ptype = (row[2] if len(row) > 2 else "").strip()
            (labelled if wtype else blank).append((name, wtype, ptype))
    return labelled, blank


def main():
    labelled, blank = _load()
    print("=" * 78)
    print(f"WINDOW classification vs ground truth  ({len(labelled)} labelled, {len(blank)} blank)")
    print("=" * 78)

    t_ok = 0
    t_mis = collections.Counter()
    p_ok = p_tot = 0
    p_mis = collections.Counter()
    for name, want_t, want_p in labelled:
        res = classify_window.classify(_Win(name))
        got_t = res.get("formx_type", "GATED")
        gated = bool(res.get("gate"))
        got_p = "" if gated else (res.get("pset_panel", {}) or {}).get("PanelType", "")
        if got_t == want_t:
            t_ok += 1
        else:
            t_mis[(_family(name), want_t, got_t)] += 1
        # panel is only authored on NON-gated windows → assert only those
        if want_p and not gated:
            p_tot += 1
            if got_p == want_p:
                p_ok += 1
            else:
                p_mis[(_family(name), want_p, got_p)] += 1

    tacc = 100.0 * t_ok / len(labelled)
    pacc = 100.0 * p_ok / p_tot if p_tot else 100.0
    print(f"\n  window_type accuracy: {t_ok}/{len(labelled)} = {tacc:.1f}%")
    for (fam, want, got), n in t_mis.most_common():
        print(f"    x{n:<4} {fam:<48} want={want:<24} got={got}")
    print(f"\n  panel_type accuracy (non-gated): {p_ok}/{p_tot} = {pacc:.1f}%")
    for (fam, want, got), n in p_mis.most_common():
        print(f"    x{n:<4} {fam:<48} want={want:<24} got={got or '(none)'}")

    # teeth — a constant classifier must NOT reach 100% on type
    const_ok = sum(1 for _, wt, _ in labelled if wt == "SINGLE_PANEL_WINDOW")
    teeth = const_ok < len(labelled)

    print(f"\n  blank (FormX-unassigned) families → classifier fallback:")
    seen = {}
    for name, _, _ in blank:
        fam = _family(name)
        if fam not in seen:
            res = classify_window.classify(_Win(name))
            seen[fam] = res.get("formx_type", "GATED") + (" (gated)" if res.get("gate") else "")
    for fam in sorted(seen):
        print(f"    {fam:<48} → {seen[fam]}")

    fails = []
    if t_ok != len(labelled):
        fails.append(f"type accuracy {tacc:.1f}% != 100%")
    if p_ok != p_tot:
        fails.append(f"panel accuracy {pacc:.1f}% != 100%")
    if not teeth:
        fails.append("teeth: constant classifier reached 100% (harness cannot detect a break)")

    print("\n" + "=" * 78)
    if fails:
        print("RESULT: FAIL")
        for f in fails:
            print(f"  - {f}")
        return 1
    print("RESULT: ALL PASS  (100% type + non-gated panel on labelled names; teeth verified)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
