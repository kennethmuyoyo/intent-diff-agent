#!/usr/bin/env python3
"""Intent-Diff gate — post findings as a PR comment and set a blocking commit status.

Local + `gh`, no GitHub Action: capture/distill/diff already ran on the laptop
(that's where the agent transcripts live), so the gate just needs to publish the
result and block the merge. A required `intent-diff` status that is `failure` —
OR missing — blocks the merge; flipping it to `success` is the unblock.

Usage:
  gate.py <diff_result.json> --repo owner/repo --pr N [--dry-run]
  # unblock after the author answers each question:
  gate.py <diff_result.json> --repo owner/repo --pr N --resolve [--dry-run]

One-time per repo (requires admin): make `intent-diff` a required check, e.g.
  gh api -X PUT repos/{owner}/{repo}/branches/{branch}/protection/required_status_checks/contexts \
    -f 'contexts[]=intent-diff'
"""
from __future__ import annotations
import argparse, json, subprocess, sys, tempfile
from pathlib import Path

CONTEXT = "intent-diff"
CLASS_BADGE = {"drift": "🟥 DRIFT", "revision": "🟨 REVISION?", "bug": "🟥 BUG"}


def gh(*args: str) -> str:
    p = subprocess.run(["gh", *args], capture_output=True, text=True)
    if p.returncode != 0:
        sys.exit(f"gh {' '.join(args)}\n  failed: {p.stderr.strip()[:500]}")
    return p.stdout.strip()


def build_comment(d: dict) -> str:
    L = []
    L.append(f"## 🧭 Intent-Diff — `{d.get('branch','?')}`")
    L.append(f"_{d.get('goal','').split('[')[0].strip()}_\n")

    L.append("### Settled intent vs. code")
    L.append("| | id | intended behavior |")
    L.append("|--|--|--|")
    mark = {"present": "✅", "partial": "🟡", "absent": "❌", "contradicted": "❌", "uncertain": "❔"}
    for b in d.get("behaviors", []):
        L.append(f"| {mark.get(b['verdict'],'·')} | `{b['id']}` | {b['statement']} |")
    allok = all(b["verdict"] == "present" for b in d.get("behaviors", []))
    L.append(f"\n{'✅ Every settled behavior is present in the code.' if allok else '🟡 Some behaviors diverge — see above.'}\n")

    nchecks = d.get("negative_checks", [])
    if nchecks:
        nm = {"respected": "✅ respected", "violated": "🟥 **VIOLATED**", "uncertain": "❔ uncertain"}
        L.append("### 🚫 Negative constraints (things you rejected — code must NOT do these)")
        for n in nchecks:
            L.append(f"- {nm.get(n['verdict'], n['verdict'])} — {n['statement']}  \n  ↳ {n.get('evidence','')}"
                     + (f"\n  > {n['question']}" if n.get("question") else ""))
            if n["verdict"] == "violated":
                L.append(f"  - [ ] **Your call:** `accept` / `fix` — _why:_ …")
        L.append("")

    unx = d.get("unexplained", [])
    L.append(f"### ⛔ {len(unx)} divergence(s) need your call")
    L.append("_In the diff, but your conversation never settled on them. "
             "Answering each — **classify** (drift / revision / bug) + **one line why** — is what unblocks the merge. "
             "This is the gate, not a bypass._\n")
    for i, u in enumerate(unx, 1):
        L.append(f"#### {i}. {CLASS_BADGE.get(u['proposed'], u['proposed'].upper())} — {u['title']}  ·  _{u['severity']}_")
        L.append(f"{u['detail']}")
        L.append(f"\n> {u['question']}")
        L.append(f"\n- [ ] **Your call:** `drift` / `revision` / `bug` — _why:_ …\n")

    nf = d.get("not_flagged", [])
    if nf:
        L.append("<details><summary>Correctly ignored (explained, not flagged)</summary>\n")
        for n in nf:
            L.append(f"- {n}")
        L.append("\n</details>")

    L.append("\n<sub>🤖 Intent-Diff · distilled from your agent transcript · raw transcript never left your machine</sub>")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("diff_result", help="intent-diff result JSON")
    ap.add_argument("--repo", required=True, help="owner/repo")
    ap.add_argument("--pr", required=True, help="PR number")
    ap.add_argument("--resolve", action="store_true", help="set status to success (unblock after answers)")
    ap.add_argument("--dry-run", action="store_true", help="print what would happen; change nothing")
    a = ap.parse_args()

    d = json.loads(Path(a.diff_result).read_text())
    violations = sum(1 for x in d.get("negative_checks", []) if x["verdict"] == "violated")
    n = len(d.get("unexplained", [])) + violations

    # head SHA (read-only; safe to resolve even in dry-run)
    sha = gh("pr", "view", a.pr, "--repo", a.repo, "--json", "headRefOid", "-q", ".headRefOid")

    if a.resolve:
        state, desc = "success", "all divergences answered — unblocked"
    else:
        state = "success" if n == 0 else "failure"
        desc = ("no divergences" if n == 0 else f"{n} divergence(s) need your call")[:140]

    body = build_comment(d)
    status_cmd = ["api", "-X", "POST", f"repos/{a.repo}/statuses/{sha}",
                  "-f", f"state={state}", "-f", f"context={CONTEXT}", "-f", f"description={desc}"]

    if a.dry_run:
        print("=" * 78)
        print(f"DRY RUN · repo={a.repo} pr=#{a.pr} headSHA={sha[:12]}…  → status: {state} ({desc})")
        print("=" * 78)
        print("\n--- COMMENT that would be posted (gh pr comment) ---\n")
        print(body)
        print("\n--- COMMANDS that would run (nothing executed) ---")
        print(f"$ gh pr comment {a.pr} --repo {a.repo} --body-file <comment.md>")
        print("$ gh " + " ".join(status_cmd))
        return

    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False) as f:
        f.write(body)
        body_path = f.name
    if not a.resolve:
        gh("pr", "comment", a.pr, "--repo", a.repo, "--body-file", body_path)
    gh(*status_cmd)
    print(f"intent-diff status set: {state} ({desc}) on {a.repo}#{a.pr} @ {sha[:12]}")


if __name__ == "__main__":
    main()
