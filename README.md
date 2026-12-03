# Claude Command Center

A zero-dependency local dashboard for [Claude Code](https://docs.claude.com/en/docs/claude-code/overview). It shows
when your prompt cache is about to expire, how close your session is to context rot, which tool calls are eating
your tokens, and gives you a one-click launcher for a PRD-driven, one-task-per-session workflow across git worktrees.

It is a single Python file and a single HTML page. Run it inside any project (Node/TypeScript, Python, Rust, Go or
anything else) and it detects the repo, its build system and its Claude Code session logs.

```
python server.py            # → http://127.0.0.1:8765/
```

---

## What you get

| Tab | What it shows |
|-----|---------------|
| **1 · Live HUD** | Cache TTL countdown ring (5-minute or 1-hour, detected from your transcripts) with warm / tail-warning / cold states. Context-window gauge (200k or 1M, detected) with sharp / heavy / rot zones and a one-click handoff brief. Cache hit ratio, a token ledger, and the top token-consuming tool calls of the session. Agent roster by model tier. PRD worker launcher. |
| **2 · Mastery Guide** | Eleven short explainers (what / why / exact rule) on prompt caching, the cache tail cliff, silent cache breakers, `/clear` vs `/compact`, subagents, skills, MCP cost, model routing and PRD orchestration. |
| **3 · Prompt Studio** | Vague-vs-precise prompt pairs and a builder that turns target / goal / constraints / proof into a structured prompt, with a pre-flight checklist. |
| **4 · Power Prompts & Templates** | Copy-ready prompts (parallel subagent audit, cross-model red-team review, session kickoff, focused `/compact`, a starter `.mcp.json`) and the bundled workflow templates. |
| **5 · Waterfall & Inspector** | Per-turn cache read / write / uncached bars with an explanation of every large cache rebuild. Workspace inspector: CLAUDE.md size, deny rules, templates, MCP servers, plugins, git, worktrees, build-folder sizes. Skill and MCP inventories. |

Every card and button carries a **What it is / Why it matters / When to use it** note.

### Blue and Red decks

Actions are detected from your project and are an **allowlist**: the server only runs commands it built itself.

| Stack (detected by) | Blue (read-only checks) | Red (changes things, 2-click confirm) |
|---------------------|-------------------------|----------------------------------------|
| Rust (`Cargo.toml`) | `cargo check`, `cargo clippy`, `cargo test` | `cargo clean` |
| Node/TS (`package.json`) | your `typecheck` / `lint` / `test` / `build` scripts, `tsc --noEmit` (pnpm, yarn, bun or npm detected from the lockfile) | |
| Python (`pyproject.toml`, `setup.py`, `setup.cfg`, `requirements.txt`) | `pytest -q`, `ruff check`, `mypy` (if installed) | |
| Go (`go.mod`) | `go build`, `go vet`, `go test` | |
| Any | handoff brief | install templates, deploy deny rules, prune worktrees, spawn PRD worktree, merge & cleanup |

Output streams into a console drawer with exit code, duration and a parsed summary (cargo, pytest, jest/vitest and
`go test` formats).

---

## Security & auditability

This tool reads your Claude Code transcripts, which can contain anything you have pasted into a session. It is built
so that you can verify what it does in one sitting.

- **Python 3 standard library only.** No `pip install`, no `node_modules`, no CDN, no bundler. The UI is one static
  HTML file with inline CSS and JS.
- **Zero external network calls.** The server never opens an outbound connection. The page's Content-Security-Policy
  (`default-src 'self'; connect-src 'self'`) stops the browser from loading or sending anything off-host. The only `urllib` call is `--selftest` talking to its own `127.0.0.1` server.
- **Binds only to `127.0.0.1`.** It is not reachable from your network. Requests with a foreign `Host` header
  (DNS-rebinding) or a foreign `Origin` are rejected with 403.
- **CSRF protection.** Every state-changing request is a `POST` that must carry a random per-run token (injected into
  the page at load time) and `Content-Type: application/json`. Requests without it get 403 / 415.
- **Explicit clicks for every workspace action.** Nothing runs on a timer. Destructive actions need a second click
  within 8 seconds after showing a preview, and only one action can run at a time.
- **Never touches API keys.** It does not read `.env` files or credentials. MCP configs (`~/.claude.json`,
  `.mcp.json`) are reduced to server **names** and transport type before they leave the parser; commands, args, env,
  headers and URLs are never returned.
- **Reads logs only for the matching project.** Claude Code stores transcripts in `~/.claude/projects/<encoded-path>/`.
  The server computes that folder name from your project path (and its git worktrees) and opens it by exact name. It
  never lists `~/.claude/projects/`, so other projects' sessions are not read.
- **Writes only where you'd expect.** Inside your project (only when you click), sibling git worktrees it creates for
  you, and `state/` next to `server.py` (last results per project).
- **Auditable in full inside `server.py`.** About 1,300 lines, commented, no dynamic imports, no `eval`, no shell
  strings: every subprocess is an argument list. `python server.py --selftest` starts a server on a free port and
  checks every endpoint and every rejection path above.

---

## Quickstart

Requirements: Python 3.9+ and git. Chrome, Edge or Chromium for the frameless app window (optional; otherwise your
default browser is used).

```sh
git clone https://github.com/yuihr641-coder/claude-command-center.git
cd /path/to/your/project
python /path/to/claude-command-center/server.py --open
```

Or use a launcher, which watches the folder you start it from and opens a frameless app window:

```sh
# macOS / Linux / Git Bash
/path/to/claude-command-center/start.sh            # or: start.sh /path/to/project --port 9000
```

```bat
:: Windows CMD
C:\path\to\claude-command-center\start.bat         :: or: start.bat C:\path\to\project
```

```powershell
# Windows PowerShell
C:\path\to\claude-command-center\start.ps1 -Project C:\path\to\project -Port 8765
```

### Command-line options

| Option | Default | Meaning |
|--------|---------|---------|
| `--project PATH` | current directory | Folder to watch. The enclosing git repo root is used if there is one. |
| `--port N` | `8765` | Port on `127.0.0.1`. |
| `--app` | off | Open a frameless Chrome/Edge/Chromium window. |
| `--open` | off | Open your default browser. |
| `--selftest` | | Start on a free port, run every endpoint and security check, exit 0 or 1. |

Environment: `CCC_CONTEXT_WINDOW=1000000` forces the context-window size if auto-detection guesses wrong.

### Install the workflow templates (optional)

`templates/` holds four subagents (`opus-architect`, `sonnet-coder`, `sonnet-auditor`, `haiku-scout`), three slash
commands (`/draft-prd`, `/dispatch-worker`, `/audit-diff`) and `specs/prds/PRD_TEMPLATE.md`. Click **Install** in the
dashboard (never overwrites existing files), or copy them yourself from your project root:

```sh
cp -rn /path/to/claude-command-center/templates/.claude /path/to/claude-command-center/templates/specs .
```

```powershell
robocopy C:\path\to\claude-command-center\templates . /E /XC /XN /XO /XF README.md
```

Then commit them, so every worktree and teammate gets the same agents. See [`templates/README.md`](templates/README.md).

---

## The PRD workflow in one minute

1. In Claude Code, `/draft-prd add rate limiting to the public API` writes `specs/prds/PRD_004_RATE_LIMIT.md`: a single
   objective, the exact files allowed, a spec, one verification command and done criteria. Review it, set
   `Status: READY`, commit it.
2. In the dashboard's PRD panel, click **Spawn Dedicated Worktree** (creates `../<repo>-wt-prd-004` on `wt/prd-004`),
   then **Run as Sonnet Worker** (copies a one-line `claude --model sonnet` command for CMD, PowerShell or bash) and
   paste it into a new terminal. **Run as Gemini CLI Worker** does the same for `gemini -p`.
3. The worker reads only `CLAUDE.md` and that PRD, implements, runs the verification command, commits and exits.
4. `/audit-diff specs/prds/PRD_004_RATE_LIMIT.md` gets a read-only verdict; then **Merge & Cleanup** merges
   `wt/prd-004` with `--no-ff`, removes the worktree and deletes the branch (aborting cleanly on conflict).

Each worker stays in a small, fresh context, so it never reaches the context-rot zone and rereads far fewer tokens
than a long chat.

---

## How the numbers are computed

- **Source:** Claude Code JSONL transcripts in `~/.claude/projects/<project>/` (including `subagents/`), parsed
  incrementally. Assistant turns are de-duplicated by message id.
- **Cache TTL:** from the latest turn that wrote cache: `ephemeral_1h_input_tokens` > 0 means 1 hour, otherwise 5
  minutes. The ring warns at 70% of the TTL.
- **Context:** input + cache read + cache write of the latest turn, against 1M if the model id has `[1m]`, a turn
  ever exceeded 200k or your settings select a 1M model, otherwise 200k. Zones: under 50% sharp, under 70% heavy,
  above that rot risk.
- **Savings:** `cache_read × 0.9 − write_5m × 0.25 − write_1h × 1.0`, in full-price input-token equivalents.
- **Top tools:** the size of each tool result (≈ characters / 4), grouped by tool and target.

These are estimates from local logs, not billing data.

## API

| Method | Path | Notes |
|--------|------|-------|
| GET | `/` | Dashboard (token injected) |
| GET | `/api/telemetry` | Session, cache, context, waterfall, top tools |
| GET | `/api/audit` | Skills, agents, MCP names, settings, git, PRDs, disk, last results |
| GET | `/api/meta` | Project, stacks, OS, available actions |
| GET | `/api/templates` | Bundled template files |
| GET | `/api/health` | Liveness |
| POST | `/api/action` | `{"action", "confirm", "arg"}`; needs `X-CCC-Token` and `application/json` |

## Limitations

- Transcript format is Claude Code's internal format and may change between versions.
- Token counts for tool results are approximations.
- One project per server instance; run a second instance with `--port` for another project.

## License

[MIT](LICENSE)
