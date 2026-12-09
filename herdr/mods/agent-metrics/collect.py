#!/usr/bin/env python3
"""Claude Code usage collector for the agent-metrics Herdr mod.

Runs inside WSL. Prints one JSON object: one entry per live Claude Code
session (~/.claude/sessions/<pid>.json), with token totals read incrementally
from its transcript (~/.claude/projects/<cwd>/<sessionId>.jsonl).
Read-only on ~/.claude; keeps its own offsets in ~/.cache/herdr-metrics.json.

It also reports messages between agents for the Flow tab: every `hc send` (and every hc note) reaches
a Claude Code agent as a user line starting with <hc from="tN">, so the receiver's transcript says who
sent what and when. The last FLOW_KEEP of them come out as "events"; `--since <cursor>` keeps only
the ones after an earlier run's "cursor".

Usage: collect.py [--since <cursor>] [extra ~/.claude roots...]
"""
import json, os, glob, re, sys, time
from datetime import datetime
from pathlib import Path

HOME = os.path.expanduser("~")
CLAUDE = os.path.join(HOME, ".claude")
# HERDR_METRICS_CACHE: another cache file, so a test run does not move the live panel's offsets
CACHE = os.environ.get("HERDR_METRICS_CACHE") or os.path.join(HOME, ".cache", "herdr-metrics.json")
VERSION = 6     # cache layout; a change makes every transcript be read again
# Models whose price goes up when one request's prompt (input + cache reads + cache writes) passes a size.
# Such requests are counted under "<model>@long", priced apart by the mod.
LONG_PROMPT = {"claude-haiku-5-5": 100_000}
FLOW = "_flow"  # cache key of the message events (never a session id)
FLOW_KEEP = 50  # events kept and printed
SUMMARY_MAX = 60
# A message delivered by hc: the tag opens the text, possibly inside the wrapper Claude Code puts around long pastes.
HC_TAG = re.compile(r'^\s*(?:<pasted_content[^>]*>\s*)?<hc from="(t[0-9a-z]+)(?: ([^"]*))?"[^>]*>(.*?)(?:</hc>|$)', re.S)


def load_cache():
    try:
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_cache(c):
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    tmp = CACHE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(c, f)
    os.replace(tmp, CACHE)


def pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.path.isdir("/proc"):
        return os.path.exists(f"/proc/{pid}")
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ctypes.get_last_error() == 5  # ERROR_ACCESS_DENIED => process exists
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def transcript_path(root, cwd, sid):
    # Claude Code names the folder after the cwd with separators and dots replaced by -
    enc = "".join("-" if ch in r"/\.:" else ch for ch in cwd)
    p = os.path.join(root, "projects", enc, sid + ".jsonl")
    if os.path.exists(p):
        return p
    hits = glob.glob(os.path.join(root, "projects", "*", sid + ".jsonl"))
    return hits[0] if hits else None


def zero():
    return {"off": 0, "in": 0, "out": 0, "cr": 0, "cw": 0, "turns": 0, "tools": 0,
            "model": None, "ctx": 0, "last_id": None, "last": None, "cost_by_model": {},
            "base": 0, "hist": [], "tool": None, "title": None, "custom": None,
            "turn": {"in": 0, "out": 0, "cr": 0, "cw": 0, "by": {}}, "v": VERSION}


def cache_writes(u):
    """Cache writes split by TTL: (5 minutes, 1 hour). Without the split, all of it counts as 5 minutes."""
    cw = u.get("cache_creation_input_tokens", 0) or 0
    cc = u.get("cache_creation")
    if not isinstance(cc, dict):
        return cw, 0
    w1h = cc.get("ephemeral_1h_input_tokens", 0) or 0
    w5m = cc.get("ephemeral_5m_input_tokens", 0) or 0
    return max(w5m, cw - w1h), w1h  # whatever the split leaves out of the total is priced as 5m


def price_key(model, prompt):
    """The model id, plus "@long" for a request priced at the model's long-prompt rate."""
    limit = LONG_PROMPT.get(model or "")
    return (model or "?") + ("@long" if limit and prompt > limit else "")


def add(st, u, model, sign):
    i, o = u.get("input_tokens", 0), u.get("output_tokens", 0)
    cr = u.get("cache_read_input_tokens", 0)
    w5, w1 = cache_writes(u)
    cw = w5 + w1
    key = price_key(model, i + cr + cw)
    # per model: [input, output, cache read, cache write 5m, cache write 1h]
    st["in"] += sign * i; st["out"] += sign * o; st["cr"] += sign * cr; st["cw"] += sign * cw
    m = st["cost_by_model"].setdefault(key, [0, 0, 0, 0, 0])
    m[0] += sign * i; m[1] += sign * o; m[2] += sign * cr; m[3] += sign * w5; m[4] += sign * w1
    # the current turn: everything since the person's last prompt
    t = st["turn"]
    t["in"] += sign * i; t["out"] += sign * o; t["cr"] += sign * cr; t["cw"] += sign * cw
    m = t["by"].setdefault(key, [0, 0, 0, 0, 0])
    m[0] += sign * i; m[1] += sign * o; m[2] += sign * cr; m[3] += sign * w5; m[4] += sign * w1


