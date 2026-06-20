#!/usr/bin/env bash
# Intent-Diff installer — run once per developer machine.
#   git clone <intent-diff repo> && cd intent-diff && ./install.sh
set -euo pipefail
HERE="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" >/dev/null 2>&1 && pwd)"
echo "Intent-Diff installer  ($HERE)"
echo

# 1) prerequisites -----------------------------------------------------------
ok=1
command -v python3 >/dev/null || { echo "✗ python3 is required"; ok=0; }
if command -v claude >/dev/null; then echo "✓ claude CLI found"; else
  echo "⚠ 'claude' CLI not found — install Claude Code and log into a Pro/Max plan (claude → /login)"; fi
if command -v gh >/dev/null; then
  if gh auth status >/dev/null 2>&1; then echo "✓ gh authenticated"; else
    echo "⚠ gh not authenticated — run 'gh auth login' (needs the 'repo' scope)"; fi
else echo "⚠ 'gh' CLI not found — needed only for posting to PRs (gate)"; fi
[ "$ok" = 1 ] || { echo "fix the ✗ items above and re-run"; exit 1; }

# 2) put the launcher on PATH ------------------------------------------------
BINDIR=""
for d in "$HOME/.local/bin" /opt/homebrew/bin /usr/local/bin; do
  case ":$PATH:" in *":$d:"*) if [ -d "$d" ] && [ -w "$d" ]; then BINDIR="$d"; break; fi;; esac
done
if [ -z "$BINDIR" ] && [ -d "$HOME/.local/bin" -o -w "$HOME" ]; then
  mkdir -p "$HOME/.local/bin"; BINDIR="$HOME/.local/bin"
  case ":$PATH:" in *":$BINDIR:"*) ;; *) echo "  (add \$HOME/.local/bin to your PATH)";; esac
fi
if [ -n "$BINDIR" ]; then
  ln -sf "$HERE/intent-diff" "$BINDIR/intent-diff"
  echo "✓ linked: $BINDIR/intent-diff → $HERE/intent-diff"
else
  echo "⚠ no writable PATH dir; symlink yourself: ln -sf '$HERE/intent-diff' <dir-on-PATH>/"
fi

# 3) install the /intent-diff slash command ----------------------------------
mkdir -p "$HOME/.claude/commands"
cp "$HERE/intent-diff.command.md" "$HOME/.claude/commands/intent-diff.md"
echo "✓ installed /intent-diff slash command (restart open Claude Code sessions to see it)"

# 4) gotchas -----------------------------------------------------------------
if [ -n "${ANTHROPIC_API_KEY:-}" ]; then
  echo "⚠ ANTHROPIC_API_KEY is set in your env — it OVERRIDES your subscription (per-token billing)."
  echo "  unset it to distill on your Claude Code plan: unset ANTHROPIC_API_KEY"
fi
echo
echo "Done.  Try:  cd <a repo on a branch you built with Claude>;  intent-diff"
