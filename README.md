# Intent-Diff

A PR-time gate that distills the developer's AI-agent conversation into **settled
intent**, diffs that intent against the actual code change, and surfaces each
divergence as a neutral question the author must answer before merging.

The insight: the real intent already exists, uncontaminated, in the agent transcript
that produced the code — including the code you **rejected** and the options you
**chose**. Mine that; don't ask the author to re-write it after the fact. Everything
runs **locally on your Claude Code or Cursor subscription** (no API key) — the raw
transcript never leaves your machine; only the distilled intent does.

---

## How you use it (TL;DR)

From inside the repo, on the branch under review:

```bash
intent-diff                  # uncommitted work: diff working-tree vs HEAD
intent-diff --base HEAD~2    # committed work: diff the last 2 commits
intent-diff --pr 7           # a PR: diff base..head, offer to post the gate
intent-diff --pr 7 --post    # also post: findings comment + blocking status
intent-diff --pr 7 --resolve # unblock after you've answered each question
```

(Inside a Claude Code session: `/intent-diff --base HEAD~2`.)

It auto-finds the agent session for the current branch and prints which one it used
(`• source: …`) so you can catch a wrong pick — override with `--transcript` /
`--composer`. If nothing is uncommitted it auto-diffs your branch against its base;
narrow with `--base`.

### Flags
| flag | meaning |
|---|---|
| `--base REF` | diff `REF..HEAD` (e.g. `HEAD~2`, `origin/main`) — for committed work |
| `--pr N` | diff a PR (`base..head`) and enable posting |
| `--post` / `--resolve` | post the gate / flip the status to `success` (the unblock) |
| `--source claude\|cursor\|auto` | which IDE's transcript (auto: Claude Code, else Cursor) |
| `--engine claude\|cursor\|auto` | which LLM backend (auto: claude if installed, else cursor-agent) |
| `--transcript PATH` / `--composer ID` | override auto-find (Claude Code / Cursor) |
| `--model M` | model alias (default `sonnet`; mapped to `composer-2.5` on Cursor) |
| `--repo owner/repo` / `--branch B` / `--yes` | repo (default from gh) / branch / skip the post prompt |

---

## What it does, stage by stage

```
find session ─→ distill ─→ collect diff ─→ verifying differ ─→ render ─→ gate
  (join key)   (subscription)   (git)        (subscription)    (term)    (gh)
```

1. **find** — joins `cwd + branch` to the agent session: a Claude Code JSONL under
   `~/.claude/projects`, or a Cursor composer in its SQLite DB. Prefers substantial
   sessions (filters sub-minute strays); branch is the *selector*, not a within-session
   filter (sessions often span a branch switch).
2. **distill** — collapses the session to *settled* intent: `behaviors`, `constraints`,
   `negative_constraints` (must-nots mined from code/actions you **rejected** or
   interrupted), `discarded` (deferred ≠ done), non-code requests, and `privacy_flags`
   (never copies secrets into the output). One `claude -p` / `cursor-agent` call.
3. **collect diff** — deterministic change inventory + current file contents (so the
   differ verifies in one pass instead of many file-read turns).
4. **verifying differ** — a single pass that (a) verifies each behavior against the
   **real code** (reads declarations, not filenames), (b) checks each must-not for
   **violations**, (c) classifies anything unexplained as `drift` / `revision` / `bug`.
   Discipline: cite `file:line`, and default to *uncertain + ask* over a false accusation.
5. **render** — prints the Intent-Diff to the terminal (✓ behaviors, ✗ VIOLATED
   must-nots, and a neutral question per divergence).
6. **gate** — one PR comment + a commit status (`intent-diff` = `failure` while
   divergences/violations are open, `success` when resolved).

---

## Choosing the diff (important)

- **Uncommitted work** → plain `intent-diff` (working tree vs HEAD).
- **Committed on a feature branch** → `--base HEAD~2` (the range that is your work).
  Plain `intent-diff` auto-falls-back to *branch vs its base* (`origin/main`/`develop`/…),
  which can be broad on long-lived branches — it prints the file count so you can narrow.
- **A PR** → `--pr N` (diffs `base..head`).

---

## Setup (per machine)

**Requirements:** macOS/Linux, `python3` (stdlib only — no pip installs), a logged-in
**Claude Code** (`claude`, Pro/Max) and/or **Cursor** (`cursor-agent login`); and `gh`
authenticated (with the `repo` scope) for posting to PRs.