def is_prompt(d):
    """A line the person typed (not a tool result, a meta line, a compact summary or command output)."""
    if d.get("type") != "user" or d.get("isMeta") or d.get("isSidechain") or d.get("isCompactSummary"):
        return False
    c = (d.get("message") or {}).get("content")
    if isinstance(c, str):
        return not c.startswith("<local-command-")
    return isinstance(c, list) and any(isinstance(x, dict) and x.get("type") in ("text", "image") for x in c)


def prompt_text(d):
    c = (d.get("message") or {}).get("content")
    if isinstance(c, str):
        return c
    return "".join(x.get("text", "") for x in c if isinstance(x, dict) and x.get("type") == "text") if isinstance(c, list) else ""


def epoch_ms(iso):
    try:
        return int(datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp() * 1000)
    except Exception:
        return None


def hc_event(d, sid):
    """The message event of a transcript line that hc delivered, or None. Only a short one-line summary is kept.

    A message reaches the agent in one of two ways: as a prompt (a user line), or, when it arrives while the
    agent is working, absorbed into the running turn (an attachment line of type queued_command)."""
    if d.get("isSidechain"):
        return None
    if d.get("type") == "attachment":
        a = d.get("attachment") or {}
        if a.get("type") != "queued_command" or not isinstance(a.get("prompt"), str):
            return None
        text = a["prompt"]
    elif is_prompt(d):
        text = prompt_text(d)
    else:
        return None
    return hc_message(text, d.get("timestamp"), d.get("uuid"), sid)


def hc_message(text, timestamp, line_id, sid):
    """The event of a message text that starts with an hc tag (Claude or Codex), or None."""
    m = HC_TAG.match(text or "")
    ts = epoch_ms(timestamp)
    if not m or ts is None or not line_id:
        return None
    text = " ".join(m.group(3).split())
    summary = text if len(text) <= SUMMARY_MAX else text[: SUMMARY_MAX - 1].rstrip() + "…"
    return {"id": f"{sid}:{line_id}", "ts": ts, "from": m.group(1), "from_name": m.group(2) or None,
            "to": None, "to_session": sid, "kind": "send", "summary": summary}


def tool_label(c):
    """A short 'Edit main.js' / 'Bash npm test' for a tool_use block."""
    name, inp = c.get("name") or "tool", c.get("input") or {}
    target = inp.get("file_path") or inp.get("path") or inp.get("notebook_path")
    if target:
        target = str(target).replace("\\", "/").rstrip("/").split("/")[-1]
    elif name == "Bash":
        target = " ".join(str(inp.get("command", "")).split())[:40]
    else:
        target = str(inp.get("pattern") or inp.get("query") or inp.get("description") or inp.get("url") or inp.get("subagent_type") or "")[:40]
    return (name + " " + target).strip()


def scan(path, st, sid=None, events=None):
    # v6 splits cache writes by TTL (5m/1h), v5 adds the hc message events, v4 the per-turn usage, v3 the session title: an older cache never saw those lines,
    # so read the transcript again. Events found are appended to `events`.
    if st.get("v") != VERSION:
        acct = st.get("account")
        st.clear(); st.update(zero())
        if acct:
            st["account"] = acct
    for k, v in zero().items():
        st.setdefault(k, v)
    size = os.path.getsize(path)
    if size < st["off"]:
        st.clear(); st.update(zero())
    with open(path, "rb") as f:
        f.seek(st["off"])
        data = f.read()
    # only consume whole lines
    end = data.rfind(b"\n")
    if end < 0:
        return
    st["off"] += end + 1
    for line in data[: end + 1].split(b"\n"):
        # Session title: Claude Code's own (ai-title) or the person's /rename (custom-title). It is also the
        # terminal title Herdr shows, which is how the mod pairs a terminal with its session.
        if b'"aiTitle"' in line or b'"customTitle"' in line:
            try:
                d = json.loads(line)
                if d.get("type") == "ai-title" and d.get("aiTitle"):
                    st["title"] = d["aiTitle"]
                elif d.get("type") == "custom-title" and d.get("customTitle"):
                    st["custom"] = d["customTitle"]
            except Exception:
                pass
            continue
        # a message from another agent, as a prompt or absorbed mid-turn (its quotes are escaped in the JSON line)
        if events is not None and b'<hc from=\\"' in line:
            try:
                ev = hc_event(json.loads(line), sid)
                if ev:
                    events.append(ev)
            except Exception:
                pass
        user = b'"type":"user"' in line and b'"tool_result"' not in line
        if not user and b'"usage"' not in line and b'"tool_use"' not in line:
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        if user:
            if is_prompt(d):  # a new turn starts: its usage is counted from zero
                st["turn"] = {"in": 0, "out": 0, "cr": 0, "cw": 0, "by": {}}
            continue
        msg = d.get("message")
        if d.get("type") != "assistant" or not isinstance(msg, dict):
            continue
        u, mid, model = msg.get("usage"), msg.get("id"), msg.get("model")
        for c in msg.get("content") or []:
            if isinstance(c, dict) and c.get("type") == "tool_use":
                st["tools"] += 1
                st["tool"] = tool_label(c)
        if not isinstance(u, dict) or not model or model == "<synthetic>":
            continue
        if mid and mid == st["last_id"] and st["last"]:
            add(st, st["last"][0], st["last"][1], -1)  # same message streamed again: replace
        else:
            st["turns"] += 1
        add(st, u, model, 1)
        st["last_id"], st["last"], st["model"] = mid, [u, model], model
        st["ctx"] = u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
        if not st["base"]:
            st["base"] = st["ctx"]  # first turn: system prompt, tools, rules, skills, MCP
        if mid and mid == st.get("hist_id") and st["hist"]:
            st["hist"][-1] = st["ctx"]
        else:
            st["hist"] = (st["hist"] + [st["ctx"]])[-24:]
        st["hist_id"] = mid


