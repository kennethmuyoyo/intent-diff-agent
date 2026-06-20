#!/usr/bin/env python3
"""Intent-Diff verifying differ — a `claude -p` step.

Given the settled intent + the code change + read access to the repo, one
`claude -p` call (non-bare, subscription) verifies each behavior against the
real code and classifies unexplained changes, emitting a diff-result JSON.

This is the standalone-CLI form of the verifying differ. The Claude Code
session form (independent agent per behavior) is more robust; this single-call
form is the portable default. `--thorough` (future) would fan out to N calls.
"""
from __future__ import annotations
import json
from pathlib import Path

import llm  # backend: claude -p / cursor-agent

HERE = Path(__file__).resolve().parent
PROMPT = HERE / "differ_prompt.md"
SCHEMA = HERE / "differ_schema.json"


def diff_intent(intent: dict, diff_packet: dict, repo: str, model: str = "sonnet",
                backend: str = "auto") -> dict:
    # keep intent compact; drop privacy_flags etc. the differ doesn't need
    intent_view = {k: intent.get(k) for k in
                   ("goal", "behaviors", "constraints", "negative_constraints", "secondary_artifacts")}
    # inline current file contents (those small enough) so the differ verifies from the
    # payload in ~one pass instead of many read-turns; big files are marked for on-demand Read
    contents = diff_packet.get("file_contents", {})
    inlined = {p: c for p, c in contents.items() if c is not None}
    too_big = [p for p, c in contents.items() if c is None]
    payload = (
        "=== SETTLED INTENT ===\n" + json.dumps(intent_view, indent=2) +
        "\n\n=== CODE CHANGE (changed files + hunks; untracked = new files) ===\n" +
        json.dumps({"changed_files": diff_packet.get("changed_files"),
                    "untracked_source": diff_packet.get("untracked_source")}, indent=2) +
        "\n\n=== CURRENT FILE CONTENTS (verify declarations from here; do NOT Read these) ===\n" +
        "\n".join(f"--- {p} ---\n{c}" for p, c in inlined.items()) +
        (f"\n\n=== TOO BIG TO INLINE — Read these from the repo if you must verify them ===\n"
         + "\n".join(too_big) if too_big else "") +
        f"\n\n=== REPO ROOT (only for the too-big files above) ===\n{repo}\n"
    )
    return llm.call_structured(
        instruction="Verify the settled intent against the code change per your instructions. "
                    "Read the real files in the repo to confirm declarations. Output only the JSON.",
        payload=payload,
        system_prompt_file=PROMPT,
        schema_path=SCHEMA,
        model=model,
        repo_dir=repo,
        backend=backend,
        label="verifying",
        allow_tools=False,   # single-shot from inline content; no read-turns (token blowup)
    )


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("intent_json")
    ap.add_argument("diff_packet_json")
    ap.add_argument("--repo", required=True)
    ap.add_argument("--model", default="sonnet")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    res = diff_intent(json.loads(Path(a.intent_json).read_text()),
                      json.loads(Path(a.diff_packet_json).read_text()),
                      a.repo, a.model)
    txt = json.dumps(res, indent=2)
    Path(a.out).write_text(txt) if a.out else print(txt)
