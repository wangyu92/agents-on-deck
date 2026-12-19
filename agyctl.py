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
STUCK = 6 * 3600  # a job still running after this is stopped
# agy on the host; empty means the tmux server's PATH. The job runs on the host, so it gets this through its folder.
BIN = os.path.expanduser(os.environ.get("CCB_AGY_BIN", "").strip())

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
    """Jobs as [{"dir", "id", "pid", "running", "code", "at", "end"}], newest first. Old finished ones are deleted.
    Several threads call this at once, so a folder may vanish under it."""
    out = []
    for d in glob.glob(os.path.join(JOBS, "*")):
        try:
            if not os.path.isdir(d):
                continue
            code = _read(os.path.join(d, "code"))
            pid = _read(os.path.join(d, "pid"))
            pid = int(pid) if pid and pid.isdigit() else None
            at = os.path.getmtime(d)
            started = _read(os.path.join(d, "started"))
            started = float(started) if started else at
            alive = _alive(pid) if pid else False
            running = code is None and (alive or (not pid and time.time() - at < 60))  # 60 s for tmux to start it
            if running and pid and time.time() - started > STUCK:
                os.kill(pid, signal.SIGTERM)  # twice over two polls: the second one ends agy itself
            end = os.path.getmtime(os.path.join(d, "code")) if code is not None else (None if running else at)
        except (OSError, ValueError):
            continue
        if not running and time.time() - at > KEEP:
            shutil.rmtree(d, ignore_errors=True)
            continue
        try:
            code = json.loads(code) if code else None
        except ValueError:
            code = {"error": "bad result"}
        out.append({"dir": d, "id": _read(os.path.join(d, "id")) or _read(os.path.join(d, "conv")), "pid": pid,
                    "running": running, "code": code, "at": started, "end": end})
    return sorted(out, key=lambda j: -j["at"])


def running_ids():
    return {j["id"] for j in jobs() if j["running"] and j["id"]}


def ended():
    """{conversation id: (when its newest board job ended, its error or None)} for jobs that are over."""
    out = {}
    for j in jobs():
        if j["id"] and not j["running"] and j["end"] and j["id"] not in out:
            out[j["id"]] = (j["end"], (j["code"] or {}).get("error") if isinstance(j["code"], dict) else None)
    return out


def _is_daemon(pid):
    """True for the `agy remote-control serve` daemon, which serves the agy web and phone app."""
    try:
        with open("/proc/%s/cmdline" % pid, "rb") as fh:
            argv = fh.read().split(b"\0")
    except OSError:
        return False
    return bool(argv) and os.path.basename(argv[0]) == b"agy" and b"remote-control" in argv and b"serve" in argv


def _open_elsewhere(cid):
    """True if another process has the conversation open. An agy TUI keeps the .db and presence/<id>.lock open for
    as long as it shows that conversation, even when idle (checked on agy 1.6.0). The remote-control daemon keeps only
    the presence lock of a conversation opened on the web (and may keep it after the page is closed), so its lock alone
    does not count (its .db does)."""
    db, lock = "/conversations/" + cid + ".db", "/presence/" + cid + ".lock"
    for p in os.listdir("/proc"):
        if not p.isdigit():
            continue
        try:
            fds = os.listdir("/proc/%s/fd" % p)
        except OSError:
            continue
        daemon = None
        for fd in fds:
            try:
                t = os.readlink("/proc/%s/fd/%s" % (p, fd))
            except OSError:
                continue
            if t.endswith(db):
                return True
            if t.endswith(lock):
                if daemon is None:
                    daemon = _is_daemon(p)
                if not daemon:
                    return True
    return False


_REMOTE = [0.0, None]
_REMOTE_RE = re.compile(rb"\[remote-control-([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}-v\d+)\]")


def remote_instance():
    """The instance id of the running remote-control daemon, for links of the form
    https://antigravity.google.com/r/<id>?p=c%2F<conversation>, or None. Read from the log the daemon writes (its
    log lines carry [remote-control-<id>]); checked once a minute."""
    now = time.time()
    if now - _REMOTE[0] < 60:
        return _REMOTE[1]
    found = None
    for p in os.listdir("/proc"):
        if not p.isdigit() or not _is_daemon(p):
            continue
        logs = []
        try:
            for fd in os.listdir("/proc/%s/fd" % p):
                try:
                    t = os.readlink("/proc/%s/fd/%s" % (p, fd))
                except OSError:
                    continue
                if re.search(r"/log/cli-[0-9_]+\.log$", t) and t not in dict(logs):
                    logs.append((t, "/proc/%s/fd/%s" % (p, fd)))  # opened through /proc: the path may differ here
        except OSError:
            continue
        for _, path in sorted(logs, reverse=True):  # the newest log first
            try:
                with open(path, "rb") as fh:
                    fh.seek(0, 2)
                    fh.seek(max(0, fh.tell() - (4 << 20)))
                    ids = _REMOTE_RE.findall(fh.read())
            except OSError:
                continue
            if ids:
                found = ids[-1].decode()
                break
        if found:
            break
    _REMOTE[:] = [now, found]
    return found


def _run(runner, cwd, text, conv=None, model=None, images=()):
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
        for name, value in (("prompt", text), ("cwd", cwd), ("conv", conv or ""), ("model", model or ""), ("images", "\n".join(images)), ("bin", BIN), ("started", str(time.time()))):
            fd = os.open(os.path.join(d, name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(value)
        q = shlex.quote
        cmd = ('P=$(command -v python3 || echo /usr/bin/python3); "$P" -I %s %s > %s 2>&1'
               % (q(HELPER), q(d), q(os.path.join(d, "out"))))
        try:
            runner(cwd, cmd)
        except Exception:
            shutil.rmtree(d, ignore_errors=True)  # it never started: do not let it count as running
            raise
    return d


def start(runner, text, cwd, wait=40, model=None, images=()):
    """A new conversation. Returns its id once agy has made it (about 3 s)."""
    d = _run(runner, cwd, text, model=model, images=images)
    end = time.time() + wait
    while time.time() < end:
        cid = _read(os.path.join(d, "id"))
        if cid and CONV_RE.match(cid):
            return cid
        code = _read(os.path.join(d, "code"))
        if code:
            try:
                err = str(json.loads(code).get("error") or "")
            except ValueError:
                raise AgyError("agyfail")
            raise AgyError(err if err == "agynobin" else "agyfail:" + err[:120])
        time.sleep(0.3)
    pid = _read(os.path.join(d, "pid"))  # too slow: stop it, so "not sent" stays true and a retry makes no twin
    if pid and pid.isdigit() and _alive(int(pid)):
        os.kill(int(pid), signal.SIGTERM)
    raise AgyError("agyslow")


def send(runner, cid, text, cwd, model=None, images=()):
    if not CONV_RE.match(cid):
        raise AgyError("gone")
    _run(runner, cwd, text, cid, model, images)


def stop(cid):
    for j in jobs():
        if j["running"] and j["id"] == cid and j["pid"] and _alive(j["pid"]):
            os.kill(j["pid"], signal.SIGTERM)  # agy_job.py turns it into session/cancel
            return True
    return False
