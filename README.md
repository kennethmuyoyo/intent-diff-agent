# Intent-Diff

A PR-time gate that distills the developer's AI-agent conversation into **settled
intent**, diffs that intent against the actual code change, and surfaces each
divergence as a neutral question the author must answer to merge.

The insight: the real intent already exists, uncontaminated, in the agent
transcript that produced the code. Mine that — don't ask the author to re-write it
after the fact. Everything runs **locally on your Claude Code subscription**; the
raw transcript never leaves your machine, only the distilled intent does.

---

## How you use it (TL;DR)

From inside the repo, on the branch under review:

```bash
intent-diff                  # distill + diff working-tree vs HEAD, print to terminal
intent-diff --pr 1           # diff the PR (base..head), print, offer to post the gate
intent-diff --pr 1 --post    # also post: findings comment + blocking commit status
intent-diff --pr 1 --resolve # unblock — flip the status to success after you've answered
```

Or inside a Claude Code session: `/intent-diff --pr 1` (same engine, asks before posting).

It auto-finds the transcript for the current branch and prints which one it used, so
you can catch a wrong match. Distill + diff each run as a `claude -p` call (a couple of
minutes total on `sonnet`).

### Flags
| flag | meaning |
|---|---|
| `--pr N` | PR number → diff `base..HEAD` and enable posting |
| `--repo owner/repo` | default: inferred from `gh` |
| `--branch B` | default: current branch |
| `--transcript PATH` | skip auto-find, use this transcript |
| `--model M` | model alias (default `sonnet`; mapped to `sonnet-4` on Cursor) |
| `--engine E` | LLM backend: `auto` (default) / `claude` / `cursor` |
| `--post` | post the gate without prompting |
| `--resolve` | set the `intent-diff` status to success (the unblock) |
| `--yes` | don't prompt before posting |

---

## What it does, stage by stage

```
find transcript ─→ distill ─→ collect diff ─→ verifying differ ─→ render ─→ gate
   (join key)     (claude -p)    (git)          (claude -p)       (term)   (gh)
```

1. **find** — joins `cwd + branch` to the Claude Code session under `~/.claude/projects`
   (confirms via the `cwd` field inside the JSONL, not the lossy dir name).
2. **distill** — collapses the transcript to *settled* intent: behaviors, constraints,
   discarded branches (deferred ≠ done), non-code requests, and **privacy flags** (it
   never copies secrets into the output).
