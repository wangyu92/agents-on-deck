#!/usr/bin/env python3
"""Server for the Claude Code session status board.

It merges three data sources.
1. ~/.claude/sessions/*.json  : name, busy/idle, waitingFor, remote session ID (the registry the CLI writes)
2. ~/.cache/cc-board/*.json   : copies of the statusline JSON (context %, cost, plan limits, model, effort)
3. ~/.claude/projects/*/<id>.jsonl : end of the transcript (summary, last prompt, running tool, last reply)
"""
import base64, glob, gzip, hashlib, hmac, io, json, os, re, secrets, shlex, shutil, subprocess, sys, threading, time, unicodedata, uuid
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import quote, unquote

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # find sibling modules even under python -I
import transcript  # noqa: E402
import codex  # noqa: E402
import agy  # noqa: E402
import agyctl  # noqa: E402
import codexctl  # noqa: E402
import memory  # noqa: E402

import tokens  # noqa: E402
TOK = tokens.Tokens(os.path.join(os.path.expanduser("~"), ".cache", "cc-board", "tokens.state"))

SUM = None


def _load_summarizer():
    """Summaries are on only when the anthropic SDK and an API key are present and CCB_SUMMARY is not off.
    Importing the SDK is slow on some machines, so the server starts first and this runs in the background."""
    global SUM
    if SUMMARY_MODE == "off":
        print("summarizer off: CCB_SUMMARY=off", flush=True)
        return
    try:
        import summarizer
        SUM = summarizer.Summarizer(LANG)
        print("summarizer on", flush=True)
    except Exception as e:  # without the SDK or a key, run without summaries
        print("summarizer off:", repr(e)[:200], flush=True)



PUSH = None


def _load_push():
    """Notifications are on only when the cryptography package is present."""
    global PUSH
    try:
        import push
        PUSH = push.Push(os.path.join(SL_DIR, "push"), os.environ.get("CCB_PUSH_CONTACT", "").strip() or "mailto:cc-board@example.com")
    except Exception as e:
        print("notifications off:", repr(e)[:200], flush=True)
        return
    _watch()


HOME = os.path.expanduser("~")
SESS_DIR = os.path.join(HOME, ".claude", "sessions")
SL_DIR = os.path.join(HOME, ".cache", "cc-board")
PROJ_DIR = os.path.join(HOME, ".claude", "projects")
MEMORY = memory.Memory(PROJ_DIR, os.path.join(SL_DIR, "memory-trash"))
os.makedirs(SL_DIR, exist_ok=True)  # create the cache folder on first run
LANG = "ko" if os.environ.get("CCB_LANG", "en").strip().lower().startswith("ko") else "en"  # default screen language and summary language
HOST = os.environ.get("CCB_HOST", "127.0.0.1")


def _num(name, default):
    """Non-negative number from an environment variable, or the default if unset or invalid."""
    try:
        v = float(os.environ.get(name, "").strip() or default)
        return v if v >= 0 else default
    except ValueError:
        print("%s is not a number, using %s" % (name, default), flush=True)
        return default


# Timing settings (see .env.example). The screen gets the same values through CONFIG.
DONE_MIN = _num("CCB_DONE_MIN", 120)          # "just finished" lasts this long after a session ends
OLD_HOURS = _num("CCB_OLD_HOURS", 24)         # idle sessions older than this move to the last section
REMIND_MIN = _num("CCB_REMIND_MIN", 5)        # chime again this often while a session needs you (0 = once)
POLL_SEC = max(1, _num("CCB_POLL_SEC", 3))    # screen refresh interval
PUSH_DONE_MIN = _num("CCB_PUSH_DONE_MIN", 1)  # notify about a finished turn only if it took at least this long
AGENT_STALE_MIN = _num("CCB_AGENT_STALE_MIN", 30)  # a subagent with no activity this long counts as finished
DONE_MS = DONE_MIN * 60 * 1000
NEW_CWD = os.environ.get("CCB_NEW_CWD", "").strip() or HOME  # where new Codex and agy chats from the board work
# Message box in the chat view: types text into a session's tmux pane. off (default) | local (only direct connections,
# not through a reverse proxy) | on (anyone with the key). The session acts on the text, so keep it off unless needed.
SEND_MODE = os.environ.get("CCB_SEND", "off").strip().lower()
if SEND_MODE not in ("off", "local", "on"):
    sys.exit("CCB_SEND must be off, local, or on (got %r)" % SEND_MODE)
if SEND_MODE != "off" and not os.path.isdir("/proc/self"):  # sessions, tmux sockets and agy are all found through /proc
    print("send disabled: no /proc", flush=True)
    SEND_MODE = "off"
# Summaries: auto (default) when ~/.config/anthropic/api_key exists, on (ANTHROPIC_API_KEY also counts), off
SUMMARY_MODE = os.environ.get("CCB_SUMMARY", "").strip().lower() or "auto"
if SUMMARY_MODE not in ("auto", "on", "off"):
    sys.exit("CCB_SUMMARY must be auto, on, or off (got %r)" % SUMMARY_MODE)
# on: summarize every finished turn of every live session ahead of time (paid calls for chats nobody opens)
PREWARM = os.environ.get("CCB_SUMMARY_PREWARM", "off").strip().lower() == "on"
# With sending on, starting new chats and ending sessions can each be turned off on their own
NEW_ON = os.environ.get("CCB_NEW", "on").strip().lower() != "off"
END_ON = os.environ.get("CCB_END", "on").strip().lower() != "off"
# Names of the four card colours (teal, violet, pink, green), comma-separated; empty keeps the screen language's defaults
MARK_NAMES = [x.strip()[:20] for x in os.environ.get("CCB_MARK_NAMES", "").split(",")][:4] if os.environ.get("CCB_MARK_NAMES", "").strip() else None
CONFIG = json.dumps({"newDir": os.path.basename(NEW_CWD.rstrip("/")) or NEW_CWD, "send": SEND_MODE != "off", "newOn": NEW_ON, "endOn": END_ON, "markNames": MARK_NAMES, "doneMin": DONE_MIN, "oldHours": OLD_HOURS, "remindMin": REMIND_MIN, "pollSec": POLL_SEC})
PORT = int(os.environ.get("CCB_PORT", "8791"))
HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
    "/sw.js": ("sw.js", "text/javascript; charset=utf-8"),
    "/icon-180.png": ("icon-180.png", "image/png"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
    "/keepawake.mp4": ("keepawake.mp4", "video/mp4"),
}

# Access key. CCB_AUTH decides when the key is required.
#   always (default): every /api/ request needs the key.
#   local: direct connections from localhost need no key. A request carrying X-Real-IP or
#          X-Forwarded-For (set by a reverse proxy) still needs it, even from localhost.
#          Meant for a browser on the same machine or a tunnel that hands connections to
#          localhost (such as Tailscale userspace). Use it only if your proxy always sets one of those headers.
#   off: never ask for a key. Only on a network you trust.
AUTH_MODE = os.environ.get("CCB_AUTH", "always").strip().lower()
if AUTH_MODE not in ("always", "local", "off"):
    sys.exit("CCB_AUTH must be always, local, or off (got %r)" % AUTH_MODE)
KEY_FILE = os.path.join(HOME, ".config", "cc-board", "key")
FAIL_MAX, FAIL_WIN, BLOCK_SEC = 10, 600, 900
_fails = {}    # ip -> [failure times]
ACCESS_LOG = os.path.join(HOME, ".cache", "cc-board", "access.log")
_sec_events = []  # (time, kind) for the last 24 hours, for the warning at the bottom of the screen


