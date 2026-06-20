#!/usr/bin/env python3
"""Intent-Diff capture adapter for **Cursor** — emits the same normalized turns
as normalize.py, so all downstream stages (distill/diff/gate) are unchanged.

Cursor stores agent sessions in a VSCode-fork SQLite DB:
  ~/Library/Application Support/Cursor/User/globalStorage/state.vscdb
    cursorDiskKV:
      composerData:<composerId>          -> session (ordered bubble refs, branch, ts)
      bubbleId:<composerId>:<bubbleId>   -> one message (type 1=user/2=assistant, text)
Folder join: workspaceStorage/<hash>/workspace.json -> {"folder": "file://..."}
             workspaceStorage/<hash>/state.vscdb ItemTable['composer.composerData'] -> composerIds
"""
from __future__ import annotations
import json, sqlite3, sys
from dataclasses import dataclass
from pathlib import Path

GLOBAL = Path.home() / "Library/Application Support/Cursor/User/globalStorage/state.vscdb"
WORKSPACES = Path.home() / "Library/Application Support/Cursor/User/workspaceStorage"


def _ro(db: Path) -> sqlite3.Connection:
    # read-only + immutable: safe to read while Cursor is running
    return sqlite3.connect(f"file:{db}?immutable=1", uri=True)


@dataclass
class Turn:
    role: str
    text: str
    ts: str | None
    branch: str | None
    cwd: str | None
    kind: str


def _kv(conn, key):
    r = conn.execute("SELECT value FROM cursorDiskKV WHERE key=?", (key,)).fetchone()
    return json.loads(r[0]) if r else None


def composer_ids_for_folder(folder: str) -> set[str]:
    """folder = plain repo path (e.g. /home/you/project); returns composerIds seen in that workspace."""
    want = "file://" + folder
    ids = set()
    for ws in WORKSPACES.glob("*/workspace.json"):
        try:
            if json.loads(ws.read_text()).get("folder", "").rstrip("/") != want.rstrip("/"):
                continue
        except Exception:
            continue
        sdb = ws.parent / "state.vscdb"
        if not sdb.exists():
            continue
        with _ro(sdb) as c:
            row = c.execute("SELECT value FROM ItemTable WHERE key='composer.composerData'").fetchone()
        if not row:
            continue
        try:
            data = json.loads(row[0])
            for comp in data.get("allComposers", []):
                if comp.get("composerId"):
                    ids.add(comp["composerId"])
        except Exception:
            pass
    return ids


def normalize_composer(composer_id: str) -> list[Turn]:
    with _ro(GLOBAL) as c:
        comp = _kv(c, f"composerData:{composer_id}")
        if not comp:
            return []
        branch = (comp.get("activeBranch") or comp.get("committedToBranch") or {}).get("branchName")
        turns = []
        for ref in comp.get("fullConversationHeadersOnly", []):
            b = _kv(c, f"bubbleId:{composer_id}:{ref.get('bubbleId')}")
            if not b:
                continue
            role = "user" if b.get("type") == 1 else "assistant"
            text = (b.get("text") or "").strip()
            kind = "intent" if (role == "user" and text) else (
                "assistant_text" if (role == "assistant" and text) else "tool_only")
            turns.append(Turn(role, text, b.get("createdAt"), branch, None, kind))
    return turns


def extract_rejections(composer_id: str) -> list[Turn]:
    """Cursor negative intent: edits the author REJECTED (codeBlockPartialInlineDiffFates
    fate=rejected) and rejected tool calls (toolFormerData), each paired with the author's
    next message. Fate keys are composerId:bubbleId, so they're timeline-linkable."""
    with _ro(GLOBAL) as c:
        comp = _kv(c, f"composerData:{composer_id}")
        if not comp:
            return []
        branch = (comp.get("activeBranch") or comp.get("committedToBranch") or {}).get("branchName")
        code_block_data = comp.get("codeBlockData") or {}     # {fileURI: blob containing codeblock ids}
        # rejected edits: codeblockId -> rejected added lines (fate key is composerId:codeblockId)
        rejected_edits = []
        for k, v in c.execute("SELECT key,value FROM cursorDiskKV WHERE key LIKE ?",
                              (f"codeBlockPartialInlineDiffFates:{composer_id}:%",)).fetchall():
            try:
                added = [ln for f in json.loads(v).get("fates", [])
                         if f.get("fate") == "rejected" for ln in f.get("addedLines", [])]
            except json.JSONDecodeError:
                continue
            if added:
                rejected_edits.append((k.rsplit(":", 1)[1], added))
        bubbles = [(ref.get("bubbleId"), _kv(c, f"bubbleId:{composer_id}:{ref.get('bubbleId')}") or {})
                   for ref in comp.get("fullConversationHeadersOnly", [])]

    def file_for(cbid):
        for furi, blob in code_block_data.items():
            if cbid in json.dumps(blob):
                return furi.replace("file://", "")
        return None

    def next_reason(i):
        for _, b in bubbles[i + 1:i + 4]:
            if b.get("type") == 1 and (b.get("text") or "").strip():
                return b["text"].strip()[:200]
        return ""

    out, seen = [], set()
    # 1) rejected tool calls — timeline-linked, paired with the next message (reason)
    for i, (bid, b) in enumerate(bubbles):
        tf = b.get("toolFormerData") or {}
        if (tf.get("additionalData") or {}).get("status") != "rejected":
            continue
        reason = next_reason(i)
        key = (tf.get("name"), reason)
        if key in seen:
            continue
        seen.add(key)
        out.append(Turn(role="user", kind="rejection", ts=b.get("createdAt"), branch=branch, cwd=None,
                        text=f"REJECTED ACTION: tool {tf.get('name','?')}\nAUTHOR'S REASON: {reason or '(none stated)'}"))
    # 2) rejected edits — attributed to a file via codeBlockData (no prose reason: rejected in the diff UI)
    for cbid, added in rejected_edits:
        f = file_for(cbid) or "?"
        snippet = " ".join(ln.strip() for ln in added if ln.strip())[:140]
        if cbid in seen:
            continue
        seen.add(cbid)
        out.append(Turn(role="user", kind="rejection", ts=None, branch=branch, cwd=f,
                        text=f"REJECTED EDIT to {f.split('/')[-1]}\nREJECTED CODE (author declined this change): {snippet}"))
    return out


