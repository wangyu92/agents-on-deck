"""Antigravity CLI (agy) conversations for the board, read from agy's own files.

agy keeps each conversation in ~/.gemini/antigravity-cli/conversations/<id>.db, an SQLite file whose rows hold
protobuf messages with no published schema. The field numbers used here were read off real conversations; if agy
changes them, values go blank and the board keeps running. Read only: nothing here writes to agy's files.

The files are in WAL mode, so the newest steps are often only in <id>.db-wal. Opening a read-only mount would skip
them (SQLite needs to write the -shm file to read a WAL), so a changed file is copied, with its WAL, to a scratch
folder and read there.

Only conversations started by a person (the TUI, the web or phone remote) are listed; `agy -p` runs are scripts.
They are told apart by field 25 of trajectory_metadata_blob (1 typed, 2 print mode); older web conversations lack it.
"""
import glob, json, os, re, shutil, sqlite3, threading, time

import transcript

ROOT = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli")
CONV = os.path.join(ROOT, "conversations")
META = os.path.join(ROOT, "cache", "conversation_metadata.json")  # titles: conversations.<id>.summary.Title
SCRATCH = os.path.join(os.path.expanduser("~"), ".cache", "cc-board", "agy")
USAGE = os.path.join(SCRATCH, "usage.json")  # `agy usage --json`, written by the server through tmux on the host
STALE = 15 * 60
# start.sh sets 0 when agy is not installed: Docker then mounts an empty folder at CONV, so the folder alone proves nothing
HAS_AGY = os.environ.get("CCB_HAS_AGY", "").strip() != "0"
WEB_SOURCE = 1  # trajectory_meta.source of conversations from the web or phone remote (17: the CLI, TUI or -p)

# Step types and states seen in agy 1.5.x
USER, REPLY, TOOL = 14, 15, 132
DONE, ENDED = 3, (3, 4, 5, 6, 7)  # 3 done; 6 and 7 cancelled or failed. 8 is generating, 2 is a running tool.

_LOCK = threading.Lock()
_ST = {}  # id -> parsed conversation
_SKIP = {}  # id -> True for print-mode runs (their source never changes)
_TITLES = {"mtime": 0, "titles": {}}


def _varint(b, i):
    v = s = 0
    while True:
        x = b[i]
        i += 1
        v |= (x & 0x7F) << s
        s += 7
        if x < 0x80:
            return v, i


def _fields(b):
    """Top-level fields of one protobuf message: {number: [value, ...]}; values are int or bytes."""
    out, i = {}, 0
    while i < len(b):
        k, i = _varint(b, i)
        f, w = k >> 3, k & 7
        if w == 0:
            v, i = _varint(b, i)
        elif w == 2:
            n, i = _varint(b, i)
            v, i = b[i:i + n], i + n
        elif w == 1:
            v, i = None, i + 8
        elif w == 5:
            v, i = None, i + 4
        else:
            raise ValueError("wire type %d" % w)
        if i > len(b):
            raise ValueError("truncated")
        out.setdefault(f, []).append(v)
    return out


def _get(b, *path):
    """The first value at a field path, such as _get(payload, 20, 1); None if absent or undecodable."""
    try:
        for f in path:
            if not isinstance(b, (bytes, bytearray)):
                return None
            vs = _fields(b).get(f)
            if not vs:
                return None
            b = vs[0]
        return b
    except (ValueError, IndexError):
        return None


def _all(b, *path):
    """Every value at the last field of a path."""
    try:
        for f in path[:-1]:
            b = _get(b, f)
        return _fields(b).get(path[-1], []) if isinstance(b, (bytes, bytearray)) else []
    except (ValueError, IndexError):
        return []


def _text(v):
    return v.decode("utf-8", "replace") if isinstance(v, (bytes, bytearray)) else None


def _iso(sec):
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(sec)) if isinstance(sec, int) and sec > 0 else None


def _short(text, n):
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _tool_label(name, args):
    try:
        a = json.loads(args) if args else {}
    except ValueError:
        a = {}
    if not isinstance(a, dict):
        a = {}
    if name == "run_command":
        return "Shell: " + _short(a.get("CommandLine") or "", 70)
    for k in ("Path", "AbsolutePath", "TargetFile", "query", "Url", "url"):
        if a.get(k):
            v = str(a[k])
            return "%s: %s" % (name, _short(os.path.basename(v) if k != "query" and "/" in v else v, 70))
    return name or "tool"


_MODEL = re.compile(rb"\xaa\x01([\x04-\x50])((?:Gemini|Claude|GPT|Orchestrator)[ -~]{2,78})")


