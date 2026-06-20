#!/usr/bin/env python3
"""Intent-Diff distiller — production runner.

transcript.jsonl --[normalize]--> signal --[claude -p, non-bare]--> settled intent JSON

Runs entirely locally under the developer's Claude Code subscription (no API key):
`claude -p` in NON-bare mode reads the logged-in subscription / CLAUDE_CODE_OAUTH_TOKEN.
The raw transcript never leaves the machine; the distiller is told to scrub secrets,
and only the distilled intent is emitted.
"""
from __future__ import annotations
import argparse, json, subprocess, sys
from pathlib import Path

import normalize  # local module
import llm        # backend: claude -p / cursor-agent

HERE = Path(__file__).resolve().parent
PROMPT_FILE = HERE / "distill_prompt.md"
SCHEMA_FILE = HERE / "distill_schema.json"


def build_signal(transcript: Path, branch: str | None) -> str:
    turns = normalize.normalize(transcript)
    sig = normalize.extract_signal(turns, branch=branch)
    # a session often spans a branch switch (work done under branch A, then committed
    # and continued under branch B). Branch is the selector for WHICH transcript; don't
    # let it gut the intent within it. If filtering leaves almost no user intent, use all.
    if branch is not None and sum(1 for t in sig if t.kind == "intent") < 2:
        sig = normalize.extract_signal(turns, branch=None)
        branch = None
    lines = []
    for t in sig:
        tag = "USER" if t.role == "user" else "ASST"
        lines.append(f"=== {tag} [{t.ts}] ===\n{t.text}")
    # negative/decisive intent the prose stream omits
    rej = normalize.extract_rejections(transcript, branch=branch)
    if rej:
        lines.append("=== REJECTIONS / NEGATIVE INTENT "
                     "(agent actions the author rejected or interrupted, + their reason) ===")
        for t in rej:
            lines.append(t.text)
    return "\n\n".join(lines)


def distill(signal: str, model: str, backend: str = "auto") -> dict:
    out = llm.call_structured(
        instruction="Distill the transcript signal in the INPUT into settled intent. "
                    "Output only JSON matching the schema.",
        payload=signal,
        system_prompt_file=PROMPT_FILE,
        schema_path=SCHEMA_FILE,
        model=model,
        backend=backend,
        label="distilling",
        allow_tools=False,   # pure text->JSON: no repo/tools needed (~16k fewer tokens)
    )
    return {"_meta": {"model": model}, **out}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("transcript", help="path to a Claude Code session .jsonl")
    ap.add_argument("--branch", default=None, help="filter signal to this git branch")
    ap.add_argument("--model", default="sonnet", help="claude model alias (default: sonnet)")
    ap.add_argument("--out", default=None, help="write JSON here (default: stdout)")
    a = ap.parse_args()

    signal = build_signal(Path(a.transcript), a.branch)
    if not signal.strip():
        sys.exit("empty signal — no intent-bearing turns found (check branch filter?)")
    result = distill(signal, a.model)
    text = json.dumps(result, indent=2)
    if a.out:
        Path(a.out).write_text(text)
        meta = result["_meta"]
        print(f"wrote {a.out}  ·  {len(result.get('behaviors',[]))} behaviors, "
              f"{len(result.get('discarded',[]))} discarded  ·  model={meta['model']} "
              f"notional ${meta.get('cost_usd_notional')}")
    else:
        print(text)


if __name__ == "__main__":
    main()
