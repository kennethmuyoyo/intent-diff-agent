#!/usr/bin/env python3
"""intent-diff — the one-command engine.

  cd <repo on the PR branch>
  intent-diff                 # distill+diff the working tree vs HEAD, print
  intent-diff --pr 1          # diff the PR (base..head), print, offer to post
  intent-diff --pr 1 --post   # also post the gate (comment + blocking status)
  intent-diff --pr 1 --resolve  # unblock after you've answered the questions

Chains: find transcript (auto) -> distill -> collect diff -> verifying differ
-> render -> (gate). Distill + differ run as `claude -p` on your subscription.
"""
from __future__ import annotations
import argparse, json, subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import hashlib  # noqa: E402
import find_transcript, distill, collect_diff, differ, render_diff, gate, llm, cursor_adapter  # noqa: E402


def _toks(stage):
    u = llm.last_usage
    if u.get("in") is None:
        return f"  {stage}: (cursor — tokens not reported)"
    return f"  {stage}: {u['in']//1000}k in / {u['out']//1000 or 1}k out" + (
        f"  ~${u['cost']:.3f}" if u.get("cost") else "")


def sh(*a) -> str:
    return subprocess.run(a, capture_output=True, text=True).stdout.strip()


def detect_base(repo: str) -> str | None:
    """Best-guess base branch for a feature branch with no PR."""
    cur = sh("git", "-C", repo, "rev-parse", "--abbrev-ref", "HEAD")
    for b in ("origin/HEAD", "origin/main", "main", "origin/develop", "develop", "master"):
        ref = sh("git", "-C", repo, "rev-parse", "--abbrev-ref", b) if b == "origin/HEAD" else b
        if ref and ref != cur and sh("git", "-C", repo, "rev-parse", "--verify", "--quiet", ref):
            return ref
    return None