def _model(db):
    """Display name of the model of the last generation, such as "Gemini 4 Neon (XHigh)"."""
    row = db.execute("select data from gen_metadata order by idx desc limit 1").fetchone()
    if not row or not row[0]:
        return None
    for m in reversed(list(_MODEL.finditer(row[0]))):
        if m.group(1)[0] == len(m.group(2)):
            return m.group(2).decode()
    return None


def _mtime(path):
    t = os.path.getmtime(path)
    try:
        t = max(t, os.path.getmtime(path + "-wal"))
    except OSError:
        pass
    return t


def _open(cid):
    """A connection to a scratch copy of the conversation and its WAL. The caller removes it with _drop."""
    os.makedirs(SCRATCH, exist_ok=True)
    dst = os.path.join(SCRATCH, "%s-%d.db" % (cid, threading.get_ident()))
    src = os.path.join(CONV, cid + ".db")
    shutil.copyfile(src, dst)
    try:
        shutil.copyfile(src + "-wal", dst + "-wal")
    except OSError:
        pass
    return sqlite3.connect(dst), dst


def _drop(db, dst):
    db.close()
    for x in ("", "-wal", "-shm"):
        try:
            os.remove(dst + x)
        except OSError:
            pass


def _parse(cid):
    """Read one conversation. Returns the parsed state, or None for print-mode runs and unreadable files."""
    db, dst = _open(cid)
    try:
        src = db.execute("select source from trajectory_meta").fetchone()
        meta = db.execute("select data from trajectory_metadata_blob").fetchone()
        how = _get(meta[0], 25) if meta and meta[0] else None  # 1 typed by a person, 2 `agy -p`
        if how == 2:
            _SKIP[cid] = True
            return None
        if how != 1 and not (src and src[0] == WEB_SOURCE):  # not known yet: look again when the file changes
            return None
        ws = _text(_get(meta[0], 1, 1)) if meta and meta[0] else None  # the workspace, as a file:// URI
        rows = db.execute("select idx, step_type, status, step_payload from steps order by idx").fetchall()
        model = _model(db)
    finally:
        _drop(db, dst)
    st = {"items": [], "turns": [], "prompt": None, "text": None, "textAt": None, "replyAt": None, "turnAt": None,
          "lastTurnSec": None, "model": model, "busy": False, "tool": None, "error": None,
          "cwd": _unquote(ws[7:]) if ws and ws.startswith("file://") else None}
    last = None
    for idx, typ, status, p in rows:
        p = p or b""
        at = _get(p, 5, 1, 1)
        k = idx * 16
        if typ == USER:
            text = _text(_get(p, 19, 2)) or ""
            text = text.strip()
            if text:
                body, pics = transcript.split_pics(text)  # pictures and files sent from the board
                st["prompt"], st["turnAt"] = transcript.no_paths(text), _iso(at)
                st["items"].append(dict({"k": k, "role": "user", "text": body[:20000], "at": _iso(at)}, **({"pics": pics} if pics else {})))
                st["turns"].append({"at": _iso(at), "prompt": st["prompt"][:2500], "replies": [], "tools": 0, "notice": False})
        elif typ == REPLY:
            text = (_text(_get(p, 20, 1)) or "").strip()
            calls = _all(p, 20, 7)
            end = _get(p, 5, 7, 1) or at
            if text:
                st["text"], st["textAt"] = text, _iso(end)
                st["items"].append({"k": k, "role": "assistant", "text": text, "at": _iso(end)})
                if st["turns"]:
                    rs = st["turns"][-1]["replies"]
                    if rs:
                        rs[-1] = rs[-1][:600]
                    rs.append(text[:5000])
                    del rs[:-20]
            if status == DONE and not calls:  # a reply with no tool calls ends the turn
                st["replyAt"] = _iso(end)
                if st["turnAt"] and isinstance(end, int):
                    a = _iso_sec(st["turnAt"])
                    st["lastTurnSec"] = end - a if a else None
        elif typ == TOOL:
            name = _text(_get(p, 5, 4, 2)) or "tool"
            label = _tool_label(name, _text(_get(p, 5, 4, 3)))
            st["items"].append({"k": k, "role": "tool", "text": label, "at": _iso(at)})
            if st["turns"]:
                st["turns"][-1]["tools"] += 1
            if status not in ENDED:
                st["tool"] = label
        last = (typ, status, _all(p, 20, 7) if typ == REPLY else None)
    if last:
        typ, status, calls = last
        st["busy"] = not (typ == REPLY and status in ENDED and not calls) and not (status in (6, 7))
        if not st["busy"]:
            st["tool"] = None
        if status == 7:
            st["error"] = "failed"
    del st["turns"][:-200]
    del st["items"][:-3000]
    return st


