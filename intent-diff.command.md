---
description: Intent-Diff — distill the agent transcript for this branch and diff it against the code (optionally a PR), then offer to post the gate
argument-hint: "[--pr N] [--repo owner/repo]"
allowed-tools: Bash(intent-diff:*), Bash(git:*), Bash(gh:*)
---
Run the Intent-Diff engine on the current repository and report the result.

1. From the current working directory (must be inside the git repo for the branch under review), run:
   `intent-diff $ARGUMENTS`
   It auto-finds the Claude Code transcript for this branch, distills settled intent, diffs it against the code, and prints the Intent-Diff. (Distill + differ run as `claude -p` on the subscription; this can take a couple of minutes.)
2. Show me the rendered Intent-Diff output verbatim (it's the point).
3. If `--pr` was supplied and there are divergences, the engine will NOT auto-post (non-interactive). Summarize the divergences, then ask me whether to post the gate. If I say yes, run the same command again with `--post` appended.
4. To unblock after I've answered the questions, run with `--resolve` (plus the same `--pr`/`--repo`).

Pass through whatever I put in $ARGUMENTS (e.g. `--pr 1 --repo owner/repo`). If I gave no arguments, run with none (working-tree-vs-HEAD, print-only).
