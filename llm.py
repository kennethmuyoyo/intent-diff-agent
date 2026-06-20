#!/usr/bin/env python3
"""LLM backend for Intent-Diff — no API key required.

Auto-selects:
  • `claude -p`     when Claude Code is installed (uses your Claude subscription)
  • `cursor-agent`  otherwise (uses your Cursor subscription; prompts you to
                    `cursor-agent login` once if you haven't)

Both run locally and non-interactively. claude enforces the JSON schema natively;
cursor-agent has no --json-schema, so we fold the schema into the prompt and
validate + retry once. A spinner gives a "loading" feel during the call.
"""
from __future__ import annotations
import itertools, json, re, shutil, subprocess, sys, threading, time
from pathlib import Path

# Cursor: default to composer-2.5 (fast, included in Pro, NOT subject to the
# premium-model monthly cap that Sonnet hits). Override with --model.
CURSOR_MODEL = {"sonnet": "composer-2.5", "haiku": "composer-2.5", "opus": "sonnet-4-thinking"}

last_usage: dict = {}  # tokens of the most recent call (claude only; cursor doesn't report)


def _have(bin_): return shutil.which(bin_) is not None


def detect_backend() -> str:
    if _have("claude"):
        return "claude"
    if _have("cursor-agent"):
        return "cursor"
    sys.exit("Intent-Diff needs a local LLM backend (no API key required):\n"
             "  • Claude Code  — install + `claude` then /login (Pro/Max), or\n"
             "  • Cursor CLI   — install `cursor-agent` then `cursor-agent login`.")


def _cursor_logged_in() -> bool:
    try:
        r = subprocess.run(["cursor-agent", "status"], capture_output=True, text=True, timeout=15)
        return "not logged in" not in (r.stdout + r.stderr).lower()
    except Exception:
        return False


class spinner:
    """Tiny stderr spinner so a 1–3 min model call doesn't look frozen."""
    def __init__(self, label): self.label = label; self._stop = threading.Event(); self._t = None
    def __enter__(self):
        def run():
            for ch in itertools.cycle("⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"):
                if self._stop.is_set():
                    break
                sys.stderr.write(f"\r  {ch} {self.label}   ")
                sys.stderr.flush()
                time.sleep(0.1)
        self._t = threading.Thread(target=run, daemon=True); self._t.start(); return self
    def __exit__(self, *a):
        self._stop.set()
        if self._t:
            self._t.join(timeout=1)
        sys.stderr.write("\r" + " " * (len(self.label) + 12) + "\r"); sys.stderr.flush()


def _extract_json(text: str) -> dict:
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.M).strip()
    s, e = t.find("{"), t.rfind("}")
    if 0 <= s < e:
        t = t[s:e + 1]
    return json.loads(t)


def call_structured(instruction: str, payload: str, system_prompt_file, schema_path,
                    model: str | None = None, repo_dir: str | None = None,
                    backend: str = "auto", label: str = "thinking",
                    allow_tools: bool = True) -> dict:
    backend = detect_backend() if backend == "auto" else backend
    schema = Path(schema_path).read_text()
    required = json.loads(schema).get("required", [])
    with spinner(f"{label} · {backend}"):
        if backend == "claude":
            return _claude(instruction, payload, system_prompt_file, schema, model or "sonnet",
                           repo_dir, allow_tools)
        return _cursor(instruction, payload, system_prompt_file, schema, required, model, repo_dir)


def _claude(instruction, payload, sysfile, schema, model, repo_dir, allow_tools) -> dict:
    cmd = ["claude", "-p", instruction, "--system-prompt-file", str(sysfile),
           "--json-schema", schema, "--output-format", "json", "--model", model,
           "--permission-mode", "plan"]
    if not allow_tools:
        cmd += ["--tools", ""]        # single-shot: no tools -> no read-turns -> payload billed once
    if repo_dir and allow_tools:
        cmd += ["--add-dir", repo_dir]
    p = subprocess.run(cmd, input=payload, capture_output=True, text=True, cwd=repo_dir)
    if p.returncode != 0:
        sys.exit(f"\nclaude -p failed (rc={p.returncode}):\n{p.stderr[:1500]}")
    env = json.loads(p.stdout)
    if env.get("is_error") or env.get("structured_output") is None:
        sys.exit(f"\nclaude produced no structured output:\n{env.get('result','')[:1500]}")
    global last_usage
    u = env.get("usage", {})
    last_usage = {"in": u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
                        + u.get("cache_read_input_tokens", 0),
                  "out": u.get("output_tokens", 0), "cost": env.get("total_cost_usd")}
    return env["structured_output"]


def _cursor(instruction, payload, sysfile, schema, required, model, repo_dir) -> dict:
    if not _cursor_logged_in():
        sys.exit("\nCursor distillation needs a one-time login (no API key needed):\n"
                 "    cursor-agent login\n"
                 "  (in Claude Code you can run it inline:  ! cursor-agent login )\n"
                 "Then re-run intent-diff.")
    global last_usage
    last_usage = {"in": None, "out": None, "cost": None}  # cursor-agent doesn't report tokens
    system = Path(sysfile).read_text()
    model = CURSOR_MODEL.get(model or "sonnet", model or "composer-2.5")
    base = (f"{system}\n\n{instruction}\n\nOutput ONLY a JSON object conforming to this schema "
            f"(no prose, no markdown fences):\n{schema}\n\n=== INPUT ===\n{payload}")
    for attempt in range(2):
        prompt = base if attempt == 0 else base + "\n\nYour previous reply was not valid JSON with the required keys. Return ONLY the JSON object."
        cmd = ["cursor-agent", "-p", prompt, "--mode", "ask", "--trust",
               "--output-format", "text", "--model", model]
        p = subprocess.run(cmd, capture_output=True, text=True, cwd=repo_dir)
        if p.returncode != 0:
            sys.exit(f"\ncursor-agent failed (rc={p.returncode}):\n{p.stderr[:1500]}")
        try:
            out = _extract_json(p.stdout)
            if all(k in out for k in required):
                return out
        except Exception:
            pass
    sys.exit("\ncursor-agent did not return valid structured JSON after a retry. "
             "Try --model sonnet-4-thinking, or use Claude Code.")