1. **Clone the repo, then `./install.sh`** — checks prereqs, symlinks `intent-diff`
   onto your PATH, installs the `/intent-diff` slash command, and warns if
   `ANTHROPIC_API_KEY` is set.
2. **LLM backend, no API key.** Auto-detected:
   - **Claude Code** → `claude -p` (non-bare, reads your Pro/Max login). Don't set
     `ANTHROPIC_API_KEY` — it overrides the subscription.
   - else **Cursor** → `cursor-agent -p --mode ask` (run `cursor-agent login` once;
     the tool prompts you if not). Cursor's premium models (Sonnet) have a monthly cap —
     the default `composer-2.5` avoids it.
   - Force with `--engine claude|cursor`. Capture works from either IDE regardless of
     which engine distills.
3. **`gh` authed with `repo` scope** (commit statuses + branch protection):
   `gh auth status`, `gh auth setup-git`.

---

## Making it actually block a merge (one-time, per repo)

A `failure` status only *blocks* if `intent-diff` is a **required status check**:
- **UI:** repo → Settings → Branches → "Require status checks to pass" → tick
  `intent-diff` (it appears after the gate posts it once).
- **API:**
  ```bash
  gh api -X PATCH repos/<owner>/<repo>/branches/<base>/protection/required_status_checks \
    -f 'contexts[]=intent-diff'
  ```

Then a `failure` **or a missing** status blocks merge — so the gate is enforced (skip
running it → the PR stays blocked).
> Classic branch protection needs **GitHub Pro** on a *private personal* repo; it's free
> on **org** and public repos.

---

## Privacy

The raw transcript never leaves your machine. The distiller flags any secrets/PII
generically in `privacy_flags` ("transcript contained a plaintext client secret") and
**never reproduces the values**. Only the distilled intent and the findings comment are
published. Workdir is `~/.cache/intent-diff/<key>`, outside the analyzed repo.

---

## Troubleshooting

- **0 behaviors / "no intent"** — usually the wrong session was picked or there's no
  diff. Check the `• source:` line; override with `--transcript PATH` (Claude Code) or
  `--composer ID` (Cursor — list ids with `python3 cursor_adapter.py --list`).
- **`diff: 0 changed`** — your work is committed; use `--base HEAD~2` (or `--pr N`).
  Plain `intent-diff` only sees *uncommitted* changes unless it can find a base branch.
- **wrong session picked** — the auto-pick prefers long sessions and filters sub-minute
  strays, but `--transcript` / `--composer` always override.
- **`claude -p` wrong account / billed** — ensure you're logged into the subscription and
  `ANTHROPIC_API_KEY` is unset (`claude -p "hi" --model haiku` to smoke-test).
- **Cursor "usage limit"** — Sonnet is capped on Pro; stay on the default
  `composer-2.5` (or `--model composer-2.5`).
- **status posts but PR not blocked** — `intent-diff` isn't a required check yet (above).

---

## File map

| file | role |
|---|---|
| `intent-diff` · `intent_diff.py` | launcher + orchestrator (the engine) |
| `find_transcript.py` · `normalize.py` | Claude Code: session↔branch join + transcript adapter |
| `cursor_adapter.py` | Cursor: composer↔folder join + adapter (reads Cursor's SQLite) |
| `llm.py` | LLM backend: `claude -p` / `cursor-agent`, structured output, spinner |
| `distill.py` · `distill_prompt.md` · `distill_schema.json` | distiller |
| `collect_diff.py` | deterministic change inventory + file contents |
| `differ.py` · `differ_prompt.md` · `differ_schema.json` | verifying differ |
| `render_diff.py` | terminal report |
| `gate.py` | PR comment + blocking commit status (via `gh`) |
| `install.sh` · `intent-diff.command.md` | installer + `/intent-diff` slash command |

---

## Not yet (by leverage)

1. **Smarter session↔diff join** — match a session's time-window / touched files to the
   diff's commits (today: branch + substance + recency).
2. **`--thorough` differ** — one independent verifier per behavior (current is single-shot).
3. **Team phase** — a **GitHub App** identity instead of a personal `gh` token (so the
   check isn't tied to one person and can't be silently self-cleared); host the repo for
   `git clone && ./install.sh`.