# ---- account resolution -------------------------------------------------------------------------
# Which Claude identity a session runs as. Only email/org/kind leave this function; tokens never do.
CRED_ENV = {"ANTHROPIC_API_KEY": "API KEY", "ANTHROPIC_AUTH_TOKEN": "API KEY", "CLAUDE_CODE_OAUTH_TOKEN": "OAUTH TOKEN",
            "CLAUDE_CODE_USE_BEDROCK": "BEDROCK", "CLAUDE_CODE_USE_VERTEX": "VERTEX", "CLAUDE_CODE_USE_FOUNDRY": "FOUNDRY"}


def proc_env(pid):
    try:
        with open(f"/proc/{pid}/environ", "rb") as f:
            return dict(kv.split("=", 1) for kv in f.read().decode("utf-8", "ignore").split(chr(0)) if "=" in kv)
    except Exception:
        return None


def local_path(p):
    # On Windows, keep native paths intact. Under Linux/WSL, translate Windows paths to /mnt/<drive>/...
    if os.name == "nt":
        return p
    u = p.replace("\\", "/")
    m = re.match(r"^//wsl[.$]localhost/[^/]+(/.*)$", u, re.I)
    if m:
        return m.group(1)
    m = re.match(r"^([A-Za-z]):/(.*)$", u)
    return f"/mnt/{m.group(1).lower()}/{m.group(2)}" if m else u


def settings_env(path):
    try:
        with open(path, encoding="utf-8") as f:
            e = json.load(f).get("env")
        return e if isinstance(e, dict) else {}
    except Exception:
        return {}


_json_memo = {}


def read_json(path):
    # One parse per file per run: ~/.claude.json is large and every session reads it.
    if path not in _json_memo:
        try:
            with open(path, encoding="utf-8") as f:
                o = json.load(f)
            _json_memo[path] = o if isinstance(o, dict) else {}
        except Exception:
            _json_memo[path] = {}
    return _json_memo[path]


def mcp_names(d):
    # A plugin's .mcp.json is either {"mcpServers": {...}} or the server map itself.
    m = d.get("mcpServers", d)
    return [k for k, v in m.items() if isinstance(v, dict)] if isinstance(m, dict) else []


def hook_keys(src, hooks):
    # settings and plugin hooks: {event: [{"matcher": ..., "hooks": [{"type": ..., "command": ...}]}]}; one key per handler.
    out = []
    if isinstance(hooks, dict):
        for ev, groups in hooks.items():
            for i, g in enumerate(groups if isinstance(groups, list) else []):
                for j, _ in enumerate(g.get("hooks", []) if isinstance(g, dict) else []):
                    out.append(f"{src}|{ev}|{i}|{j}")
    return out


def config_of(native, root, cwd):
    """What the session's folder has configured: MCP servers, hook handlers, enabled plugins.

    Read from files only, so it is what is configured, not what is connected (claude.ai connectors
    live in the cloud and are not counted). Plugin MCP servers and hooks are read from their install
    folder, which only works for a native root (installPath is an OS path of the same machine)."""
    cwd_p = local_path(cwd)
    home_root = os.path.dirname(root.rstrip("/\\"))
    settings = [os.path.join(root, "settings.json"), os.path.join(root, "settings.local.json")] + \
               [os.path.join(cwd_p, ".claude", n) for n in ("settings.json", "settings.local.json")]
    plugins, hooks = {}, []
    for sp in settings:
        d = read_json(sp)
        for k, v in (d.get("enabledPlugins") or {}).items():
            plugins[k] = bool(v)  # later files override earlier ones
        hooks += hook_keys(sp, d.get("hooks"))
    on = sorted(k for k, v in plugins.items() if v)
    mcp = set()
    cj = read_json(os.path.join(home_root, ".claude.json"))
    mcp.update((cj.get("mcpServers") or {}).keys())
    projects = cj.get("projects") or {}
    proj = projects.get(cwd_p) or projects.get(cwd_p.replace("\\", "/")) or projects.get(cwd) or {}
    mcp.update((proj.get("mcpServers") or {}).keys())
    mcp.update(mcp_names(read_json(os.path.join(cwd_p, ".mcp.json"))))
    if native:
        inst = (read_json(os.path.join(root, "plugins", "installed_plugins.json")).get("plugins")) or {}
        for name in on:
            entries = inst.get(name) or []
            path = (next((e for e in entries if e.get("scope") == "user"), entries[0] if entries else None) or {}).get("installPath")
            if not path:
                continue
            mcp.update(f"{name.split('@')[0]}:{m}" for m in mcp_names(read_json(os.path.join(path, ".mcp.json"))))
            hooks += hook_keys(name, (read_json(os.path.join(path, "hooks", "hooks.json"))).get("hooks"))
    mcp -= set(proj.get("disabledMcpServers") or [])
    return {"mcp": sorted(mcp), "hooks": sorted(set(hooks)), "plugins": on}