3. **collect diff** — the changed files + hunks (deterministic; this is what's fed to the differ).
4. **verifying differ** — verifies each intended behavior against the **real code**
   (reads declarations, not filenames), and classifies anything unexplained as
   `drift` / `revision` / `bug`. Default to *uncertain + ask* rather than a false accusation.
5. **render** — prints the Intent-Diff to the terminal.
6. **gate** — posts a single findings comment and sets a commit status
   (`intent-diff` = `failure` while divergences are open, `success` when resolved).

---

## Setup (already done on this machine; here's how to redo / set up elsewhere)

**Requirements:** macOS/Linux, `python3` (stdlib only — no pip installs), the `claude`
CLI logged into a Claude **Pro/Max** subscription, and `gh` authenticated.

1. **Clone the repo** somewhere stable, then run `./install.sh` — it does steps 4–5
   below for you (symlinks the launcher onto your PATH, installs the slash command).

2. **An LLM backend on your subscription (no API key).** The engine auto-detects:
   - **Claude Code** present → uses `claude -p` (non-bare, reads your Pro/Max login).
     Don't set `ANTHROPIC_API_KEY` — it overrides the subscription.
   - else **Cursor** → uses `cursor-agent -p --mode ask` on your Cursor subscription;
     if you haven't logged its CLI in, the tool prints `cursor-agent login` and stops
     (one-time). Most Cursor devs only use the GUI side panel — that's fine for
     **capture** (we read its local DB), but the **distill/diff** step needs one of
     these CLIs logged in, or use `--engine claude` if you have Claude Code too.
   - Force a backend with `--engine claude|cursor`. Capture works from either IDE
     regardless of which engine distills.

3. **`gh` authenticated with the `repo` scope** (covers commit statuses + branch protection):
   ```bash
   gh auth status                 # confirm the right account is active
   gh auth switch --user <you>    # if needed
   gh auth setup-git              # so HTTPS git push uses gh creds
   ```

4. **Put `intent-diff` on PATH** (or just run `./install.sh`):
   ```bash
   ln -sf "$(pwd)/intent-diff" /opt/homebrew/bin/intent-diff   # run from the repo dir
   ```

5. **Slash command** — `~/.claude/commands/intent-diff.md` exists; `/intent-diff` appears
   in any *new* Claude Code session (restart an already-open one to pick it up).

---

## Making it actually block a merge (one-time, per repo)

Setting a `failure` status only *blocks* the merge if `intent-diff` is a **required
status check**. After the gate has posted the status once, make it required:

- **UI:** repo → Settings → Branches → branch protection for your base branch →
  "Require status checks to pass" → tick `intent-diff`.
- **API (needs repo admin):**
  ```bash
  gh api -X PATCH repos/<owner>/<repo>/branches/<base>/protection/required_status_checks \
    -f 'contexts[]=intent-diff'
  ```

Once required, a `failure` **or a missing** `intent-diff` status blocks merge — which
also means the gate is *enforced*: skip running the tool and the PR stays blocked.

> Note: classic branch protection on a **private personal** repo needs GitHub Pro;
> it's free on **org** repos (e.g. `signvrse/*`) and public repos.

---

## Privacy

The raw transcript never leaves your machine. The distiller is instructed to put any
secrets/credentials/PII it sees into generic `privacy_flags` (e.g. "transcript
contained a plaintext client secret") and **never reproduce the values**. Only the
distilled intent and the findings comment are published. Workdir is
`~/.cache/intent-diff/<key>` — outside the analyzed repo.

---

## Troubleshooting

- **"no transcript found"** — you're not on the branch you did the work on, or the work
  was in a different working dir. Pass `--transcript <path>`; list candidates with
  `python3 find_transcript.py --branch <b>`.
- **`claude -p` errors / wrong account** — make sure you're logged into the subscription
  and `ANTHROPIC_API_KEY` is unset. `claude -p "hi" --model haiku` to smoke-test.
- **status posts but PR isn't blocked** — `intent-diff` isn't a required check yet (see above).
- **branch protection 403 "Upgrade to GitHub Pro"** — private personal repo limit; use an
  org/public repo.
- **PR diff looks wrong/empty** — the base ref must exist locally; the engine falls back to
  `origin/<base>`, so `git fetch` the base branch first.

---

## File map

| file | role |
|---|---|
| `intent-diff` / `intent_diff.py` | launcher + orchestrator (the engine) |
| `find_transcript.py` | transcript ↔ branch join |
| `normalize.py` | Claude Code transcript adapter + signal extraction |
| `distill.py` · `distill_prompt.md` · `distill_schema.json` | distiller (claude -p) |
| `collect_diff.py` | deterministic change inventory |
| `differ.py` · `differ_prompt.md` · `differ_schema.json` | verifying differ (claude -p) |
| `differ_agent.md` | design notes for the multi-agent (`--thorough`) differ |
| `render_diff.py` | terminal report |
| `gate.py` | PR comment + blocking commit status (via `gh`) |
| `~/.claude/commands/intent-diff.md` | the `/intent-diff` slash command |

## Not yet (by leverage)

1. `--thorough` differ mode — one independent `claude -p` verifier per behavior.
2. Fetch-less PR diffs via `gh pr diff` (today the base ref must be local).
3. Team phase: a **GitHub App** identity instead of a personal `gh` token, so the check
   isn't tied to one person and can't be silently self-cleared.
