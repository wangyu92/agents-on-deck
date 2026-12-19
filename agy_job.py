"""One agy turn, run on the host (not in the container) through tmux run-shell by the board.

    python3 -I agy_job.py <jobdir>

<jobdir> holds what the board wrote: "prompt" (the message), "cwd", "conv" (a conversation id to continue; absent for
a new conversation), "model", "images" (picture paths, one a line) and "bin" (the agy binary; empty means PATH). This script starts `agy acp` (Agent Client Protocol, JSON-RPC lines on stdin and stdout), opens or
resumes the session, sends the prompt and waits for the turn to end. It writes:
    pid    its own pid, so the board can stop the turn with SIGTERM
    id     the conversation id, as soon as it is known (a new session takes about 3 s)
    code   {"stopReason", "rc", "error"} when it is done
Progress is read by the board from agy's own conversation files. SIGTERM sends session/cancel, which also ends the tools
agy started. Standard library only: it runs with whatever python3 the host has.
"""
import base64, json, os, shutil, signal, subprocess, sys, threading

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
prompt, conv, model = get("prompt") or "", (get("conv") or "").strip(), (get("model") or "").strip()
images = [x for x in (get("images") or "").split("\n") if x.strip()]  # pictures from the board, as paths on this host
cwd = (get("cwd") or "").strip()
if not os.path.isdir(cwd):  # a workspace that was deleted since: work in the home folder rather than fail
    cwd = os.path.expanduser("~")
agy = shutil.which((get("bin") or "").strip() or "agy")  # None when missing: reported as "agynobin" below
env = dict(os.environ, TMPDIR=os.environ.get("TMPDIR") or os.path.join(job, "tmp"))
os.makedirs(env["TMPDIR"], exist_ok=True)
OPEN_WAIT = 120  # initialize, session/new and session/resume; the prompt itself may take as long as it takes

proc = None
lock, waiting, results, sid = threading.Lock(), {}, {}, [conv or None]
n, closing, terms = [0], [False], [0]


def write(msg):
    with lock:
        proc.stdin.write((json.dumps(msg) + "\n").encode())
        proc.stdin.flush()


def call(method, params, timeout=None):
    with lock:
        n[0] += 1
        rid = n[0]
        ev = waiting[rid] = threading.Event()
    write({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
    if not ev.wait(timeout):
        waiting.pop(rid, None)
        raise RuntimeError("%s: no answer in %d s" % (method, timeout))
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
        if not isinstance(m, dict):
            continue
        if "id" in m and "method" in m:  # a request from agy: allow permission prompts once, refuse the rest
            if m["method"] == "session/request_permission":
                opts = (m.get("params") or {}).get("options") or []
                # Allow this one call only, like a person pressing "allow once". Never "always" (that would change agy's
                # saved settings) and never a guess: with no allow_once choice the call is refused.
                pick = next((o for o in opts if isinstance(o, dict) and o.get("kind") == "allow_once" and o.get("optionId")), None)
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


def on_term(*_):
    """Stop: cancel the turn, so agy ends it and the tools it started. Before a session exists, or on a second
    SIGTERM, end agy itself. Only flags and plain writes here: the main thread may be anywhere."""
    terms[0] += 1
    if proc is None or closing[0]:
        return
    try:
        if sid[0] and terms[0] == 1:
            # not through write(): the signal may arrive while the main thread holds its lock
            proc.stdin.write((json.dumps({"jsonrpc": "2.0", "method": "session/cancel", "params": {"sessionId": sid[0]}}) + "\n").encode())
            proc.stdin.flush()
        else:
            proc.kill()
    except Exception:  # noqa: BLE001 - a closed pipe or a write already under way; the turn ends either way
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


signal.signal(signal.SIGTERM, on_term)
out = {"stopReason": None, "rc": None, "error": None}
try:
    if not agy:
        raise RuntimeError("agynobin")
    proc = subprocess.Popen([agy, "acp"], cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=open(os.path.join(job, "agy.err"), "wb"), env=env)
    threading.Thread(target=reader, daemon=True).start()
    if terms[0]:
        raise RuntimeError("stopped")
    call("initialize", {"protocolVersion": 1, "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}, "terminal": False}}, OPEN_WAIT)
    if conv:
        opened = call("session/resume", {"sessionId": conv, "cwd": cwd, "mcpServers": []}, OPEN_WAIT)
    else:
        opened = call("session/new", {"cwd": cwd, "mcpServers": []}, OPEN_WAIT)
        sid[0] = opened["sessionId"]
    put("id", sid[0])
    try:  # the models agy offers, for the board's model menu
        avail = (opened.get("models") or {}).get("availableModels")
        if avail:
            tmp = os.path.join(os.path.dirname(os.path.dirname(job)), "models.json.tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(avail, fh)
            os.replace(tmp, tmp[:-4])
    except (OSError, TypeError, AttributeError):
        pass
    if model:  # the conversation keeps it for later turns
        call("session/set_model", {"sessionId": sid[0], "modelId": model}, OPEN_WAIT)
    if terms[0]:
        raise RuntimeError("stopped")
    blocks = [{"type": "text", "text": prompt}]
    for path in images:  # ACP image blocks; agy announces promptCapabilities.image
        with open(path, "rb") as fh:
            blocks.append({"type": "image", "mimeType": "image/png" if path.lower().endswith(".png") else "image/jpeg", "data": base64.b64encode(fh.read()).decode()})
    r = call("session/prompt", {"sessionId": sid[0], "prompt": blocks})
    out["stopReason"] = r.get("stopReason")
    try:
        call("session/close", {"sessionId": sid[0]}, 30)
    except RuntimeError:
        pass
except Exception as e:  # noqa: BLE001 - every failure is reported to the board
    out["error"] = str(e)[:300]
finally:
    closing[0] = True
    if proc is not None:
        try:
            proc.stdin.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            out["rc"] = proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            out["rc"] = proc.wait()
    put("code", out)
