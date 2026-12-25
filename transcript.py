"""Read the end of a session transcript (jsonl) and extract what the board shows."""
import json, os, re, threading, time

TAIL_BYTES = 1_500_000


def _tail_lines(path, nbytes=TAIL_BYTES):
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        if size > nbytes:
            fh.seek(size - nbytes)
            fh.readline()
        data = fh.read()
    for line in data.splitlines():
        try:
            yield json.loads(line)
        except Exception:
            continue


_MD = re.compile(r"(\*\*|__|`+|^#+\s*|^>\s*)", re.M)


def _short(text, n):
    text = _MD.sub("", str(text))
    text = re.sub(r"\|?\s*:?-{3,}:?\s*", " ", text)  # table separator rows
    text = re.sub(r"\s*\|\s*", " / ", text)  # table cells
    text = re.sub(r"(\s*/\s*){2,}", " / ", text).strip(" /")
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def _tool_label(block):
    name = block.get("name", "")
    inp = block.get("input") or {}
    if not isinstance(inp, dict):
        return name
    if name in ("Bash", "BashOutput", "Monitor"):  # command lines may contain secrets, so show only the description
        v = inp.get("description")
        return f"{name}: {_short(v, 70)}" if isinstance(v, str) and v.strip() else name
    for key in ("description", "file_path", "path", "pattern", "query", "url", "skill", "prompt"):
        v = inp.get(key)
        if isinstance(v, str) and v.strip():
            return f"{name}: {_short(v, 70)}"
    return name


# Pictures and files sent from the board: the message carries one such line for each, with the path of the saved file.
# A file keeps its own name after the stamp; it has no spaces (see server.save_file)
PIC_LINE = "Attached image: "
FILE_LINE = "Attached file: "
PIC_NAME = r"\d{8}-\d{6}-[0-9a-f]{16}(?:\.(?:jpg|png)|-[^\s/]+)"
_PIC = re.compile(r"^Attached (?:image|file): /[^\n]*/cc-board/uploads/(" + PIC_NAME + r")[ \t]*$\n?", re.M)
# Files sent from the Claude app or claude.ai arrive as @"path" in the text
APP_NAME = r"[0-9a-f-]{36}/[0-9a-f]{8}-[^\"/\n]+"
_APP = re.compile(r'@"/[^"\n]*/\.claude/uploads/(' + APP_NAME + r')"[ \t]*\n?')
_PIC_LOOSE = re.compile(r"Attached (image|file): /\S*")  # also matches a path that was cut short
_PIC_WORD = {"image": "(사진)", "file": "(파일)"} if os.environ.get("CCB_LANG", "").strip().lower().startswith("ko") else {"image": "(picture)", "file": "(file)"}


def _no_paths(text):
    return _PIC_LOOSE.sub(lambda m: _PIC_WORD[m[1]], text)


def split_pics(text):
    """(text without the upload lines, [upload names]) of a message sent from the board. Used by the Codex and agy readers."""
    pics = _PIC.findall(text)
    return (_PIC.sub("", text).strip() if pics else text), pics


def no_paths(text):
    return _no_paths(text)


# Replies to selected parts of a message, as the Claude app and this board send them: the marker, "> " lines, the comment
_REP_FLAT = re.compile(r"<!-- reply ?\d* --> > .*?(?<=[^\s>])  (?=[^\s>])")  # in "last-prompt" entries line breaks are spaces
_REP_MARK = re.compile(r"^<!-- reply ?\d* -->[ \t]*\n((?:>.*(?:\n|$))+)", re.M)


def _no_quotes(text):
    """The user's own words of a one-line prompt. If only a quote is left (it was cut short), the quote."""
    if not text.startswith("<!-- reply"):
        return text
    own = re.sub(r"<!-- reply.*", "", _REP_FLAT.sub("", text)).strip(" …")
    return own or re.sub(r"<!-- reply ?\d* -->\s*", "", text)