def account_of(native, root, pid, cwd):
    env = (proc_env(pid) if native else None) or {}
    cfg_dir = env.get("CLAUDE_CONFIG_DIR") if native else None
    merged = dict(env)
    # env set in settings files reaches the agent too: user settings, then the project's
    for p in [os.path.join(cfg_dir or root, "settings.json")] + [os.path.join(local_path(cwd), ".claude", n) for n in ("settings.json", "settings.local.json")]:
        merged.update({k: str(v) for k, v in settings_env(p).items()})
    for key, label in CRED_ENV.items():
        if merged.get(key):
            return {"kind": "env", "label": label, "email": None, "org": None, "source": key}
    # The global config sits next to the config dir (~/.claude.json), or inside CLAUDE_CONFIG_DIR.
    home_root = os.path.dirname(root.rstrip("/\\"))
    candidates = [os.path.join(cfg_dir, ".claude.json")] if cfg_dir else [os.path.join(home_root, ".claude.json"), os.path.join(root, ".claude.json")]
    for c in candidates:
        try:
            with open(c, encoding="utf-8") as f:
                o = json.load(f).get("oauthAccount") or {}
        except Exception:
            continue
        if o.get("emailAddress"):
            return {"kind": "login", "label": None, "email": o["emailAddress"], "org": o.get("organizationName"),
                    "source": c, "approx": not native}
    return None


# ---- Codex ----------------------------------------------------------------------------------------
# Codex CLI keeps one rollout per thread: <codex home>/sessions/YYYY/MM/DD/rollout-<time>-<thread id>.jsonl.
# Read-only, like the Claude side. The rollout says: session_meta (id, cwd, start), turn_context (model),
# event_msg task_started (context window, a new turn), event_msg token_count (running totals, the last
# request's usage, plan rate limits), response_item (tool calls, and the prompts, where hc messages arrive).
CODEX_V = "codex1"  # cache layout of a Codex entry
CODEX_DAYS = 7      # day folders looked at: a thread started earlier than that is not seen
LIVE_S = 2 * 86400  # a rollout untouched for longer is not a running agent


def codex_zero():
    return {"v": CODEX_V, "off": 0, "agent": "codex", "id": None, "cwd": None, "started": None, "model": None,
            "tot": [0, 0, 0, 0], "snap": [0, 0, 0, 0], "turns": 0, "tools": 0, "ctx": 0, "base": 0, "hist": [],
            "tool": None, "window": None, "plan": None}


def codex_usage(u):
    """Codex usage as the Claude fields: input without the cached part, output, cache read, cache write."""
    i, cached = u.get("input_tokens", 0), u.get("cached_input_tokens", 0)
    return [max(0, i - cached), u.get("output_tokens", 0), cached, u.get("cache_write_input_tokens", 0)]


def codex_tool(p):
    name, args = p.get("name") or "tool", p.get("arguments") if p.get("type") == "function_call" else p.get("input")
    target = ""
    if isinstance(args, str):
        try:
            a = json.loads(args)
            c = a.get("command") or a.get("cmd") or a.get("path") or a.get("file_path") or ""
            target = " ".join(c) if isinstance(c, list) else str(c)
        except Exception:
            target = args
    return (name + " " + " ".join(target.split())[:40]).strip()