@dataclass
class CMatch:
    composer_id: str
    name: str
    branch: str | None
    last_ts: int
    user_turns: int

    def __str__(self):
        return (f"{self.composer_id[:8]}…  [{self.branch}]  {(self.name or '?')[:40]!r}  "
                f"({self.user_turns} user turns)")


def find(folder: str, branch: str | None = None) -> list[CMatch]:
    """Cursor analogue of find_transcript.find: composers for a repo folder, branch-
    filtered (when the composer records a branch), most-recent first."""
    ids = composer_ids_for_folder(folder)
    out = []
    with _ro(GLOBAL) as c:
        for cid in ids:
            comp = _kv(c, f"composerData:{cid}")
            if not comp:
                continue
            br = (comp.get("activeBranch") or comp.get("committedToBranch") or {}).get("branchName")
            if branch and br and br != branch:
                continue
            refs = comp.get("fullConversationHeadersOnly", [])
            out.append(CMatch(cid, comp.get("name", "?"), br, comp.get("lastUpdatedAt", 0),
                              sum(1 for r in refs if r.get("type") == 1)))
    out.sort(key=lambda m: m.last_ts, reverse=True)
    return out


def build_signal(composer_id: str, branch: str | None = None) -> str:
    """Distill-ready signal for a Cursor composer: intent/assistant turns + the
    REJECTIONS section. Mirrors distill.build_signal so the rest of the pipeline
    (distill -> diff -> gate) is identical to the Claude Code path."""
    lines = []
    for t in normalize_composer(composer_id):
        if t.kind not in ("intent", "assistant_text"):
            continue
        tag = "USER" if t.role == "user" else "ASST"
        lines.append(f"=== {tag} [{t.ts}] ===\n{t.text}")
    rej = extract_rejections(composer_id)
    if rej:
        lines.append("=== REJECTIONS / NEGATIVE INTENT "
                     "(edits/actions the author rejected, + reason where available) ===")
        for t in rej:
            lines.append(t.text)
    return "\n\n".join(lines)


def list_composers(limit=30):
    with _ro(GLOBAL) as c:
        rows = c.execute("SELECT key,value FROM cursorDiskKV WHERE key LIKE 'composerData:%'").fetchall()
    out = []
    for k, v in rows:
        try:
            o = json.loads(v)
        except Exception:
            continue
        out.append((o.get("createdAt", 0), k.split(":", 1)[1], o.get("name", "?"),
                    (o.get("activeBranch") or {}).get("branchName"),
                    len(o.get("fullConversationHeadersOnly", []))))
    out.sort(reverse=True)
    return out[:limit]


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--composer", default=None)
    ap.add_argument("--folder", default=None)
    a = ap.parse_args()
    if a.folder:
        ids = composer_ids_for_folder(a.folder)
        print(f"{len(ids)} composer(s) for folder {a.folder}")
        for i in list(ids)[:20]:
            print("  ", i)
    elif a.list or not a.composer:
        for ts, cid, name, br, n in list_composers():
            print(f"  {cid}  [{br}]  {(name or '?')[:44]!r}  msgs={n}")
    if a.composer:
        sig = [t for t in normalize_composer(a.composer) if t.kind in ("intent", "assistant_text")]
        print(f"=== {len(sig)} intent-bearing turns (branch={sig[0].branch if sig else '?'}) ===")
        for t in sig[:8]:
            print(f"\n[{('USER' if t.role=='user' else 'ASST')} {t.ts}]\n{t.text[:400]}")