def main():
    ap = argparse.ArgumentParser(prog="intent-diff")
    ap.add_argument("--pr", default=None, help="PR number (enables base..head diff + posting)")
    ap.add_argument("--base", default=None, help="diff against this ref (e.g. origin/main, HEAD~2) instead of HEAD")
    ap.add_argument("--repo", default=None, help="owner/repo (default: from gh)")
    ap.add_argument("--branch", default=None, help="default: current branch")
    ap.add_argument("--transcript", default=None, help="override: Claude Code transcript path")
    ap.add_argument("--composer", default=None, help="override: Cursor composer id (see: cursor_adapter.py --list)")
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--engine", default="auto", choices=["auto", "claude", "cursor"],
                    help="LLM backend: auto-detect (claude if installed, else cursor-agent)")
    ap.add_argument("--source", default="auto", choices=["auto", "claude", "cursor"],
                    help="transcript source: auto (Claude Code transcript, else Cursor composer)")
    ap.add_argument("--post", action="store_true", help="post the gate (comment + status)")
    ap.add_argument("--resolve", action="store_true", help="flip the status to success (unblock)")
    ap.add_argument("--yes", action="store_true", help="don't prompt before posting")
    a = ap.parse_args()

    repo_dir = sh("git", "rev-parse", "--show-toplevel")
    if not repo_dir:
        sys.exit("not inside a git repo")
    branch = a.branch or sh("git", "rev-parse", "--abbrev-ref", "HEAD")
    # workdir lives OUTSIDE the analyzed repo so the tool never pollutes the diff it reads
    key = hashlib.md5(f"{repo_dir}@{branch}".encode()).hexdigest()[:10]
    work = Path.home() / ".cache" / "intent-diff" / key
    work.mkdir(parents=True, exist_ok=True)

    # ----- fast path: just unblocking -----
    if a.resolve:
        if not (a.pr and a.repo):
            sys.exit("--resolve needs --pr and --repo")
        gate_run(work / "result.json", a.repo, a.pr, resolve=True, post=True, yes=True)
        return

    # ----- 1. find the transcript -----
    win, source_label, signal = ["", ""], "", None
    if a.transcript:
        tpath = Path(a.transcript)
        signal, source_label = distill.build_signal(tpath, branch), f"claude:{tpath.name}"
        print(f"• source (override): {tpath.name}")
    elif a.composer:
        signal, source_label = cursor_adapter.build_signal(a.composer, branch), f"cursor:{a.composer[:8]}"
        print(f"• source (cursor override): {a.composer[:8]}…")
    else:
        if a.source in ("auto", "claude"):
            ms = find_transcript.find(repo_dir, branch)
            if ms:
                m = ms[0]
                signal, source_label, win = distill.build_signal(m.path, branch), f"claude:{m.path.name}", \
                    [m.first_ts or "", m.last_ts or ""]
                print(f"• source: Claude Code · {m}"
                      + (f"  (+{len(ms)-1} more)" if len(ms) > 1 else ""))
            elif a.source == "claude":
                sys.exit(f"no Claude Code transcript for cwd={repo_dir} branch={branch}")
        if signal is None and a.source in ("auto", "cursor"):
            cms = cursor_adapter.find(repo_dir, branch)
            if cms:
                cm = cms[0]
                signal, source_label = cursor_adapter.build_signal(cm.composer_id, branch), f"cursor:{cm.composer_id[:8]}"
                print(f"• source: Cursor · {cm}" + (f"  (+{len(cms)-1} more)" if len(cms) > 1 else ""))
            elif a.source == "cursor":
                sys.exit(f"no Cursor composer for folder={repo_dir} branch={branch}")
        if signal is None:
            sys.exit(f"no Claude Code transcript or Cursor composer found for {repo_dir} @ {branch}\n"
                     f"  (pass --transcript <path>, or check --source)")
    if not signal.strip():
        sys.exit("empty signal — no intent-bearing turns found (wrong branch/source?)")

    # ----- 2. distill -----
    intent = distill.distill(signal, a.model, a.engine)
    (work / "intent.json").write_text(json.dumps(intent, indent=2))
    print(f"  → {len(intent.get('behaviors',[]))} behaviors, {len(intent.get('discarded',[]))} discarded"
          + (f", {len(intent['privacy_flags'])} privacy flag(s)" if intent.get("privacy_flags") else ""))
    print(_toks("distill"))

    # ----- 3. diff -----
    if a.pr:
        repo = a.repo or sh("gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner")
        base = sh("gh", "pr", "view", a.pr, "--repo", repo, "--json", "baseRefName", "-q", ".baseRefName")
        base_ref = base if sh("git", "rev-parse", "--verify", base) else f"origin/{base}"
        packet = collect_diff.collect(repo_dir, base_ref)
        print(f"• diff: PR #{a.pr} ({base_ref}..HEAD) — {packet['summary']['changed']} changed, "
              f"{packet['summary']['untracked']} new")
    elif a.base:
        repo = a.repo
        base_ref = a.base if sh("git", "-C", repo_dir, "rev-parse", "--verify", "--quiet", a.base) else f"origin/{a.base}"
        base_ref = sh("git", "-C", repo_dir, "merge-base", "HEAD", base_ref) or base_ref
        packet = collect_diff.collect(repo_dir, base_ref)
        if packet["summary"]["changed"] == 0 and packet["summary"]["untracked"] == 0:
            print(f"• diff: {a.base}..HEAD is EMPTY — '{a.base}' resolved to HEAD or an ancestor with no changes. "
                  f"Did you mean --base HEAD~2 (recent commits)?")
        else:
            print(f"• diff: {a.base}..HEAD — {packet['summary']['changed']} changed, {packet['summary']['untracked']} new")
    else:
        repo = a.repo
        packet = collect_diff.collect(repo_dir, "HEAD")
        if packet["summary"]["changed"] == 0 and packet["summary"]["untracked"] == 0:
            base = detect_base(repo_dir)
            if base:
                mb = sh("git", "-C", repo_dir, "merge-base", "HEAD", base) or base
                packet = collect_diff.collect(repo_dir, mb)
                print(f"• diff: nothing uncommitted — your branch vs {base} "
                      f"({packet['summary']['changed']} files; narrow with --base <ref> if too broad)")
            else:
                print("• diff: 0 changed, no uncommitted work and no base branch found — try --base <ref> or --pr")
        else:
            print(f"• diff: working tree vs HEAD — {packet['summary']['changed']} changed, "
                  f"{packet['summary']['untracked']} new")
    (work / "diff.json").write_text(json.dumps(packet, indent=2))

    # ----- 4. verifying differ -----
    dr = differ.diff_intent(intent, packet, repo_dir, a.model, a.engine)
    print(_toks("differ"))

    # ----- 5. assemble + render -----
    result = {
        "branch": branch, "cwd": repo_dir,
        "transcript": source_label, "window": win,
        "goal": intent.get("goal", ""),
        "behaviors": dr["behaviors"], "negative_checks": dr.get("negative_checks", []),
        "unexplained": dr["unexplained"], "not_flagged": dr["not_flagged"],
    }
    (work / "result.json").write_text(json.dumps(result, indent=2))
    print()
    render_diff.main(str(work / "result.json"))

    # ----- 6. gate -----
    if a.pr:
        n = len(dr["unexplained"])
        do_post = a.post
        if not do_post and not a.yes and sys.stdin.isatty():
            do_post = input(f"\npost gate to {repo}#{a.pr} (status={'failure' if n else 'success'})? [y/N] ").lower() == "y"
        if do_post:
            gate_run(work / "result.json", repo, a.pr, resolve=False, post=True, yes=True)
        else:
            print(f"(not posted — rerun with --post, or: intent-diff --pr {a.pr} --post)")


def gate_run(result_path, repo, pr, resolve, post, yes):
    argv = [str(result_path), "--repo", repo, "--pr", str(pr)]
    if resolve:
        argv.append("--resolve")
    sys.argv = ["gate.py"] + argv
    gate.main()


if __name__ == "__main__":
    main()