def scan_codex(path, st, events):
    if st.get("v") != CODEX_V or os.path.getsize(path) < st["off"]:
        st.clear(); st.update(codex_zero())
    with open(path, "rb") as f:
        f.seek(st["off"])
        data = f.read()
    end = data.rfind(b"\n")
    if end < 0:
        return
    st["off"] += end + 1
    for line in data[: end + 1].split(b"\n"):
        if not line.strip():
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        t, p = d.get("type"), d.get("payload") or {}
        if not isinstance(p, dict):
            continue
        pt = p.get("type")
        if t == "session_meta":
            st["id"] = p.get("id") or p.get("session_id")
            st["cwd"] = p.get("cwd")
            st["started"] = epoch_ms(p.get("timestamp") or d.get("timestamp"))
        elif t == "turn_context":
            st["model"] = p.get("model") or st["model"]
        elif t == "event_msg" and pt == "task_started":
            st["window"] = p.get("model_context_window") or st["window"]
            # a turn the person (or an hc message) started; Codex automations' heartbeats are not prompts
            if ((p.get("turn_attribution") or {}).get("turn_trigger") or "user") == "user":
                st["snap"] = list(st["tot"])
        elif t == "event_msg" and pt == "token_count":
            info = p.get("info") or {}
            if isinstance(info.get("total_token_usage"), dict):
                st["tot"] = codex_usage(info["total_token_usage"])
            last = info.get("last_token_usage")
            if isinstance(last, dict):
                st["turns"] += 1
                st["ctx"] = last.get("total_tokens") or last.get("input_tokens", 0) + last.get("output_tokens", 0)
                st["base"] = st["base"] or last.get("input_tokens", 0)
                st["hist"] = (st["hist"] + [st["ctx"]])[-24:]
            st["window"] = info.get("model_context_window") or st["window"]
            rl = p.get("rate_limits") or {}
            prim = rl.get("primary") or {}
            if rl:
                st["plan"] = {"type": rl.get("plan_type"), "used": prim.get("used_percent"),
                              "window_min": prim.get("window_minutes"), "resets": prim.get("resets_at")}
        elif t == "response_item" and pt in ("function_call", "custom_tool_call"):
            st["tools"] += 1
            st["tool"] = codex_tool(p)
        elif t == "response_item" and pt == "message" and p.get("role") == "user" and events is not None and b"<hc from=" in line:
            text = "".join(c.get("text", "") for c in p.get("content") or [] if isinstance(c, dict) and c.get("type") == "input_text")
            ev = hc_message(text, d.get("timestamp"), p.get("id"), st["id"] or "?")
            if ev:
                events.append(ev)


