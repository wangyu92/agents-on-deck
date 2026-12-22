"""Codex threads for the board, read from Codex's own rollout files (~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl).

Codex has no registry of running sessions like Claude Code's, so the board lists threads whose rollout was written to
recently. A thread is working while its last turn has started and not ended, and the file is still being written.
Sub-agent threads are not listed; they count as running agents of their parent. Neither are `codex exec` runs.
Read only: nothing here writes.
"""
import calendar, glob, json, os, re, threading, time

import transcript

ROOT = os.path.join(os.path.expanduser("~"), ".codex")
SESS = os.path.join(ROOT, "sessions")
INDEX = os.path.join(ROOT, "session_index.jsonl")  # thread names: {"id", "thread_name", "updated_at"}
STALE = 15 * 60  # an unfinished turn in a file untouched this long was cut off (Codex stopped or crashed)
KEEP = 3000  # chat items kept per thread

_LOCK = threading.Lock()
_ST = {}  # path -> parsed state
_NAMES = {"mtime": 0, "names": {}}
_LIST = {"at": 0, "files": []}


def _ms(iso):
    try:
        return calendar.timegm(time.strptime(iso[:19], "%Y-%m-%dT%H:%M:%S")) * 1000
    except (TypeError, ValueError):
        return None


def _short(text, n):
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _text(content):
    return "\n".join(c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("text")).strip()


_CMD = re.compile(r'\bcmd\s*:\s*"((?:[^"\\]|\\.)*)"')


def _tool_label(item):
    """One line for a finished tool item."""
    t = item.get("type")
    if t == "CommandExecution":
        cmd = item.get("command") or []
        cmd = cmd[-1] if isinstance(cmd, list) and cmd else str(cmd)
        return "Shell: " + _short(cmd, 70)
    if t == "McpToolCall":
        return "%s: %s" % (item.get("appName") or item.get("server") or "MCP", item.get("actionName") or item.get("tool") or "")
    if t == "DynamicToolCall":
        return str(item.get("tool") or "tool")
    if t == "Extension":
        q = item.get("query") or (item.get("action") or {}).get("url") or ""
        return "%s: %s" % (item.get("kind") or "tool", _short(q, 70))
    if t == "ImageView":
        return "Image: " + os.path.basename(str(item.get("path") or ""))
    if t == "FileChange" or t == "PatchApply":
        return "Edit"
    if t == "SubAgentActivity":
        return "Agent %s: %s" % (item.get("kind") or "", item.get("agent_path") or "")
    return str(t or "tool")


def _call_label(p):
    """One line for a tool call still running (the item for it is written when it ends)."""
    name = p.get("name") or "tool"
    if name == "exec":
        m = _CMD.search(str(p.get("input") or ""))
        if m:
            return "Shell: " + _short(m.group(1).replace('\\"', '"').replace("\\\\", "\\"), 70)
    return name


def _new():
    return {"off": 0, "meta": {}, "model": None, "effort": None, "window": None, "lastInput": None, "total": None,
            "turn": None, "turnAt": None, "turnEnd": None, "lastTurnSec": None, "prompt": None, "text": None, "textAt": None,
            "replyAt": None, "calls": {}, "items": [], "turns": [], "n": 0, "error": None}


def _read(path):
    """Parse what was added to a rollout since the last call. Returns the state."""
    st = _ST.get(path)
    try:
        size = os.path.getsize(path)
    except OSError:
        return None
    if st is None or size < st["off"]:
        st = _ST[path] = _new()
    if size == st["off"]:
        return st
    with open(path, "rb") as fh:
        fh.seek(st["off"])
        for raw in fh:
            if not raw.endswith(b"\n"):  # a line still being written is read next time
                break
            st["off"] += len(raw)
            st["n"] += 1
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            _line(st, d)
    if len(st["items"]) > KEEP:
        del st["items"][:-KEEP]
    del st["turns"][:-200]
    return st


