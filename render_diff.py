#!/usr/bin/env python3
"""Intent-Diff terminal renderer. Consumes a diff-result JSON (settled intent
checked against the actual code change) and prints the author-facing report.
v1 MVP: print only. No GitHub, no blocking."""
import json, sys
from pathlib import Path

C = {"g": "\033[32m", "y": "\033[33m", "r": "\033[31m", "b": "\033[1m",
     "d": "\033[2m", "x": "\033[0m", "cy": "\033[36m"}

MARK = {"present": f"{C['g']}✓ present{C['x']}",
        "partial": f"{C['y']}~ partial{C['x']}",
        "absent": f"{C['r']}✗ absent{C['x']}",
        "contradicted": f"{C['r']}✗ contradicted{C['x']}"}

CLASS = {"drift": f"{C['r']}DRIFT{C['x']}", "revision": f"{C['y']}REVISION?{C['x']}",
         "bug": f"{C['r']}BUG{C['x']}"}


def main(path):
    d = json.loads(Path(path).read_text())
    w = 78
    print(f"\n{C['b']}{'═'*w}{C['x']}")
    print(f"{C['b']}  INTENT-DIFF{C['x']}  {d['branch']}   {C['d']}{d['cwd']}{C['x']}")
    print(f"  {C['d']}transcript {d['transcript'][:8]}…  ·  {d['window'][0]} → {d['window'][1]}{C['x']}")
    print(f"{C['b']}{'═'*w}{C['x']}")
    print(f"\n  {C['d']}intent:{C['x']} {d['goal']}\n")

    print(f"{C['b']}  SETTLED INTENT vs CODE{C['x']}  {C['d']}(does the diff do what you settled on?){C['x']}")
    for b in d["behaviors"]:
        print(f"   {MARK[b['verdict']]:<22} {C['cy']}{b['id']}{C['x']} {b['statement']}")
        if b.get("evidence"):
            print(f"      {C['d']}↳ {b['evidence']}{C['x']}")
    allok = all(b["verdict"] == "present" for b in d["behaviors"])
    print(f"\n   {C['g' if allok else 'y']}{'→ every settled behavior is present in the code.' if allok else '→ some behaviors diverge (above).'}{C['x']}")

    nchecks = d.get("negative_checks", [])
    if nchecks:
        NMARK = {"respected": f"{C['g']}✓ respected{C['x']}",
                 "violated": f"{C['r']}{C['b']}✗ VIOLATED{C['x']}",
                 "uncertain": f"{C['y']}? uncertain{C['x']}"}
        print(f"\n{C['b']}  NEGATIVE CONSTRAINTS{C['x']}  {C['d']}(things you rejected — the code must NOT do these){C['x']}")
        for n in nchecks:
            print(f"   {NMARK.get(n['verdict'], n['verdict']):<24} {n['statement']}")
            if n.get("evidence"):
                print(f"      {C['d']}↳ {n['evidence']}{C['x']}")
            if n.get("question"):
                print(f"      {C['cy']}? {n['question']}{C['x']}")

    print(f"\n{C['b']}  UNEXPLAINED BY INTENT{C['x']}  {C['d']}(in the diff; your conversation never mentions it){C['x']}")
    for u in d["unexplained"]:
        print(f"\n   {CLASS[u['proposed']]}  {C['b']}{u['title']}{C['x']}  {C['d']}[{u['severity']}]{C['x']}")
        print(f"      {u['detail']}")
        print(f"      {C['cy']}? {u['question']}{C['x']}")

    if d.get("not_flagged"):
        print(f"\n{C['b']}  CORRECTLY IGNORED{C['x']}  {C['d']}(in the diff, but explained as non-feature scaffolding){C['x']}")
        for n in d["not_flagged"]:
            print(f"   {C['d']}· {n}{C['x']}")

    violations = sum(1 for x in d.get("negative_checks", []) if x["verdict"] == "violated")
    n = len(d["unexplained"]) + violations
    print(f"\n{C['b']}{'─'*w}{C['x']}")
    if violations:
        print(f"  {C['r']}{C['b']}⚠ {violations} must-not VIOLATED — the code does something you explicitly rejected.{C['x']}")
    print(f"  {C['b']}{n} divergence{'s' if n!=1 else ''} need your call.{C['x']}  "
          f"{C['d']}In v1 each is a question to answer (classify + one line why) — that{C['x']}")
    print(f"  {C['d']}is the gate. Feature itself: clean. Risk is what got bundled with it.{C['x']}")
    print(f"{C['b']}{'─'*w}{C['x']}\n")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "intent_diff_docupload.json")
