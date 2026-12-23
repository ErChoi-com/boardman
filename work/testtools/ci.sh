#!/bin/sh
# ci.sh MESSAGE files...
m=$1; shift
cd /home/user/tracewright/.claude/worktrees/agent-a1cc2e1541e3fe5ee && git add "$@" && git commit -q -m "$m

Co-Authored-By: Claude Opus 5.6 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01EAmRfTVaVv3W9hWkW96SVs" && git log --oneline -1