def _cut_quotes(text):
    """Long quotes shortened, so that the comments below them still fit."""
    return _REP_MARK.sub(lambda m: (m[1] if len(m[1]) <= 300 else m[1][:300] + "…\n"), text)


def summarize(path):
    info = {
        "lastPrompt": None, "awaySummary": None, "awayAt": None,
        "lastText": None, "lastTextAt": None, "currentTool": None, "runningAgents": 0,
        "model": None, "effort": None, "mode": None, "contextTokens": None,
        "gitBranch": None, "turnStartedAt": None, "lastTurnSec": None,
        "toolCount": 0, "error": None, "title": None, "permMode": None,
        "_fullPrompt": "", "_fullText": "",
        "lastReplyAt": None,  # time of Claude's last message: when the session really went quiet
        "fresh": True,  # no reply yet in this transcript, or none since /clear
    }
    open_tools = {}
    for d in _tail_lines(path):
        t = d.get("type")
        if t == "last-prompt":
            info["lastPrompt"] = _short(_no_quotes(_no_paths(str(d.get("lastPrompt") or ""))), 160)
            info["_fullPrompt"] = _no_paths(str(d.get("lastPrompt") or ""))[:3000]
        elif t == "custom-title":
            info["title"] = d.get("customTitle")
        elif t == "mode":
            info["mode"] = d.get("mode")
        elif t == "system":
            st = d.get("subtype")
            if st == "away_summary":
                info["awaySummary"] = _short(d.get("content", ""), 260)
                info["awayAt"] = d.get("timestamp")
            elif st == "turn_duration":
                ms = d.get("durationMs") or d.get("duration_ms")
                if isinstance(ms, (int, float)):
                    info["lastTurnSec"] = int(ms / 1000)
        elif t == "user":
            if d.get("isSidechain"):
                continue
            if d.get("gitBranch"):
                info["gitBranch"] = d["gitBranch"]
            if d.get("permissionMode"):  # permission mode when the prompt was sent (a mid-turn change shows from the next prompt)
                info["permMode"] = d["permissionMode"]
            m = d.get("message") or {}
            c = m.get("content")
            is_prompt = isinstance(c, str) or (
                isinstance(c, list) and any(isinstance(b, dict) and b.get("type") == "text" for b in c)
                and not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in c))
            if isinstance(c, str) and c.lstrip().startswith("<command-name>/clear</command-name>"):
                info["fresh"] = True
            if is_prompt and not d.get("isMeta"):
                info["turnStartedAt"] = d.get("timestamp")
                info["toolCount"] = 0
                info["error"] = None
            if isinstance(c, list):
                for b in c:
                    if isinstance(b, dict) and b.get("type") == "tool_result":
                        open_tools.pop(b.get("tool_use_id"), None)
                        if b.get("is_error"):
                            info["error"] = _short(str(b.get("content", ""))[:200], 120)
                        else:
                            info["error"] = None  # a later successful tool clears the earlier failure
        elif t == "assistant":
            if d.get("isSidechain"):
                continue
            m = d.get("message") or {}
            info["fresh"] = False
            info["lastReplyAt"] = d.get("timestamp")
            if m.get("model"):
                info["model"] = m["model"]
            if d.get("effort"):
                info["effort"] = d["effort"]
            u = m.get("usage") or {}
            if u:
                info["contextTokens"] = (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0)
            for b in m.get("content") or []:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "text" and b.get("text", "").strip():
                    info["lastText"] = _short(b["text"], 220)
                    info["_fullText"] = b["text"][:8000]  # used only for the summary API, never sent to the screen
                    info["lastTextAt"] = d.get("timestamp")
                elif b.get("type") == "tool_use":
                    open_tools[b.get("id")] = b
                    info["toolCount"] += 1
    if open_tools:
        last = list(open_tools.values())[-1]
        info["currentTool"] = _tool_label(last)
        info["runningAgents"] = sum(1 for b in open_tools.values() if b.get("name") in ("Agent", "Task"))
    return info