def _line(st, d):
    t, p, at = d.get("type"), d.get("payload"), d.get("timestamp")
    if not isinstance(p, dict):
        return
    k = st["n"]
    if t == "session_meta":
        if st["meta"]:  # a forked thread repeats its parent's meta after its own
            return
        st["meta"] = {x: p.get(x) for x in ("id", "cwd", "originator", "timestamp", "parent_thread_id", "agent_path")}
        src = p.get("source")
        if isinstance(src, dict) and "subagent" in src:
            st["meta"]["parent"] = ((src["subagent"] or {}).get("thread_spawn") or {}).get("parent_thread_id") or p.get("parent_thread_id") or "?"
        return
    if t == "turn_context":
        st["model"], st["effort"] = p.get("model") or st["model"], p.get("effort") or st["effort"]
        return
    if t == "response_item" and p.get("type") in ("custom_tool_call", "function_call") and p.get("call_id"):
        st["calls"][p["call_id"]] = _call_label(p)
        return
    if t == "response_item" and p.get("type") in ("custom_tool_call_output", "function_call_output"):
        st["calls"].pop(p.get("call_id"), None)
        return
    if t != "event_msg":
        return
    e = p.get("type")
    if e == "task_started":
        if p.get("model_context_window"):
            st["window"] = p["model_context_window"]
        if st["turn"] is None:  # a nested start inside a running turn keeps the first time
            st["turnAt"] = at
        st["turn"], st["calls"], st["error"] = p.get("turn_id") or "?", {}, None
    elif e in ("task_complete", "turn_aborted"):
        if st["turnAt"]:
            a, b = _ms(st["turnAt"]), _ms(at)
            st["lastTurnSec"] = (b - a) // 1000 if a and b else None
        st["turn"], st["turnEnd"], st["calls"] = None, at, {}
        if e == "task_complete":
            st["replyAt"] = at
            if p.get("last_agent_message"):
                st["text"], st["textAt"] = p["last_agent_message"], at
        else:
            st["items"].append({"k": k, "role": "note", "kind": "stop", "text": "", "at": at})
    elif e == "token_count":
        info = p.get("info") or {}
        last, total = info.get("last_token_usage") or {}, info.get("total_token_usage") or {}
        if info.get("model_context_window"):
            st["window"] = info["model_context_window"]
        if last.get("input_tokens") is not None:
            st["lastInput"] = last["input_tokens"]
        if total:
            st["total"] = total
    elif e == "error":
        st["error"] = _short(p.get("message") or "error", 120)
    elif e == "item_completed":
        item = p.get("item") or {}
        it = item.get("type")
        if it == "UserMessage":
            text = _text(item.get("content"))
            if text:
                body, pics = transcript.split_pics(text)  # pictures and files sent from the board
                st["prompt"] = transcript.no_paths(text)
                st["items"].append(dict({"k": k, "role": "user", "text": body[:20000], "at": at}, **({"pics": pics} if pics else {})))
                st["turns"].append({"at": at, "prompt": st["prompt"][:2500], "replies": [], "tools": 0, "notice": False})
        elif it == "AgentMessage":
            text = _text(item.get("content"))
            if text:
                st["text"], st["textAt"] = text, at
                st["items"].append({"k": k, "role": "assistant", "text": text, "at": at})
                if st["turns"]:
                    rs = st["turns"][-1]["replies"]
                    if rs:
                        rs[-1] = rs[-1][:600]
                    rs.append(text[:5000])
                    del rs[:-20]
        elif it not in ("Reasoning", None):
            st["items"].append({"k": k, "role": "tool", "text": _tool_label(item), "at": at})
            if st["turns"]:
                st["turns"][-1]["tools"] += 1


