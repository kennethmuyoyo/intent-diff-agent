#!/usr/bin/env python3
"""
Intent-Diff capture adapter (Claude Code) + signal extractor.

Stage 1 (normalize): read a Claude Code session JSONL and emit a tool-agnostic
list of turns: {role, text, ts, branch, cwd, kind, tools}.

Stage 2 (extract signal): throw away ~90% of the bytes (tool plumbing, file
reads, snapshots, command echoes) and keep only what carries *author intent* —
the user's text turns and the assistant text the user was reacting to.

Pure stdlib. The raw transcript never leaves the machine; downstream only ever
sees the distilled intent.
"""
from __future__ import annotations
import json
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path


@dataclass
class Turn:
    role: str            # "user" | "assistant"
    text: str            # extracted human-readable text (may be "")
    ts: str | None       # ISO timestamp
    branch: str | None
    cwd: str | None
    kind: str            # "intent" | "assistant_text" | "tool_result" | "command" | "meta" | "tool_only"
    tools: list[str] = field(default_factory=list)  # tool_use names in this turn


def _blocks(content):
    """content is either a str or a list of typed blocks."""
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if isinstance(content, list):
        return content
    return []


def _classify_user(text: str, blocks) -> str:
    has_tool_result = any(b.get("type") == "tool_result" for b in blocks)
    if has_tool_result and not text.strip():
        return "tool_result"
    t = text.strip()
    if t.startswith("<command-name>") or t.startswith("<local-command-stdout>") \
       or t.startswith("Caveat:") or t.startswith("<system-reminder>"):
        return "command"
    if not t:
        return "tool_only"
    return "intent"


def normalize(path: Path) -> list[Turn]:
    turns: list[Turn] = []
    with path.open() as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except json.JSONDecodeError:
                continue
            typ = o.get("type")
            if typ not in ("user", "assistant"):
                continue
            if o.get("isMeta"):
                continue
            msg = o.get("message")
            if not isinstance(msg, dict):
                continue
            role = msg.get("role")
            blocks = _blocks(msg.get("content"))

            texts, tools = [], []
            for b in blocks:
                bt = b.get("type")
                if bt == "text":
                    texts.append(b.get("text", ""))
                elif bt == "tool_use":
                    tools.append(b.get("name", "?"))
                # tool_result / thinking / image -> dropped from text
            text = "\n".join(t for t in texts if t).strip()

            if role == "user":
                kind = _classify_user(text, blocks)
            else:
                kind = "assistant_text" if text else "tool_only"

            turns.append(Turn(
                role=role, text=text, ts=o.get("timestamp"),
                branch=o.get("gitBranch"), cwd=o.get("cwd"),
                kind=kind, tools=tools,
            ))
    return turns


def extract_signal(turns: list[Turn], branch: str | None = None) -> list[Turn]:
    """Keep only intent-bearing turns. Optionally filter to a git branch
    (per-turn, since a session can span branch switches)."""
    out = []
    for t in turns:
        if branch is not None and t.branch != branch:
            continue
        if t.kind in ("intent", "assistant_text"):
            out.append(t)
    return out


_REJECT_MARKERS = ("doesn't want to proceed", "tool use was rejected", "the user doesn't want")


def _tool_summary(tu: dict) -> str:
    n, i = tu.get("name", "?"), tu.get("input", {})
    t = i.get("file_path") or i.get("command") or i.get("pattern") or i.get("path") or json.dumps(i)[:50]
    return f"{n}({str(t)[:70]})"


def _utext(msg: dict) -> str:
    return " ".join(b.get("text", "") for b in _blocks(msg.get("content")) if b.get("type") == "text").strip()


def extract_rejections(path: Path, branch: str | None = None) -> list[Turn]:
    """Negative/decisive intent the signal extractor drops: rejected or interrupted
    agent actions, each paired with the author's follow-up reason. Deduped (an
    interrupt-during-tool produces both an interrupt marker and a rejection)."""
    raw = []
    with path.open() as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    raw.append(json.loads(line))
                except json.JSONDecodeError:
                    pass

    def next_reason(idx: int) -> str:
        for o in raw[idx + 1: idx + 4]:
            if o.get("type") == "user" and isinstance(o.get("message"), dict):
                t = _utext(o["message"])
                if t and "Request interrupted" not in t and "doesn't want" not in t.lower():
                    return t[:200]
        return ""

    tu_by_id, last_action, out, seen = {}, None, [], set()
    for idx, o in enumerate(raw):
        m = o.get("message")
        if o.get("type") == "assistant" and isinstance(m, dict):
            tus = [b for b in _blocks(m.get("content")) if b.get("type") == "tool_use"]
            for tu in tus:
                tu_by_id[tu.get("id")] = _tool_summary(tu)
            if tus:
                last_action = _tool_summary(tus[-1])
            else:
                txt = _utext(m)
                if txt:
                    last_action = "(proposed) " + txt[:90]
        elif o.get("type") == "user" and isinstance(m, dict):
            action = None
            for b in _blocks(m.get("content")):
                if b.get("type") == "tool_result":
                    c = b.get("content", "")
                    ct = c if isinstance(c, str) else json.dumps(c)
                    if any(r in ct.lower() for r in _REJECT_MARKERS):
                        action = tu_by_id.get(b.get("tool_use_id"), last_action or "?")
            if action is None and "Request interrupted" in _utext(m):
                action = last_action
            if not action:
                continue
            if branch and o.get("gitBranch") and o["gitBranch"] != branch:
                continue
            reason = next_reason(idx)
            key = (action, reason)
            if key in seen:
                continue
            seen.add(key)
            out.append(Turn(role="user", kind="rejection",
                            text=f"REJECTED ACTION: {action}\nAUTHOR'S REASON: {reason or '(none stated)'}",
                            ts=o.get("timestamp"), branch=o.get("gitBranch"), cwd=o.get("cwd")))
    return out


def stats(turns: list[Turn]) -> dict:
    from collections import Counter
    c = Counter((t.role, t.kind) for t in turns)
    branches = sorted({t.branch for t in turns if t.branch})
    chars = sum(len(t.text) for t in turns)
    intent_chars = sum(len(t.text) for t in turns if t.kind == "intent")
    return {
        "total_turns": len(turns),
        "by_role_kind": {f"{r}/{k}": n for (r, k), n in sorted(c.items())},
        "branches": branches,
        "total_text_chars": chars,
        "intent_text_chars": intent_chars,
    }


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: normalize.py <session.jsonl> [--signal] [--branch B] [--json]")
        sys.exit(1)
    path = Path(sys.argv[1])
    args = sys.argv[2:]
    branch = None
    if "--branch" in args:
        branch = args[args.index("--branch") + 1]

    turns = normalize(path)
    if "--signal" in args:
        sig = extract_signal(turns, branch=branch)
        if "--json" in args:
            print(json.dumps([asdict(t) for t in sig], indent=2))
        else:
            for t in sig:
                tag = "USER" if t.role == "user" else "ASST"
                print(f"\n=== {tag} [{t.ts}] ===")
                print(t.text)
    else:
        print(json.dumps(stats(turns), indent=2))
