#!/usr/bin/env python3
"""Auto-discover the Claude Code transcript(s) that produced a branch.

Join key (per the spec): working-directory + git branch + time window. The
directory-slug under ~/.claude/projects is only a *hint* (it's lossy — '/', '_',
'.' all collapse to '-'), so we narrow by slug but CONFIRM with the `cwd` field
inside each session, and require the branch to actually appear.
"""
from __future__ import annotations
import json, re, sys
from datetime import datetime
from dataclasses import dataclass
from pathlib import Path

PROJECTS = Path.home() / ".claude" / "projects"


@dataclass
class Match:
    path: Path
    cwd: str
    branches: set
    first_ts: str | None
    last_ts: str | None
    user_turns: int

    def __str__(self):
        return (f"{self.path.name[:8]}…  branch∈{sorted(self.branches)}  "
                f"{self.first_ts} → {self.last_ts}  ({self.user_turns} user turns)")


def _slug(cwd: str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", cwd)


def _scan(path: Path, branch: str | None, want_cwd: str | None) -> Match | None:
    cwd = None
    branches, first_ts, last_ts, uturns = set(), None, None, 0
    hit = False
    try:
        with path.open() as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    o = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if o.get("cwd"):
                    cwd = o["cwd"]
                gb = o.get("gitBranch")
                if gb:
                    branches.add(gb)
                    if branch is None or gb == branch:
                        hit = True
                ts = o.get("timestamp")
                if ts:
                    first_ts = first_ts or ts
                    last_ts = ts
                if o.get("type") == "user" and isinstance(o.get("message"), dict) \
                        and o["message"].get("role") == "user":
                    uturns += 1
    except OSError:
        return None
    if want_cwd and cwd != want_cwd:
        return None
    if branch is not None and not hit:
        return None
    return Match(path, cwd or "?", branches, first_ts, last_ts, uturns)


def find(cwd: str, branch: str | None) -> list[Match]:
    """Return matching transcripts, most-recent first. cwd must match exactly;
    branch (if given) must appear in the session."""
    slug_dir = PROJECTS / _slug(cwd)
    dirs = [slug_dir] if slug_dir.is_dir() else list(PROJECTS.glob("*"))
    out = []
    for d in dirs:
        if not d.is_dir():
            continue
        for jf in d.glob("*.jsonl"):
            m = _scan(jf, branch, want_cwd=cwd)
            if m:
                out.append(m)
    # prefer substantial sessions: a few-turn, sub-minute stray shouldn't beat a long
    # work session just for being seconds newer. Filter by duration + turns; keep the
    # trivial ones only if there's nothing else. Among the rest, most recent wins.
    def dur(m):
        try:
            a = datetime.fromisoformat((m.first_ts or "").replace("Z", "+00:00"))
            b = datetime.fromisoformat((m.last_ts or "").replace("Z", "+00:00"))
            return (b - a).total_seconds()
        except ValueError:
            return 0
    substantial = [m for m in out if m.user_turns >= 4 and dur(m) >= 120]
    pool = substantial if substantial else out
    pool.sort(key=lambda m: m.last_ts or "", reverse=True)
    return pool


if __name__ == "__main__":
    import argparse, subprocess
    ap = argparse.ArgumentParser()
    ap.add_argument("--cwd", default=None, help="repo working dir (default: git toplevel of cwd)")
    ap.add_argument("--branch", default=None, help="git branch (default: current)")
    a = ap.parse_args()
    cwd = a.cwd or subprocess.run(["git", "rev-parse", "--show-toplevel"],
                                  capture_output=True, text=True).stdout.strip()
    branch = a.branch or subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"],
                                        capture_output=True, text=True).stdout.strip()
    print(f"cwd={cwd}  branch={branch}")
    ms = find(cwd, branch)
    if not ms:
        print("no matching transcript found")
        sys.exit(1)
    for i, m in enumerate(ms):
        print(f"  [{i}] {m}")
