#!/usr/bin/env python3
"""Claude Code Command Center: a local, zero-dependency dashboard for Claude Code sessions.

Python 3.9+ standard library only. No network calls. Binds to 127.0.0.1 only.

  python server.py                     watch the git repo (or folder) you run it from
  python server.py --project PATH      watch another folder
  python server.py --app               also open a frameless Chrome/Edge app window
  python server.py --open              also open the default browser
  python server.py --port 8765         choose the port (default 8765)
  python server.py --selftest          start on a free port, check every endpoint, exit 0/1

What it reads (read-only):
  <project>/                           git state, CLAUDE.md, .claude/, specs/prds/, build-dir sizes
  ~/.claude/projects/<this project>/   Claude Code session transcripts (*.jsonl) of THIS project only,
                                       located by exact name; no other project folder is listed or opened
  ~/.claude.json, <project>/.mcp.json  MCP server NAMES only (top level + this project's entry);
                                       commands, args, env, headers and URLs are never returned
  ~/.claude/settings.json              enabled plugin names, model name
  ~/.claude/skills, ~/.claude/commands, ~/.claude/agents   names + descriptions

What it writes: only when you click a button in the UI (POST /api/action with the per-run token),
and only inside <project> (plus sibling git worktrees it creates), and ./state/ next to this file.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEMPLATES = HERE / "templates"
STATE = HERE / "state"
HOME = Path.home()
CLAUDE_HOME = HOME / ".claude"
PROJECTS_DIR = CLAUDE_HOME / "projects"

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
PORT = DEFAULT_PORT
TOKEN = secrets.token_urlsafe(24)       # injected into the page; required on every POST
BOOT = secrets.token_hex(4)             # changes per start; the page reloads itself when it changes

ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
MAX_OUT = 300_000

ROOT: Path = Path.cwd()                 # set by set_project()
IS_GIT = False
BASE_BRANCH = "main"


def now_iso() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


# ================================================================ project
def _git_raw(args: list[str], cwd: Path, timeout: int = 20) -> tuple[int, str]:
    exe = shutil.which("git")
    if not exe:
        return 127, "git not found on PATH"
    try:
        r = subprocess.run([exe, *args], cwd=str(cwd), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, creationflags=NO_WINDOW)
        # rstrip only: porcelain status lines start with a meaningful space (" M file")
        return r.returncode, (r.stdout + (r.stderr if r.returncode else "")).rstrip().lstrip("\r\n")
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def git(*args: str, cwd: Path | None = None, timeout: int = 20) -> tuple[int, str]:
    return _git_raw(list(args), cwd or ROOT, timeout)


def set_project(arg: str | None):
    global ROOT, IS_GIT, BASE_BRANCH
    start = Path(arg or os.getcwd()).expanduser().resolve()
    rc, top = _git_raw(["rev-parse", "--show-toplevel"], start)
    ROOT = Path(top).resolve() if rc == 0 and top else start
    IS_GIT = rc == 0
    if IS_GIT:
        rc, br = _git_raw(["branch", "--show-current"], ROOT)
        BASE_BRANCH = br if rc == 0 and br else "main"


def encode_project(path: Path) -> str:
    """Claude Code names a project's log folder by replacing every non-alphanumeric char with '-'."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(path))


def project_log_dirs() -> list[Path]:
    """Exact-name lookups only: this project and its own git worktrees. Nothing is listed."""
    paths = [ROOT]
    if IS_GIT:
        for w in worktrees():
            p = Path(w.get("path", ""))
            if p and p not in paths:
                paths.append(p)
    out = []
    for p in paths:
        d = PROJECTS_DIR / encode_project(p)
        if d.is_dir() and d not in out:
            out.append(d)
    return out


STACK_MARKERS = {
    "rust": ["Cargo.toml"],
    "node": ["package.json"],
    "python": ["pyproject.toml", "setup.py", "setup.cfg", "requirements.txt"],
    "go": ["go.mod"],
}


def detect_stacks() -> list[str]:
    return [s for s, files in STACK_MARKERS.items() if any((ROOT / f).is_file() for f in files)]


def node_scripts() -> dict:
    try:
        return dict(json.loads((ROOT / "package.json").read_text(encoding="utf-8")).get("scripts") or {})
    except (OSError, ValueError, AttributeError):
        return {}


def node_pm() -> str:
    for lock, pm in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lockb", "bun"), ("bun.lock", "bun")):
        if (ROOT / lock).is_file():
            return pm
    return "npm"


# ======================================================= transcript parsing
def _label(inp) -> str:
    if not isinstance(inp, dict):
        return ""
    for k in ("file_path", "path", "notebook_path", "command", "pattern", "url", "query", "description", "prompt"):
        v = inp.get(k)
        if isinstance(v, str) and v:
            v = " ".join(v.split())
            return v if len(v) <= 140 else v[:137] + "..."
    return ""


def _chars(content) -> int:
    if isinstance(content, str):
        return len(content)
    if isinstance(content, list):
        n = 0
        for c in content:
            if isinstance(c, dict):
                if c.get("type") == "text":
                    n += len(c.get("text") or "")
                elif c.get("type") == "image":
                    n += 6000
        return n
    return 0


def _epoch(ts) -> float | None:
    if not isinstance(ts, str):
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


class Transcript:
    """Incrementally parsed .jsonl transcript (append-only; only new bytes are read)."""

    def __init__(self, path: Path):
        self.path = path
        self.reset()

    def reset(self):
        self.offset = 0
        self.partial = b""
        self.turns: dict[str, dict] = {}
        self.order: list[str] = []
        self.tool_uses: dict[str, tuple[str, str]] = {}
        self.tool_chars: dict[str, int] = {}
        self.last_prompt = ""
        self.prompts = 0

    def update(self):
        try:
            size = self.path.stat().st_size
        except OSError:
            return
        if size < self.offset:
            self.reset()
        if size == self.offset:
            return
        with open(self.path, "rb") as fh:
            fh.seek(self.offset)
            data = fh.read()
        self.offset += len(data)
        lines = (self.partial + data).split(b"\n")
        self.partial = lines.pop()
        for raw in lines:
            if raw.strip():
                self._line(raw)

    def _line(self, raw: bytes):
        try:
            obj = json.loads(raw)
        except ValueError:
            return
        if not isinstance(obj, dict) or not isinstance(obj.get("message"), dict):
            return
        msg, kind = obj["message"], obj.get("type")
        content = msg.get("content")
        if kind == "assistant":
            if isinstance(content, list):
                for c in content:
                    if isinstance(c, dict) and c.get("type") == "tool_use" and c.get("id"):
                        self.tool_uses[c["id"]] = (str(c.get("name", "?")), _label(c.get("input")))
            usage, model = msg.get("usage"), str(msg.get("model") or "")
            if not isinstance(usage, dict) or model == "<synthetic>":
                return
            mid = msg.get("id") or obj.get("requestId") or obj.get("uuid")
            if not mid:
                return
            cc = usage.get("cache_creation") if isinstance(usage.get("cache_creation"), dict) else {}
            turn = {
                "ts": _epoch(obj.get("timestamp")), "model": model, "side": bool(obj.get("isSidechain")),
                "input": int(usage.get("input_tokens") or 0),
                "read": int(usage.get("cache_read_input_tokens") or 0),
                "write": int(usage.get("cache_creation_input_tokens") or 0),
                "out": int(usage.get("output_tokens") or 0),
                "w5m": int(cc.get("ephemeral_5m_input_tokens") or 0),
                "w1h": int(cc.get("ephemeral_1h_input_tokens") or 0),
            }
            if mid not in self.turns:
                self.order.append(mid)
            self.turns[mid] = turn
        elif kind == "user":
            if isinstance(content, str):
                if not obj.get("isMeta") and not content.lstrip().startswith("<"):
                    self.last_prompt, self.prompts = content, self.prompts + 1
            elif isinstance(content, list):
                for c in content:
                    if not isinstance(c, dict):
                        continue
                    if c.get("type") == "tool_result" and c.get("tool_use_id"):
                        self.tool_chars[c["tool_use_id"]] = _chars(c.get("content"))
                    elif c.get("type") == "text" and not obj.get("isMeta"):
                        t = c.get("text") or ""
                        if t and not t.lstrip().startswith("<"):
                            self.last_prompt, self.prompts = t, self.prompts + 1

    def turn_list(self) -> list[dict]:
        return [self.turns[m] for m in self.order]


