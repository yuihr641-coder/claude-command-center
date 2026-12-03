---
description: Run exactly one PRD through an isolated worker (sonnet-coder subagent, or a 1-line claude/gemini command for a separate worktree window), then audit the diff with sonnet-auditor before committing.
argument-hint: <specs/prds/PRD_NNN_*.md> [subagent|sonnet-window|gemini-window]
---
PRD and mode: $ARGUMENTS   (default mode: subagent)

You are the ORCHESTRATOR. Do not implement, read the source the PRD targets, or read build logs yourself.

1. Check that the PRD exists and says `Status: READY`. If it says DRAFT, stop and list its open questions.
2. Dispatch:
   - **subagent:** launch ONE `sonnet-coder` with exactly: "Read CLAUDE.md and <PRD path>. Execute completely and verify. Follow the PRD's report format." Add no other context; the PRD is the whole brief.
   - **sonnet-window / gemini-window:** run nothing. Print, for a new terminal:
     `git worktree add -b wt/prd-NNN ../<repo>-wt-prd-NNN` (skip it if the folder exists), then one of
     `cd ../<repo>-wt-prd-NNN && claude --model sonnet "Read CLAUDE.md and <PRD path>. Execute completely and verify."`
     `cd ../<repo>-wt-prd-NNN && gemini -p "Read CLAUDE.md and <PRD path>. Execute completely and verify."`
     Then stop until I say the worker has finished.
3. Audit: run `/audit-diff <PRD path>` (or launch `sonnet-auditor` on the worker's diff with the PRD named). Act on its verdict, not on your own reading of the diff.
4. FIX FIRST: send the findings to a new `sonnet-coder` with the same PRD plus the findings table. At most 2 rounds, then escalate to me.
5. MERGE: run the PRD's verification command yourself, piped through `tail -n 15`. If it passes, commit (subagent mode) or merge `wt/prd-NNN` (window mode), and set the PRD to `Status: DONE`. Never push unless I ask.

Reply in at most 10 lines: PRD, mode, worker result, auditor verdict, verification result, commit or merge hash.
