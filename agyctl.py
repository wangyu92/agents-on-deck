"""Start, continue and stop agy conversations from the board.

The container has neither agy nor its sign-in, so each turn runs on the host: the server writes a job folder under
~/.cache/cc-board/agy/jobs/ and starts agy_job.py there through tmux run-shell (the same way as the side chat).
agy_job.py drives `agy acp` and writes the conversation id, its pid and the result into the job folder.

agy has no lock per conversation: two writers on one conversation overwrite each other's steps. So a conversation that
another process has open (the TUI, a running job) is refused.
"""
import glob, json, os, re, shlex, shutil, signal, threading, time, uuid

HOME = os.path.expanduser("~")
ROOT = os.path.join(HOME, ".cache", "cc-board", "agy")
JOBS = os.path.join(ROOT, "jobs")
HELPER = os.path.join(ROOT, "agy_job.py")  # copied here from the code folder, which the host may not know the path of
CONV_RE = re.compile(r"^[0-9a-f-]{36}$")
MAX_JOBS = 3  # each one holds an agy process of about 300 MB
KEEP = 24 * 3600

_lock = threading.Lock()


class AgyError(Exception):
    pass


def install(src):
    """Copy agy_job.py where the host can run it."""
    os.makedirs(JOBS, exist_ok=True)
    tmp = HELPER + ".tmp"
    shutil.copyfile(src, tmp)
    os.replace(tmp, HELPER)


def _read(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return None


def _alive(pid):
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as fh:
            return b"agy_job.py" in fh.read()
    except (OSError, ValueError):
        return False


def jobs():
    """Jobs as [{"dir", "id", "pid", "running", "code", "at"}], newest first. Old finished ones are deleted."""
    out = []
    for d in glob.glob(os.path.join(JOBS, "*")):
        if not os.path.isdir(d):
            continue
        code = _read(os.path.join(d, "code"))
        pid = _read(os.path.join(d, "pid"))
        pid = int(pid) if pid and pid.isdigit() else None
        at = os.path.getmtime(d)
        started = _read(os.path.join(d, "started"))
        running = code is None and (_alive(pid) if pid else time.time() - at < 60)  # 60 s for tmux to start it
        if not running and time.time() - at > KEEP:
            shutil.rmtree(d, ignore_errors=True)
            continue
        try:
            code = json.loads(code) if code else None
        except ValueError:
            code = {"error": "bad result"}
        out.append({"dir": d, "id": _read(os.path.join(d, "id")) or _read(os.path.join(d, "conv")), "pid": pid,
                    "running": running, "code": code, "at": float(started) if started else at})
    return sorted(out, key=lambda j: -j["at"])


def running_ids():
    return {j["id"] for j in jobs() if j["running"] and j["id"]}


def _open_elsewhere(cid):
    """True if a process other than our jobs has the conversation file open (a TUI, the remote daemon)."""
    target = cid + ".db"
    for p in os.listdir("/proc"):
        if not p.isdigit():
            continue
        try:
            fds = os.listdir("/proc/%s/fd" % p)
        except OSError:
            continue
        for fd in fds:
            try:
                if os.readlink("/proc/%s/fd/%s" % (p, fd)).endswith("/conversations/" + target):
                    return True
            except OSError:
                pass
    return False


def _run(runner, cwd, text, conv=None):
    with _lock:
        js = jobs()
        if sum(j["running"] for j in js) >= MAX_JOBS:
            raise AgyError("agybusy")
        if conv and any(j["running"] and j["id"] == conv for j in js):
            raise AgyError("agyrunning")
        if conv and _open_elsewhere(conv):
            raise AgyError("agyopen")
        d = os.path.join(JOBS, time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:8])
        os.makedirs(d)
        for name, value in (("prompt", text), ("cwd", cwd), ("conv", conv or ""), ("started", str(time.time()))):
            fd = os.open(os.path.join(d, name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(value)
        q = shlex.quote
        cmd = ('P=$(command -v python3 || echo /usr/bin/python3); "$P" -I %s %s > %s 2>&1'
               % (q(HELPER), q(d), q(os.path.join(d, "out"))))
        runner(cwd, cmd)
    return d


def start(runner, text, cwd, wait=40):
    """A new conversation. Returns its id once agy has made it (about 3 s)."""
    d = _run(runner, cwd, text)
    end = time.time() + wait
    while time.time() < end:
        cid = _read(os.path.join(d, "id"))
        if cid and CONV_RE.match(cid):
            return cid
        code = _read(os.path.join(d, "code"))
        if code:
            try:
                raise AgyError("agyfail:" + str(json.loads(code).get("error") or "")[:120])
            except ValueError:
                raise AgyError("agyfail")
        time.sleep(0.3)
    raise AgyError("agyslow")


def send(runner, cid, text, cwd):
    if not CONV_RE.match(cid):
        raise AgyError("gone")
    _run(runner, cwd, text, cid)


def stop(cid):
    for j in jobs():
        if j["running"] and j["id"] == cid and j["pid"] and _alive(j["pid"]):
            os.kill(j["pid"], signal.SIGTERM)  # agy_job.py turns it into session/cancel
            return True
    return False