TRANSCRIPTS: dict[str, Transcript] = {}
TLOCK = threading.Lock()


def _sum(turns) -> dict:
    t = {"input": 0, "read": 0, "write": 0, "out": 0, "w5m": 0, "w1h": 0, "turns": 0}
    for x in turns:
        for k in ("input", "read", "write", "out", "w5m", "w1h"):
            t[k] += x[k]
        t["turns"] += 1
    denom = t["input"] + t["read"] + t["write"]
    t["hit_ratio"] = round(100.0 * t["read"] / denom, 2) if denom else 0.0
    # full-price input-token equivalents saved: reads bill 0.1x, writes 1.25x (5 min) / 2x (1 h)
    t["net_saved"] = int(t["read"] * 0.9 - t["w5m"] * 0.25 - t["w1h"] * 1.0)
    return t


def detect_window(model: str, max_ctx: int) -> tuple[int, str]:
    env = os.environ.get("CCC_CONTEXT_WINDOW", "").strip()
    if env.isdigit():
        return int(env), "CCC_CONTEXT_WINDOW environment override"
    if "[1m]" in model.lower():
        return 1_000_000, f"model id '{model}' is a 1M-context variant"
    if max_ctx > 200_000:
        return 1_000_000, f"this session already carried {max_ctx:,} tokens (> 200k), so an extended window is active"
    try:
        s = json.loads((CLAUDE_HOME / "settings.json").read_text(encoding="utf-8"))
        if "[1m]" in str(s.get("model", "")).lower():
            return 1_000_000, "~/.claude/settings.json selects a [1m] model"
    except (OSError, ValueError):
        pass
    return 200_000, "standard 200k window (no turn has exceeded 200k yet)"


def detect_ttl(turns: list[dict]) -> tuple[int, str]:
    for t in reversed(turns):
        if t["w1h"] or t["w5m"]:
            if t["w1h"] >= t["w5m"]:
                return 3600, "latest cache write in this session went to the 1-hour cache"
            return 300, "latest cache write in this session went to the 5-minute cache"
    return 300, "no cache-write detail in the logs yet; assuming the 5-minute default"


