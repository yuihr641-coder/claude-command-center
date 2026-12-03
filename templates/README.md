# Workflow templates

Optional files that set up a PRD-driven, one-task-per-session workflow for Claude Code.
Copy them into the root of your project, or click **Install** in the dashboard
(Tab 5 → Inspector, or Tab 4 → Templates). Install never overwrites a file that already exists.

| File | Purpose |
|------|---------|
| `.claude/agents/opus-architect.md` | Opus subagent for architecture and the hardest implementation steps |
| `.claude/agents/sonnet-coder.md` | Sonnet worker: reads only `CLAUDE.md` + one PRD, implements, verifies, reports in 10 lines |
| `.claude/agents/sonnet-auditor.md` | Read-only diff reviewer: at most 15 findings plus a VERDICT |
| `.claude/agents/haiku-scout.md` | Read-only Haiku scout: locate files and symbols, condense logs |
| `.claude/commands/draft-prd.md` | `/draft-prd <goal>`: write one `specs/prds/PRD_NNN_*.md` work order |
| `.claude/commands/dispatch-worker.md` | `/dispatch-worker <PRD> [mode]`: run one PRD through a worker, audit, merge |
| `.claude/commands/audit-diff.md` | `/audit-diff [target]`: read-only audit of a diff with a verdict |
| `specs/prds/PRD_TEMPLATE.md` | The PRD shape every worker expects |

Manual copy:

```sh
# macOS / Linux / Git Bash, from your project root
cp -rn /path/to/claude-command-center/templates/.claude /path/to/claude-command-center/templates/specs .
```

```powershell
# PowerShell, from your project root (skips files that already exist)
robocopy C:\path\to\claude-command-center\templates . /E /XC /XN /XO /XF README.md
```

Edit the agents' `tools:` lists and the PRD template's verification examples to match your stack.
Commit them so every worktree and every teammate gets the same workflow.