def _names():
    try:
        m = os.path.getmtime(INDEX)
    except OSError:
        return {}
    if m != _NAMES["mtime"]:
        names = {}
        with open(INDEX, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                if d.get("id") and d.get("thread_name"):
                    names[d["id"]] = d["thread_name"]
        _NAMES.update(mtime=m, names=names)
    return _NAMES["names"]


def _files():
    """Every rollout with its modification time. The folder list is read again once a minute."""
    if time.time() - _LIST["at"] > 60:
        _LIST["files"] = glob.glob(os.path.join(SESS, "*", "*", "*", "rollout-*.jsonl"))
        _LIST["days"] = sorted(glob.glob(os.path.join(SESS, "*", "*", "*")))[-2:]
        _LIST["at"] = time.time()
    files = set(_LIST["files"])
    for d in _LIST.get("days") or []:  # new threads appear at once: the newest day folders are listed on every call
        files.update(glob.glob(os.path.join(d, "rollout-*.jsonl")))
    out = []
    for f in files:
        try:
            out.append((f, os.path.getmtime(f)))
        except OSError:
            pass
    return out


def threads(hours):
    """Threads written to in the last `hours`, as {"id", "path", "info"} with board fields in info."""
    now = time.time()
    with _LOCK:
        if time.time() - _LIST["at"] > 60 or not _LIST["files"]:
            _LIST["at"] = 0
        recent = [(f, m) for f, m in _files() if now - m < hours * 3600]
        if not recent:
            return []
        names, kids, out = _names(), {}, []
        states = [(f, m, _read(f)) for f, m in recent]
        for f, m, st in states:  # running sub-agents, counted for their parent
            if st and st["meta"].get("parent") and st["turn"] and now - m < STALE:
                kids[st["meta"]["parent"]] = kids.get(st["meta"]["parent"], 0) + 1
        for f, m, st in states:
            if not st or not st["meta"].get("id") or st["meta"].get("parent") or st["meta"].get("originator") == "codex_exec":
                continue  # sub-agents count for their parent; `codex exec` runs are scripts (such as the Codex plugin), not sessions
            tid, busy = st["meta"]["id"], bool(st["turn"]) and now - m < STALE
            tot = st["total"] or {}
            inp, cached, write = tot.get("input_tokens") or 0, tot.get("cached_input_tokens") or 0, tot.get("cache_write_input_tokens") or 0
            info = {
                "name": names.get(tid) or _short(st["prompt"] or tid[:8], 40),
                "status": "busy" if busy else "idle",
                "since": int(m * 1000),
                "cwd": st["meta"].get("cwd"),
                "origin": st["meta"].get("originator"),
                "model": st["model"], "modelName": st["model"], "effort": st["effort"],
                "ctxPct": round(100 * st["lastInput"] / st["window"]) if st["lastInput"] and st["window"] else None,
                "ctxSize": st["window"],
                "lastPrompt": _short(st["prompt"], 160) if st["prompt"] else None,
                "lastText": _short(st["text"], 300) if st["text"] else None,
                "lastTextAt": st["textAt"], "lastReplyAt": st["replyAt"],
                "turnStartedAt": st["turnAt"] if busy else None, "lastTurnSec": st["lastTurnSec"],
                "currentTool": next(reversed(st["calls"].values()), None) if busy and st["calls"] else None,
                "error": st["error"], "fresh": not st["replyAt"], "agents": kids.get(tid, 0),
                "tokens": [max(0, inp - cached - write), write, cached, tot.get("output_tokens") or 0] if tot else None,
                "lastWriteAt": int(m * 1000),
                "_fullPrompt": (st["prompt"] or "")[:3000], "_fullText": (st["text"] or "")[:3000],
            }
            out.append({"id": tid, "path": f, "info": info})
        for p in [p for p in _ST if p not in dict(recent)]:  # forget threads that left the list
            del _ST[p]
        return out


_LIM = {"key": None, "val": None}


def limits():
    """Codex usage limits as last reported to any thread (token_count events carry them), in the shape of Claude's
    statusline: {"five_hour": {"used_percentage", "resets_at"}, "seven_day": {...}, "plan", "at"}. None if never seen.
    Read from the end of the newest rollouts, so it works even when no thread is on the board."""
    with _LOCK:
        files = sorted(_files(), key=lambda x: -x[1])[:6]
        key = tuple(files)
        if key == _LIM["key"]:
            return _LIM["val"]
        best = None
        for f, _ in files:
            try:
                with open(f, "rb") as fh:
                    fh.seek(max(0, os.path.getsize(f) - 400000))
                    data = fh.read()
            except OSError:
                continue
            for raw in reversed(data.split(b"\n")):
                if b'"rate_limits"' not in raw or b'"primary":{' not in raw:
                    continue
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if best is None or (d.get("timestamp") or "") > best[0]:
                    best = (d.get("timestamp") or "", d["payload"]["rate_limits"])
                break
        val = None
        if best:
            at, rl = best
            val = {"plan": rl.get("plan_type"), "at": at}
            for w in (rl.get("primary"), rl.get("secondary")):
                if not isinstance(w, dict) or not isinstance(w.get("used_percent"), (int, float)):
                    continue
                k = "five_hour" if (w.get("window_minutes") or 0) <= 600 else "seven_day"
                ends = w.get("resets_at")
                if ends and ends < time.time():  # the window has rolled over since: nothing used in the new one yet
                    val[k] = {"used_percentage": 0}
                else:
                    val[k] = {"used_percentage": w["used_percent"], "resets_at": ends}
        _LIM.update(key=key, val=val)
        return val


def week_points(since):
    """[(time, used %, window end)] of the weekly limit, from every token_count since then. Reads whole files: run once."""
    out = []
    with _LOCK:
        files = [f for f, m in _files() if m >= since]
    for f in files:
        try:
            with open(f, "rb") as fh:
                for raw in fh:
                    if b'"rate_limits"' not in raw or b'"primary":{' not in raw:
                        continue
                    d = json.loads(raw)
                    rl, at = d["payload"]["rate_limits"], (_ms(d.get("timestamp")) or 0) / 1000
                    for w in (rl.get("primary"), rl.get("secondary")):
                        if at and isinstance(w, dict) and (w.get("window_minutes") or 0) > 600 and w.get("resets_at") and isinstance(w.get("used_percent"), (int, float)):
                            out.append((at, w["used_percent"], w["resets_at"]))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return out


def conversation(path, limit=40):
    """The last `limit` messages, in the same form as transcript.conversation."""
    with _LOCK:
        st = _read(path) or _new()
        items = list(st["items"])
    n, first = 0, 0
    for i in range(len(items) - 1, -1, -1):
        if items[i]["role"] in ("user", "assistant"):
            n += 1
            if n == limit:
                first = i
                break
    out = []
    for m in items[first:]:
        if m["role"] == "tool" and out and out[-1]["role"] == "tool":
            if len(out[-1]["text"]) < 1500:
                out[-1]["text"] += " · " + m["text"]
            out[-1]["n"] += 1
        else:
            out.append(dict(m, n=1) if m["role"] == "tool" else dict(m))
    return {"messages": out, "more": first > 0}


def turns(path, limit=40):
    with _LOCK:
        st = _read(path) or _new()
        return [dict(t, replies=list(t["replies"])) for t in st["turns"][-limit:]]