def codex_titles(home):
    """Thread id -> name, from session_index.jsonl (one line per rename; the last one wins)."""
    out = {}
    try:
        with open(os.path.join(home, "session_index.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                    if d.get("id") and d.get("thread_name"):
                        out[d["id"]] = d["thread_name"]
                except Exception:
                    pass
    except Exception:
        pass
    return out


def codex_config(home):
    """Codex's configured MCP servers, enabled plugins and hook handlers, named apart from Claude's."""
    try:
        import tomllib
        with open(os.path.join(home, "config.toml"), "rb") as f:
            cfg = tomllib.load(f)
    except Exception:
        cfg = {}
    plugins = sorted("codex:" + k for k, v in (cfg.get("plugins") or {}).items() if not isinstance(v, dict) or v.get("enabled", True))
    mcp = sorted("codex:" + k for k in (cfg.get("mcp_servers") or {}))
    hooks = hook_keys("codex:hooks.json", read_json(os.path.join(home, "hooks.json")).get("hooks"))
    hooks += hook_keys("codex:config.toml", cfg.get("hooks"))
    return {"mcp": mcp, "hooks": sorted(set(hooks)), "plugins": plugins}


def codex_rollouts(home):
    """Rollouts in the day folders of the last CODEX_DAYS days (and tomorrow's, for time zones) changed lately."""
    now, out = time.time(), []
    for k in range(-1, CODEX_DAYS + 1):
        day = time.strftime("%Y/%m/%d", time.localtime(now - k * 86400))
        for p in glob.glob(os.path.join(home, "sessions", day, "rollout-*.jsonl")):
            try:
                if now - os.path.getmtime(p) <= LIVE_S:
                    out.append(p)
            except OSError:
                pass
    return sorted(set(out))


def codex_sessions(homes, cache, found):
    out = []
    for home in homes:
        titles, config = None, None
        for path in codex_rollouts(home):
            key = "codex:" + os.path.basename(path)
            st = cache.setdefault(key, codex_zero())
            try:
                scan_codex(path, st, found)
                mtime = int(os.path.getmtime(path) * 1000)
            except Exception as e:
                print(f"scan {path}: {e}", file=sys.stderr)
                continue
            if not st["id"]:
                continue
            if titles is None:
                titles, config = codex_titles(home), codex_config(home)
            tot, snap, model = st["tot"], st["snap"], st["model"] or "codex"
            turn = [a - b for a, b in zip(tot, snap)]
            plan = st["plan"] or {}
            out.append({"agent": "codex", "cache_key": key, "pid": None, "session": st["id"], "cwd": st["cwd"], "started": st["started"], "mtime": mtime,
                        "account": {"kind": "plan", "label": ("CHATGPT " + plan["type"].upper()) if plan.get("type") else "CHATGPT",
                                    "email": None, "org": "OPENAI"},
                        "in": tot[0], "out": tot[1], "cache_read": tot[2], "cache_write": tot[3],
                        "turn": {"in": turn[0], "out": turn[1], "cr": turn[2], "cw": turn[3], "by": {model: turn}},
                        "turns": st["turns"], "tools": st["tools"], "model": st["model"], "ctx": st["ctx"], "base": st["base"],
                        "hist": st["hist"], "tool": st["tool"], "by_model": {model: list(tot)}, "window": st["window"],
                        "plan": st["plan"], "title": titles.get(st["id"]), "config": config})
    return out


# ---- Antigravity CLI (agy) ------------------------------------------------------------------------
# agy keeps <home>/.gemini/antigravity-cli/: cache/last_conversations.json (folder -> its current conversation),
# conversation_summaries.db (title, folder, parent, last prompt's step) and conversations/<id>.db, whose
# gen_metadata table holds one protobuf record per model request. No schema is published; the fields below
# were read off real records (checked 2026-11-30) and an unknown layout just yields zeros, never an error.
#   record.1 (generation) .4 usage: 2 input (uncached), 3 output (= 9 thinking + 10 text), 5 cached input
#                         .9.10 context: 1 tokens now, 4 window;  .20 {key, value}: last_step_index;  .21 model name
AGY_V = "agy1"
AGY_USED = set()  # cache keys of the conversations read this run (sub-agents included)


def pb_varint(b, i):
    r = s = 0
    while True:
        x = b[i]; i += 1; r |= (x & 0x7F) << s; s += 7
        if x < 0x80:
            return r, i


def pb_fields(b):
    """Top-level (field, value) pairs of a protobuf message: ints for varints, bytes for length-delimited."""
    i, out = 0, []
    while i < len(b):
        k, i = pb_varint(b, i)
        f, w = k >> 3, k & 7
        if w == 0:
            v, i = pb_varint(b, i)
        elif w == 1:
            v = b[i:i + 8]; i += 8
        elif w == 5:
            v = b[i:i + 4]; i += 4
        elif w == 2:
            n, i = pb_varint(b, i)
            v = b[i:i + n]; i += n
        else:
            raise ValueError("wire type")
        out.append((f, v))
    return out


def pb_get(fields, f):
    return [v for ff, v in fields if ff == f]


def agy_record(data):
    """[input, output, cache read, ctx, window, last step, model] of one gen_metadata record, or None."""
    for gen in pb_get(pb_fields(data), 1):
        if not isinstance(gen, bytes):
            continue
        try:
            g = pb_fields(gen)
            us = pb_get(g, 4)
            if not us or not isinstance(us[0], bytes):
                continue
            u = {f: v for f, v in pb_fields(us[0]) if isinstance(v, int)}
            ctx = win = 0
            for x in pb_get(g, 9):
                for y in pb_get(pb_fields(x), 10):
                    c = {f: v for f, v in pb_fields(y) if isinstance(v, int)}
                    ctx, win = c.get(1, 0), c.get(4, 0)
            step = -1
            for kv in pb_get(g, 20):
                p = dict(pb_fields(kv))
                if p.get(1) == b"last_step_index":
                    step = int(p.get(2, b"-1"))
            names = pb_get(g, 21) or pb_get(g, 19)
            model = names[0].decode("utf-8", "replace") if names else None
            return [u.get(2, 0), u.get(3, 0), u.get(5, 0), ctx, win, step, model]
        except Exception:
            continue
    return None


def agy_scan(db, st):
    """Reads the records not seen yet (and the newest one again, in case it was still being written)."""
    import sqlite3
    if st.get("v") != AGY_V:
        st.clear(); st.update({"v": AGY_V, "rows": {}})
    rows = st["rows"]
    con = sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    try:
        ids = [r[0] for r in con.execute("select idx from gen_metadata order by idx")]
        last = max((int(k) for k in rows), default=-1)
        for idx in ids:
            if str(idx) in rows and idx != last:
                continue
            row = con.execute("select data from gen_metadata where idx=?", (idx,)).fetchone()
            rec = agy_record(row[0]) if row and row[0] else None
            rows[str(idx)] = rec or [0, 0, 0, 0, 0, -1, None]
        for k in [k for k in rows if int(k) not in set(ids)]:
            del rows[k]
    finally:
        con.close()


def agy_sessions(homes, cache):
    import sqlite3
    out = []
    for home in homes:
        try:
            with open(os.path.join(home, "cache", "last_conversations.json"), encoding="utf-8") as f:
                current = json.load(f)
        except Exception:
            continue
        summ = {}
        try:
            con = sqlite3.connect(Path(home, "conversation_summaries.db").resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
            for cid, title, mod, parent, lui, aname, cstat, nfi, killed, scnt in con.execute(
                    "select conversation_id, title, last_modified_time, parent_conversation_id, last_user_input_step_index, agent_name, status, not_fully_idle, killed, step_count from conversation_summaries"):
                summ[cid] = {
                    "title": title or None,
                    "mtime": epoch_ms(str(mod).replace(" ", "T")),
                    "parent": parent or None,
                    "lui": lui,
                    "agent_name": aname or None,
                    "status": cstat or "",
                    "not_fully_idle": bool(nfi),
                    "killed": bool(killed),
                    "steps": scnt or 0,
                }
            con.close()
        except Exception as e:
            print(f"agy summaries: {e}", file=sys.stderr)
        now_ms = int(time.time() * 1000)
        for cwd, cid in current.items():
            if not isinstance(cid, str):
                continue
            # the conversation and its sub-agents (one level is what agy makes): their usage counts as one session
            child_ids = [k for k, v in summ.items() if v["parent"] == cid]
            ids = [cid] + child_ids
            info = summ.get(cid, {})
            mtime = max([summ[k]["mtime"] or 0 for k in ids if k in summ] or [0]) or None
            if mtime and now_ms - mtime > LIVE_S * 1000:
                continue
            tot, turn, model, hist, ctx, win, base, gens = [0, 0, 0], [0, 0, 0], None, [], 0, 0, 0, 0
            subagent_list = []
            for k in ids:
                db = os.path.join(home, "conversations", k + ".db")
                ki = summ.get(k) or {}
                ktot, kctx, kwin, kmodel, kgens = [0, 0, 0], 0, 0, None, 0
                if os.path.exists(db):
                    st = cache.setdefault("agy:" + k, {})
                    AGY_USED.add("agy:" + k)
                    try:
                        agy_scan(db, st)
                    except Exception as e:
                        print(f"agy {k}: {e}", file=sys.stderr)
                    else:
                        lui = ki.get("lui", -1)
                        for idx in sorted(st["rows"], key=int):
                            i, o, cr, c, w, step, m = st["rows"][idx]
                            if not (i or o or cr):
                                continue
                            gens += 1
                            kgens += 1
                            tot = [tot[0] + i, tot[1] + o, tot[2] + cr]
                            ktot = [ktot[0] + i, ktot[1] + o, ktot[2] + cr]
                            kmodel, kctx, kwin = m or kmodel, c or kctx, w or kwin
                            if k == cid:
                                if step > lui:
                                    turn = [turn[0] + i, turn[1] + o, turn[2] + cr]
                                model, ctx, win = m or model, c or ctx, w or win
                                base = base or c
                                hist = (hist + [c])[-24:]
                if k != cid and not ki.get("killed"):
                    cst = ki.get("status") or ""
                    km = ki.get("mtime") or 0
                    if "WAITING" in cst:
                        sub_st = "blocked"
                    elif cst == "CASCADE_RUN_STATUS_RUNNING" or (ki.get("not_fully_idle") and km and now_ms - km < 30000):
                        sub_st = "working"
                    else:
                        sub_st = "idle"
                    if sub_st in ("working", "blocked"):
                        subagent_list.append({
                            "id": k,
                            "name": ki.get("agent_name") or ki.get("title") or "subagent",
                            "title": ki.get("title") or ki.get("agent_name") or "",
                            "status": sub_st,
                            "model": kmodel or model,
                            "in": ktot[0],
                            "out": ktot[1],
                            "cache_read": ktot[2],
                            "ctx": kctx,
                            "window": kwin or win or None,
                            "turns": kgens,
                            "steps": ki.get("steps") or 0,
                            "mtime": km or None,
                        })
            subagent_list.sort(key=lambda x: (0 if x["status"] == "blocked" else 1, -(x["mtime"] or 0)))
            if not gens and not info:
                continue
            m = model or "gemini"
            out.append({"agent": "agy", "cache_key": "agy:" + cid, "pid": None, "session": cid, "cwd": cwd,
                        "started": None, "mtime": mtime,
                        "account": {"kind": "plan", "label": "GOOGLE", "email": None, "org": "GOOGLE"},
                        "in": tot[0], "out": tot[1], "cache_read": tot[2], "cache_write": 0,
                        "turn": {"in": turn[0], "out": turn[1], "cr": turn[2], "cw": 0, "by": {m: turn + [0, 0]}},
                        "turns": gens, "tools": None, "model": model, "ctx": ctx, "base": base, "hist": hist,
                        "tool": None, "by_model": {m: tot + [0, 0]}, "window": win or None, "plan": None,
                        "title": info.get("title"), "config": {"mcp": [], "hooks": [], "plugins": []},
                        "subagents": len(ids) - 1, "subagent_list": subagent_list})
    return out


def claude_subagents(tp):
    """Active in-process Claude Code subagents under <session>/subagents/agent-*.jsonl."""
    if not tp:
        return []
    sdir = os.path.join(os.path.splitext(tp)[0], "subagents")
    if not os.path.isdir(sdir):
        return []
    now = time.time()
    active = []
    for jp in glob.glob(os.path.join(sdir, "agent-*.jsonl")):
        try:
            mt = os.path.getmtime(jp)
        except OSError:
            continue
        if now - mt > 90:
            continue
        base = os.path.splitext(jp)[0]
        meta = read_json(base + ".meta.json")
        if meta.get("finished") is True:
            continue
        aid = os.path.basename(base).removeprefix("agent-")
        active.append({
            "id": aid,
            "name": meta.get("agentType") or "subagent",
            "title": meta.get("description") or "",
            "status": "working",
            "model": meta.get("model"),
            "in": 0,
            "out": 0,
            "cache_read": 0,
            "ctx": 0,
            "window": None,
            "turns": 0,
            "steps": 0,
            "mtime": int(mt * 1000),
        })
    active.sort(key=lambda x: -(x["mtime"] or 0))
    return active


def parse_args(argv):
    """(since, extra roots). An unknown or missing cursor counts as none: every kept event is printed."""
    since, rest, i = 0, [], 0
    while i < len(argv):
        if argv[i] == "--since":
            try:
                since = int(argv[i + 1])
            except (IndexError, ValueError):
                since = 0
            i += 2
            continue
        rest.append(argv[i])
        i += 1
    return since, rest


def add_events(flow, found):
    """New events get the next sequence numbers, oldest first; ones already kept (a transcript read again) are skipped."""
    known = {e["id"] for e in flow["events"]}
    for ev in sorted(found, key=lambda e: e["ts"]):
        if ev["id"] in known:
            continue
        flow["seq"] += 1
        ev["seq"] = flow["seq"]
        flow["events"].append(ev)
        known.add(ev["id"])
    flow["events"] = sorted(flow["events"], key=lambda e: (e["ts"], e["seq"]))[-FLOW_KEEP:]


def main():
    cache = load_cache()
    flow = cache.pop(FLOW, None)
    if not isinstance(flow, dict) or flow.get("v") != VERSION:
        # keep counting from the old cursor, so a reader's --since never points past the new events
        flow = {"v": VERSION, "seq": flow.get("seq", 0) if isinstance(flow, dict) else 0, "events": []}
    found = []
    out = []
    since, extra = parse_args(sys.argv[1:])
    # Native root (~/.claude) plus any distinct extra roots given as arguments
    # (e.g. /mnt/c/Users/<you>/.claude when running inside WSL). Deduplicate by real path
    # so passing ~/.claude redundantly never scans native sessions twice.
    roots = [(CLAUDE, True)]
    seen_roots = {os.path.normcase(os.path.realpath(CLAUDE))}
    for r in extra:
        if os.path.isdir(r):
            rk = os.path.normcase(os.path.realpath(r))
            if rk not in seen_roots:
                seen_roots.add(rk)
                roots.append((r, False))
    entries = [(root, native, p) for root, native in roots for p in glob.glob(os.path.join(root, "sessions", "*.json"))]
    for root, native, p in entries:
        try:
            with open(p, encoding="utf-8") as f:
                s = json.load(f)
        except Exception:
            continue
        pid, sid, cwd = s.get("pid"), s.get("sessionId"), s.get("cwd")
        if not (pid and sid and cwd):
            continue
        if native and not pid_alive(pid):
            continue  # other roots' pids live in another OS: judged by transcript age below
        tp = transcript_path(root, cwd, sid)
        if not native and (not tp or time.time() - os.path.getmtime(tp) > 2 * 86400):
            continue
        st = cache.setdefault(sid, zero())
        mtime = None
        if tp:
            try:
                scan(tp, st, sid, found)
                mtime = int(os.path.getmtime(tp) * 1000)
            except Exception as e:
                print(f"scan {sid}: {e}", file=sys.stderr)
        # Pinned on first sight: a later /login must not relabel a session that is already running.
        if not st.get("account"):
            st["account"] = account_of(native, root, pid, cwd)
        out.append({"agent": "claude", "pid": pid, "account": st.get("account"), "session": sid, "cwd": cwd, "started": s.get("startedAt"),
                    "mtime": mtime, "in": st["in"], "out": st["out"], "cache_read": st["cr"],
                    "cache_write": st["cw"], "turn": st["turn"], "turns": st["turns"], "tools": st["tools"],
                    "model": st["model"], "ctx": st["ctx"], "base": st["base"], "hist": st["hist"], "tool": st["tool"], "by_model": st["cost_by_model"],
                    "title": st.get("custom") or st.get("title"), "config": config_of(native, root, cwd),
                    "subagent_list": claude_subagents(tp)})
    # Codex: its home sits next to each Claude config folder (~/.codex beside ~/.claude), on either OS.
    homes = []
    for root, _ in roots:
        h = os.path.join(os.path.dirname(root.rstrip("/\\")), ".codex")
        if os.path.isdir(os.path.join(h, "sessions")) and os.path.normcase(os.path.realpath(h)) not in {os.path.normcase(os.path.realpath(x)) for x in homes}:
            homes.append(h)
    out += codex_sessions(homes, cache, found)
    # Antigravity CLI: its home is ~/.gemini/antigravity-cli beside each Claude config folder.
    agy_homes = []
    for root, _ in roots:
        h = os.path.join(os.path.dirname(root.rstrip("/\\")), ".gemini", "antigravity-cli")
        if os.path.isdir(h) and os.path.normcase(os.path.realpath(h)) not in {os.path.normcase(os.path.realpath(x)) for x in agy_homes}:
            agy_homes.append(h)
    out += agy_sessions(agy_homes, cache)
    # forget sessions that are gone (an agy session's per-conversation caches are kept while it is listed)
    live = {o.get("cache_key") or o["session"] for o in out}
    live |= AGY_USED
    for k in list(cache):
        if k not in live:
            del cache[k]
    add_events(flow, found)
    cache[FLOW] = flow
    save_cache(cache)
    events = [e for e in flow["events"] if e["seq"] > since]
    print(json.dumps({"now": int(time.time() * 1000), "sessions": out, "events": events, "cursor": str(flow["seq"])}))


if __name__ == "__main__":
    main()