# Claude Code wraps pasted text in a tag with a random id; the board shows the text alone
_PASTE = re.compile(r'\n*<pasted_content id="(\w+)">\n(.*?)\n?</pasted_content id="\1">', re.S)


def _no_paste(text):
    return _PASTE.sub(lambda m: "\n" + m[2], text) if "<pasted_content" in text else text


def _is_command(text):
    t = text.lstrip()
    return t.startswith("<command-") or t.startswith("<local-command") or t.startswith("<system-reminder>")


_CMD = re.compile(r"<command-name>\s*(/?[^<]*?)\s*</command-name>")
_CMD_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)
_CMD_OUT = re.compile(r"<local-command-(?:stdout|stderr)>(.*?)</local-command-(?:stdout|stderr)>", re.S)
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_NOTE_SUM = re.compile(r"<summary>(.*?)</summary>", re.S)
_CHAT = {}  # path -> {"start", "end": byte range already read, "items": [...], "lock"}
_CHAT_LOCK = threading.Lock()
_CHAT_BLOCK = 4_000_000


def _chat_items(raw, off):
    """Chat items of one transcript line: [{"k", "role": "user"|"assistant"|"tool"|"note"|"cmd"|"out", "text", "at"}].
    "k" comes from the line's place in the file, so an item keeps the same key between requests."""
    queued = b'"queued_command"' in raw
    if b'"type":"tool_result"' in raw:
        return _seen(raw, off) if b'"type":"image"' in raw else []  # results can be megabytes each: skip them without parsing
    if not (queued or b'"local_command"' in raw or b'"type":"user"' in raw or b'"type":"assistant"' in raw):
        return []
    try:
        d = json.loads(raw)
    except ValueError:
        return []
    if d.get("isSidechain") or d.get("isMeta"):
        return []
    t, a, at, out = d.get("type"), d.get("attachment"), d.get("timestamp"), []
    if t == "attachment" and isinstance(a, dict) and a.get("type") == "queued_command":
        # a message sent while Claude was working is stored as an attachment, not as a user entry
        t, c = "user", a.get("prompt")
    else:
        c = (d.get("message") or {}).get("content")

    def add(role, text, **more):
        out.append({"k": off * 16 + min(len(out), 15), "role": role, "text": text, "at": at, **more})

    if t == "system":
        c = d.get("content") if d.get("subtype") == "local_command" else None
    if t in ("user", "system") and isinstance(c, str) and _is_command(c):  # a slash command, or what it printed
        m = _CMD.search(c)
        if m:
            args = _CMD_ARGS.search(c)
            name = m.group(1) if m.group(1).startswith("/") else "/" + m.group(1)
            add("cmd", _no_paths((name + " " + (args.group(1) if args else "")).strip())[:2000])
        else:
            text = _ANSI.sub("", "\n".join(_CMD_OUT.findall(c))).strip("\n").rstrip()
            if text.strip():
                add("out", text[:6000])
        return out
    if t == "user":
        if d.get("isCompactSummary"):
            add("note", "", kind="compact")
            return out
        blocks = [{"type": "text", "text": c}] if isinstance(c, str) else [b for b in c or [] if isinstance(b, dict)]
        texts = [b.get("text") or "" for b in blocks if b.get("type") == "text"]
        imgs = ["%d.%d.0" % (off, i) for i, b in enumerate(blocks) if b.get("type") == "image"]
        text = _no_paste("\n".join(x for x in texts if x and not _is_command(x))).strip()
        if text.startswith("<task-notification"):  # a background task reporting back, not the user
            m = _NOTE_SUM.search(text)
            add("note", _short(m.group(1), 200) if m else "", kind="task")
        elif text.startswith("[Request interrupted"):
            add("note", "", kind="stop")
        elif text or imgs:
            pics = _PIC.findall(text) + ["app/" + x for x in _APP.findall(text)]
            if pics:
                text = _APP.sub("", _PIC.sub("", text)).strip()
            add("user", text[:20000], **({"imgs": imgs} if imgs else {}), **({"pics": pics} if pics else {}))
    elif t == "assistant":
        for i, b in enumerate(c if isinstance(c, list) else []):
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "SendUserFile" and _sent_files(b):
                add("file", str(b["input"].get("caption") or "")[:2000],
                    files=[{"name": os.path.basename(p), "ref": "%d.%d.%d" % (off, i, j)} for j, p in enumerate(_sent_files(b))])
            elif isinstance(b, dict) and b.get("type") == "text" and b.get("text", "").strip():
                add("assistant", b["text"][:12000])
            elif isinstance(b, dict) and b.get("type") == "tool_use":
                add("tool", _tool_label(b))
    return out


