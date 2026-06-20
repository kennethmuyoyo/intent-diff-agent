#!/usr/bin/env python3
"""Intent-Diff change-inventory collector (deterministic).

Given a repo and a base ref, produce the inventory the verifying differ reasons
over: which files changed, the hunks, and untracked source files. No judgement
here — this is the differ's *input*, kept dumb on purpose so all the judgement
lives in the verifier agents (which read the real code, not this summary).
"""
from __future__ import annotations
import json, subprocess, sys
from pathlib import Path

# source we care about; everything else (build output, lockfiles) is ignored
SRC_EXT = {".al", ".xml", ".json", ".md", ".cs", ".ts", ".tsx", ".js", ".py",
           ".dart", ".go", ".rs", ".java", ".kt", ".rb", ".sql", ".sh", ".yaml", ".yml"}
IGNORE_SUBSTR = (".alpackages/", "/node_modules/", "/.git/", "/dist/", "/build/", ".intent-diff/")
IGNORE_SUFFIX = (".app", ".lock", ".png", ".jpg", ".pdf")


def git(repo: str, *args: str) -> str:
    return subprocess.run(["git", "-C", repo, *args],
                          capture_output=True, text=True).stdout


def _is_source(path: str) -> bool:
    if any(s in path for s in IGNORE_SUBSTR):
        return False
    if path.endswith(IGNORE_SUFFIX):
        return False
    return Path(path).suffix.lower() in SRC_EXT


def collect(repo: str, base: str = "HEAD", hunk_cap: int = 12000) -> dict:
    files = []
    # tracked changes vs base
    name_status = git(repo, "diff", "--name-status", base).strip().splitlines()
    for line in name_status:
        parts = line.split("\t")
        status, path = parts[0], parts[-1]
        if not _is_source(path):
            continue
        diff = git(repo, "diff", base, "--", path)
        added = sum(1 for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++"))
        deleted = sum(1 for l in diff.splitlines() if l.startswith("-") and not l.startswith("---"))
        files.append({
            "path": path, "status": status,
            "added": added, "deleted": deleted,
            "hunks": diff[:hunk_cap] + ("\n…[truncated]" if len(diff) > hunk_cap else ""),
        })
    # untracked source files (new, never added)
    untracked = [p for p in git(repo, "ls-files", "--others", "--exclude-standard").splitlines()
                 if _is_source(p)]
    # inline current content (capped) so the differ verifies from the payload instead of
    # reading files across many turns (each turn re-bills the growing context -> token blowup)
    contents, CAP = {}, 80000
    for p in [f["path"] for f in files] + untracked:
        try:
            t = (Path(repo) / p).read_text(errors="replace")
            contents[p] = t if len(t) <= CAP else None   # None -> too big; differ reads it on demand
        except OSError:
            contents[p] = None
    return {
        "repo": repo, "base": base,
        "changed_files": files,
        "untracked_source": untracked,
        "file_contents": contents,
        "summary": {
            "changed": len(files), "untracked": len(untracked),
            "files": [f["path"] for f in files] + [u + " (new)" for u in untracked],
        },
    }


if __name__ == "__main__":
    repo = sys.argv[1] if len(sys.argv) > 1 else "."
    base = sys.argv[2] if len(sys.argv) > 2 else "HEAD"
    out = collect(repo, base)
    # default: print the cheap summary; --full dumps hunks too
    if "--full" in sys.argv:
        print(json.dumps(out, indent=2))
    else:
        print(json.dumps({"repo": out["repo"], "base": out["base"], **out["summary"]}, indent=2))