def _iso_sec(iso):
    try:
        import calendar
        return calendar.timegm(time.strptime(iso[:19], "%Y-%m-%dT%H:%M:%S"))
    except (TypeError, ValueError):
        return None


def _titles():
    try:
        m = os.path.getmtime(META)
    except OSError:
        return {}
    if m != _TITLES["mtime"]:
        t = {}
        try:
            with open(META, encoding="utf-8") as fh:
                for cid, v in (json.load(fh).get("conversations") or {}).items():
                    s = (v or {}).get("summary") or {}
                    if s.get("Title"):
                        t[cid] = s["Title"]
        except (OSError, ValueError, AttributeError):
            pass
        _TITLES.update(mtime=m, titles=t)
    return _TITLES["titles"]


def _state(cid, mt):
    """Parsed conversation, read again only when its files changed."""
    st = _ST.get(cid)
    if st is not None and st["mt"] == mt:
        return st["st"]
    try:
        parsed = _parse(cid)
    except (OSError, sqlite3.Error, ValueError, IndexError) as e:
        print("agy:", cid[:8], repr(e)[:160], flush=True)
        parsed = None
    _ST[cid] = {"mt": mt, "st": parsed}
    return parsed


def installed():
    return HAS_AGY and os.path.isdir(CONV)


def threads(hours):
    """Conversations written to in the last `hours`, as {"id", "path", "info"} like codex.threads."""
    now, out = time.time(), []
    with _LOCK:
        if not installed():
            return []
        titles = _titles()
        seen = set()
        for f in glob.glob(os.path.join(CONV, "*.db")):
            cid = os.path.basename(f)[:-3]
            if cid in _SKIP:
                continue
            try:
                mt = _mtime(f)
            except OSError:
                continue
            if now - mt > hours * 3600:
                continue
            seen.add(cid)
            st = _state(cid, mt)
            if not st:
                continue
            busy = st["busy"] and now - mt < STALE
            info = {
                "name": titles.get(cid) or _short(st["prompt"] or cid[:8], 40),
                "status": "busy" if busy else "idle",
                "since": int(mt * 1000),
                "model": st["model"], "modelName": st["model"], "effort": None,
                "lastPrompt": _short(st["prompt"], 160) if st["prompt"] else None,
                "lastText": _short(st["text"], 300) if st["text"] else None,
                "lastTextAt": st["textAt"], "lastReplyAt": st["replyAt"],
                "turnStartedAt": st["turnAt"] if busy else None, "lastTurnSec": st["lastTurnSec"],
                "currentTool": st["tool"] if busy else None,
                "error": st["error"], "fresh": not st["replyAt"], "agents": 0,
                "lastWriteAt": int(mt * 1000),
                "_fullPrompt": (st["prompt"] or "")[:3000], "_fullText": (st["text"] or "")[:3000],
            }
            out.append({"id": cid, "path": cid, "info": info})
        for cid in [c for c in _ST if c not in seen]:
            del _ST[cid]
    return out


def _unquote(path):
    from urllib.parse import unquote
    return unquote(path)


def cwd_of(cid):
    """The folder the conversation works in, or None."""
    st = _cached(cid)
    return st.get("cwd") if st else None


def _cached(cid):
    with _LOCK:
        st = _ST.get(cid)
        return st["st"] if st else None


def conversation(cid, limit=40):
    st = _cached(cid) or {"items": []}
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


def turns(cid, limit=40):
    st = _cached(cid) or {"turns": []}
    return [dict(t, replies=list(t["replies"])) for t in st["turns"][-limit:]]


def limits():
    """Gemini model limits from the last `agy usage --json`, in the shape of Claude's statusline."""
    try:
        with open(USAGE, encoding="utf-8") as fh:
            d = json.load(fh)
        at = os.path.getmtime(USAGE)
    except (OSError, ValueError):
        return None
    groups = ((d.get("command") or {}).get("data") or {}).get("groups") or []
    g = next((x for x in groups if str(x.get("name", "")).startswith("Gemini")), groups[0] if groups else None)
    if not g:
        return None
    out = {"at": int(at * 1000)}
    for b in g.get("buckets") or []:
        frac = b.get("remaining_fraction")
        if not isinstance(frac, (int, float)):
            continue
        k = "five_hour" if b.get("window") == "5h" else "seven_day" if b.get("window") == "weekly" else None
        if not k:
            continue
        r = _iso_sec(b.get("reset_time") or "")
        if r and r < time.time():
            out[k] = {"used_percentage": 0}
        else:
            out[k] = {"used_percentage": round((1 - frac) * 100, 1), "resets_at": r}
    return out