def _seen(raw, off):
    """Pictures a tool gave Claude (a picture it read, a screenshot it took), as one "seen" item."""
    try:
        d = json.loads(raw)
    except ValueError:
        return []
    c = (d.get("message") or {}).get("content")
    if d.get("type") != "user" or d.get("isSidechain") or d.get("isMeta") or not isinstance(c, list):
        return []
    imgs = ["%d.%d.%d" % (off, i, j) for i, b in enumerate(c) if isinstance(b, dict) and b.get("type") == "tool_result" and isinstance(b.get("content"), list)
            for j, x in enumerate(b["content"]) if isinstance(x, dict) and x.get("type") == "image"]
    return [{"k": off * 16, "role": "seen", "text": "", "at": d.get("timestamp"), "imgs": imgs}] if imgs else []


def _sent_files(block):
    """Paths in a SendUserFile call (Claude handing files to the user)."""
    inp = block.get("input")
    files = inp.get("files") if isinstance(inp, dict) else None
    return [p for p in files if isinstance(p, str) and p] if isinstance(files, list) else []


def media(path, ref):
    """What a "ref" of a chat item points to: ("data", media type, base64 text) for a picture stored in the transcript,
    ("file", path) for a file Claude sent, or None. Only these can be reached, so no other file is ever served."""
    off, i, j = map(int, ref.split("."))
    with open(path, "rb") as fh:
        if off:
            fh.seek(off - 1)
            if fh.read(1) != b"\n":
                return None
        d = json.loads(fh.readline())
    a = d.get("attachment")
    c = a.get("prompt") if d.get("type") == "attachment" and isinstance(a, dict) else (d.get("message") or {}).get("content")
    b = c[i] if isinstance(c, list) and i < len(c) else None
    if not isinstance(b, dict):
        return None
    if b.get("type") == "tool_result" and d.get("type") == "user":  # a picture a tool gave Claude
        got = b.get("content")
        b = got[j] if isinstance(got, list) and j < len(got) and isinstance(got[j], dict) else {}
    if b.get("type") == "image" and d.get("type") != "assistant":
        src = b.get("source") or {}
        return ("data", src.get("media_type"), src["data"]) if src.get("type") == "base64" else None
    if b.get("type") == "tool_use" and b.get("name") == "SendUserFile" and d.get("type") == "assistant":
        files = _sent_files(b)
        return ("file", os.path.join(d.get("cwd") or "/", files[j])) if j < len(files) else None
    return None


def _is_text(m):
    return m["role"] in ("user", "assistant")


