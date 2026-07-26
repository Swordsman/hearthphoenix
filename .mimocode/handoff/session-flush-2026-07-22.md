# Session Flush — 2026-07-22

## Repo state
- Branch: master
- **35+ commits behind origin/master.** FETCH BEFORE TRUSTING ANY LOCAL STATE.
- Working tree: clean (after fetch, before pull)
- Remote has fleet/herd management, MCP server, s-expr translation, PID-reuse detection, 16 design spec wash passes

## Critical lesson from this session
Ran `git status` without `git fetch`, reported "up to date with origin/master" based on stale data. Cascade of ~10 errors followed. Root cause: optimizing for speed over accuracy in initial actions, and performance over substance in analysis.

**Preventive action:** Before acting on any system-state question, write one sentence: "The question asks X, which requires Y, and this command produces Z." If Z doesn't match Y, find a different command.

## Failure analysis protocol (user's process)
- Every failure gets full root-cause analysis before moving on
- Solutions must address the CATEGORY of failure, not just the instance
- Adversarial/contra-adversarial oscillation tests proposals
- Both sides must be honest, no confabulation, no misrepresentation
- External input needed for blind spots (agent can't find its own)
- Persist findings. Test the analysis itself, not just solutions.

## Behavioral rule
**Substance > performance, accuracy > speed.** (In project memory at projects/8576d06b-ee4b-43b6-8b48-2834723c35eb/MEMORY.md)

## Skill files reviewed (not installed)
~/Downloads:
- aimpack, bbdbc-tool-batch, cbtdag, deepseek-api, kimi-force-graph

/mnt/c/Users/porta/Downloads/:
- context-window-washing, design-spec-authoring, single-authority-systems, subagent-orchestration, decision-briefing, environment-recon

## What to do next
1. Pull remote changes (git pull origin master)
2. Review the 35+ new commits
3. Decide whether to install skill files
4. Consider adding "substance > performance, accuracy > speed" to user-level ~/.claude/CLAUDE.md for cross-project effect