def telemetry() -> dict:
    with TLOCK:
        dirs = project_log_dirs()
        files: list[Path] = []
        for d in dirs:
            files.extend(sorted(d.rglob("*.jsonl")))
        live = {str(f) for f in files}
        for k in list(TRANSCRIPTS):
            if k not in live:
                del TRANSCRIPTS[k]
        for f in files:
            tr = TRANSCRIPTS.get(str(f)) or TRANSCRIPTS.setdefault(str(f), Transcript(f))
            tr.update()
        top_level = [f for f in files if f.parent in dirs]
        res: dict = {"ok": True, "generated_at": now_iso(), "now_epoch": time.time(), "boot": BOOT,
                     "log_dirs": len(dirs), "session": None,
                     "log_hint": "" if dirs else f"No Claude Code logs for this folder yet (looked for ~/.claude/projects/{encode_project(ROOT)}/). Start `claude` inside the project."}
        all_turns = [t for tr in TRANSCRIPTS.values() for t in tr.turn_list()]
        res["alltime"] = dict(_sum(all_turns), sessions=len(top_level), files=len(files))
        if not top_level:
            return res
        cur = max(top_level, key=lambda p: p.stat().st_mtime)
        main = TRANSCRIPTS[str(cur)]
        sub_dir = cur.parent / cur.stem / "subagents"
        subs = [TRANSCRIPTS[str(f)] for f in files if f.parent == sub_dir and str(f) in TRANSCRIPTS]
        main_turns = [t for t in main.turn_list() if not t["side"]]
        sess_turns = main.turn_list() + [t for s in subs for t in s.turn_list()]
        stamped = [t for t in main_turns if t["ts"]]
        last = stamped[-1] if stamped else (main_turns[-1] if main_turns else None)
        ctx = (last["input"] + last["read"] + last["write"]) if last else 0
        max_ctx = max((t["input"] + t["read"] + t["write"] for t in main_turns), default=0)
        model = last["model"] if last else ""
        window, wsrc = detect_window(model, max_ctx)
        pct = round(100.0 * ctx / window, 2) if window else 0.0
        ttl, tsrc = detect_ttl(main_turns)
        agg: dict[tuple[str, str], list[int]] = {}
        for tid, n in main.tool_chars.items():
            a = agg.setdefault(main.tool_uses.get(tid, ("?", "")), [0, 0])
            a[0] += n
            a[1] += 1
        top = sorted(agg.items(), key=lambda kv: kv[1][0], reverse=True)[:12]
        res["session"] = {"id": cur.stem, "model": model, "prompts": main.prompts, "subagent_files": len(subs),
                          "first_epoch": stamped[0]["ts"] if stamped else None,
                          "last_epoch": last["ts"] if last else None,
                          "totals": _sum(sess_turns), "last_prompt": (main.last_prompt or "")[:600]}
        res["cache"] = {"ttl": ttl, "ttl_source": tsrc, "last_turn_epoch": last["ts"] if last else None}
        res["context"] = {"tokens": ctx, "window": window, "pct": pct, "window_source": wsrc, "max_seen": max_ctx,
                          "zone": "sharp" if pct < 50 else ("heavy" if pct < 70 else "rot")}
        res["top_tools"] = [{"tool": k[0], "target": k[1], "chars": v[0], "tokens": v[0] // 4, "calls": v[1]} for k, v in top]
        res["waterfall"] = [{"n": i + 1, "ts": t["ts"], "r": t["read"], "w": t["write"], "i": t["input"], "o": t["out"]}
                            for i, t in enumerate(main_turns)][-150:]
        return res


# ================================================================== audit
def _frontmatter(path: Path) -> dict:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace")[:8000].splitlines()
    except OSError:
        return {}
    out: dict[str, str] = {}
    if lines and lines[0].strip() == "---":
        for i, ln in enumerate(lines[1:80], start=1):
            if ln.strip() == "---":
                break
            m = re.match(r"^([A-Za-z_-]+):\s*(.*)$", ln)
            if m:
                val = m.group(2).strip()
                if val in ("", ">", "|", ">-", "|-"):
                    parts = []
                    for nxt in lines[i + 1:i + 12]:
                        if nxt.startswith((" ", "\t")):
                            parts.append(nxt.strip())
                        else:
                            break
                    val = " ".join(parts)
                out[m.group(1)] = val.strip().strip("\"'")
    return out


def _desc(path: Path) -> str:
    d = _frontmatter(path).get("description", "")
    if not d:
        try:
            d = next((ln.strip().lstrip("#").strip() for ln in path.read_text(encoding="utf-8", errors="replace").splitlines()
                      if ln.strip() and ln.strip() != "---"), "")
        except OSError:
            d = ""
    return d if len(d) <= 260 else d[:257] + "..."


def scan_skills() -> list[dict]:
    out = []
    for scope, base, shown in (("project command", ROOT / ".claude" / "commands", ".claude/commands/"),
                               ("global command", CLAUDE_HOME / "commands", "~/.claude/commands/")):
        if base.is_dir():
            for f in sorted(base.rglob("*.md")):
                rel = f.relative_to(base)
                out.append({"scope": scope, "name": "/" + rel.with_suffix("").as_posix().replace("/", ":"),
                            "desc": _desc(f), "where": shown + rel.as_posix()})
    for scope, base, shown in (("project skill", ROOT / ".claude" / "skills", ".claude/skills/"),
                               ("global skill", CLAUDE_HOME / "skills", "~/.claude/skills/")):
        if base.is_dir():
            for d in sorted(p for p in base.iterdir() if p.is_dir()):
                if (d / "SKILL.md").is_file():
                    out.append({"scope": scope, "name": "/" + d.name, "desc": _desc(d / "SKILL.md"),
                                "where": shown + d.name + "/SKILL.md"})
    return out


TIER = {"opus": "Brain", "sonnet": "Builder / Auditor", "haiku": "Scout"}


def scan_agents() -> list[dict]:
    out = []
    for scope, d in (("project", ROOT / ".claude" / "agents"), ("global", CLAUDE_HOME / "agents")):
        if d.is_dir():
            for f in sorted(d.glob("*.md")):
                fm = _frontmatter(f)
                model = (fm.get("model") or "inherit").lower()
                out.append({"scope": scope, "file": f.name, "name": fm.get("name", f.stem), "model": model,
                            "tier": TIER.get(model, "Inherits main model"), "tools": fm.get("tools", "(all tools)"),
                            "desc": fm.get("description", "")[:300]})
    return out


def _same_path(a: str, b: Path) -> bool:
    try:
        return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(str(b)))
    except (TypeError, ValueError):
        return False


def _server_entry(name: str, cfg, scope: str) -> dict:
    """Name and transport only. Never args, env, headers or URLs: those can carry secrets."""
    kind = "stdio"
    if isinstance(cfg, dict):
        kind = str(cfg.get("type") or ("http" if cfg.get("url") else "stdio"))
    return {"name": str(name)[:80], "scope": scope, "transport": kind[:20]}


def scan_mcp() -> dict:
    servers, notes = [], []
    pj = ROOT / ".mcp.json"
    if pj.is_file():
        try:
            for n, c in (json.loads(pj.read_text(encoding="utf-8")).get("mcpServers") or {}).items():
                servers.append(_server_entry(n, c, "project .mcp.json"))
        except (OSError, ValueError, AttributeError) as e:
            notes.append(f".mcp.json could not be parsed: {type(e).__name__}")
    cj = HOME / ".claude.json"
    if cj.is_file():
        try:
            data = json.loads(cj.read_text(encoding="utf-8"))
            for n, c in (data.get("mcpServers") or {}).items():
                servers.append(_server_entry(n, c, "global ~/.claude.json"))
            for key, proj in (data.get("projects") or {}).items():
                if isinstance(proj, dict) and _same_path(str(key), ROOT):      # this project's entry only
                    for n, c in (proj.get("mcpServers") or {}).items():
                        servers.append(_server_entry(n, c, "project entry in ~/.claude.json"))
        except (OSError, ValueError, AttributeError) as e:
            notes.append(f"~/.claude.json could not be parsed: {type(e).__name__}")
    plugins: list[str] = []
    for sp in (CLAUDE_HOME / "settings.json", ROOT / ".claude" / "settings.json"):
        try:
            for n, on in (json.loads(sp.read_text(encoding="utf-8")).get("enabledPlugins") or {}).items():
                if on and n not in plugins:
                    plugins.append(str(n)[:120])
        except (OSError, ValueError, AttributeError):
            pass
    notes.append("Connectors attached to your claude.ai account are not listed in these files.")
    return {"servers": servers, "plugins": plugins, "notes": notes}


COMMON_DENY = ["Read(./.env)", "Read(./.env.local)", "Read(./.env.*.local)"]
STACK_DENY = {
    "rust": ["Read(./target/**)", "Read(./Cargo.lock)"],
    "node": ["Read(./node_modules/**)", "Read(./dist/**)", "Read(./build/**)", "Read(./.next/**)", "Read(./coverage/**)",
             "Read(./package-lock.json)", "Read(./pnpm-lock.yaml)", "Read(./yarn.lock)"],
    "python": ["Read(./.venv/**)", "Read(./venv/**)", "Read(./**/__pycache__/**)", "Read(./.pytest_cache/**)",
               "Read(./.mypy_cache/**)", "Read(./dist/**)", "Read(./build/**)", "Read(./poetry.lock)"],
    "go": ["Read(./go.sum)"],
}
BUILD_DIRS = {"rust": ["target"], "node": ["node_modules", "dist", "build", ".next"],
              "python": [".venv", "venv", "dist", "build"], "go": []}


def deny_rules() -> list[str]:
    rules = list(COMMON_DENY)
    for s in detect_stacks():
        for r in STACK_DENY[s]:
            if r not in rules:
                rules.append(r)
    return rules


def settings_status() -> dict:
    p = ROOT / ".claude" / "settings.json"
    want = deny_rules()
    if not p.is_file():
        return {"exists": False, "deny": [], "missing": want, "error": None}
    try:
        s = json.loads(p.read_text(encoding="utf-8"))
        deny = list(((s.get("permissions") or {}).get("deny")) or [])
    except (OSError, ValueError, AttributeError) as e:
        return {"exists": True, "deny": [], "missing": want, "error": type(e).__name__}
    return {"exists": True, "deny": deny, "missing": [r for r in want if r not in deny], "error": None}


def claude_md() -> dict:
    for rel in ("CLAUDE.md", ".claude/CLAUDE.md"):
        p = ROOT / rel
        if p.is_file():
            n = p.stat().st_size
            return {"exists": True, "path": rel, "bytes": n, "approx_tokens": n // 4}
    return {"exists": False, "path": "CLAUDE.md", "bytes": 0, "approx_tokens": 0}


def worktrees() -> list[dict]:
    if not IS_GIT:
        return []
    rc, out = git("worktree", "list", "--porcelain")
    if rc:
        return []
    items, cur = [], {}
    for ln in out.splitlines() + [""]:
        if not ln.strip():
            if cur:
                items.append(cur)
            cur = {}
            continue
        k, _, v = ln.partition(" ")
        if k == "worktree":
            cur["path"] = v
        elif k == "HEAD":
            cur["head"] = v[:7]
        elif k == "branch":
            cur["branch"] = v.replace("refs/heads/", "")
        elif k in ("bare", "detached", "locked", "prunable"):
            cur[k] = True
    for i, w in enumerate(items):
        w["main"] = i == 0
    return items


def git_status() -> dict:
    if not IS_GIT:
        return {"is_git": False, "branch": "", "head": "", "subject": "", "date": "", "dirty_count": 0, "dirty": [], "worktrees": []}
    _, branch = git("branch", "--show-current")
    _, head = git("log", "-1", "--format=%h|%s|%cs")
    h = head.split("|", 2) + ["", "", ""]
    _, dirty = git("status", "--porcelain")
    dl = [ln for ln in dirty.splitlines() if ln.strip()]
    return {"is_git": True, "branch": branch, "head": h[0], "subject": h[1], "date": h[2],
            "dirty_count": len(dl), "dirty": dl[:60], "worktrees": worktrees()}


DISK: dict = {"dirs": {}, "at": 0.0, "busy": False}
DLOCK = threading.Lock()


def _dir_size(p: Path) -> int:
    total, stack = 0, [str(p)]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return total


def refresh_disk(force: bool = False):
    with DLOCK:
        if DISK["busy"] or (not force and time.time() - DISK["at"] < 300 and DISK["at"]):
            return
        DISK["busy"] = True

    def work():
        try:
            sizes = {}
            for s in detect_stacks():
                for d in BUILD_DIRS[s]:
                    if (ROOT / d).is_dir() and d not in sizes:
                        sizes[d] = _dir_size(ROOT / d)
            with DLOCK:
                DISK.update(dirs=sizes, at=time.time())
        finally:
            with DLOCK:
                DISK["busy"] = False

    threading.Thread(target=work, daemon=True).start()


# ----------------------------------------------------------------- PRDs
PRD_RE = re.compile(r"^PRD_(\d{3})[A-Za-z0-9_-]*\.md$")


def prd_dir() -> Path:
    return ROOT / "specs" / "prds"


def prd_files() -> dict[str, Path]:
    d = prd_dir()
    if not d.is_dir():
        return {}
    return {f.name: f for f in sorted(d.iterdir()) if f.is_file() and PRD_RE.match(f.name)}


def prd_key(fname: str) -> str:
    m = PRD_RE.match(fname)
    return f"prd-{m.group(1)}" if m else ""


def worker_def(key: str) -> dict | None:
    for fname in prd_files():
        if prd_key(fname) == key:
            return {"dir": f"{ROOT.name}-wt-{key}", "branch": f"wt/{key}", "prd": fname}
    return None


def worker_names() -> set[str]:
    return {prd_key(f) for f in prd_files()}


def worker_status(key: str) -> dict:
    w = worker_def(key)
    if w is None or not IS_GIT:
        return {"name": key, "dir": "", "path": "", "branch": "", "exists": False, "has_branch": False,
                "dirty": 0, "ahead": 0, "behind": 0}
    p = ROOT.parent / w["dir"]
    rc, _ = git("rev-parse", "--verify", "--quiet", f"refs/heads/{w['branch']}")
    st = {"name": key, "dir": w["dir"], "path": str(p), "branch": w["branch"], "exists": p.is_dir(),
          "has_branch": rc == 0, "dirty": 0, "ahead": 0, "behind": 0}
    if st["has_branch"]:
        rc, out = git("rev-list", "--left-right", "--count", f"{BASE_BRANCH}...{w['branch']}")
        if rc == 0 and len(out.split()) == 2:
            st["behind"], st["ahead"] = (int(x) for x in out.split())
    if st["exists"]:
        rc, out = git("status", "--porcelain", cwd=p)
        st["dirty"] = len([ln for ln in out.splitlines() if ln.strip()]) if rc == 0 else -1
    return st


def _section(text: str, num: int) -> str:
    m = re.search(rf"^## {num}\..*?$(.*?)(?=^## |\Z)", text, re.M | re.S)
    return m.group(1).strip() if m else ""


def prd_commands(fname: str, where: Path) -> dict:
    prompt = f"Read CLAUDE.md and specs/prds/{fname}. Execute completely and verify."
    return {
        "sonnet_cmd": f'cd /d "{where}" && claude --model sonnet "{prompt}"',
        "sonnet_ps": f'Set-Location "{where}"; claude --model sonnet "{prompt}"',
        "sonnet_sh": f'cd "{where}" && claude --model sonnet "{prompt}"',
        "gemini_cmd": f'cd /d "{where}" && gemini -p "{prompt}"',
        "gemini_ps": f'Set-Location "{where}"; gemini -p "{prompt}"',
        "gemini_sh": f'cd "{where}" && gemini -p "{prompt}"',
        "dispatch": f"/dispatch-worker specs/prds/{fname}",
    }


def scan_prds() -> list[dict]:
    tracked_set, dirty_set = set(), set()
    if IS_GIT:
        rc, tracked = git("ls-files", "specs/prds")
        tracked_set = set(tracked.splitlines()) if rc == 0 else set()
        rc, dirty = git("status", "--porcelain", "--", "specs/prds")
        dirty_set = {ln[3:].strip() for ln in dirty.splitlines() if ln.strip()} if rc == 0 else set()
    out = []
    for fname, path in prd_files().items():
        text = path.read_text(encoding="utf-8", errors="replace")
        m_status = re.search(r"Status:\s*([A-Z][A-Z ]*[A-Z])", text)
        m_scope = re.search(r"(?:Crate|Package|Module|Scope):\s*`([^`]+)`", text)
        vm = re.search(r"```[a-z]*\n(.+?)\n```", _section(text, 4), re.S)
        rel = f"specs/prds/{fname}"
        key = prd_key(fname)
        ws = worker_status(key)
        out.append({"file": fname, "key": key,
                    "title": next((ln[2:].strip() for ln in text.splitlines() if ln.startswith("# ")), fname),
                    "status": m_status.group(1) if m_status else "?", "scope": m_scope.group(1) if m_scope else "",
                    "objective": " ".join(_section(text, 1).split())[:400], "verify": vm.group(1).strip() if vm else "",
                    "lines": text.count("\n") + 1, "approx_tokens": len(text) // 4,
                    "committed": rel in tracked_set and rel not in dirty_set, "worker": ws,
                    **prd_commands(fname, Path(ws["path"]) if ws["exists"] else ROOT)})
    return out


def template_files() -> dict[str, str]:
    out = {}
    if TEMPLATES.is_dir():
        for f in sorted(TEMPLATES.rglob("*")):
            if f.is_file() and f.name != "README.md":
                out[f.relative_to(TEMPLATES).as_posix()] = f.read_text(encoding="utf-8", errors="replace")
    return out


def audit() -> dict:
    refresh_disk()
    with DLOCK:
        disk = {"dirs": dict(DISK["dirs"]), "busy": DISK["busy"], "measured": bool(DISK["at"])}
    tmpl = template_files()
    return {
        "ok": True, "generated_at": now_iso(),
        "skills": scan_skills(), "agents": scan_agents(), "mcp": scan_mcp(),
        "templates_missing": [k for k in tmpl if not (ROOT / k).is_file()],
        "claude_md": claude_md(), "settings": settings_status(), "git": git_status(),
        "prds": scan_prds(), "disk": disk, "last_results": load_results(),
    }


# ================================================================ results
RLOCK = threading.Lock()


def results_file() -> Path:
    return STATE / f"{hashlib.sha256(str(ROOT).encode()).hexdigest()[:16]}.json"


def load_results() -> dict:
    try:
        return json.loads(results_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_result(action: str, rec: dict):
    with RLOCK:
        data = load_results()
        data[action] = rec
        STATE.mkdir(parents=True, exist_ok=True)
        results_file().write_text(json.dumps(data, indent=2), encoding="utf-8")


def summarize(code: int, out: str) -> str:
    m = re.findall(r"test result: \w+\. (\d+) passed; (\d+) failed", out)                    # cargo
    if m:
        return f"{sum(int(a) for a, _ in m)} passed, {sum(int(b) for _, b in m)} failed"
    m = re.search(r"=+ (?:(\d+) failed, )?(\d+) passed", out)                                   # pytest
    if m:
        return f"{m.group(2)} passed, {m.group(1) or 0} failed"
    m = re.search(r"Tests:\s+(?:(\d+) failed, )?(\d+) passed", out)                             # jest
    if m:
        return f"{m.group(2)} passed, {m.group(1) or 0} failed"
    if re.search(r"^(ok|FAIL)\s+\S+", out, re.M):                                              # go test
        return f"{len(re.findall(r'^ok ', out, re.M))} package(s) ok, {len(re.findall(r'^FAIL', out, re.M))} failed"
    return "ok" if code == 0 else f"exit {code}"


# ================================================================ actions
def run_cmd(argv: list[str], timeout: int = 3600) -> tuple[int, str, str]:
    exe = shutil.which(argv[0])
    if not exe:
        return 127, "", f"'{argv[0]}' was not found on PATH."
    env = dict(os.environ, CARGO_TERM_COLOR="never", NO_COLOR="1", FORCE_COLOR="0", TERM="dumb", CI="1")
    try:
        r = subprocess.run([exe, *argv[1:]], cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, env=env, creationflags=NO_WINDOW)
        return r.returncode, ANSI.sub("", r.stdout), ANSI.sub("", r.stderr)
    except subprocess.TimeoutExpired:
        return 124, "", f"Timed out after {timeout}s."
    except OSError as e:
        return 1, "", str(e)


def stack_actions() -> dict[str, dict]:
    """Allowlisted build/verify commands, derived from the files present in the project."""
    acts: dict[str, dict] = {}
    st = detect_stacks()

    def add(i, title, cmd, what, why, when, deck="blue", confirm=False):
        acts[i] = {"title": title, "cmd": cmd, "what": what, "why": why, "when": when, "deck": deck, "confirm": confirm}

    if "rust" in st:
        add("rust_check", "Cargo Check", ["cargo", "check", "--workspace"], "Type- and borrow-checks every crate without producing binaries.",
            "The compiler's verdict in seconds, for zero Claude tokens.", "After any Rust edit, before asking for the next change.")
        add("rust_clippy", "Cargo Clippy", ["cargo", "clippy", "--workspace", "--all-targets", "--", "-D", "warnings"],
            "Rust's linter with warnings promoted to errors.", "Catches whole classes of bugs and rule violations mechanically.", "Before every commit.")
        add("rust_test", "Cargo Test", ["cargo", "test", "--workspace"], "Runs every unit, integration and doc test in the workspace.",
            "The only real proof that a change works.", "After behaviour changes; paste failures back to Claude verbatim.")
        add("rust_clean", "Cargo Clean", ["cargo", "clean"], "Deletes target/: all compiled artifacts.",
            "Reclaims gigabytes and clears stale-build oddities; the next build is a full rebuild.", "When disk is tight or a build behaves impossibly.",
            deck="red", confirm=True)
    if "node" in st:
        pm, scripts = node_pm(), node_scripts()
        run = [pm, "run"] if pm != "npm" else ["npm", "run"]
        for name, title, what in (("typecheck", "Typecheck", "Runs the project's typecheck script."),
                                  ("lint", "Lint", "Runs the project's lint script."),
                                  ("test", "Test", "Runs the project's test script."),
                                  ("build", "Build", "Runs the project's build script.")):
            if name in scripts:
                add(f"node_{name}", f"{pm} {title}", [*run, name], what + f" ({scripts[name][:80]})",
                    "Fast local feedback that costs no Claude tokens.", "After edits, before handing the next task to Claude.")
        if "typecheck" not in scripts and (ROOT / "tsconfig.json").is_file():
            add("node_tsc", "TypeScript Check", ["npx", "--no-install", "tsc", "--noEmit"], "Type-checks the project with the locally installed tsc.",
                "Type errors surface instantly instead of via a Claude round-trip.", "After any .ts/.tsx edit.")
    if "python" in st:
        py = sys.executable or "python"
        add("py_test", "Pytest", [py, "-m", "pytest", "-q"], "Runs the test suite with pytest (must be installed in this interpreter).",
            "The proof that a change works.", "After behaviour changes.")
        if shutil.which("ruff"):
            add("py_ruff", "Ruff Check", ["ruff", "check", "."], "Lints the project with ruff.", "Cheap, fast catch of bugs and style drift.", "Before commits.")
        if shutil.which("mypy"):
            add("py_mypy", "Mypy", ["mypy", "."], "Static type check with mypy.", "Finds type errors before runtime.", "After interface changes.")
    if "go" in st:
        add("go_build", "Go Build", ["go", "build", "./..."], "Compiles every package.", "Instant compile verdict.", "After any Go edit.")
        add("go_vet", "Go Vet", ["go", "vet", "./..."], "Reports suspicious constructs.", "Catches real bugs the compiler accepts.", "Before commits.")
        add("go_test", "Go Test", ["go", "test", "./..."], "Runs all tests.", "Proof that a change works.", "After behaviour changes.")
    return acts


DEFAULT_IGNORE_HEADER = "# Paths Claude should not read (written by Claude Command Center).\n# Claude Code enforces permissions.deny in .claude/settings.json; this file is for tools that read it.\n"


def act_deploy_deny(confirm: bool) -> tuple[int, str, str]:
    rules = deny_rules()
    sp = ROOT / ".claude" / "settings.json"
    data: dict = {}
    if sp.is_file():
        try:
            data = json.loads(sp.read_text(encoding="utf-8"))
        except ValueError as e:
            return 1, "", f".claude/settings.json is not valid JSON, left untouched: {e}"
        if not isinstance(data, dict):
            return 1, "", ".claude/settings.json is not a JSON object, left untouched."
    deny = data.setdefault("permissions", {}).setdefault("deny", [])
    added = [r for r in rules if r not in deny]
    if not confirm:
        return -1, ("Will merge these Read deny rules into .claude/settings.json (existing settings kept) and write .claudeignore:\n"
                    + "\n".join(f"  + {r}" for r in added) if added else "All deny rules already present; will only refresh .claudeignore."), ""
    deny.extend(added)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="\n")
    globs = [r[len("Read(./"):-1] for r in rules]
    (ROOT / ".claudeignore").write_text(DEFAULT_IGNORE_HEADER + "\n".join(globs) + "\n", encoding="utf-8", newline="\n")
    return 0, f"Merged {len(added)} deny rule(s) into .claude/settings.json and wrote .claudeignore.\nTakes effect in new Claude Code sessions.", ""


def act_install_templates(confirm: bool) -> tuple[int, str, str]:
    tmpl = template_files()
    if not tmpl:
        return 1, "", f"No templates found in {TEMPLATES.name}/."
    todo = [k for k in tmpl if not (ROOT / k).exists()]
    if not confirm:
        return -1, ("Will copy these templates into the project (existing files are never overwritten):\n"
                    + "\n".join(f"  + {k}" for k in todo) if todo else "Every template already exists in the project. Nothing to copy."), ""
    for k in todo:
        dst = ROOT / k
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(tmpl[k], encoding="utf-8", newline="\n")
    kept = [k for k in tmpl if k not in todo]
    return 0, "\n".join([f"+ {k}" for k in todo] + [f"= {k} (exists, kept)" for k in kept]
                        + ["", "Start a new Claude Code session in the project to load new agents and commands (/agents to check)."]), ""


def act_handoff(confirm: bool) -> tuple[int, str, str]:
    tel, g, res = telemetry(), git_status(), load_results()
    L = [f"# Handoff: {ROOT.name} ({now_iso()})", "",
         "Fresh session after /clear. Read CLAUDE.md first and follow it.", ""]
    if g["is_git"]:
        L += ["## Repo state", f"- Branch `{g['branch']}` at `{g['head']}`: {g['subject']} ({g['date']})",
              (f"- Uncommitted: {g['dirty_count']} path(s): " + ", ".join(x[3:] for x in g["dirty"][:12]) +
               (" ..." if g["dirty_count"] > 12 else "")) if g["dirty_count"] else "- Working tree clean"]
    acts = stack_actions()
    if acts:
        L += ["", "## Verified by the Command Center (latest runs)"]
        for k, a in acts.items():
            if a["deck"] != "blue":
                continue
            r = res.get(k)
            L.append(f"- {a['title']}: exit {r['exit']} | {r.get('summary', '')} | {r['at']} @ {r.get('commit', '?')}" if r
                     else f"- {a['title']}: not run from the dashboard; run it before trusting its state")
    ready = [p for p in scan_prds() if p["status"] == "READY"]
    if ready:
        L += ["", "## Next READY PRD", f"- specs/prds/{ready[0]['file']}: {ready[0]['objective'][:200]}"]
    s = tel.get("session")
    if s:
        c = tel["context"]
        L += ["", "## Previous session", f"- Context at handoff: {c['tokens']:,} / {c['window']:,} tokens ({c['pct']}%)"]
        if s.get("last_prompt"):
            L.append(f"- Last prompt: \"{' '.join(s['last_prompt'].split())[:400]}\"")
    L += ["", "## First step", "Restate the task in one line and list the files you will touch before editing."]
    text = "\n".join(L) + "\n"
    return 0, text, ""


def act_spawn_prd(confirm: bool, arg: str) -> tuple[int, str, str]:
    if not IS_GIT:
        return 1, "", "Not a git repository: worktrees need git."
    w = worker_def(prd_key(arg))
    if not w:
        return 1, "", f"No PRD named {arg} in specs/prds/."
    p = ROOT.parent / w["dir"]
    out = []
    if p.exists():
        out.append(f"= {w['dir']} already exists.")
    else:
        rc, _ = git("rev-parse", "--verify", "--quiet", f"refs/heads/{w['branch']}")
        args = ["worktree", "add", str(p), w["branch"]] if rc == 0 else ["worktree", "add", "-b", w["branch"], str(p), BASE_BRANCH]
        rc, msg = git(*args, timeout=180)
        if rc:
            return rc, "", f"git worktree add failed:\n{msg}"
        out.append(f"+ {w['dir']} created on branch {w['branch']} (from {BASE_BRANCH})")
    c = prd_commands(arg, p)
    out += ["", "Open a NEW terminal and paste one of these:",
            f"  Sonnet: {c['sonnet_sh'] if os.name != 'nt' else c['sonnet_cmd']}",
            f"  Gemini: {c['gemini_sh'] if os.name != 'nt' else c['gemini_cmd']}",
            "When the worker reports DONE and has committed, audit the diff, then click Merge & Cleanup."]
    if not (p / "specs" / "prds" / arg).is_file():
        out += ["", f"WARNING: {arg} is not committed on {BASE_BRANCH}, so this worktree does not contain it.",
                "Commit specs/ first, then remove and respawn the worktree."]
        return 2, "\n".join(out), ""
    return 0, "\n".join(out), ""


def act_merge_worker(confirm: bool, arg: str) -> tuple[int, str, str]:
    s = worker_status(arg)
    if not s["exists"] and not s["has_branch"]:
        return 0, f"Worker '{arg}' has no worktree and no branch. Nothing to do.", ""
    if s["dirty"]:
        return 1, "", f"{s['dir']} has {s['dirty']} uncommitted change(s). Commit or discard them first."
    if s["ahead"]:
        rc, br = git("branch", "--show-current")
        rc2, st = git("status", "--porcelain", "--untracked-files=no")
        if br != BASE_BRANCH or st.strip():
            return 1, "", f"The project must be on {BASE_BRANCH} with no uncommitted tracked changes to merge."
    plan = [f"{s['dir']} [{s['branch']}]: {s['ahead']} commit(s) ahead of {BASE_BRANCH}, {s['behind']} behind.",
            f"1. git merge --no-ff --no-edit {s['branch']}" if s["ahead"] else "1. nothing to merge",
            f"2. git worktree remove {s['path']}" if s["exists"] else "2. (no worktree folder)",
            f"3. git branch -d {s['branch']}"]
    if not confirm:
        return -1, "Merge & Cleanup plan:\n" + "\n".join(plan), ""
    log = plan + [""]
    if s["ahead"]:
        rc, out = git("merge", "--no-ff", "--no-edit", s["branch"], timeout=120)
        log.append(out)
        if rc:
            git("merge", "--abort")
            return rc, "\n".join(log), "Merge hit a conflict and was aborted; nothing changed. Resolve it in the worktree and retry."
    if s["exists"]:
        rc, out = git("worktree", "remove", s["path"], timeout=120)
        log.append(f"git worktree remove: {'ok' if rc == 0 else out}")
        if rc:
            return rc, "\n".join(log), "Worktree not removed (open files?). Close its terminal/editor and retry."
    rc, out = git("branch", "-d", s["branch"])
    log.append(f"git branch -d: {'ok' if rc == 0 else out}")
    git("worktree", "prune")
    return 0, "\n".join(log), ""


def act_prune(confirm: bool) -> tuple[int, str, str]:
    if not IS_GIT:
        return 1, "", "Not a git repository."
    plan = []
    for w in worktrees():
        if w.get("main"):
            continue
        path, br = w.get("path", ""), w.get("branch")
        item = {"path": path, "branch": br, "ok": False, "why": ""}
        if not Path(path).exists():
            item.update(ok=True, why="folder is gone")
        elif w.get("locked"):
            item["why"] = "locked"
        else:
            rc, dirty = git("status", "--porcelain", cwd=Path(path))
            if rc or dirty.strip():
                item["why"] = "has uncommitted changes"
            elif br:
                rc, _ = git("merge-base", "--is-ancestor", br, BASE_BRANCH)
                item.update(ok=rc == 0, why=f"clean and merged into {BASE_BRANCH}" if rc == 0 else f"not merged into {BASE_BRANCH}")
            else:
                item["why"] = "detached HEAD"
        plan.append(item)
    lines = [f"{'REMOVE' if p['ok'] else 'KEEP  '}  {p['path']} [{p['branch'] or 'detached'}]: {p['why']}" for p in plan]
    if not confirm:
        return -1, ("Prune plan:\n" + "\n".join(lines)) if lines else "No extra worktrees. Will run git worktree prune.", ""
    log = []
    for p in plan:
        if p["ok"]:
            if Path(p["path"]).exists():
                rc, out = git("worktree", "remove", p["path"], timeout=120)
                log.append(f"remove {p['path']}: {'ok' if rc == 0 else out}")
                if rc:
                    continue
            if p["branch"]:
                rc, out = git("branch", "-d", p["branch"])
                log.append(f"branch -d {p['branch']}: {'ok' if rc == 0 else out}")
    git("worktree", "prune")
    return 0, "\n".join(lines + [""] + log + ["git worktree prune: ok"]), ""


ACTION_LOCK = threading.Lock()
RUNNING = {"name": None, "since": 0.0}
COMMON_ACTIONS: dict[str, dict] = {
    "install_templates": {"fn": act_install_templates, "deck": "blue", "confirm": True, "title": "Install Workflow Templates",
                          "cmd": "copy templates/ -> project (never overwrites)",
                          "what": "Copies the optional agents (opus-architect, sonnet-coder, sonnet-auditor, haiku-scout), commands (/draft-prd, /dispatch-worker, /audit-diff) and the PRD template into this project.",
                          "why": "Gives you the 1-task PRD workflow in one click; files you already have are left alone.",
                          "when": "Once per project, if you want the workflow. Then start a new Claude Code session."},
    "deploy_deny": {"fn": act_deploy_deny, "deck": "red", "confirm": True, "title": "Deploy Read-Deny Rules",
                    "cmd": "merge permissions.deny into .claude/settings.json + write .claudeignore",
                    "what": "Blocks Claude's Read/Grep/Glob from build output, dependency folders, lock files and .env for the stacks detected here.",
                    "why": "One stray search through node_modules/ or target/ can pour tens of thousands of tokens into context, re-read on every later turn.",
                    "when": "Once per project, and when the Inspector shows missing rules."},
    "handoff": {"fn": act_handoff, "deck": "blue", "title": "Generate Clean Handoff Brief", "cmd": "build a paste-ready summary",
                "what": "A compact brief from git state, the latest verified runs, the next READY PRD and your last prompt.",
                "why": "Lets you /clear without losing the thread: the next session starts with a few hundred tokens instead of hundreds of thousands.",
                "when": "When context health turns amber/red, or when you switch tasks."},
    "prune_worktrees": {"fn": act_prune, "deck": "red", "confirm": True, "title": "Prune Merged Worktrees",
                        "cmd": "git worktree remove + git branch -d (clean & merged only)",
                        "what": "Removes extra worktrees whose branch is merged and whose tree is clean; keeps and lists the rest.",
                        "why": "Each worktree can hold its own large build directory.", "when": "After merging worker branches."},
    "spawn_prd_worktree": {"fn": act_spawn_prd, "deck": "panel", "args": lambda: set(prd_files()), "title": "Spawn PRD Worktree"},
    "merge_worker": {"fn": act_merge_worker, "deck": "panel", "args": worker_names, "confirm": True, "title": "Merge & Cleanup"},
}


def all_actions() -> dict[str, dict]:
    return {**stack_actions(), **COMMON_ACTIONS}


def run_action(name: str, confirm: bool, arg: str = "") -> tuple[int, dict]:
    spec = all_actions().get(name)
    if spec is None:
        return 400, {"ok": False, "error": f"Unknown action '{name}'."}
    allowed = spec.get("args")
    if callable(allowed):
        allowed = allowed()
    if allowed is not None and arg not in allowed:
        return 400, {"ok": False, "error": f"Action '{name}' needs an argument from {sorted(allowed)}."}
    if not ACTION_LOCK.acquire(blocking=False):
        return 409, {"ok": False, "error": f"Busy: '{RUNNING['name']}' is still running."}
    try:
        RUNNING.update(name=name, since=time.time())
        t0 = time.perf_counter()
        if "fn" in spec:
            code, out, err = spec["fn"](confirm, arg) if allowed is not None else spec["fn"](confirm)
            shown = f"{name} {arg}".strip()
        elif spec.get("confirm") and not confirm:
            code, out, err, shown = -1, f"Will run: {' '.join(spec['cmd'])}\n{spec['why']}", "", " ".join(spec["cmd"])
        else:
            code, out, err = run_cmd(spec["cmd"])
            shown = " ".join(spec["cmd"])
            if name.endswith("clean"):
                refresh_disk(force=True)
        ms = int((time.perf_counter() - t0) * 1000)
        if code == -1:
            return 200, {"ok": True, "needs_confirm": True, "action": name, "arg": arg, "command": shown, "stdout": out, "stderr": err, "duration_ms": ms}
        summary = summarize(code, out + "\n" + err)
        commit = ""
        if IS_GIT:
            _, commit = git("rev-parse", "--short", "HEAD")
            _, dirty = git("status", "--porcelain")
            commit += "-dirty" if dirty.strip() else ""
        save_result(name + (f":{arg}" if arg else ""), {"exit": code, "ms": ms, "at": now_iso(), "summary": summary, "commit": commit})
        return 200, {"ok": True, "action": name, "arg": arg, "command": shown, "exit_code": code, "duration_ms": ms,
                     "summary": summary, "stdout": out[-MAX_OUT:], "stderr": err[-MAX_OUT:],
                     "truncated": len(out) > MAX_OUT or len(err) > MAX_OUT}
    finally:
        RUNNING.update(name=None)
        ACTION_LOCK.release()


def meta() -> dict:
    acts = []
    for k, a in all_actions().items():
        if a.get("deck") == "panel":
            continue
        acts.append({"id": k, "deck": a["deck"], "title": a["title"], "confirm": bool(a.get("confirm")),
                     "cmd": " ".join(a["cmd"]) if isinstance(a.get("cmd"), list) else a.get("cmd", ""),
                     "what": a.get("what", ""), "why": a.get("why", ""), "when": a.get("when", "")})
    return {"ok": True, "project": ROOT.name, "is_git": IS_GIT, "base_branch": BASE_BRANCH, "stacks": detect_stacks(),
            "os": platform.system(), "port": PORT, "actions": acts, "self_watch": ROOT == HERE}


# =================================================================== HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "ClaudeCommandCenter/1.0"

    def log_message(self, fmt, *args):
        if self.command == "POST" and sys.stderr:
            sys.stderr.write(f"[{now_iso()}] {fmt % args}\n")

    def _host_ok(self) -> bool:
        allowed = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
        if (self.headers.get("Host") or "").lower() not in allowed:
            return False                               # blocks DNS rebinding
        origin = self.headers.get("Origin")
        return not origin or origin.lower() in {f"http://{h}" for h in allowed}

    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj):
        self._send(code, json.dumps(obj).encode("utf-8"))

    def do_GET(self):
        if not self._host_ok():
            return self._json(403, {"ok": False, "error": "Forbidden host/origin"})
        path = self.path.split("?", 1)[0]
        try:
            if path in ("/", "/index.html"):
                html = (HERE / "index.html").read_text(encoding="utf-8").replace("__CCC_TOKEN__", TOKEN).replace("__CCC_BOOT__", BOOT)
                return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
            routes = {"/api/telemetry": telemetry, "/api/audit": audit, "/api/meta": meta,
                      "/api/templates": lambda: {"ok": True, "templates": template_files()},
                      "/api/health": lambda: {"ok": True, "project": ROOT.name, "running": RUNNING["name"]}}
            if path in routes:
                return self._json(200, routes[path]())
            if path == "/favicon.ico":
                return self._send(204, b"", "image/x-icon")
            return self._json(404, {"ok": False, "error": "Not found"})
        except Exception as e:  # noqa: BLE001 - report, never crash the server
            return self._json(500, {"ok": False, "error": f"{type(e).__name__}: {e}"})

    def do_POST(self):
        if not self._host_ok():
            return self._json(403, {"ok": False, "error": "Forbidden host/origin"})
        if self.path.split("?", 1)[0] != "/api/action":
            return self._json(404, {"ok": False, "error": "Not found"})
        if not secrets.compare_digest(self.headers.get("X-CCC-Token", ""), TOKEN):
            return self._json(403, {"ok": False, "error": "Missing or wrong X-CCC-Token (reload the page)"})
        if "application/json" not in (self.headers.get("Content-Type") or ""):
            return self._json(415, {"ok": False, "error": "Content-Type must be application/json"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 65536:
                return self._json(413, {"ok": False, "error": "Body too large"})
            body = json.loads(self.rfile.read(n) or b"{}")
            code, obj = run_action(str(body.get("action", "")), bool(body.get("confirm")), str(body.get("arg") or ""))
            return self._json(code, obj)
        except ValueError:
            return self._json(400, {"ok": False, "error": "Body must be JSON"})
        except Exception as e:  # noqa: BLE001
            return self._json(500, {"ok": False, "error": f"{type(e).__name__}: {e}"})


def make_server(port: int) -> ThreadingHTTPServer:
    global PORT
    srv = ThreadingHTTPServer((HOST, port), Handler)
    srv.daemon_threads = True
    PORT = srv.server_address[1]
    return srv


def find_app_browser() -> str | None:
    """Chrome/Edge/Chromium executable for --app= mode, or None."""
    sysname = platform.system()
    cands: list[str] = []
    if sysname == "Windows":
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
            if base:
                cands += [os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                          os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")]
        cands += [shutil.which("msedge") or "", shutil.which("chrome") or ""]
    elif sysname == "Darwin":
        cands += ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                  "/Applications/Chromium.app/Contents/MacOS/Chromium"]
    else:
        cands += [shutil.which(n) or "" for n in ("google-chrome", "google-chrome-stable", "chromium",
                                                  "chromium-browser", "microsoft-edge", "microsoft-edge-stable")]
    return next((c for c in cands if c and os.path.isfile(c)), None)


def open_ui(url: str, app: bool):
    exe = find_app_browser() if app else None
    if exe:
        try:
            subprocess.Popen([exe, f"--app={url}", "--window-size=1500,960", "--new-window"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
            print(f"Opened app window ({os.path.basename(exe)}).")
            return
        except OSError:
            pass
    if app:
        print("Chrome/Edge not found; opening the default browser instead.")
    webbrowser.open(url)


def selftest() -> int:
    srv = make_server(0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base, fails = f"http://127.0.0.1:{PORT}", 0
    hdr = {"Content-Type": "application/json", "X-CCC-Token": TOKEN}

    def post(body: bytes, headers=None):
        return urllib.request.Request(base + "/api/action", data=body, headers=headers if headers is not None else hdr, method="POST")

    def check(label, req, want, test=None):
        nonlocal fails
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                status, body = r.status, r.read()
        except urllib.error.HTTPError as e:
            status, body = e.code, e.read()
        ok = status == want and (test is None or test(body))
        fails += 0 if ok else 1
        print(f"  [{'PASS' if ok else 'FAIL'}] {label:<50} HTTP {status} (want {want}) {(time.perf_counter() - t0) * 1000:7.1f} ms")
        return body

    print(f"Self-test against {base}  (project: {ROOT.name}, stacks: {', '.join(detect_stacks()) or 'generic'})")
    check("GET /  dashboard page, token injected", base + "/", 200, lambda b: b"<!DOCTYPE html>" in b[:200] and b"__CCC_TOKEN__" not in b)
    tel = check("GET /api/telemetry", base + "/api/telemetry", 200, lambda b: json.loads(b)["ok"])
    check("GET /api/audit", base + "/api/audit", 200, lambda b: json.loads(b)["ok"])
    check("GET /api/meta", base + "/api/meta", 200, lambda b: json.loads(b)["ok"])
    check("GET /api/templates", base + "/api/templates", 200, lambda b: len(json.loads(b)["templates"]) >= 8)
    check("GET /api/health", base + "/api/health", 200)
    check("POST handoff with token -> 200", post(b'{"action":"handoff"}'), 200, lambda b: json.loads(b)["exit_code"] == 0)
    check("POST without token -> 403", post(b'{"action":"handoff"}', {"Content-Type": "application/json"}), 403)
    check("POST with wrong token -> 403", post(b'{"action":"handoff"}', {"Content-Type": "application/json", "X-CCC-Token": "x"}), 403)
    check("POST text/plain (CSRF simple request) -> 415", post(b'{"action":"handoff"}', {"Content-Type": "text/plain", "X-CCC-Token": TOKEN}), 415)
    check("GET with foreign Host (DNS rebinding) -> 403", urllib.request.Request(base + "/api/audit", headers={"Host": "evil.example"}), 403)
    check("POST with foreign Origin -> 403", post(b'{"action":"handoff"}', dict(hdr, Origin="http://evil.example")), 403)
    check("POST unknown action -> 400", post(b'{"action":"rm_rf"}'), 400)
    check("POST spawn_prd_worktree bad arg -> 400", post(b'{"action":"spawn_prd_worktree","arg":"../x.md"}'), 400)
    check("POST deploy_deny without confirm -> preview only", post(b'{"action":"deploy_deny"}'), 200,
          lambda b: json.loads(b).get("needs_confirm") is True)
    check("POST install_templates without confirm -> preview only", post(b'{"action":"install_templates"}'), 200,
          lambda b: json.loads(b).get("needs_confirm") is True)
    srv.shutdown()
    try:
        t = json.loads(tel)
        print(f"  telemetry: {t['log_dirs']} matching log folder(s), {t['alltime']['files']} transcript file(s)")
    except (ValueError, KeyError, TypeError):
        pass
    print("SELF-TEST " + ("PASSED" if fails == 0 else f"FAILED ({fails} check(s))"))
    return 0 if fails == 0 else 1


def main():
    if sys.stdout is None or sys.stderr is None:          # pythonw: no console
        STATE.mkdir(parents=True, exist_ok=True)
        log = open(STATE / "server.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log
    argv = sys.argv[1:]

    def opt(name: str) -> str | None:
        if name in argv:
            i = argv.index(name)
            return argv[i + 1] if i + 1 < len(argv) else None
        return None

    set_project(opt("--project"))
    if "--selftest" in argv:
        sys.exit(selftest())
    port = int(opt("--port") or DEFAULT_PORT)
    try:
        srv = make_server(port)
    except OSError as e:
        print(f"Cannot bind {HOST}:{port}: {e}\nIs another instance running? Use --port to pick another.")
        sys.exit(1)
    url = f"http://{HOST}:{PORT}/"
    print(f"Claude Command Center watching {ROOT} [{', '.join(detect_stacks()) or 'generic'}] at {url}  (Ctrl+C to stop)")
    if ROOT == HERE:
        print("Note: this is the Command Center's own folder. Run it from your project, or pass --project PATH.")
    refresh_disk(force=True)
    if "--app" in argv or "--open" in argv:
        threading.Timer(0.6, lambda: open_ui(url, "--app" in argv)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
