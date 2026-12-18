"""One agy turn, run on the host (not in the container) through tmux run-shell by the board.

    python3 -I agy_job.py <jobdir>

<jobdir> holds what the board wrote: "prompt" (the message), "cwd", and "conv" (a conversation id to continue; absent for
a new conversation). This script starts `agy acp` (Agent Client Protocol, JSON-RPC lines on stdin and stdout), opens or
resumes the session, sends the prompt and waits for the turn to end. It writes:
    pid    its own pid, so the board can stop the turn with SIGTERM
    id     the conversation id, as soon as it is known (a new session takes about 3 s)
    code   {"stopReason", "rc", "error"} when it is done
Progress is read by the board from agy's own conversation files. SIGTERM sends session/cancel, which also ends the tools
agy started. Standard library only: it runs with whatever python3 the host has.
"""
import json, os, shutil, signal, subprocess, sys, threading

job = sys.argv[1]


def put(name, value):
    tmp = os.path.join(job, name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(value if isinstance(value, str) else json.dumps(value))
    os.replace(tmp, os.path.join(job, name))


def get(name):
    try:
        with open(os.path.join(job, name), encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return None


put("pid", str(os.getpid()))
prompt, cwd, conv = get("prompt") or "", (get("cwd") or "").strip() or os.path.expanduser("~"), (get("conv") or "").strip()
agy = shutil.which("agy") or os.path.expanduser("~/bin/agy")
env = dict(os.environ, TMPDIR=os.environ.get("TMPDIR") or os.path.join(job, "tmp"))
os.makedirs(env["TMPDIR"], exist_ok=True)

proc = subprocess.Popen([agy, "acp"], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                        stderr=open(os.path.join(job, "agy.err"), "wb"), env=env)
lock, waiting, results, sid = threading.Lock(), {}, {}, [conv or None]
n = [0]


def write(msg):
    with lock:
        proc.stdin.write((json.dumps(msg) + "\n").encode())
        proc.stdin.flush()


def call(method, params):
    with lock:
        n[0] += 1
        rid = n[0]
        ev = waiting[rid] = threading.Event()
    write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
    ev.wait()
    r = results.pop(rid)
    if "error" in r:
        raise RuntimeError("%s: %s" % (method, (r["error"] or {}).get("message")))
    return r.get("result") or {}


def reader():
    for line in proc.stdout:
        try:
            m = json.loads(line)
        except ValueError:
            continue
        if "id" in m and "method" in m:  # a request from agy: allow permission prompts, refuse the rest
            if m["method"] == "session/request_permission":
                opts = (m.get("params") or {}).get("options") or []
                pick = next((o for o in opts if "allow" in str(o.get("kind", ""))), opts[0] if opts else None)
                res = {"outcome": {"outcome": "selected", "optionId": pick["optionId"]}} if pick else {"outcome": {"outcome": "cancelled"}}
                write({"jsonrpc": "2.0", "id": m["id"], "result": res})
            else:
                write({"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32601, "message": "not supported"}})
        elif "id" in m and m["id"] in waiting:
            results[m["id"]] = m
            waiting.pop(m["id"]).set()
    for rid in list(waiting):  # agy exited: release whoever waits
        results[rid] = {"error": {"message": "agy exited"}}
        waiting.pop(rid).set()


threading.Thread(target=reader, daemon=True).start()


def on_term(*_):
    if sid[0]:
        try:
            # not through write(): the signal may arrive while the main thread holds its lock
            proc.stdin.write((json.dumps({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": sid[0]}}) + "\n").encode())
            proc.stdin.flush()
        except OSError:
            pass


signal.signal(signal.SIGTERM, on_term)
out = {"stopReason": None, "rc": None, "error": None}
try:
    call("initialize", {"protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}})
    if conv:
        call("session/resume", {"sessionId": conv, "cwd": cwd, "mcpServers": []})
    else:
        sid[0] = call("session/new", {"cwd": cwd, "mcpServers": []})["sessionId"]
    put("id", sid[0])
    r = call("session/prompt", {"sessionId": sid[0], "prompt": [{"type": "text", "text": prompt}]})
    out["stopReason"] = r.get("stopReason")
    try:
        call("session/close", {"sessionId": sid[0]})
    except RuntimeError:
        pass
except Exception as e:  # noqa: BLE001 - every failure is reported to the board
    out["error"] = str(e)[:300]
try:
    proc.stdin.close()
except OSError:
    pass
try:
    out["rc"] = proc.wait(timeout=20)
except subprocess.TimeoutExpired:
    proc.terminate()
    out["rc"] = proc.wait()
put("code", out)