def conversation(path, limit=40, seconds=3.0):
    """The last `limit` messages for the chat view, with the tool calls and notices between them.
    Returns {"messages": [...], "more": True if older ones exist}.

    One turn can write many megabytes of tool results, so a fixed-size tail may hold only one message or none.
    This reads backwards from the end until it has enough messages, remembers them, and later reads only new lines.
    A very large file may need more than one call: each call stops after `seconds` and the next one goes on."""
    with _CHAT_LOCK:
        st = _CHAT.pop(path, None) or {"start": None, "end": 0, "items": [], "lock": threading.Lock()}
        _CHAT[path] = st
        for k in list(_CHAT)[:-30]:  # forget files not asked for in a while
            del _CHAT[k]
    with st["lock"], open(path, "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        if st["start"] is None or size < st["end"]:  # first time, or the file was replaced
            st["items"], pos = [], size
            while pos > 0:  # begin after the last complete line
                step = min(65536, pos)
                fh.seek(pos - step)
                i = fh.read(step).rfind(b"\n")
                if i >= 0:
                    pos = pos - step + i + 1
                    break
                pos -= step
            st["start"] = st["end"] = pos
        fh.seek(st["end"])
        for raw in fh:
            if not raw.endswith(b"\n"):  # a line still being written is read next time
                break
            st["items"] += _chat_items(raw, st["end"])
            st["end"] += len(raw)
        have, stop, block = sum(map(_is_text, st["items"])), time.monotonic() + seconds, _CHAT_BLOCK
        while st["start"] > 0 and have < limit and time.monotonic() < stop:
            a = max(0, st["start"] - block)
            fh.seek(a)
            data = fh.read(st["start"] - a)
            if a > 0:
                i = data.find(b"\n") + 1
                if i == 0 or i == len(data):  # one line longer than the block
                    block *= 2
                    continue
                data, a = data[i:], a + i
            block, off, older = _CHAT_BLOCK, a, []
            for raw in data[:-1].split(b"\n"):
                older += _chat_items(raw, off)
                off += len(raw) + 1
            st["items"][:0] = older
            st["start"] = a
            have += sum(map(_is_text, older))
        if have > 1500:  # keep memory bounded when a session runs for days
            drop = st["items"][:-3000]
            if drop:
                st["items"] = st["items"][-3000:]
                st["start"] = st["items"][0]["k"] // 16
        items, n, first = st["items"], 0, 0
        for i in range(len(items) - 1, -1, -1):
            if _is_text(items[i]):
                n += 1
                if n == limit:
                    first = i
                    break
        more = first > 0 or st["start"] > 0
        out, run = [], {}  # run: the "tool" line and the "seen" pictures of the tool calls since the last other item
        for m in items[first:]:
            x = run.get(m["role"])
            if m["role"] not in ("tool", "seen"):
                run = {}
                out.append(dict(m))
            elif x is None:
                x = run[m["role"]] = dict(m, n=1, **({"imgs": list(m["imgs"])} if m["role"] == "seen" else {}))
                out.append(x)
            elif m["role"] == "seen":
                x["imgs"] += m["imgs"]
                x["n"] += 1
            else:
                if len(x["text"]) < 1500:
                    x["text"] += " · " + m["text"]
                x["n"] += 1
        return {"messages": out, "more": more}


_QUEUE_LOCK = threading.Lock()
_QUEUE = {}  # path -> {"off": bytes read, "items": [...], "popped": [...]}


def _queue(path):
    """Follow the queue entries of a transcript: messages sent while Claude works, until Claude takes them."""
    st, size = _QUEUE.get(path), os.path.getsize(path)
    if st is None or size < st["off"]:
        st = _QUEUE[path] = {"off": max(0, size - TAIL_BYTES), "items": [], "popped": []}
    with open(path, "rb") as fh:
        fh.seek(st["off"])
        for raw in fh:
            if not raw.endswith(b"\n"):
                break
            st["off"] += len(raw)
            if b'"queue-operation"' not in raw:
                continue
            try:
                d = json.loads(raw)
            except ValueError:  # the first line read may be cut
                continue
            if d.get("type") != "queue-operation":
                continue
            op, c, items = d.get("operation"), d.get("content"), st["items"]
            c = c if isinstance(c, str) else None
            if op == "enqueue":
                items.append({"q": str(d.get("timestamp")), "raw": c})
                del items[:-100]
                continue
            # "dequeue" does not say which one: Claude Code takes the user's messages before background notices
            i = next((i for i, x in enumerate(items) if (x["raw"] == c if c is not None else not _is_notice(x["raw"]))), 0 if c is None and items else None)
            if i is not None:
                items.pop(i)
            if op == "popAll" and c is not None:
                st["popped"] = (st["popped"] + [(st["off"], c)])[-100:]
    for k in list(_QUEUE)[:-50]:
        del _QUEUE[k]
    return st


def _is_notice(raw):
    return bool(raw) and raw.lstrip().startswith("<task-notification")


def queued(path):
    """Messages still waiting: [{"q": id, "raw", "text", "pics"}]. raw is None for one whose content is not recorded."""
    with _QUEUE_LOCK:
        items = [dict(x) for x in _queue(path)["items"] if not _is_notice(x["raw"])]
    for x in items:
        x["pics"] = _PIC.findall(x["raw"] or "")
        x["text"] = _PIC.sub("", x["raw"] or "").strip()
    return items


def popped(path, after):
    """Messages taken back out of the queue into the input box after byte `after` of the transcript."""
    with _QUEUE_LOCK:
        return [c for off, c in _queue(path)["popped"] if off > after]


_TURNS_LOCK = threading.Lock()
_TURNS = {}  # path -> {"off": bytes read, "turns": [...]}; the whole file is read once, then only new lines


def turns(path, limit=40):
    with _TURNS_LOCK:
        return [dict(t, replies=list(t["replies"])) for t in _turns(path, limit)]


def _turns(path, limit):
    """Request/answer pairs for the flow view: [{"at", "prompt", "replies": [text...], "tools"}].
    A turn starts at each prompt and collects Claude's text replies and tool-call count until the next prompt."""
    st = _TURNS.get(path)
    size = os.path.getsize(path)
    if st is None or size < st["off"]:
        st = _TURNS[path] = {"off": 0, "turns": []}
    out = st["turns"]
    with open(path, "rb") as fh:
        fh.seek(st["off"])
        for raw in fh:
            if not raw.endswith(b"\n"):  # a line still being written is read next time
                break
            st["off"] += len(raw)
            if b'"type":"tool_result"' in raw or not (
                    b'"queued_command"' in raw or b'"type":"user"' in raw or b'"type":"assistant"' in raw):
                continue
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            t, c, a = d.get("type"), (d.get("message") or {}).get("content"), d.get("attachment")
            if t == "attachment" and isinstance(a, dict) and a.get("type") == "queued_command" and a.get("commandMode") == "prompt":
                t, c = "user", a.get("prompt")  # sent while Claude was working
            if t not in ("user", "assistant") or d.get("isSidechain") or d.get("isMeta") or d.get("isCompactSummary"):
                continue
            if t == "user":
                if isinstance(c, str):
                    texts = [c]
                elif isinstance(c, list):
                    texts = [b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text"]
                else:
                    continue
                text = _no_paste("\n".join(x for x in texts if x and not _is_command(x) and not x.startswith("[Request interrupted"))).strip()
                if text:
                    out.append({"at": d.get("timestamp"), "prompt": _cut_quotes(_no_paths(text))[:2500], "replies": [], "tools": 0,
                                "notice": text.startswith("<task-notification")})  # a background task reporting back, not the user
                    del out[:-200]
            elif out:
                for b in c if isinstance(c, list) else []:
                    if isinstance(b, dict) and b.get("type") == "text" and b.get("text", "").strip():
                        rs = out[-1]["replies"]
                        if rs:  # only the last reply is kept long; earlier ones are cut as the summarizer cuts them
                            rs[-1] = rs[-1][:600]
                        rs.append(b["text"][:5000])
                        del rs[:-20]
                    elif isinstance(b, dict) and b.get("type") == "tool_use":
                        out[-1]["tools"] += 1
    if len(_TURNS) > 50:  # forget files not asked for in a while
        for k in list(_TURNS)[:-50]:
            del _TURNS[k]
    _TURNS[path] = _TURNS.pop(path)
    return out[-limit:]