def _log_access(kind, ip, ua):
    """Log a failed request (no key, wrong key, blocked)."""
    now = time.time()
    if kind != "nokey":
        _sec_events.append((now, kind))
    del _sec_events[: len([e for e in _sec_events if now - e[0] > 86400])]
    try:
        with open(ACCESS_LOG, "a", encoding="utf-8") as fh:
            fh.write("%s\t%s\t%s\t%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), kind, ip, (ua or "")[:120]))
    except OSError:
        pass


def _load_sec_events():  # reload from the log so the 24-hour warning survives restarts
    try:
        with open(ACCESS_LOG, encoding="utf-8") as fh:
            lines = fh.readlines()[-2000:]
    except OSError:
        return
    now = time.time()
    for line in lines:
        p = line.split("\t")
        if len(p) < 2 or p[1] == "nokey":
            continue
        try:
            t = time.mktime(time.strptime(p[0], "%Y-%m-%d %H:%M:%S"))
        except ValueError:
            continue
        if now - t < 86400:
            _sec_events.append((t, p[1]))


_load_sec_events()


def sec_summary():
    now = time.time()
    ev = [k for t, k in _sec_events if now - t < 86400]
    return {"badKey": ev.count("badkey"), "blocked": ev.count("blocked")}
_blocked = {}  # ip -> time the block ends


def load_key():
    if not os.path.exists(KEY_FILE):
        os.makedirs(os.path.dirname(KEY_FILE), exist_ok=True)
        fd = os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(secrets.token_urlsafe(24) + "\n")
    with open(KEY_FILE, encoding="utf-8") as fh:
        return fh.read().strip()


KEY = load_key()

_tcache = {}   # path -> (mtime, size, info)
_jsonl_path = {}  # sessionId -> path


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _load(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None


AGENT_STALE = AGENT_STALE_MIN * 60  # CCB_AGENT_STALE_MIN


def running_agents(jp):
    """Number of subagents running now.
    Regular agents: running unless subagents/agent-*.meta.json has finished == true.
    Workflow agents: running if workflows/wf_*/journal.jsonl has a started entry but no result.
    Only agents whose jsonl changed within CCB_AGENT_STALE_MIN count, to skip agents left behind by a crashed session."""
    sub = os.path.join(jp[:-len(".jsonl")], "subagents")
    now, n = time.time(), 0
    for f in glob.glob(os.path.join(sub, "agent-*.jsonl")):
        try:
            if now - os.path.getmtime(f) > AGENT_STALE:
                continue
            with open(f[:-len(".jsonl")] + ".meta.json") as m:
                if json.load(m).get("finished") is not True:
                    n += 1
        except (OSError, ValueError):
            pass
    for wf in glob.glob(os.path.join(sub, "workflows", "wf_*")):
        fresh = set()
        for f in glob.glob(os.path.join(wf, "agent-*.jsonl")):
            try:
                if now - os.path.getmtime(f) <= AGENT_STALE:
                    fresh.add(os.path.basename(f)[len("agent-"):-len(".jsonl")])
            except OSError:
                pass
        if not fresh:
            continue
        started, ended = set(), set()
        try:
            with open(os.path.join(wf, "journal.jsonl")) as j:
                for line in j:
                    try:
                        d = json.loads(line)
                    except ValueError:
                        continue
                    a = d.get("agentId")
                    if a:
                        (started if d.get("type") == "started" else ended).add(a)
        except OSError:
            continue
        n += len((started - ended) & fresh)
    return n


def _find_jsonl(sid):
    p = _jsonl_path.get(sid)
    if p and os.path.exists(p):
        return p
    hits = glob.glob(os.path.join(PROJ_DIR, "*", sid + ".jsonl"))
    if hits:
        _jsonl_path[sid] = os.path.realpath(hits[0])  # one name per file, even if a project folder is also a symlink
        return _jsonl_path[sid]
    return None


def _transcript(path):
    st = os.stat(path)
    c = _tcache.get(path)
    if c and c[0] == st.st_mtime and c[1] == st.st_size:
        return c[2], st.st_mtime
    info = transcript.summarize(path)
    _tcache[path] = (st.st_mtime, st.st_size, info)
    return info, st.st_mtime


# API balance: the user writes the Console balance once (balance.json), and the board subtracts summary costs since then.
# There is no balance API, so this is an estimate. Spending with the same key elsewhere is not counted.
BAL_FILE = os.path.join(SL_DIR, "balance.json")
SUM_LOG = os.path.join(SL_DIR, "summary.log")
PRICE = {"claude-opus-5-5": (4, 20), "claude-opus-5": (5, 25), "claude-opus-4-8": (5, 25),
         "claude-sonnet-5-5": (2, 10), "claude-haiku-5-5": (0.1, 0.5)}  # $ per 1M input, output tokens
_api_cache = {"key": None, "val": None}


def api_money():
    try:
        key = (os.path.getmtime(BAL_FILE), os.path.getmtime(SUM_LOG) if os.path.exists(SUM_LOG) else 0)
    except OSError:
        return None
    if _api_cache["key"] == key:
        return _api_cache["val"]
    b = _load(BAL_FILE) or {}
    since, today = b.get("at", ""), time.strftime("%Y-%m-%d")
    spent = spent_today = 0.0
    n = 0
    try:
        with open(SUM_LOG, encoding="utf-8") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                u = d.get("usage")
                if not u:
                    continue
                pi, po = PRICE.get(u.get("model"), (5, 25))
                c = (u.get("in", 0) * pi + u.get("out", 0) * po) / 1e6
                if d.get("t", "") > since:
                    spent += c
                if d.get("t", "").startswith(today):
                    spent_today += c
                    n += 1
    except OSError:
        pass
    val = {"balance": round(b["balance"] - spent, 2) if isinstance(b.get("balance"), (int, float)) else None,
           "today": round(spent_today, 3), "todayCalls": n, "baseAt": since}
    _api_cache.update(key=key, val=val)
    return val


def _proc_kb(path, keys):
    out = {}
    try:
        with open(path) as fh:
            for line in fh:
                k, _, v = line.partition(":")
                if k in keys:
                    out[k] = int(v.split()[0])
    except (OSError, ValueError):
        pass
    return out


def nas_memory():
    """Host memory and swap usage (Linux /proc). Inside the container /proc/meminfo still shows the host."""
    m = _proc_kb("/proc/meminfo", ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree"))
    if not m.get("MemTotal"):
        return None
    used = m["MemTotal"] - m.get("MemAvailable", 0)
    st = m.get("SwapTotal", 0)
    return {"pct": round(used * 100 / m["MemTotal"]), "usedGB": round(used / 1048576, 1),
            "totalGB": round(m["MemTotal"] / 1048576, 1),
            "swapPct": round((st - m.get("SwapFree", 0)) * 100 / st) if st else 0}


def host_disk():
    """Use of the disk that holds ~/.claude. The folder is a bind mount, so the container sees the host's numbers."""
    try:
        d = shutil.disk_usage(os.path.join(HOME, ".claude"))
    except OSError:
        return None
    if not d.used + d.free:
        return None
    return {"pct": round(d.used * 100 / (d.used + d.free)), "freeGB": round(d.free / 1073741824, 1)}


_CPU = {"prev": None, "pct": None}


def nas_cpu():
    """Host CPU use since the last call (Linux /proc/stat, which shows the host inside the container too),
    plus the 1-minute load average and core count."""
    try:
        with open("/proc/stat") as fh:
            v = [int(x) for x in fh.readline().split()[1:]]
        with open("/proc/loadavg") as fh:
            load = float(fh.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None
    idle, total, now = v[3] + (v[4] if len(v) > 4 else 0), sum(v[:8]), time.time()  # idle includes iowait
    prev = _CPU["prev"]
    if prev is None or now - prev[2] >= 2:  # a gap under 2 s is too short to be a fair reading
        if prev and total > prev[1]:
            _CPU["pct"] = round(100 * (1 - (idle - prev[0]) / (total - prev[1])))
        _CPU["prev"] = (idle, total, now)
    return {"pct": _CPU["pct"], "load": round(load, 1), "cores": os.cpu_count()}


def _ms(v):
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        try:
            from datetime import datetime
            return datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp() * 1000
        except ValueError:
            return None
    return None


def _wants_summary(s):
    """Summarize only cards whose body is shown (needs you, just finished)."""
    if s.get("waitingFor") or s.get("status") == "waiting":
        return True
    t = _ms(s.get("lastReplyAt")) or _ms(s.get("since"))
    return not s.get("fresh", True) and s.get("status") == "idle" and t is not None and time.time() * 1000 - t < DONE_MS


_SID = re.compile(r"^[A-Za-z0-9-]{8,64}$")


def _live_ids():
    return set(_live_status())


# Other agents, read from their own files and shown read only: {"agent": name, "mod": reader module}
OTHERS = {"codex": codex, "agy": agy}
_OTHER = [0.0, []]
_OTHER_LOCK = threading.Lock()


def _agy_remote():
    try:
        return agyctl.remote_instance()
    except Exception:
        return None


def _codex():
    """Recent Codex and agy threads ({"id", "path", "info", "agent"}), shared for two seconds.
    Empty for an agent that is not installed."""
    with _OTHER_LOCK:
        if time.time() - _OTHER[0] > 2:
            out = []
            for name, mod in OTHERS.items():
                try:
                    ts = mod.threads(OLD_HOURS)
                    if mod is agy:  # a job the board started is working, whatever the file shows yet
                        run, done = agyctl.running_ids(), agyctl.ended()
                        for t in ts:
                            # its job is over and wrote nothing after: agy was stopped mid-step, so the turn is over too
                            end, err = done.get(t["id"], (0, None))
                            if t["id"] not in run and end and t["info"]["lastWriteAt"] <= end * 1000 + 2000:
                                if t["info"]["status"] == "busy":
                                    t["info"] = dict(t["info"], status="idle", error=t["info"].get("error") or "stopped")
                                if err and err != "stopped":  # the last message from the board did not go in
                                    t["info"] = dict(t["info"], error=str(err)[:200])
                            if t["id"] in run and t["info"]["status"] != "busy":
                                t["info"] = dict(t["info"], status="busy", turnStartedAt=t["info"].get("turnStartedAt") or agy._iso(t["info"]["lastWriteAt"] // 1000))
                    hid = _hidden()  # ended from the board, and nothing written since
                    out += [dict(t, agent=name) for t in ts if hid.get(t["id"], -1) < t["info"]["lastWriteAt"]]
                except Exception as e:  # keep the board working if their file format changes
                    print(name + ":", repr(e)[:200], flush=True)
            _OTHER[:] = [time.time(), out]
        return _OTHER[1]


def _other_limits():
    out = {}
    for name, mod in OTHERS.items():
        try:
            out[name] = mod.limits()
        except Exception as e:
            print(name + " limits:", repr(e)[:200], flush=True)
    return out


def _other(sid):
    """(reader module, path) of a Codex or agy thread, or (None, None)."""
    t = next((t for t in _codex() if t["id"] == sid), None)
    return (OTHERS[t["agent"]], t["path"]) if t else (None, None)


_AGY_AT = [0.0]


def _agy_bin():
    """Shell text for the agy binary on the host: CCB_AGY_BIN, else whatever the tmux server's PATH finds (may be empty)."""
    return shlex.quote(agyctl.BIN) if agyctl.BIN else "$(command -v agy)"


def _agy_usage():  # runs on the host, so only with sending on (CCB_SEND=off runs nothing there)
    """Run `agy usage --json` on the host every 10 minutes while agy threads are on the board. It needs agy's own
    sign-in, which the container does not have, so it runs through tmux like the side chat."""
    if SEND_MODE == "off":
        return
    if not any(t["agent"] == "agy" for t in _codex()) or time.time() - _AGY_AT[0] < 600:
        return
    _AGY_AT[0] = time.time()
    tmux, _ = _side_runner(None)
    if not tmux:
        return
    d = shlex.quote(agy.SCRATCH)
    cmd = ('mkdir -p %s && A=%s && [ -n "$A" ] && TMPDIR=%s timeout 60 "$A" usage --json '
           '> %s/usage.tmp 2>/dev/null && mv %s/usage.tmp %s/usage.json' % (d, _agy_bin(), d, d, d, d))
    try:
        tmux("run-shell", "-b", "-c", HOME, cmd)
    except (subprocess.SubprocessError, OSError) as e:
        print("agy usage:", repr(e)[:200], flush=True)


_MODELS_AT, _MODELS = [0.0, 0.0], [None]
_EFF_RE = re.compile(r"^(.*)-(none|low|medium|high|xhigh|max)$")


def _agy_models_refresh():
    """`agy models` on the host every 6 hours, for the model menu of agy chats (jobs also save the list they see)."""
    if SEND_MODE == "off":
        return
    if not agy.installed() or time.time() - _MODELS_AT[1] < 6 * 3600:
        return
    _MODELS_AT[1] = time.time()
    tmux, _ = _side_runner(None)
    if not tmux:
        return
    d = shlex.quote(agy.SCRATCH)
    cmd = ('mkdir -p %s && A=%s && [ -n "$A" ] && TMPDIR=%s timeout 60 "$A" models '
           '> %s/models.tmp 2>/dev/null && mv %s/models.tmp %s/models.txt' % (d, _agy_bin(), d, d, d, d))
    try:
        tmux("run-shell", "-b", "-c", HOME, cmd)
    except (subprocess.SubprocessError, OSError) as e:
        print("agy models:", repr(e)[:200], flush=True)


def _agy_models():
    """[{"id", "name", "efforts": {effort: model id}}] from what agy listed last. agy's model ids carry the effort."""
    flat = []
    try:
        with open(os.path.join(agy.SCRATCH, "models.json"), encoding="utf-8") as fh:
            flat = [(m["modelId"], m["name"]) for m in json.load(fh) if m.get("modelId") and m.get("name")]
    except (OSError, ValueError, KeyError, TypeError):
        try:
            with open(os.path.join(agy.SCRATCH, "models.txt"), encoding="utf-8") as fh:
                flat = [tuple(ln.rstrip("\n").split("\t", 1)) for ln in fh if "\t" in ln]
        except OSError:
            pass
    out = {}
    for mid, name in flat:
        m = _EFF_RE.match(mid)
        base, eff = (m.group(1), m.group(2)) if m else (mid, "")
        e = out.setdefault(base, {"id": base, "name": re.sub(r"\s*\([^)]*\)$", "", name) if m else name, "efforts": {}, "names": {}})
        e["efforts"][eff] = mid
        e["names"][name] = eff
    return list(out.values())


def agent_models():
    """Model menus for Codex and agy chats: {"codex": [...], "agy": [...]}, refreshed every 30 minutes."""
    if _MODELS[0] is not None and time.time() - _MODELS_AT[0] < 1800:
        return _MODELS[0]
    _MODELS_AT[0] = time.time()
    res = {}
    try:
        res["codex"] = [{"id": m["id"], "name": m.get("displayName") or m["id"], "default": bool(m.get("isDefault")),
                         "defaultEffort": m.get("defaultReasoningEffort"),
                         "efforts": {e["reasoningEffort"]: m["id"] for e in m.get("supportedReasoningEfforts") or []}}
                        for m in codexctl.models() if not m.get("hidden")]
    except (codexctl.CodexError, OSError) as e:
        print("codex models:", repr(e)[:200], flush=True)
        _MODELS_AT[0] = time.time() - 1500  # try again in 5 minutes
    res["agy"] = _agy_models()
    if not res["agy"]:
        _MODELS_AT[0] = min(_MODELS_AT[0], time.time() - 1740)  # the list is on its way: look again in a minute
    _MODELS[0] = res
    return res


def _pick(agent, model, effort):
    """A model and effort the page asked for, checked against the menu: (model, effort) for Codex, (model id, None)
    for agy. ("", None) when nothing valid was asked."""
    model, effort = str(model or "")[:80], str(effort or "")[:20]
    for m in (agent_models().get(agent) or []):
        if m["id"] != model:
            continue
        if agent == "agy":
            return m["efforts"].get(effort) or m["efforts"].get("high") or next(iter(m["efforts"].values())), None
        return model, effort if effort in m["efforts"] else None
    return "", None


def _live_status():
    """{session id: registry status} for sessions whose process is alive."""
    st = {}
    for f in glob.glob(os.path.join(SESS_DIR, "*.json")):
        d = _load(f)
        if d and isinstance(d.get("pid"), int) and alive(d["pid"]) and d.get("sessionId") not in _SIDE_IDS:
            st[d.get("sessionId")] = d.get("status")
    for t in _codex():
        st[t["id"]] = t["info"]["status"]
    return st


def _clip(text, n):
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "\u2026"


def _prewarm_flows():
    """Summarize finished turns of every live session ahead of time, so the chat view opens with summaries ready.
    Runs at low priority behind an open chat view; each turn is summarized once and cached."""
    time.sleep(10)
    while True:
        try:
            if SUM:
                live = _live_status()
                jobs = [(sid, _find_jsonl(sid)) for sid in live if sid]
                jobs = [(sid, jp) for sid, jp in jobs if jp]
                jobs.sort(key=lambda x: -os.path.getmtime(x[1]))  # recently active sessions first
                for sid, jp in jobs:
                    ts = transcript.turns(jp)
                    for t in reversed(ts[:-1] if live[sid] == "busy" else ts):
                        SUM.flow(sid, t["prompt"], t["replies"], prio=1)
        except Exception as e:
            print("prewarm:", repr(e)[:200], flush=True)
        time.sleep(20)


def flow(sid, jp, busy, read=transcript.turns):
    """The session as a list of request/result pairs. Finished turns are summarized by the API (cached);
    the running turn and turns still waiting for a summary show shortened original text."""
    out = []
    ts = read(jp)
    if SUM:  # queue the newest turns first
        for t in reversed(ts[:-1] if busy else ts):
            SUM.flow(sid, t["prompt"], t["replies"])
    for i, t in enumerate(ts):
        running = busy and i == len(ts) - 1
        r = SUM.flow(sid, t["prompt"], t["replies"]) if SUM and not running else None
        item = {"at": t["at"], "tools": t["tools"], "running": running, "done": bool(r), "notice": t.get("notice", False)}
        if r:
            item["ask"], item["res"] = r
        else:
            m = re.search(r"<summary>(.*?)</summary>", t["prompt"], re.S) if item["notice"] else None
            item["ask"] = _clip(m.group(1) if m else t["prompt"], 120)
            item["res"] = _clip(t["replies"][-1], 160) if t["replies"] else ""
        out.append(item)
    return out


def _ppid(pid):
    try:
        with open("/proc/%d/stat" % pid) as fh:
            return int(fh.read().rsplit(")", 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        return 0


def _descends(pid, target):
    """True if pid is the pane's process or runs under it (claude is often started by a wrapper or shell)."""
    for _ in range(6):
        if pid == target:
            return True
        if pid <= 1:
            return False
        pid = _ppid(pid)
    return False


def _tmux_socket(pid):
    """Path of the tmux socket the session runs in, taken from its own environment. In the container the host's
    folders are reached through /proc/<pid>/root, so no socket folder has to be mounted."""
    try:
        with open("/proc/%d/environ" % pid, "rb") as fh:
            env = dict(x.split(b"=", 1) for x in fh.read().split(b"\0") if b"=" in x)
    except OSError:
        return None
    sock = env.get(b"TMUX", b"").decode("utf-8", "replace").split(",")[0]
    if not sock.startswith("/"):
        return None
    return _host_path(pid, sock)


def _host_path(pid, path):
    """Where this process can open a path as process pid sees it, or None. Links are followed by hand: an absolute link
    under /proc/<pid>/root would otherwise lead back into the container."""
    root, done, todo = "/proc/%d/root" % pid, "", [x for x in path.split("/") if x]
    try:
        for _ in range(200):
            if not todo:
                break
            x = todo.pop(0)
            if x == ".":
                continue
            if x == "..":
                done = done.rpartition("/")[0]
                continue
            if os.path.islink(root + done + "/" + x):
                link = os.readlink(root + done + "/" + x)
                done, todo = "" if link.startswith("/") else done, [y for y in link.split("/") if y] + todo
            else:
                done += "/" + x
        if not todo and os.path.exists(root + done):
            return root + done
    except OSError:
        pass
    return path if os.path.exists(path) else None


# Pictures, sound, video and files in the chat view. <img>, <video> and links cannot send the access key, so each address
# carries its own signature. It covers one item of one session and works for one to two days.
INLINE = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif", "webp": "image/webp", "avif": "image/avif",
          "svg": "image/svg+xml", "mp3": "audio/mpeg", "m4a": "audio/mp4", "aac": "audio/aac", "wav": "audio/wav", "ogg": "audio/ogg",
          "opus": "audio/ogg", "flac": "audio/flac", "mp4": "video/mp4", "m4v": "video/mp4", "mov": "video/quicktime", "webm": "video/webm",
          "pdf": "application/pdf", "html": "text/html; charset=utf-8", "htm": "text/html; charset=utf-8",
          **{x: "text/plain; charset=utf-8" for x in ("txt", "md", "csv", "tsv", "json", "log", "py", "js", "css", "sh", "yml", "yaml", "tex", "c", "h")}}


# Office files are shown as PDF pages. The conversion is a program of the user's own, ~/.config/cc-board/office2pdf IN OUT.pdf,
# run on the host like the agy jobs (docs/office2pdf.example uses LibreOffice). Without it these files can only be downloaded.
OFFICE_CMD = os.path.join(HOME, ".config", "cc-board", "office2pdf")
OFFICE_DIR = os.path.join(SL_DIR, "office")  # same path inside and outside the container
OFFICE = ("pptx", "ppt", "docx", "doc", "xlsx", "xls", "odt", "odp", "ods", "rtf", "hwp", "hwpx")
OFFICE_SECS = 55
_OFFICE_LOCK = threading.Lock()  # one conversion at a time


def _ext(name):
    return name.rpartition(".")[2].lower() if "." in name else ""


def _view(name):
    """How the page shows a file: image, audio, video, pdf, office (converted to PDF), html, md, text, or "" for download only."""
    e, t = _ext(name), _media_type(name)
    if e in OFFICE:
        return "office" if SEND_MODE != "off" and os.access(OFFICE_CMD, os.X_OK) else ""
    return "pdf" if e == "pdf" else "html" if e in ("html", "htm") else "md" if e == "md" else "" if t == "application/octet-stream" else t.split("/")[0]


def office_pdf(path, real):
    """The PDF made from an Office file, kept until UP_DAYS after its last use. None when it could not be made."""
    st = os.stat(real)
    base = os.path.join(OFFICE_DIR, hashlib.sha256(("%s %d %d" % (path, st.st_mtime_ns, st.st_size)).encode()).hexdigest()[:32])
    pdf, src, done = base + ".pdf", base + "." + _ext(path), base + ".done"
    with _OFFICE_LOCK:
        if os.path.isfile(pdf):
            os.utime(pdf)
            return pdf
        tmux, _ = _side_runner(None)
        if not tmux:
            return None
        os.makedirs(OFFICE_DIR, mode=0o700, exist_ok=True)
        try:
            shutil.copyfile(real, src)  # under a plain name: the file's own name never reaches a shell
            q = shlex.quote
            tmux("run-shell", "-b", "timeout %d %s %s %s > %s 2>&1 < /dev/null && mv %s %s; touch %s" % (
                OFFICE_SECS, q(OFFICE_CMD), q(src), q(base + ".tmp.pdf"), q(base + ".log"), q(base + ".tmp.pdf"), q(pdf), q(done)))
            end = time.time() + OFFICE_SECS + 3
            while time.time() < end and not os.path.exists(done):
                time.sleep(0.2)
        finally:
            for x in (src, done, base + ".tmp.pdf"):
                try:
                    os.remove(x)
                except OSError:
                    pass
        if os.path.isfile(pdf):
            return pdf
        print("office2pdf failed, see", base + ".log", flush=True)
        return None


def _media_type(name):
    return INLINE.get(name.rpartition(".")[2].lower(), "application/octet-stream")


def _media_sig(sid, ref, day):
    return hmac.new(KEY.encode(), ("media %s %s %d" % (sid, ref, day)).encode(), "sha256").hexdigest()[:40]


def _media_url(sid, ref):
    return "/api/media?id=%s&ref=%s&t=%s" % (sid, ref, _media_sig(sid, unquote(ref), time.time() // 86400))


def _pid_of(sid):
    return next((x["pid"] for x in map(_load, glob.glob(os.path.join(SESS_DIR, "*.json")))
                 if x and x.get("sessionId") == sid and isinstance(x.get("pid"), int) and alive(x["pid"])), None)


def _with_media(sid, jp, messages):
    """Chat items with an address for each picture and file. A file that is gone has no address."""
    out, pid = [], None
    for m in messages:
        if m.get("imgs"):
            m = dict(m, imgs=[_media_url(sid, r) for r in m["imgs"]])
        elif m["role"] == "file":
            pid, files = pid or _pid_of(sid), []
            for f in m["files"]:
                g = {"name": f["name"], "kind": _media_type(f["name"]).split("/")[0], "type": _media_type(f["name"]).split(";")[0], "view": _view(f["name"])}
                try:
                    got = transcript.media(jp, f["ref"])
                    real = _host_path(pid, got[1]) if got and pid else None
                    if real and os.path.isfile(real):
                        g.update(url=_media_url(sid, f["ref"]), size=os.path.getsize(real))
                except (OSError, ValueError):
                    pass
                files.append(g)
            m = dict(m, files=files)
        out.append(m)
    return out


_SEND_LOCK = threading.Lock()
_send_at = {}
_stop_at = {}


UP_DIR = os.path.join(SL_DIR, "uploads")  # pictures and files sent from the chat view; same path inside and outside the container
UP_MAX = 10_000_000
FILE_MAX = 50_000_000
UP_DAYS = 7
PICS_MAX = 6
_PIC_NAME = re.compile(transcript.PIC_NAME)


def save_picture(data):
    """Store an uploaded picture. Returns its file name, or None if it is not a JPEG or PNG."""
    ext = "jpg" if data[:3] == b"\xff\xd8\xff" else "png" if data[:8] == b"\x89PNG\r\n\x1a\n" else None
    if not ext:
        return None
    os.makedirs(UP_DIR, mode=0o700, exist_ok=True)
    name = "%s-%s.%s" % (time.strftime("%Y%m%d-%H%M%S"), os.urandom(8).hex(), ext)
    with os.fdopen(os.open(os.path.join(UP_DIR, name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as fh:
        fh.write(data)
    return name


def _is_file(name):
    """Whether an upload is a file that kept its own name. Pictures are only a stamp and .jpg or .png."""
    return name[32:33] == "-"


def save_file(stream, size, name):
    """Store an upload of any type, piece by piece. Returns its file name, or None if the upload broke off."""
    name = re.sub(r"[^\w.()+,-]+", "_", unicodedata.normalize("NFC", name.replace("\\", "/").rpartition("/")[2])) or "file"
    stem, dot, ext = name.rpartition(".")
    if not dot or len(ext) > 12:
        stem, dot, ext = name, "", ""
    while len((stem + dot + ext).encode()) > 180:  # file systems allow 255 bytes, and the stamp needs 33
        stem = stem[:-1]
    os.makedirs(UP_DIR, mode=0o700, exist_ok=True)
    name = "%s-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), os.urandom(8).hex(), stem + dot + ext)
    path, left = os.path.join(UP_DIR, name), size
    try:
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as fh:
            while left:
                part = stream.read(min(left, 1 << 18))
                if not part:
                    break
                fh.write(part)
                left -= len(part)
    except OSError:
        left = -1
        raise
    finally:
        if left and os.path.exists(path):
            os.remove(path)
    return None if left else name


def _picture_path(name):
    path = os.path.join(UP_DIR, name)
    return path if _PIC_NAME.fullmatch(name) and os.path.isfile(path) else None


_APP_NAME = re.compile(transcript.APP_NAME)


def _sent_path(name):
    """(path, own name) of something the user sent: an upload of the board, or "app/..." for one of the Claude app. Else None."""
    if name.startswith("app/"):
        path = os.path.join(HOME, ".claude", "uploads", name[4:])
        ok = _APP_NAME.fullmatch(name[4:]) and os.path.isfile(path) and not os.path.islink(path)
        return (path, name[4:].partition("/")[2][9:]) if ok else None
    path = _picture_path(name)
    return (path, name[33:] if _is_file(name) else name) if path else None


def sent_info(name):
    """What the page needs to open a file the user sent. The signed address is for this one file."""
    got = _sent_path(name)
    if not got:
        return None
    t = _media_type(got[1])
    return {"name": got[1], "kind": t.split("/")[0], "type": t.split(";")[0], "view": _view(got[1]), "size": os.path.getsize(got[0]), "url": _media_url("sent", quote(name, safe=""))}


def _clean_pictures():
    """Delete pictures, files and side chats older than UP_DAYS, checked every hour."""
    while True:
        try:
            for name in os.listdir(UP_DIR) if os.path.isdir(UP_DIR) else []:
                path = os.path.join(UP_DIR, name)
                if _PIC_NAME.fullmatch(name) and time.time() - os.path.getmtime(path) > UP_DAYS * 86400:
                    os.remove(path)
            for name in os.listdir(SIDE_DIR) if os.path.isdir(SIDE_DIR) else []:  # side chats after a week, files of answers left behind
                path, age = os.path.join(SIDE_DIR, name), time.time() - os.path.getmtime(os.path.join(SIDE_DIR, name))
                if age > (UP_DAYS * 86400 if name.endswith(".json") else SIDE_SECS * 2):
                    os.remove(path)
            for name in os.listdir(OFFICE_DIR) if os.path.isdir(OFFICE_DIR) else []:
                path = os.path.join(OFFICE_DIR, name)
                if time.time() - os.path.getmtime(path) > UP_DAYS * 86400:
                    os.remove(path)
        except OSError as e:
            print("pictures:", repr(e)[:200], flush=True)
        time.sleep(3600)


def _pane(sid):
    """(session record, function that runs tmux, pane id) of a live session. The last two are None outside tmux."""
    d = next((x for x in map(_load, glob.glob(os.path.join(SESS_DIR, "*.json")))
              if x and x.get("sessionId") == sid and isinstance(x.get("pid"), int) and alive(x["pid"])), None)
    pane = re.search(r"(%\d+)$", str(d.get("tmux") or "")) if d else None
    sock = _tmux_socket(d["pid"]) if pane else None
    if not sock:
        return d, None, None

    def tmux(*a, data=None):
        return subprocess.run(["tmux", "-S", sock, *a], input=data, capture_output=True, text=True, timeout=5, check=True).stdout.strip("\n")
    return d, tmux, pane.group(1)


def _pane_mode(d, tmux, pane):
    """"0", or another value in copy mode. None if the pane now belongs to something else (ids are reused)."""
    pane_pid, mode = tmux("display-message", "-p", "-t", pane, "#{pane_pid} #{pane_in_mode}").split()
    return mode if _descends(d["pid"], int(pane_pid)) else None


# Commands such as /model and /usage open a dialog in the terminal. The chat view shows it and can work its keys.
# Only for these dialogs: permission prompts and questions have other waitingFor values and stay in Claude.
DIALOG = "dialog open"
KEYS = ("Up", "Down", "Left", "Right", "Enter", "Escape", "s")  # s: "use this session only" in /model and /effort


def dialog_screen(sid):
    """Text of the open dialog, or None."""
    d, tmux, pane = _pane(sid)
    if not tmux or d.get("waitingFor") != DIALOG:
        return None
    try:
        if _pane_mode(d, tmux, pane) is None:
            return None
        lines = [x.rstrip() for x in tmux("capture-pane", "-p", "-t", pane).split("\n")]
    except (subprocess.SubprocessError, OSError, ValueError):
        return None
    top = max((i for i, x in enumerate(lines) if x.startswith("\u2594\u2594\u2594")), default=-1)  # the dialog's upper edge
    return "\n".join(lines[top + 1:]).strip("\n")


def send_key(sid, key):
    if key not in KEYS:
        return 400, "key"
    d, tmux, pane = _pane(sid)
    if not d:
        return 404, "gone"
    if not tmux:
        return 409, "notmux"
    if d.get("waitingFor") != DIALOG:
        return 409, "nodialog"
    with _SEND_LOCK:
        try:
            mode = _pane_mode(d, tmux, pane)
            if mode is None:  # the session names a pane that tmux no longer has
                return 409, "nopane"
            if mode != "0":
                tmux("send-keys", "-t", pane, "-X", "cancel")
            tmux("send-keys", "-t", pane, key)
        except (subprocess.SubprocessError, OSError, ValueError) as e:
            print("key:", repr(e)[:200], getattr(e, "stderr", ""), flush=True)
            return 500, "tmux"
    return 200, "sent"


# Model and effort are set through the /model and /effort dialogs, because only there can a choice be limited to this
# session ("s"); "/model opus" typed in full also changes the default for new sessions. Every step reads the screen first.
EFFORTS = ("low", "medium", "high", "xhigh", "max")
NAME_MAX = 60
_EDGE = "\u2594\u2594\u2594"


class _Stop(Exception):
    """Setting the model or effort stopped. The message is the code word for the screen."""


def _drive_dialog(tmux, pane, cmd, title, step):
    """Open cmd's dialog, call step(lines) until it returns None (done) and press the keys it returns."""
    def screen():
        return [x.rstrip() for x in tmux("capture-pane", "-p", "-t", pane).split("\n")]

    def dialog():
        lines = screen()
        top = max((i for i, x in enumerate(lines) if x.startswith(_EDGE)), default=None)
        return None if top is None else [x for x in lines[top + 1:] if x.strip()]

    def wait(ok, secs):
        end = time.time() + secs
        while time.time() < end:
            d = dialog()
            if ok(d):
                return d
            time.sleep(0.15)
        raise _Stop("nodlg")

    if dialog() is not None:
        raise _Stop("waiting")
    tmux("send-keys", "-t", pane, "-l", "--", cmd)
    time.sleep(0.4)
    box = [x for x in screen() if x.startswith("\u276f")]  # the input box; menu rows and dialogs are indented
    if not box or box[-1][1:].strip() != cmd:  # something was already typed there: take ours back
        tmux("send-keys", "-t", pane, "-N", str(len(cmd)), "BSpace")
        raise _Stop("draft")
    tmux("send-keys", "-t", pane, "Enter")
    try:
        d = wait(lambda d: d and d[0].strip() == title, 6)
        for _ in range(40):
            key = step(d)
            if key is None:
                break
            tmux("send-keys", "-t", pane, key)
            d = wait(lambda n, old=d: n and n[0].strip() == title and n != old, 3)  # one key at a time, each seen to work
        else:
            raise _Stop("nochoice")
        tmux("send-keys", "-t", pane, "s")  # this session only
        time.sleep(0.3)
        d = wait(lambda d: d is None or d[0].strip() != title, 4)
        if d and d[0].strip() == "Switch model?" and any(re.match(r"\s*\u276f 1\. Yes", x) for x in d):
            tmux("send-keys", "-t", pane, "Enter")
            wait(lambda d: d is None, 4)
        elif d:
            raise _Stop("nodlg")
    except _Stop:
        for _ in range(2):  # leave no dialog behind
            if dialog() is None:
                break
            tmux("send-keys", "-t", pane, "Escape")
            time.sleep(0.6)
        raise


# The /model list as Claude Code shows it, per Claude Code version: {version: {"at": when read, "rows": [{"name": "Opus 5.6",
# "sub": ""}, ...]}}. Read when the page asks (open, read, Escape) and kept for ROWS_AGE: the list also changes within a version.
ROWS_FILE = os.path.join(SL_DIR, "model-rows-2.cache")  # not .json: those files in SL_DIR are read as statusline data
ROWS_AGE = 6 * 3600
_ROWS = _load(ROWS_FILE) or {}


def _dialog_rows(lines):
    """({number: (name, note)}, number under the cursor or None, more above, more below) of a /model dialog. A short
    terminal shows only the rows around the cursor, with "more" lines. The note is the model a "Default" row stands for."""
    rows, cur = {}, None
    for x in lines:
        m = re.match(r"\s*(\u276f)?\s*(\d+)\.\s+(.*?)(?:\s{2,}(.*))?$", x)
        if m:
            name, rest = m.group(3).replace("\u2714", "").strip(), m.group(4) or ""
            rows[int(m.group(2))] = (name, rest.split(" \u00b7 ")[0].strip() if name.startswith("Default") and " \u00b7 " in rest else "")
            if m.group(1):
                cur = int(m.group(2))
    return rows, cur, any(re.match(r"\s*\u2191 \d+ more", x) for x in lines), any(re.match(r"\s*\u2193 \d+ more", x) for x in lines)


def _model_step(want, ver):
    """Moves to the row named want, scrolling a short dialog down and then up to find it. want None: reads the whole list
    and closes the dialog. Only a list seen from its first row to its last is kept."""
    seen, ends = {}, set()

    def step(lines):
        rows, cur, up, down = _dialog_rows(lines)
        seen.update(rows)
        if not up:
            ends.add("top")
        if not down:
            ends.add("bottom")
        if len(ends) == 2 and seen and sorted(seen) == list(range(1, len(seen) + 1)) and ver:
            _ROWS[ver] = {"at": time.time(), "rows": [{"name": seen[i][0], "sub": seen[i][1]} for i in sorted(seen)]}
            try:
                with open(ROWS_FILE + ".tmp", "w", encoding="utf-8") as fh:
                    json.dump(_ROWS, fh, ensure_ascii=False)
                os.replace(ROWS_FILE + ".tmp", ROWS_FILE)
            except OSError:
                pass
        at = next((i for i, x in seen.items() if x[0] == want), None)
        if at is not None:
            return None if cur == at else "Up" if cur is None or cur > at else "Down"  # None: on "More models", the last line
        if len(ends) == 2:
            if want is not None and time.time() - _ROWS.get(ver, {"at": 0})["at"] > 60:  # not when it was read just now
                _ROWS.pop(ver, None)  # the page showed an old list: it reads a new one next time
            raise _Stop("nochoice" if want is not None else "read")
        return "Up" if "bottom" in ends else "Down"
    return step


def model_rows(sid):
    """(status, the /model list of this session's Claude Code), reading the dialog if that is not known or old."""
    d, tmux, pane = _pane(sid)
    if not d:
        return 404, None
    ver = str(d.get("version") or "")
    old = _ROWS.get(ver)
    if old and time.time() - old["at"] < ROWS_AGE:
        return 200, old["rows"]
    fail = (200, old["rows"]) if old else (409, None)
    if not tmux or d.get("waitingFor") or d.get("status") in ("waiting", "busy"):
        return fail
    with _SEND_LOCK:
        try:
            if _ROWS.get(ver) is not old:  # another request read it while this one waited
                return 200, _ROWS[ver]["rows"]
            if _pane_mode(d, tmux, pane) != "0":
                return fail
            _drive_dialog(tmux, pane, "/model", "Select model", _model_step(None, ver))
        except _Stop:
            pass
        except (subprocess.SubprocessError, OSError, ValueError):
            return fail
    return (200, _ROWS[ver]["rows"]) if ver in _ROWS else fail


def _effort_step(want):
    def step(lines):
        i = next((i for i, x in enumerate(lines) if "\u25b2" in x), None)
        marks = [(m.start(), m.end(), m.group()) for m in re.finditer(r"[a-z]+", lines[i + 1])] if i is not None and i + 1 < len(lines) else []
        marks = [m for m in marks if m[2] in EFFORTS]
        if want not in [m[2] for m in marks]:
            raise _Stop("nochoice")
        at = lines[i].index("\u25b2")
        cur = min(marks, key=lambda m: abs((m[0] + m[1] - 1) / 2 - at))[2]
        return None if cur == want else "Right" if EFFORTS.index(cur) < EFFORTS.index(want) else "Left"
    return step


def set_option(sid, what, value):
    """Change the model or the effort of one running session. Returns (status, code word for the screen)."""
    if what == "model" and re.match(r"[\w .()-]{1,60}$", value):
        args = "/model", "Select model", None  # the step needs the session's Claude Code version, below
    elif what == "effort" and value in EFFORTS:
        args = "/effort", "Effort", _effort_step(value)
    else:
        return 400, "nochoice"
    d, tmux, pane = _pane(sid)
    if not d:
        return 404, "gone"
    if d.get("waitingFor") or d.get("status") == "waiting":
        return 409, "waiting"
    if not tmux:
        return 409, "notmux"
    if args[2] is None:
        args = args[:2] + (_model_step(value, str(d.get("version") or "")),)
    with _SEND_LOCK:
        try:
            mode = _pane_mode(d, tmux, pane)
            if mode is None:  # the session names a pane that tmux no longer has
                return 409, "nopane"
            if mode != "0":
                tmux("send-keys", "-t", pane, "-X", "cancel")
            _drive_dialog(tmux, pane, *args)
        except _Stop as e:
            return 409, str(e)
        except (subprocess.SubprocessError, OSError, ValueError) as e:
            print("set:", repr(e)[:200], getattr(e, "stderr", ""), flush=True)
            return 500, "tmux"
    return 200, "set"


def _typed(tmux, pane):
    """Text in Claude Code's input box, "" when it is empty or shows only a gray hint."""
    lines = tmux("capture-pane", "-e", "-p", "-t", pane).split("\n")
    plain = [re.sub(r"\x1b\[[0-9;]*m", "", x).rstrip() for x in lines]
    top = max((i for i, x in enumerate(plain) if x.startswith("\u276f")), default=None)
    if top is None or re.search(r"\u276f\s*(\x1b\[[0-9;]*m)*\x1b\[2m", lines[top]):
        return ""
    end = next((i for i in range(top + 1, len(plain)) if plain[i].startswith("\u2500\u2500\u2500")), top + 1)
    return "\n".join([plain[top][1:].strip()] + [x[2:] for x in plain[top + 1:end]]).strip()


def _clear_box(tmux, pane):
    for _ in range(40):
        tmux("send-keys", "-t", pane, "-N", "10", "C-u")
        time.sleep(0.2)
        if not _typed(tmux, pane):
            break


def rename(sid, name):
    """Rename a running session with /rename, which also works while Claude is busy. Returns (status, code word)."""
    name = " ".join("".join(c if c.isprintable() or c in "\u200d\ufe0f" else " " for c in str(name)).split())
    if not 0 < len(name) <= NAME_MAX:
        return 400, "badname"
    mod, _ = _other(sid)
    if mod is codex:  # Codex keeps a name per thread; agy has no way to set one from outside
        try:
            codexctl.rename(sid, name)
        except codexctl.CodexError as e:
            return 409, str(e)[:160] or "fail"
        except Exception as e:  # noqa: BLE001 - always answer the page
            print("rename %s:" % sid[:12], repr(e)[:200], flush=True)
            return 500, "fail"
        with _OTHER_LOCK:
            _OTHER[0] = 0
        return 200, name
    if mod is agy:
        return 409, "norename"
    d, tmux, pane = _pane(sid)
    if not d:
        return 404, "gone"
    if d.get("name") == name:
        return 200, name
    if d.get("waitingFor") or d.get("status") == "waiting":
        return 409, "waiting"
    if not tmux:
        return 409, "notmux"
    cmd = "/rename " + name
    with _SEND_LOCK:
        try:
            mode = _pane_mode(d, tmux, pane)
            if mode is None:  # the session names a pane that tmux no longer has
                return 409, "nopane"
            if mode != "0":
                tmux("send-keys", "-t", pane, "-X", "cancel")
            if any(x.startswith(_EDGE) for x in tmux("capture-pane", "-p", "-t", pane).split("\n")):
                return 409, "waiting"
            if _typed(tmux, pane):
                return 409, "draft"
            tmux("send-keys", "-t", pane, "-l", "--", cmd)
            time.sleep(0.5)
            if "".join(_typed(tmux, pane).split()) != "".join(cmd.split()):  # a long name wraps, so spaces do not count
                _clear_box(tmux, pane)
                return 409, "norename"
            tmux("send-keys", "-t", pane, "Enter")
            end = time.time() + 5
            while time.time() < end:  # done when Claude Code has written the new name to its registry
                time.sleep(0.2)
                if (_pane(sid)[0] or {}).get("name") == name:
                    _SNAP[0] = 0.0  # the next poll shows it
                    return 200, name
            if _typed(tmux, pane).startswith("/rename"):
                _clear_box(tmux, pane)
        except (subprocess.SubprocessError, OSError, ValueError) as e:
            print("rename:", repr(e)[:200], getattr(e, "stderr", ""), flush=True)
            return 500, "tmux"
    return 409, "norename"


# Chats with Codex and agy: new ones, messages to existing ones, and stopping a turn. Codex is driven through its
# app-server daemon (codexctl.py), agy through a job run on the host (agyctl.py). Progress shows up through their files.
OTHER_MAX = 100000


def _host_runner(cwd, cmd):
    tmux, _ = _side_runner(None)
    if not tmux:  # agy jobs reach the host through the tmux server of a Claude session
        raise agyctl.AgyError("nohostrunner")
    tmux("run-shell", "-b", "-c", cwd if os.path.isdir(cwd) else HOME, cmd)


def _clean_text(text):
    text = str(text).replace("\r\n", "\n").replace("\r", "\n")
    return "".join(c for c in text if c in "\n\t" or c.isprintable() or c in "\u200d\ufe0f").strip()


def other_send(sid, text, pics, model=None, effort=None):
    """A message to a Codex or agy chat, or a new chat for sid "new:codex" / "new:agy".
    Returns (status, body); a new chat answers {"id": new id}."""
    text = _clean_text(text)
    if not (text or pics) or len(text) > OTHER_MAX or len(pics) > PICS_MAX:
        return 400, "length"
    paths = [_picture_path(p) for p in pics]
    if None in paths:
        return 400, "nopic"
    # every upload is named in the text by its path, as for Claude (the agent can open a file, and the readers show the
    # pictures from these lines); pictures also go in as images
    text = "\n".join(([text] if text else []) + [(transcript.FILE_LINE if _is_file(n) else transcript.PIC_LINE) + p for n, p in zip(pics, paths)])
    images = [p for n, p in zip(pics, paths) if not _is_file(n)]
    try:
        agent = sid[4:] if sid.startswith("new:") else {codex: "codex", agy: "agy"}.get(_other(sid)[0])
        m, e = _pick(agent, model, effort) if agent else ("", None)
        if sid == "new:codex":
            return 200, json.dumps({"id": codexctl.start(text, NEW_CWD, model=m, effort=e, images=images)})
        if sid == "new:agy":
            if not agy.installed():
                raise agyctl.AgyError("agynobin")
            return 200, json.dumps({"id": agyctl.start(_host_runner, text, NEW_CWD, model=m, images=images)})
        mod, _ = _other(sid)
        if mod is codex and text == "/compact":  # the one slash command Codex chats get: its own compaction
            codexctl.compact(sid)
            with _OTHER_LOCK:
                _OTHER[0] = 0
            return 200, "compacting"
        if mod is codex:
            codexctl.send(sid, text, model=m, effort=e, images=images)
        elif mod is agy:
            if not m:  # agy resumes a conversation with its default model: keep the one it last used
                name = (agy._cached(sid) or {}).get("model")
                m = next((mm["efforts"][e] for mm in agent_models().get("agy") or [] for n, e in mm["names"].items() if n == name), "")
            agyctl.send(_host_runner, sid, text, agy.cwd_of(sid) or NEW_CWD, model=m, images=images)
        else:
            return 404, "gone"
    except (codexctl.CodexError, agyctl.AgyError) as e:
        print("send %s:" % sid[:12], repr(e)[:200], flush=True)
        return 409, str(e)[:160] or "fail"
    except Exception as e:  # noqa: BLE001 - always answer the page
        print("send %s:" % sid[:12], repr(e)[:200], flush=True)
        return 500, "fail"
    with _OTHER_LOCK:
        _OTHER[0] = 0  # read their files again at the next poll
    return 200, "sent"


def other_stop(sid):
    mod, _ = _other(sid)
    try:
        if mod is codex:
            ok = codexctl.stop(sid)
        elif mod is agy:
            ok = agyctl.stop(sid)
        else:
            return 404, "gone"
    except codexctl.CodexError as e:
        print("stop %s:" % sid[:12], repr(e)[:200], flush=True)
        return 409, str(e)[:160] or "fail"
    except Exception as e:  # noqa: BLE001
        print("stop %s:" % sid[:12], repr(e)[:200], flush=True)
        return 500, "fail"
    if not ok:  # nothing of ours was running: a turn started elsewhere is stopped there
        return 409, "nostop"
    with _OTHER_LOCK:
        _OTHER[0] = 0
    return 200, "{}"


# Ending a session from the board. Claude: its process gets SIGTERM, as when the terminal closes (the conversation is
# kept and can be resumed), and the tmux pane goes too when only its shell is left. Codex and agy chats are no process
# of their own: a turn the board started is stopped and the chat leaves the board until something new is written to it.
HIDDEN_FILE = os.path.join(SL_DIR, "hidden.json")
_SHELLS = {"zsh", "bash", "sh", "fish", "dash", "ksh", "tcsh"}


def _hidden():
    d = _load(HIDDEN_FILE)
    return d if isinstance(d, dict) else {}


def _runner(sock):
    def tmux(*a, data=None):
        return subprocess.run(["tmux", "-S", sock, *a], input=data, capture_output=True, text=True, timeout=5, check=True).stdout.strip("\n")
    return tmux


# Colour marks on cards, set from the chat header and shared by every device. They stay until removed,
# also after the session ends; one not changed for 90 days is dropped at the next change.
MARKS_FILE = os.path.join(SL_DIR, "marks.json")
MARK_COLORS = ("teal", "violet", "pink", "green")  # the picker order, and the order of CCB_MARK_NAMES
_MARK_LOCK = threading.Lock()


def _marks():
    d = _load(MARKS_FILE)
    return {k: v for k, v in d.items() if isinstance(v, dict) and v.get("c") in MARK_COLORS} if isinstance(d, dict) else {}


def set_mark(sid, color):
    if not _SID.match(sid) or color not in MARK_COLORS + ("",):
        return 400, "bad"
    now = int(time.time() * 1000)
    with _MARK_LOCK:
        m = {k: v for k, v in _marks().items() if now - (v.get("at") or 0) < 90 * 86400000}
        if color:
            m[sid] = {"c": color, "at": now}
        else:
            m.pop(sid, None)
        tmp = MARKS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(m, fh)
        os.replace(tmp, MARKS_FILE)
    _SNAP[0] = 0.0
    return 200, "ok"


# Sessions sent to the resting list by hand, shared by every device: id -> the time (ms) of the reply that was on the
# card then. A later reply is newer than that, so the session comes back by itself.
RESTS_FILE = os.path.join(SL_DIR, "rests.json")


def _rests():
    d = _load(RESTS_FILE)
    return {k: v for k, v in d.items() if isinstance(v, int)} if isinstance(d, dict) else {}


def set_rest(sid, at):
    """at: the reply time the page showed, not the clock: a reply that arrived since must not be hidden. 0 takes it back."""
    now = int(time.time() * 1000)
    if not _SID.match(sid) or type(at) is not int or not 0 <= at <= now + 60000:
        return 400, "bad"
    with _MARK_LOCK:
        m = {k: v for k, v in _rests().items() if now - v < 30 * 86400000}
        if at:
            m[sid] = at
        else:
            m.pop(sid, None)
        tmp = RESTS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(m, fh)
        os.replace(tmp, RESTS_FILE)
    _SNAP[0] = 0.0
    return 200, "ok"


def end_session(sid):
    mod, _ = _other(sid)
    if mod:
        try:
            (codexctl.stop if mod is codex else agyctl.stop)(sid)
        except Exception as e:  # noqa: BLE001 - nothing of ours running is fine too
            print("end %s:" % sid[:12], repr(e)[:200], flush=True)
        t = next((t for t in _codex() if t["id"] == sid), None)
        h = {k: v for k, v in _hidden().items() if time.time() * 1000 - v < 30 * 86400000}
        h[sid] = max(int(time.time() * 1000), (t or {}).get("info", {}).get("lastWriteAt") or 0)
        tmp = HIDDEN_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(h, fh)
        os.replace(tmp, HIDDEN_FILE)
        with _OTHER_LOCK:
            _OTHER[0] = 0
        _SNAP[0] = 0.0
        return 200, "ended"
    d, tmux, pane = _pane(sid)
    if not d:
        return 404, "gone"
    pid = d["pid"]
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as fh:
            if b"claude" not in fh.read():
                return 404, "gone"  # the number belongs to another process now
    except OSError:
        return 404, "gone"
    shell = None
    if tmux:  # the pane's shell outlives Claude and leads to the same tmux server afterwards
        try:
            sp = int(tmux("display-message", "-p", "-t", pane, "#{pane_pid}"))
            shell = (_tmux_socket(sp), sp) if sp != pid else None
        except (subprocess.SubprocessError, OSError, ValueError):
            shell = None
    try:
        os.kill(pid, 15)
    except ProcessLookupError:
        pass
    except OSError as e:
        print("end:", repr(e)[:200], flush=True)
        return 500, "noend"
    end = time.time() + 10
    while alive(pid) and time.time() < end:
        time.sleep(0.2)
    if alive(pid):
        return 409, "noend"
    if shell and shell[0]:
        try:
            run = _runner(shell[0])
            time.sleep(0.3)
            if run("display-message", "-p", "-t", pane, "#{pane_current_command}").strip() in _SHELLS:
                run("kill-pane", "-t", pane)
        except (subprocess.SubprocessError, OSError) as e:
            print("end pane:", repr(e)[:200], flush=True)
    _SNAP[0] = 0.0
    return 200, "ended"


def stop_turn(sid, take):
    """Press Escape in a working session. Returns (status, code word), or (200, JSON {"back": text}).
    Stopped before Claude answered, Claude Code puts the prompt back in its input box, where it would be glued to the
    next message. With take, that text is removed there and returned for the board's own message box."""
    d, tmux, pane = _pane(sid)
    if not d:
        return 404, "gone"
    if d.get("waitingFor"):
        return 409, "waiting"  # Escape would answer the prompt
    if d.get("status") != "busy":
        return 409, "idle"
    if not tmux:
        return 409, "notmux"
    back = ""
    with _SEND_LOCK:
        if time.time() - _stop_at.get(sid, 0) < 2:  # two Escapes in a row open the rewind menu
            return 429, "fast"
        try:
            mode = _pane_mode(d, tmux, pane)
            if mode is None:  # the session names a pane that tmux no longer has
                return 409, "nopane"
            if mode != "0":
                tmux("send-keys", "-t", pane, "-X", "cancel")
            if any(x.startswith(_EDGE) for x in tmux("capture-pane", "-p", "-t", pane).split("\n")):
                return 409, "waiting"  # Escape would only close the open dialog
            before = _typed(tmux, pane)
            _stop_at[sid] = time.time()
            tmux("send-keys", "-t", pane, "Escape")
            if take and not before:
                time.sleep(1.2)
                back = _typed(tmux, pane)
                if back:
                    _clear_box(tmux, pane)
        except (subprocess.SubprocessError, OSError, ValueError) as e:
            print("stop:", repr(e)[:200], getattr(e, "stderr", ""), flush=True)
            return 500, "tmux"
    return 200, json.dumps({"back": back}, ensure_ascii=False)


TYPE_MAX = 4000  # bytes; tmux refuses a command over about 16 KB, so longer text is pasted instead of typed


# Claude Code does not act on "ultracode" inside a paste: these words at the end of a long message (only file lines may
# follow) are typed after it
KEYWORDS = re.compile(r"\s+(?:ultrathink|ultracode)(?:\s+(?:ultrathink|ultracode))*\s*(?:\n(?:%s|%s).*)*$" % (
    re.escape(transcript.PIC_LINE), re.escape(transcript.FILE_LINE)), re.I)


def _submit(tmux, pane, text):
    if len(text.encode()) > TYPE_MAX:  # pasted as one block, as a paste from the keyboard would be ("[Pasted text #1]")
        m = KEYWORDS.search(text)
        text, tail = (text[:m.start()], text[m.start():].lstrip(" ")) if m and m.start() else (text, "")
        buf = "ccb-" + uuid.uuid4().hex[:8]
        tmux("load-buffer", "-b", buf, "-", data=text)
        tmux("paste-buffer", "-p", "-d", "-b", buf, "-t", pane)
        time.sleep(0.8)
        if not tail:
            tmux("send-keys", "-t", pane, "Enter")
            return
        text = tail if tail[0] == "\n" else "\n" + tail
    for i, line in enumerate(text.split("\n")):
        if i:
            tmux("send-keys", "-t", pane, "C-j")  # a new line inside Claude Code's input box
        if line:
            tmux("send-keys", "-t", pane, "-l", "--", line)
    time.sleep(0.3)  # let the input box take the text before Enter
    tmux("send-keys", "-t", pane, "Enter")


def _waiting(d, jp):
    """Messages sent to a working session that Claude has not taken yet."""
    if not jp or not d or d.get("status") != "busy":
        return []
    start = d.get("startedAt") or 0  # entries of an earlier process never ran
    return [x for x in transcript.queued(jp) if x["q"] >= time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(start / 1000))]


def cancel_queued(sid, q):
    """Take one waiting message back. Returns (status, code word), or (200, JSON {"text", "pics"}).
    Claude Code only takes back all of them at once (Up in an empty input box), so the others are sent again in order.
    What really came back is read from the transcript, not from the screen."""
    d, tmux, pane = _pane(sid)
    if not d:
        return 404, "gone"
    if d.get("waitingFor") or d.get("status") == "waiting":
        return 409, "waiting"
    if not tmux:
        return 409, "notmux"
    jp = _find_jsonl(sid)
    with _SEND_LOCK:
        try:
            items = _waiting(d, jp)
            one = next((x for x in items if x["q"] == q), None)
            if not one:
                return 409, "taken"
            if any(x["raw"] is None or "[Image #" in x["raw"] for x in items):
                return 409, "mixed"  # could not be typed again
            mode = _pane_mode(d, tmux, pane)
            if mode is None:  # the session names a pane that tmux no longer has
                return 409, "nopane"
            if mode != "0":
                tmux("send-keys", "-t", pane, "-X", "cancel")
            if any(x.startswith(_EDGE) for x in tmux("capture-pane", "-p", "-t", pane).split("\n")):
                return 409, "waiting"
            if _typed(tmux, pane):
                return 409, "draft"
            after = os.path.getsize(jp)
            tmux("send-keys", "-t", pane, "Up")
            back, end = [], time.time() + 2.5
            while not back and time.time() < end:
                time.sleep(0.15)
                back = transcript.popped(jp, after)
            if back:
                time.sleep(0.3)
                back = transcript.popped(jp, after)
            _clear_box(tmux, pane)  # without a match Up has brought up an older message: clear that too
            if _typed(tmux, pane):
                return 500, "tmux"  # everything is still in the terminal's box
            found = one["raw"] in back
            if found:
                back.remove(one["raw"])
            for text in back:
                _submit(tmux, pane, text)
                time.sleep(0.5)
        except (subprocess.SubprocessError, OSError, ValueError) as e:
            print("cancel:", repr(e)[:200], getattr(e, "stderr", ""), flush=True)
            return 500, "tmux"
    return (200, json.dumps({"text": one["text"], "pics": one["pics"]}, ensure_ascii=False)) if found else (409, "taken")


TEXT_MAX = 100000  # quotes of earlier messages make a message long


def send_text(sid, text, pics=()):
    """Type text into the tmux pane of session sid and press Enter. Returns (status, code word for the screen)."""
    text = str(text).replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    text = "".join(c for c in text if c == "\n" or c.isprintable() or c in "\u200d\ufe0f").strip()  # no control keys
    if not (text or pics) or len(text) > TEXT_MAX or len(pics) > PICS_MAX:
        return 400, "length"
    paths = [_picture_path(p) for p in pics]
    if None in paths:
        return 400, "nopic"
    text = "\n".join(([text] if text else []) + [(transcript.FILE_LINE if _is_file(n) else transcript.PIC_LINE) + p for n, p in zip(pics, paths)])
    d, tmux, pane = _pane(sid)
    if not d:
        return 404, "gone"
    if d.get("waitingFor") or d.get("status") == "waiting":
        return 409, "waiting"  # a permission prompt or question is open: Enter would pick one of its options
    if not tmux:
        return 409, "notmux"
    with _SEND_LOCK:
        if time.time() - _send_at.get(sid, 0) < 1:
            return 429, "fast"
        try:
            mode = _pane_mode(d, tmux, pane)
            if mode is None:  # the session names a pane that tmux no longer has
                return 409, "nopane"
            if mode != "0":  # scrolled back: keys would go to copy mode instead of the session
                tmux("send-keys", "-t", pane, "-X", "cancel")
            _submit(tmux, pane, text)
        except (subprocess.SubprocessError, OSError, ValueError) as e:
            print("send:", repr(e)[:200], getattr(e, "stderr", ""), flush=True)
            return 500, "tmux"
        _send_at[sid] = time.time()
    return 200, "sent"


# New Claude chats from the board: a new tmux window (or a split, CCB_NEW_LAYOUT) beside the running sessions, Claude Code started in it with
# CCB_NEW_CMD (typed into the pane's shell, so the user's aliases apply), then the first message typed in as usual.
# It needs a live session in tmux: that is how this container reaches the host's tmux server.
NEW_CMD = os.environ.get("CCB_NEW_CMD", "").strip() or "claude"
NEW_TMUX = os.environ.get("CCB_NEW_TMUX", "").strip()  # tmux session for new panes; default: the one most sessions run in
# window (default): each new chat gets its own tmux window. split: a last window with one pane is split instead.
NEW_LAYOUT = os.environ.get("CCB_NEW_LAYOUT", "").strip().lower() or "window"
if NEW_LAYOUT not in ("window", "split"):
    sys.exit("CCB_NEW_LAYOUT must be window or split (got %r)" % NEW_LAYOUT)
NEW_WAIT = 45
_NEW_LOCK = threading.Lock()


def _new_place(tmux):
    """(tmux command, target) for the new pane: a new window, or with CCB_NEW_LAYOUT=split the last window split when it
    has one pane."""
    names = [str(x.get("tmux") or "").split(":")[0] for x in map(_load, glob.glob(os.path.join(SESS_DIR, "*.json")))
             if x and isinstance(x.get("pid"), int) and x.get("tmux") and alive(x["pid"])]
    sess = NEW_TMUX or (max(set(names), key=names.count) if names else "")
    if not sess:
        raise ValueError("no tmux session")
    if NEW_LAYOUT == "window":
        return ["new-window", "-d", "-t", "=" + sess + ":"]
    wins = [ln.split() for ln in tmux("list-windows", "-t", "=" + sess, "-F", "#{window_index} #{window_id} #{window_panes}").split("\n") if ln.strip()]
    last = max(wins, key=lambda w: int(w[0])) if wins else None
    if last and last[2] == "1":
        return ["split-window", "-d", "-t", last[1]]
    return ["new-window", "-d", "-t", "=" + sess + ":"]


def new_rows():
    """(status, the /model list for a new chat): the list read last. Only when none was ever read, an idle session's
    dialog is opened for it."""
    if not _ROWS:
        for x in map(_load, glob.glob(os.path.join(SESS_DIR, "*.json"))):
            if x and x.get("status") == "idle" and x.get("tmux") and isinstance(x.get("pid"), int) and alive(x["pid"]):
                return model_rows(str(x.get("sessionId")))
        return 409, None
    return 200, max(list(_ROWS.values()), key=lambda r: r["at"])["rows"]


def _new_options(sid, model, effort):
    """Model and effort of a session just started, before its first message. Returns None, or the code word of what failed."""
    if model:
        _, rows = model_rows(sid)  # reads this version's list if it is not known yet, so the next new chat shows it
        if rows and model not in [x["name"] for x in rows]:
            return "nochoice"
    for what, value in (("model", model), ("effort", effort)):
        if value:
            code, msg = set_option(sid, what, value)
            if code != 200:
                return msg
    return None


def claude_new(text, pics, model="", effort=""):
    """Start a Claude Code session in a new tmux pane, set the model and effort asked for ("" leaves them as the user's
    settings have them) and send it the first message. Returns (status, body); success answers {"id": session id}."""
    text = str(text).replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
    text = "".join(c for c in text if c == "\n" or c.isprintable() or c in "\u200d\ufe0f").strip()
    if not (text or pics) or len(text) > TEXT_MAX or len(pics) > PICS_MAX:
        return 400, "length"
    if None in (_picture_path(p) for p in pics):
        return 400, "nopic"
    if (model and not re.match(r"[\w .()-]{1,60}$", model)) or (effort and effort not in EFFORTS):
        return 400, "nochoice"
    if not _NEW_LOCK.acquire(blocking=False):
        return 409, "newbusy"
    pane = None
    try:
        tmux, pid = _side_runner(None)
        if not tmux:
            return 409, "notmux"
        cwd = NEW_CWD if _host_path(pid, NEW_CWD) else HOME
        try:
            pane = tmux(*_new_place(tmux), "-c", cwd, "-P", "-F", "#{pane_id}").strip()
            if not re.fullmatch(r"%\d+", pane):
                raise ValueError("pane id " + pane[:40])
            tmux("send-keys", "-t", pane, "-l", "--", NEW_CMD)
            tmux("send-keys", "-t", pane, "Enter")
            end, sid = time.time() + NEW_WAIT, None
            while time.time() < end:  # the session is the live registry record that names this pane
                time.sleep(0.5)
                if not sid:
                    sid = next((x.get("sessionId") for x in map(_load, glob.glob(os.path.join(SESS_DIR, "*.json")))
                                if x and str(x.get("tmux") or "").endswith("." + pane) and isinstance(x.get("pid"), int) and alive(x["pid"])), None)
                    continue
                screen = tmux("capture-pane", "-p", "-t", pane).split("\n")
                if any(x.startswith(_EDGE) for x in screen):
                    raise ValueError("newdialog")  # such as "trust this folder?": the message would answer it
                # Claude Code's input box: the prompt row between two rules (a shell prompt may use the same sign)
                if any(x.startswith("\u276f") and 0 < i < len(screen) - 1 and screen[i - 1].startswith("\u2500\u2500\u2500") and screen[i + 1].startswith("\u2500\u2500\u2500")
                       for i, x in enumerate(screen)):
                    break
            else:
                raise ValueError("noinput" if sid else "nosession")
        except (subprocess.SubprocessError, OSError, ValueError) as e:
            print("new claude:", repr(e)[:200], getattr(e, "stderr", ""), flush=True)
            if pane and re.fullmatch(r"%\d+", pane):
                try:
                    tmux("kill-pane", "-t", pane)  # only the pane made here
                except (subprocess.SubprocessError, OSError):
                    pass
            word = str(e) if isinstance(e, ValueError) else ""
            return 500, word if word in ("newdialog", "nosession", "noinput") else "tmux"
        time.sleep(0.5)
        bad = _new_options(sid, model, effort)
        if bad:  # not sent with another model than the one chosen: close the pane made here and say why
            print("new claude: %s / %s: %s" % (model, effort, bad), flush=True)
            try:
                tmux("kill-pane", "-t", pane)
            except (subprocess.SubprocessError, OSError):
                pass
            return 409, bad
        code, msg = send_text(sid, text, pics)
        _SNAP[0] = 0.0
        if code != 200:
            return code, msg
        return 200, json.dumps({"id": sid})
    finally:
        _NEW_LOCK.release()


# Side chat: questions about a session, answered beside it. Claude Code answers each one in a copy of the conversation
# (claude -p --resume --fork-session, nothing saved), so the session itself is not touched and can keep working.
# It runs on the host through a session's tmux server, since this container has no Claude Code. Read-only tools only.
SIDE_DIR = os.path.join(SL_DIR, "side")  # a subfolder: the *.json files directly in SL_DIR are read as statusline data
SIDE_MAX = 20000
SIDE_KEEP = 40
SIDE_HISTORY = 30000  # characters of earlier side questions and answers given with a new one
SIDE_SECS = 300
# Claude Code's own wording for /btw, with the tools it has here
SIDE_NOTE = ("This is a side question from the user. You are a separate instance, answering beside the conversation above. "
             "That conversation carries on by itself without this question or your answer, so do not continue its work: "
             "the main agent is not interrupted and keeps working on its own.\n\n"
             "- You can read and search files in the working folders with the file tools (Read, Grep, Glob). Nothing else runs here.\n"
             "- Look only where the answer needs it, then answer directly and briefly.\n"
             "- If the user asks for a change, say that it can be made from the main conversation.")
SIDE_BUSY = ("\n\nThe main agent is working on the latest request right now. This copy of the conversation stops where its work "
             "had got to, so the last turn may look unfinished; a closing line such as \"No response requested.\" there was added "
             "by the copy and is not something the main agent said.")
_side_lock = threading.Lock()
_side_jobs = {}  # session id -> {"uuid", "at", "item"}
_SIDE_IDS = set()  # session ids of the copies while they run, kept off the board


def _side_file(sid):
    return os.path.join(SIDE_DIR, sid + ".json")


def _side_items(sid):
    d = _load(_side_file(sid))
    return d.get("items", []) if isinstance(d, dict) else []


def _side_save(sid, items):
    os.makedirs(SIDE_DIR, mode=0o700, exist_ok=True)
    tmp = _side_file(sid) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"items": items[-SIDE_KEEP:]}, fh, ensure_ascii=False)
    os.replace(tmp, _side_file(sid))


def _side_runner(prefer):
    """(function that runs tmux, host pid) of a live tmux server: the session's own, or any other."""
    d, tmux, _ = _pane(prefer)
    if tmux:
        return tmux, d["pid"]
    for x in map(_load, glob.glob(os.path.join(SESS_DIR, "*.json"))):
        if x and x.get("sessionId") != prefer and isinstance(x.get("pid"), int) and x.get("tmux") and alive(x["pid"]):
            _, tmux, _ = _pane(x.get("sessionId"))
            if tmux:
                return tmux, x["pid"]
    return None, None


def _side_model(sid):
    """Model and effort of the session, from its statusline data. The 1M context variant is named as such."""
    d = _load(os.path.join(SL_DIR, sid + ".json")) or {}
    m = (d.get("model") or {}).get("id") if isinstance(d.get("model"), dict) else None
    big = isinstance(d.get("context_window"), dict) and (d["context_window"].get("context_window_size") or 0) >= 1_000_000
    eff = (d.get("effort") or {}).get("level") if isinstance(d.get("effort"), dict) else None
    m = m if isinstance(m, str) and re.fullmatch(r"[A-Za-z0-9.\-]+", m) else None
    return (m + "[1m]" if m and big and "[" not in m else m), (eff if eff in EFFORTS else None)


def _codex_side(sid, text):
    """Side question to a Codex thread: an ephemeral read-only fork answers it (codexctl.side), nothing is saved."""
    with _side_lock:
        if sid in _side_jobs:
            return 409, "sidebusy"
        past, n = [], 0
        for x in reversed([x for x in _side_items(sid) if x.get("a")]):
            n += len(x["q"]) + len(x["a"])
            if n > SIDE_HISTORY:
                break
            past.insert(0, "Side question: %s\n\nYour answer: %s" % (x["q"], x["a"]))
        note = SIDE_NOTE.replace("(Read, Grep, Glob)", "(the sandbox is read-only)") + ("\n\nEarlier side questions in this side chat, with your answers:\n\n" + "\n\n---\n\n".join(past) if past else "")
        job, item = str(uuid.uuid4()), {"q": text, "at": int(time.time() * 1000), "a": None}
        _side_jobs[sid] = {"uuid": job, "at": time.time(), "item": item}
        _side_save(sid, _side_items(sid) + [item])

    def run():
        a, err = None, None
        try:
            a = codexctl.side(sid, text, note, SIDE_SECS, lambda: _side_jobs.get(sid, {}).get("uuid") != job) or None
            err = None if a else "noanswer"
        except codexctl.CodexError as e:
            err = str(e) if str(e) in ("stopped", "timeout") else (str(e)[:300] or "noanswer")
        except Exception as e:  # noqa: BLE001 - the question must not stay open
            print("codex side:", repr(e)[:200], flush=True)
            err = "noanswer"
        with _side_lock:
            items = _side_items(sid)
            for x in reversed(items):
                if x.get("a") is None and not x.get("err"):
                    x["a"], x["err"] = (a, None) if a else (None, err)
                    break
            _side_save(sid, items)
            if _side_jobs.get(sid, {}).get("uuid") == job:
                del _side_jobs[sid]
    threading.Thread(target=run, daemon=True).start()
    return 200, "asked"


def side_ask(sid, text):
    text = "".join(c for c in str(text).replace("\r\n", "\n") if c in "\n\t" or c.isprintable()).strip()
    if not 0 < len(text) <= SIDE_MAX:
        return 400, "length"
    if _other(sid)[0] is codex:
        return _codex_side(sid, text)
    d = _pane(sid)[0]
    if not d:
        return 404, "gone"
    if not _find_jsonl(sid):
        return 409, "sideempty"  # no conversation yet
    with _side_lock:
        if sid in _side_jobs:
            return 409, "sidebusy"
        tmux, pid = _side_runner(sid)
        if not tmux:
            return 409, "notmux"
        items = [x for x in _side_items(sid) if x.get("a")]
        past, n = [], 0
        for x in reversed(items):  # the latest exchanges that fit
            n += len(x["q"]) + len(x["a"])
            if n > SIDE_HISTORY:
                break
            past.insert(0, "Side question: %s\n\nYour answer: %s" % (x["q"], x["a"]))
        prompt = ("<system-reminder>" + SIDE_NOTE + (SIDE_BUSY if d.get("status") == "busy" else "") + ("\n\nEarlier side questions in this side chat, with your answers:\n\n" + "\n\n---\n\n".join(past) if past else "")
                  + "</system-reminder>\n\nThe question:\n" + text)
        job = str(uuid.uuid4())
        base = os.path.join(SIDE_DIR, job)
        os.makedirs(SIDE_DIR, mode=0o700, exist_ok=True)
        with os.fdopen(os.open(base + ".in", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as fh:
            fh.write(prompt)
        model, effort = _side_model(sid)
        exe = os.path.join(HOME, ".local", "bin", "claude")
        exe = exe if _host_path(pid, exe) else "claude"
        q = shlex.quote
        cmd = " ".join([q(exe), "-p", "--resume", sid, "--fork-session", "--session-id", job, "--no-session-persistence",
                        "--tools", "Read,Grep,Glob", "--strict-mcp-config", "--output-format", "json"] + (["--model", q(model)] if model else []) + (["--effort", effort] if effort else []))
        cmd += " < %s > %s 2> %s; echo $? > %s" % (q(base + ".in"), q(base + ".tmp"), q(base + ".err"), q(base + ".code"))
        item = {"q": text, "at": int(time.time() * 1000), "a": None}
        try:
            tmux("run-shell", "-b", "-c", d.get("cwd") or HOME, cmd)
        except (subprocess.SubprocessError, OSError, ValueError) as e:
            print("side:", repr(e)[:200], getattr(e, "stderr", ""), flush=True)
            os.remove(base + ".in")
            return 500, "tmux"
        _SIDE_IDS.add(job)
        _side_jobs[sid] = {"uuid": job, "at": time.time(), "item": item}
        _side_save(sid, _side_items(sid) + [item])
    threading.Thread(target=_side_wait, args=(sid, job, base), daemon=True).start()
    return 200, "asked"


def _side_kill(job):
    for x in map(_load, glob.glob(os.path.join(SESS_DIR, "*.json"))):
        if x and x.get("sessionId") == job and isinstance(x.get("pid"), int):
            try:
                os.kill(x["pid"], 15)
            except OSError:
                pass


def _side_wait(sid, job, base):
    """Wait for the answer, then store it with the question."""
    end, a, err = time.time() + SIDE_SECS, None, None
    while not os.path.exists(base + ".code"):
        if time.time() > end or _side_jobs.get(sid, {}).get("uuid") != job:  # too slow, or stopped
            _side_kill(job)
            err = "timeout" if time.time() > end else "stopped"
            for _ in range(20):  # let the shell finish writing before its files are removed
                if os.path.exists(base + ".code"):
                    break
                time.sleep(0.25)
            break
        time.sleep(0.5)
    if not err:
        try:
            with open(base + ".tmp", encoding="utf-8") as fh:
                raw = fh.read()
            out = json.loads(raw[raw.find("{"):]) if "{" in raw else {}
            a = out.get("result") if isinstance(out.get("result"), str) and not out.get("is_error") else None
            if not a:
                with open(base + ".err", encoding="utf-8", errors="replace") as fh:
                    err = (str(out.get("result") or "") or fh.read()).strip()[-300:] or "noanswer"
        except (OSError, ValueError) as e:
            err = "noanswer"
            print("side:", repr(e)[:200], flush=True)
    with _side_lock:
        items = _side_items(sid)
        for x in reversed(items):
            if x.get("a") is None and not x.get("err"):
                x["a"], x["err"] = (a, None) if a else (None, err)
                break
        _side_save(sid, items)
        if _side_jobs.get(sid, {}).get("uuid") == job:
            del _side_jobs[sid]
    _SIDE_IDS.discard(job)
    for ext in (".in", ".tmp", ".err", ".code"):
        try:
            os.remove(base + ext)
        except OSError:
            pass


def side_stop(sid):
    with _side_lock:
        _side_jobs.pop(sid, None)  # the waiting thread notices, stops the copy and marks the question
    return 200, "stopped"


def side_clear(sid):
    with _side_lock:
        if sid in _side_jobs:
            return 409, "sidebusy"
        _side_save(sid, [])
    return 200, "cleared"


def side_view(sid):
    items, running = _side_items(sid), sid in _side_jobs
    for x in items:
        if x.get("a") is None and not x.get("err") and not running:
            x["err"] = "stopped"  # the server restarted while it ran
    return {"items": items, "running": running}


# Notifications. The same two moments as the sounds on the screen, but watched here, since the screen may be closed.
PUSH_TEXT = {
    "en": {"permission prompt": "Needs approval", "input needed": "Needs an answer", "sandbox request": "Sandbox approval",
           "worker request": "Worker request", "goal proposal": "Goal proposal", "ask": "Needs you", "done": "Done in %s",
           "shell": "Replied after %s, background work still running", "min": "%d min", "sec": "%d s",
           "test": "Notifications are on", "testBody": "You will hear from sessions that need you or have finished."},
    "ko": {"permission prompt": "승인 필요", "input needed": "답 필요", "sandbox request": "샌드박스 승인 필요",
           "worker request": "작업자 요청", "goal proposal": "목표 제안 확인", "ask": "확인 필요", "done": "끝남, %s 걸림",
           "shell": "답함, %s 걸림. 백그라운드 작업은 계속 중", "min": "%d분", "sec": "%d초",
           "test": "알림이 켜졌습니다", "testBody": "세션이 확인을 기다리거나 작업을 끝내면 알려 드립니다."},
}


def _watch_step(seen, now, first=False):
    """Compare the sessions with the last look. Returns the events to notify about: [(kind, record, seconds, transcript path)].
    seen: pid -> {"busy": start of the turn, "work": start of the first turn if background work has kept it going, "quiet": when it ended, "ask": [waitingFor, since when, notified]}"""
    out, pids = [], set()
    for f in glob.glob(os.path.join(SESS_DIR, "*.json")):
        d = _load(f)
        if not d or not isinstance(d.get("pid"), int) or not alive(d["pid"]):
            continue
        pid, sid, st, wait = d["pid"], d.get("sessionId") or "", d.get("status"), d.get("waitingFor")
        if sid in _SIDE_IDS:
            continue
        pids.add(pid)
        was = seen.setdefault(pid, {"busy": None, "work": None, "quiet": None, "ask": None})
        if not wait and st == "waiting":
            wait = "ask"
        if wait == DIALOG:  # a menu the user opened
            wait = None
        if not wait:
            was["ask"] = None
        elif not was["ask"] or was["ask"][0] != wait:
            was["ask"] = [wait, now, first]  # prompts already open when the server starts are old news
        elif not was["ask"][2] and now - was["ask"][1] >= 4:  # not answered on the spot
            was["ask"][2] = True
            out.append((wait, d, 0, _find_jsonl(sid)))
        if st == "busy":
            was["busy"], was["quiet"] = was["busy"] or now, None
            was["work"] = was["work"] or now
        elif was["busy"] and not wait and st != "waiting":
            was["quiet"] = was["quiet"] or now
            if now - was["quiet"] < 4:  # a queued message may start the next turn
                continue
            took, jp = was["quiet"] - was["busy" if st == "shell" else "work"], _find_jsonl(sid)
            if jp and running_agents(jp):  # Claude goes on when they report back
                continue
            was["busy"] = was["quiet"] = None
            if st != "shell":  # with a shell still running, its result will come in a later, often short, turn
                was["work"] = None
            if took >= PUSH_DONE_MIN * 60:
                out.append(("shell" if st == "shell" else "done", d, took, jp))
        elif st == "idle" and not wait:
            was["work"] = None
    for pid in set(seen) - pids:
        del seen[pid]
    return out


def _push_message(kind, d, took, jp, lang):
    t, info = PUSH_TEXT[lang], {}
    try:
        info = _transcript(jp)[0] if jp else {}
    except Exception:  # a changed transcript format must not stop the notification
        pass
    if kind in ("done", "shell"):
        head = t[kind] % (t["min"] % round(took / 60) if took >= 60 else t["sec"] % took)
        more = info.get("lastText")
    else:
        head, more = t.get(kind, t["ask"]), info.get("currentTool")
    sid = d.get("sessionId") or ""
    return {"title": d.get("name") or sid[:8], "body": head + ("\n" + _clip(more, 140) if more else ""), "id": sid}


def _interrupted(jp):
    """True if the last turn was stopped with Escape."""
    try:
        ms = [m for m in transcript.conversation(jp, 10)["messages"] if m["role"] != "out"] if jp else []
        return bool(ms) and ms[-1].get("kind") == "stop"
    except Exception:
        return False


def _watch_other(seen, now, first=False):
    """Codex and agy turns that finished since the last look: [(info, id, seconds)]. seen: id -> start of its turn.
    Not a stopped turn, and not one that only counts as ended because its file has been quiet for long."""
    out = []
    for t in _codex():
        info, tid = t["info"], t["id"]
        if info.get("status") == "busy":
            seen[tid] = seen.get(tid) or now
            continue
        start = seen.pop(tid, None)
        if not start or first or info.get("error") == "stopped":
            continue
        if now - (info.get("lastWriteAt") or 0) / 1000 > 120:  # nothing written lately: an old turn given up on
            continue
        if now - start >= PUSH_DONE_MIN * 60:
            out.append((info, tid, now - start))
    return out


def _push_other(info, tid, took, lang):
    t = PUSH_TEXT[lang]
    head = t["done"] % (t["min"] % round(took / 60) if took >= 60 else t["sec"] % took)
    more = info.get("error") if info.get("error") else info.get("lastText")
    return {"title": info.get("name") or tid[:8], "body": head + ("\n" + _clip(more, 140) if more else ""), "id": tid}


def _watch():
    seen, other = {}, {}
    _watch_step(seen, time.time(), True)
    _watch_other(other, time.time(), True)
    while True:
        time.sleep(2)
        try:
            for kind, d, took, jp in _watch_step(seen, time.time()):
                if PUSH.devices and not (kind in ("done", "shell") and _interrupted(jp)):
                    PUSH.notify(lambda lang: _push_message(kind, d, took, jp, lang))
            for info, tid, took in _watch_other(other, time.time()):  # Codex and agy: a finished turn
                if PUSH.devices:
                    PUSH.notify(lambda lang: _push_other(info, tid, took, lang))
        except Exception as e:
            print("watch:", repr(e)[:200], flush=True)


_WINDOW = {"five_hour": 5 * 3600, "seven_day": 7 * 86400}


_LIMIT_AT = {}  # (session id, window name) -> [value, reset time, when that number was news]


def _limit_time(sid, name, o, mtime):
    """When a session's number was news, in seconds. An idle session saves its old number again and again, so the time
    of the file says nothing: a number seen for the first time is as old as the session's last reply, a changed one is new."""
    val, ends = o["used_percentage"], o.get("resets_at") or 0
    was = _LIMIT_AT.get((sid, name))
    if was and was[:2] == [val, ends]:
        return was[2]
    at = mtime
    if not was:
        jp = _find_jsonl(sid)
        try:
            at = min(mtime, (_ms(_transcript(jp)[0].get("lastReplyAt")) or 0) / 1000) if jp else 0
        except Exception:  # noqa: BLE001 - unknown age: any other report goes first
            at = 0
    _LIMIT_AT[(sid, name)] = [val, ends, at]
    return at


def plan_limits(saved):
    """Current plan limits from the saved statusline JSONs, given as (JSON, file time) pairs. The latest window counts,
    and in it the newest number. Use only grows inside a window, so slightly older reports may still raise it by a
    point or two; one that is clearly higher is from before a reset that kept the window's end time."""
    seen = {}
    for d, mtime in saved:
        for name, o in ((d or {}).get("rate_limits") or {}).items():
            if isinstance(o, dict) and isinstance(o.get("used_percentage"), (int, float)):
                seen.setdefault(name, []).append((d.get("session_id") or "", o, mtime))
    out, now = {}, time.time()
    for name, rows in seen.items():
        last = max(o.get("resets_at") or 0 for _, o, _ in rows)
        if last and last < now - _WINDOW.get(name, 7 * 86400):  # ended a whole window ago: nothing current is known
            continue
        # reset times a few minutes apart are the same window
        rows = [(_limit_time(sid, name, o, t), o) for sid, o, t in rows if (o.get("resets_at") or 0) >= last - 600]
        rows.sort(key=lambda r: -r[0])
        best = top = rows[0][1]
        for _, o in rows[1:]:
            if o["used_percentage"] > top["used_percentage"] + 2:
                break
            best = max(best, o, key=lambda x: x["used_percentage"])
        out[name] = best
    return out or None


_OPT_ERR = {}  # part name -> last error printed, so a part that keeps failing logs once, not every poll


def _opt(name, fn, default=None):
    """An optional part of the snapshot: its failure leaves that part empty instead of failing the whole board."""
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 - the cards still show without it
        if _OPT_ERR.get(name) != repr(e)[:200]:
            _OPT_ERR[name] = repr(e)[:200]
            print(name + ":", _OPT_ERR[name], flush=True)
        return default


def snapshot():
    saved, reports = [], []
    for f in glob.glob(os.path.join(SL_DIR, "*.json")):
        d = _load(f)
        saved.append(d)
        try:
            if isinstance(d, dict):
                reports.append((d, os.path.getmtime(f)))
        except OSError:
            pass
    out, limits = [], _opt("limits", lambda: plan_limits(reports))
    files = glob.glob(os.path.join(SESS_DIR, "*.json"))
    n_alive = 0
    for f in files:
        d = _load(f)
        if not d:
            continue
        pid = d.get("pid")
        if not isinstance(pid, int) or not alive(pid):
            continue
        n_alive += 1
        sid = d.get("sessionId", "")
        if sid in _SIDE_IDS:  # a side question being answered
            continue
        s = {
            "id": sid,
            "pid": pid,  # stays the same when /clear gives the session a new id
            "name": d.get("name") or sid[:8],
            "status": d.get("status", "unknown"),
            "waitingFor": d.get("waitingFor"),
            "since": d.get("statusUpdatedAt") or d.get("updatedAt"),
            "startedAt": d.get("startedAt"),
            "bridge": d.get("bridgeSessionId"),
            "tmux": d.get("tmux"),
            "cwd": d.get("cwd"),
            "rssMB": _proc_kb("/proc/%d/status" % pid, ("VmRSS",)).get("VmRSS", 0) // 1024 or None,  # host value, since the container shares the host pid namespace
        }
        sl = _load(os.path.join(SL_DIR, sid + ".json")) or {}
        cw = sl.get("context_window") or {}
        cost = sl.get("cost") or {}
        s.update({
            # a fresh statusline can report 0 for a long conversation: no number beats a wrong one
            "ctxPct": None if cw.get("used_percentage") == 0 and (cw.get("total_input_tokens") or 0) > 20000 else cw.get("used_percentage"),
            "ctxSize": cw.get("context_window_size"),
            "costUsd": cost.get("total_cost_usd"),
            "linesAdded": cost.get("total_lines_added"),
            "linesRemoved": cost.get("total_lines_removed"),
            "modelName": (sl.get("model") or {}).get("display_name"),
            "effort": (sl.get("effort") or {}).get("level"),
        })
        jp = _find_jsonl(sid)
        if jp:
            try:
                info, mtime = _transcript(jp)
                s.update(info)
                if (sl.get("effort") or {}).get("level"):  # the transcript has the effort of the last reply, not a change since
                    s["effort"] = sl["effort"]["level"]
                s["lastWriteAt"] = int(mtime * 1000)
                s["tokens"] = TOK.session(sid, jp)
                s["agents"] = running_agents(jp)  # tokens are [input, cache_write, cache_read, output], subagents included
                if SUM and _wants_summary(s):
                    s["aiSummary"] = SUM.get(sid, info.get("_fullPrompt") or "", info.get("_fullText") or "")
            except Exception as e:  # keep the board working if the transcript format changes
                s["parseError"] = str(e)[:120]
        for k in [k for k in s if k.startswith("_")]:  # never send raw text to the screen
            del s[k]
        out.append(s)
    _opt("agy usage", _agy_usage)
    _opt("agy models", _agy_models_refresh)
    for t in _opt("threads", _codex, []):  # Codex and agy threads: read from their own files, shown but not driven from here
        s = dict(t["info"], id=t["id"], agent=t["agent"], pid=None, tmux=None, bridge=None, waitingFor=None)
        if SUM and _wants_summary(s):
            s["aiSummary"] = SUM.get(t["id"], s.get("_fullPrompt") or "", s.get("_fullText") or "")
        for k in [k for k in s if k.startswith("_")]:
            del s[k]
        out.append(s)
    try:  # send a version so browsers reload when the UI file changes
        ui_ver = int(os.path.getmtime(os.path.join(HERE, "index.html")))
    except OSError:
        ui_ver = None
    runner = _opt("tmux", lambda: _side_runner(None)[0] is not None, False)
    daemon = _opt("codex daemon", codexctl.available, False)
    agy_runner = runner and _opt("agy", agy.installed, False)
    # why a part of the board is empty, for the page to explain (other files in SL_DIR lack session_id)
    diag = {"sessDir": os.path.isdir(SESS_DIR), "sessFiles": len(files), "alive": n_alive,
            "statusline": sum(isinstance(x, dict) and "session_id" in x for x in saved), "tmux": runner}
    return {"now": int(time.time() * 1000), "limits": limits, "otherLimits": _opt("limits", _other_limits, {}),
            "agentModels": _opt("models", agent_models, {}), "agyRemote": _agy_remote(),
            "codexRemote": _opt("codex remote", codexctl.remote_enabled, False), "codexHost": _opt("codex host", codexctl.host_id),
            "codexDaemon": daemon, "agyRunner": agy_runner, "diag": diag,
            "newChat": [a for a, ok in (("claude", runner), ("codex", daemon), ("agy", agy_runner)) if ok and NEW_ON], "sessions": out,
            "uiVer": ui_ver, "api": _opt("api", api_money), "sec": _opt("sec", sec_summary), "mem": _opt("mem", nas_memory),
            "cpu": _opt("cpu", nas_cpu), "disk": _opt("disk", host_disk), "tokensToday": _opt("tokens", TOK.today),
            "push": PUSH.public if PUSH else None, "marks": {k: v["c"] for k, v in _opt("marks", _marks, {}).items()},
            "rests": _opt("rests", _rests, {})}


_SNAP_LOCK = threading.Lock()
_SNAP = [0.0, b""]


def snapshot_json():
    """One snapshot shared by every request in the same second or so. Without this, a slow NAS lets
    polls from several screens pile up: each one rebuilds the snapshot, they queue behind each other,
    and the browsers give up waiting."""
    with _SNAP_LOCK:  # requests that arrive while one is being built wait for it instead of building their own
        if time.time() - _SNAP[0] > 1.5:
            _SNAP[1] = json.dumps(snapshot(), ensure_ascii=False).encode("utf-8")
            _SNAP[0] = time.time()
        return _SNAP[1]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype, cache="no-store", extra=()):
        b = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        for k, v in extra:
            self.send_header(k, v)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", cache)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def _auth(self, always=False):
        """Check the access key. Returns None to allow, otherwise (status, message). always: no exemptions."""
        if AUTH_MODE == "off" and not always:
            return None
        fwd = self.headers.get("X-Real-IP") or (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        if AUTH_MODE == "local" and not always and not fwd and self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            return None
        ip = fwd or self.client_address[0]
        now = time.time()
        ua = self.headers.get("User-Agent", "")
        if _blocked.get(ip, 0) > now:
            _log_access("blocked", ip, ua)
            return 429, "blocked"
        given = self.headers.get("X-CCB-Key", "")
        if not given:  # a missing key is not a failure (so other devices behind the same public IP are not blocked)
            _log_access("nokey", ip, ua)
            return 401, "key required"
        if hmac.compare_digest(given.encode(), KEY.encode()):
            _fails.pop(ip, None)
            return None
        _log_access("badkey", ip, ua)
        f = [t for t in _fails.get(ip, []) if now - t < FAIL_WIN] + [now]
        _fails[ip] = f
        if len(f) >= FAIL_MAX:
            _blocked[ip] = now + BLOCK_SEC
            _fails.pop(ip, None)
        return 401, "key required"

    def end_headers(self):
        self.send_header("X-Robots-Tag", "noindex, nofollow")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def _can_send(self):
        if SEND_MODE != "local":
            return SEND_MODE == "on"
        fwd = self.headers.get("X-Real-IP") or self.headers.get("X-Forwarded-For")
        return not fwd and self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path not in ("/api/send", "/api/upload", "/api/key", "/api/set", "/api/stop", "/api/rename", "/api/cancel", "/api/side", "/api/push", "/api/end", "/api/mark", "/api/rest", "/api/memory"):
            return self._send(404, "not found", "text/plain")
        bad = self._auth(always=True)  # sending can run commands, so it needs the key even where viewing does not
        if bad:
            return self._send(bad[0], bad[1], "text/plain")
        if path not in ("/api/push", "/api/mark", "/api/rest") and not self._can_send():  # these two only change how the board shows a session
            return self._send(403, "off", "text/plain")
        # Block cross-site posts: JSON, image or octet-stream only (forces a CORS preflight, which this server never approves) and same origin
        origin = self.headers.get("Origin", "")
        if not self.headers.get("Content-Type", "").startswith(("image/", "application/octet-stream") if path == "/api/upload" else "application/json") or \
                (origin and origin.split("://", 1)[-1] != self.headers.get("Host", "")):
            return self._send(403, "origin", "text/plain")
        if path == "/api/upload":
            try:
                n = int(self.headers.get("Content-Length", "0"))
                is_file = not self.headers["Content-Type"].startswith("image/")
                if not 0 < n <= (FILE_MAX if is_file else UP_MAX):
                    return self._send(413, "big", "text/plain")
                self.connection.settimeout(60)
                if is_file:
                    name = save_file(self.rfile, n, unquote(self.headers.get("X-Name", "")))
                    return self._send(200, name, "text/plain; charset=utf-8") if name else self._send(400, "upload", "text/plain")
                data = self.rfile.read(n)
                name = save_picture(data) if len(data) == n else None
            except (ValueError, OSError) as e:
                print("upload:", repr(e)[:200], flush=True)
                return self._send(500, "upload", "text/plain")
            return self._send(200, name, "text/plain") if name else self._send(415, "notpic", "text/plain")
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if not 0 < n <= 600000:  # 100000 characters of Korean text are about 300 KB
                return self._send(400, "length", "text/plain")
            req = json.loads(self.rfile.read(n))
            if path == "/api/push":  # {"sub": subscription, "lang", "test"} turns a device on, {"off": endpoint} turns it off
                if not PUSH:
                    return self._send(404, "nopush", "text/plain")
                if "off" in req:
                    PUSH.remove(str(req["off"]))
                    return self._send(200, "off", "text/plain")
                url = PUSH.add(req["sub"], req.get("lang"))
                if not url:
                    return self._send(400, "badsub", "text/plain")
                if req.get("test") is True:
                    t = PUSH_TEXT[PUSH.devices[url]["lang"]]
                    if not 200 <= PUSH.send(url, {"title": t["test"], "body": t["testBody"], "id": ""}) < 300:
                        return self._send(502, "pushfail", "text/plain")
                return self._send(200, "on", "text/plain")
            if path == "/api/key":
                code, msg = send_key(str(req["id"]), str(req["key"]))
                return self._send(code, msg, "text/plain")
            if path == "/api/stop":
                if _other(str(req["id"]))[0]:
                    code, msg = other_stop(str(req["id"]))
                    return self._send(code, msg, "text/plain; charset=utf-8")
                code, msg = stop_turn(str(req["id"]), req.get("take") is True)
                return self._send(code, msg, "text/plain; charset=utf-8")
            if path == "/api/end":
                if not END_ON:
                    return self._send(403, "endoff", "text/plain")
                code, msg = end_session(str(req["id"]))
                return self._send(code, msg, "text/plain; charset=utf-8")
            if path == "/api/cancel":
                code, msg = cancel_queued(str(req["id"]), str(req["q"]))
                return self._send(code, msg, "text/plain; charset=utf-8")
            if path == "/api/side":  # {"id", "text"} asks, {"id", "stop": true} stops the answer, {"id", "clear": true} starts over
                sid = str(req["id"])
                if not _SID.match(sid) or sid not in _live_ids():
                    return self._send(404, "gone", "text/plain")
                code, msg = side_stop(sid) if req.get("stop") is True else side_clear(sid) if req.get("clear") is True else side_ask(sid, str(req["text"]))
                return self._send(code, msg, "text/plain; charset=utf-8")
            if path == "/api/mark":
                code, msg = set_mark(str(req["id"]), str(req.get("color") or ""))
                return self._send(code, msg, "text/plain")
            if path == "/api/rest":
                code, msg = set_rest(str(req["id"]), req["at"])
                return self._send(code, msg, "text/plain")
            if path == "/api/memory":  # deleting needs sending on (CCB_SEND), like everything that changes something on the host
                return self._send(200, json.dumps(MEMORY.change(req)), "application/json")
            if path == "/api/rename":
                code, msg = rename(str(req["id"]), str(req["name"]))
                return self._send(code, msg, "text/plain; charset=utf-8")
            if path == "/api/set":
                code, msg = set_option(str(req["id"]), str(req["what"]), str(req["value"]))
                return self._send(code, msg, "text/plain")
            sid, text, pics = str(req["id"]), str(req["text"]), [str(p) for p in req.get("pics") or []]
        except (ValueError, KeyError, TypeError, OSError):
            return self._send(400, "bad json", "text/plain")
        if sid.startswith("new:") and not NEW_ON:
            return self._send(403, "newoff", "text/plain")
        if sid == "new:claude":
            code, msg = claude_new(text, pics, str(req.get("model") or ""), str(req.get("effort") or ""))
            return self._send(code, msg, "text/plain; charset=utf-8")
        if sid.startswith("new:") or _other(sid)[0]:
            code, msg = other_send(sid, text, pics, req.get("model"), req.get("effort"))
            return self._send(code, msg, "text/plain; charset=utf-8")
        code, msg = send_text(sid, text, pics)
        self._send(code, msg, "text/plain")

    def _queued(self, sid, jp):
        if not jp or not self._can_send():
            return []
        try:
            return [{k: x[k] for k in ("q", "text", "pics")} for x in _waiting(_pane(sid)[0], jp) if x["raw"]]
        except OSError:
            return []

    def _media(self):
        from urllib.parse import parse_qs, quote
        q = {k: v[0] for k, v in parse_qs(self.path.partition("?")[2]).items()}
        sid, ref, sig, day = q.get("id", ""), q.get("ref", ""), q.get("t", ""), time.time() // 86400
        if not any(hmac.compare_digest(sig.encode(), _media_sig(sid, ref, d).encode()) for d in (day, day - 1)):
            return self._send(403, "expired", "text/plain")
        fh = None
        try:
            if sid == "sent":  # a file the user sent; the signature covers its name
                got, sent = None, _sent_path(ref)
            else:
                jp, pid, sent = _find_jsonl(sid), _pid_of(sid), None
                got = transcript.media(jp, ref) if jp and pid else None
            if got and got[0] == "data":
                name, ctype, fh = "picture", got[1], io.BytesIO(base64.b64decode(got[2]))
                if ctype not in ("image/png", "image/jpeg", "image/gif", "image/webp"):
                    ctype = "application/octet-stream"
                name += {"image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp"}.get(ctype, "")
                size = len(fh.getbuffer())
            elif got or sent:
                real, name = sent or (_host_path(pid, got[1]), os.path.basename(got[1]))
                if real and os.path.isfile(real) and q.get("pdf") and _view(name) == "office":
                    real, name = office_pdf(real if sent else got[1], real), name + ".pdf"
                    if not real:
                        return self._send(502, "convert", "text/plain")
                if real and os.path.isfile(real):
                    ctype, fh = _media_type(name), open(real, "rb")
                    size = os.fstat(fh.fileno()).st_size
        except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError) as e:
            print("media:", repr(e)[:200], flush=True)
        if not fh:
            return self._send(404, "not found", "text/plain")
        with fh:
            a, b, part = 0, size - 1, re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
            if part and (part[1] or part[2]):  # Safari plays sound and video only from a server that answers these
                if part[1]:
                    a, b = int(part[1]), min(b, int(part[2])) if part[2] else b
                else:
                    a = max(0, size - int(part[2]))
                if a > b:
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % size)
                    self.send_header("Content-Length", "0")
                    return self.end_headers()
                self.send_response(206)
                self.send_header("Content-Range", "bytes %d-%d/%d" % (a, b, size))
            else:
                self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(b - a + 1))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "private, max-age=600")
            self.send_header("Content-Disposition", "%s; filename*=UTF-8''%s" % ("attachment" if ctype == "application/octet-stream" or q.get("dl") else "inline", quote(name)))
            if ctype.startswith(("text/", "image/svg")):  # a page Claude made must not run as part of the board, where the key is stored
                self.send_header("Content-Security-Policy", "sandbox allow-scripts allow-popups")
            self.end_headers()
            fh.seek(a)
            left = b - a + 1
            try:
                while left > 0:
                    chunk = fh.read(min(262144, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except OSError:  # the player closed the connection: normal when seeking
                pass

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/media":  # signed address instead of the key
            return self._media()
        if path.startswith("/api/"):
            bad = self._auth()
            if bad:
                return self._send(bad[0], bad[1], "text/plain")
        if path == "/api/sessions":
            self._send(200, snapshot_json(), "application/json; charset=utf-8", extra=(("X-CCB-Send", "1" if self._can_send() else "0"),))
        elif path == "/api/side":
            from urllib.parse import parse_qs
            sid = parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "").get("id", [""])[0]
            if not _SID.match(sid) or sid not in _live_ids():
                return self._send(404, "session not found", "text/plain")
            self._send(200, json.dumps({**side_view(sid), "canSend": self._can_send()}, ensure_ascii=False), "application/json; charset=utf-8")
        elif path == "/api/memory":  # what Claude Code remembers between sessions, with the full texts
            body = json.dumps({**MEMORY.view(), "canEdit": self._can_send()}, ensure_ascii=False).encode("utf-8")
            zipped = "gzip" in self.headers.get("Accept-Encoding", "")
            self._send(200, gzip.compress(body, 5) if zipped else body, "application/json; charset=utf-8", extra=(("Content-Encoding", "gzip"),) if zipped else ())
        elif path == "/api/models":  # the /model list of one Claude session, for the model buttons
            from urllib.parse import parse_qs
            sid = parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "").get("id", [""])[0]
            if not (sid == "new:claude" and NEW_ON or _SID.match(sid)) or not self._can_send():
                return self._send(400, "bad", "text/plain")
            code, rows = new_rows() if sid == "new:claude" else model_rows(sid)
            self._send(code, json.dumps(rows or [], ensure_ascii=False), "application/json; charset=utf-8")
        elif path == "/api/chat":  # recent messages of one live session, for the chat view
            from urllib.parse import parse_qs
            q = parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
            sid = q.get("id", [""])[0]
            if _SID.match(sid) and sid not in _live_ids() and sid in agyctl.running_ids():  # an agy chat just started: no file to show yet
                return self._send(200, json.dumps({"messages": [], "more": False, "sig": "0", "canSend": self._can_send(), "queued": [], "screen": None}), "application/json; charset=utf-8")
            if not _SID.match(sid) or sid not in _live_ids():
                return self._send(404, "session not found", "text/plain")
            n = q.get("n", ["40"])[0]
            mod, cp = _other(sid)
            if cp:
                d = mod.conversation(cp, min(1000, max(1, int(n))) if n.isdecimal() else 40)
                ms = d["messages"]
                sig = "%d-%s-%s-%s-%d" % (len(ms), ms[0]["k"] if ms else "", ms[-1]["k"] if ms else "", ms[-1].get("n", "") if ms else "", d["more"])
                d = {"same": True} if q.get("sig", [""])[0] == sig else d
                return self._send(200, json.dumps({**d, "sig": sig, "canSend": self._can_send(), "queued": [], "screen": None}, ensure_ascii=False), "application/json; charset=utf-8")
            jp = _find_jsonl(sid)  # None until the first message of a new session
            d = transcript.conversation(jp, min(1000, max(1, int(n))) if n.isdecimal() else 40) if jp else {"messages": [], "more": False}
            ms = d["messages"]
            sig = "%d-%s-%s-%s-%d" % (len(ms), ms[0]["k"] if ms else "", ms[-1]["k"] if ms else "", ms[-1].get("n", "") if ms else "", d["more"])
            if q.get("sig", [""])[0] == sig:  # nothing new: do not send the whole chat again every few seconds
                d = {"same": True}
            else:
                d["messages"] = _with_media(sid, jp, ms)
            self._send(200, json.dumps({**d, "sig": sig, "canSend": self._can_send(), "queued": self._queued(sid, jp), "screen": dialog_screen(sid) if self._can_send() else None}, ensure_ascii=False), "application/json; charset=utf-8")
        elif path.startswith("/api/pic/"):  # a picture sent from the board
            pic = _picture_path(path[len("/api/pic/"):])
            if not pic or _is_file(os.path.basename(pic)):
                return self._send(404, "not found", "text/plain")
            with open(pic, "rb") as fh:
                self._send(200, fh.read(), "image/png" if pic.endswith("png") else "image/jpeg")
        elif path.startswith("/api/sent/"):  # a file sent from the board or the Claude app: its kind, size and address
            info = sent_info(unquote(path[len("/api/sent/"):]))
            if not info:
                return self._send(404, "not found", "text/plain")
            self._send(200, json.dumps(info, ensure_ascii=False), "application/json; charset=utf-8")
        elif path == "/api/flow":  # the session as summarized request/result pairs, for the chat view
            from urllib.parse import parse_qs
            sid = parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "").get("id", [""])[0]
            live = _live_status() if _SID.match(sid) else {}
            if sid not in live:
                return self._send(404, "session not found", "text/plain")
            mod, cp = _other(sid)
            jp = cp or _find_jsonl(sid)
            body = {"turns": flow(sid, jp, live[sid] == "busy", mod.turns if cp else transcript.turns) if jp else [], "summaries": SUM is not None}
            self._send(200, json.dumps(body, ensure_ascii=False), "application/json; charset=utf-8")
        elif path.startswith("/pdfjs/"):  # the PDF viewer, loaded when a PDF is opened; the version is in the path
            real = os.path.realpath(os.path.join(HERE, path[1:]))
            if not real.startswith(os.path.join(os.path.realpath(HERE), "pdfjs") + os.sep) or not os.path.isfile(real):
                return self._send(404, "not found", "text/plain")
            with open(real, "rb") as fh:
                body = fh.read()
            ctype = {"mjs": "text/javascript; charset=utf-8", "js": "text/javascript; charset=utf-8", "wasm": "application/wasm"}.get(_ext(real), "application/octet-stream")
            self._send(200, body, ctype, "public, max-age=31536000, immutable")
        elif path in STATIC:
            name, ctype = STATIC[path]
            with open(os.path.join(HERE, name), "rb") as fh:
                body = fh.read()
            if name == "index.html":  # default language for devices that have not picked one
                body = body.replace(b"__CCB_LANG__", LANG.encode()).replace(b"__CCB_CONFIG__", CONFIG.encode())
            self._send(200, body, ctype, "no-cache")  # not no-store: that keeps browsers from holding the page for Back
        else:
            self._send(404, "not found", "text/plain")


if __name__ == "__main__":
    srv = ThreadingHTTPServer((HOST, PORT), H)
    print("cc-board on http://%s:%d (auth=%s, lang=%s, send=%s)" % (HOST, PORT, AUTH_MODE, LANG, SEND_MODE), flush=True)
    threading.Thread(target=_load_summarizer, daemon=True).start()
    threading.Thread(target=_load_push, daemon=True).start()
    if PREWARM:
        threading.Thread(target=_prewarm_flows, daemon=True).start()
    threading.Thread(target=_clean_pictures, daemon=True).start()
    try:
        agyctl.install(os.path.join(HERE, "agy_job.py"))
    except OSError as e:
        print("agy helper:", repr(e)[:200], flush=True)
    srv.serve_forever()
