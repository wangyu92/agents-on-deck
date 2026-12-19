"""Start, continue and stop Codex threads through the local Codex app-server daemon.

The daemon (`codex app-server --listen unix:// --managed-daemon`, the one the ChatGPT app's remote control uses) listens on
a unix socket that speaks WebSocket, one JSON-RPC 2.0 message per text frame. ~/.codex/app-server-control/
app-server-control.sock links to the socket, which lies in the daemon's /tmp; the container reaches it through
/proc/<daemon pid>/root. Each action opens a short connection and closes it: a turn keeps running after the client
disconnects, and the board follows its progress in the rollout files (codex.py).

The protocol is marked experimental by Codex; field names here were checked against codex-cli 0.175.
Server-to-client requests (approvals, token refresh) are never answered here, so turns started here run with
approvalPolicy "never": nobody would be there to approve a command.
"""
import base64, json, os, select, socket, struct, time

LINK = os.path.join(os.path.expanduser("~"), ".codex", "app-server-control", "app-server-control.sock")
TIMEOUT = 15


class CodexError(Exception):
    pass


def _daemon_pid():
    try:
        procs = os.listdir("/proc")
    except OSError:  # no /proc (macOS): no daemon this board can reach
        return None
    for p in procs:
        if not p.isdigit():
            continue
        try:
            with open("/proc/%s/cmdline" % p, "rb") as fh:
                a = fh.read().split(b"\0")
        except OSError:
            continue
        if a and a[0].endswith(b"codex") and b"app-server" in a and b"--managed-daemon" in a:
            return int(p)
    return None


def _socket_path():
    pid = _daemon_pid()
    if not pid:
        raise CodexError("nodaemon")
    try:
        target = os.readlink(LINK)
    except OSError:
        raise CodexError("nodaemon")
    return "/proc/%d/root%s" % (pid, target if target.startswith("/") else os.path.join(os.path.dirname(LINK), target))


class _Conn:
    def __init__(self):
        self.s = socket.socket(socket.AF_UNIX)
        self.s.settimeout(TIMEOUT)
        try:
            self.s.connect(_socket_path())
        except OSError as e:
            self.s.close()
            raise CodexError("nodaemon") from e
        try:
            self._open()
        except Exception as e:
            self.s.close()
            if isinstance(e, CodexError):
                raise
            raise CodexError("nodaemon" if isinstance(e, OSError) else "handshake") from e

    def _open(self):
        key = base64.b64encode(os.urandom(16))
        self.s.sendall(b"GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                       b"Sec-WebSocket-Key: " + key + b"\r\nSec-WebSocket-Version: 13\r\n\r\n")
        buf = b""
        while b"\r\n\r\n" not in buf:
            d = self.s.recv(4096)
            if not d:
                raise CodexError("handshake")
            buf += d
        head, self.buf = buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise CodexError("handshake")
        self.n = 0
        self.call("initialize", {"clientInfo": {"name": "cc_board", "title": "cc-board", "version": "1"}})
        self.notify("initialized")

    def close(self):
        try:
            self.s.sendall(self._frame(b"", 0x8))
        except OSError:
            pass
        self.s.close()

    @staticmethod
    def _frame(data, op=0x1):
        n = len(data)
        head = bytes([0x80 | op])
        head += bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536 else bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        return head + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(data))

    def _read(self, n):
        while len(self.buf) < n:
            d = self.s.recv(65536)
            if not d:
                raise CodexError("closed")
            self.buf += d
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _message(self):
        data = b""
        while True:
            b0, b1 = self._read(2)
            n = b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read(8))[0]
            mask = self._read(4) if b1 & 0x80 else None
            body = self._read(n)
            if mask:
                body = bytes(b ^ mask[i & 3] for i, b in enumerate(body))
            op = b0 & 0x0F
            if op == 0x9:  # ping
                self.s.sendall(self._frame(body, 0xA))
                continue
            if op == 0x8:
                raise CodexError("closed")
            if op in (0x0, 0x1, 0x2):
                data += body
                if b0 & 0x80:
                    return json.loads(data)

    def notify(self, method, params=None):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self.s.sendall(self._frame(json.dumps(msg).encode()))

    def call(self, method, params):
        self.n += 1
        rid = self.n
        self.s.sendall(self._frame(json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}).encode()))
        while True:
            m = self._message()
            if not isinstance(m, dict):
                continue
            if m.get("id") == rid and "method" not in m:
                if "error" in m:
                    raise CodexError(str((m["error"] or {}).get("message") or "error")[:200])
                return m.get("result") or {}
            # notifications and server requests are ignored; a request we do not answer stays with other clients


def _with(fn):
    c = _Conn()
    try:
        return fn(c)
    except CodexError:
        raise
    except OSError as e:  # the daemon went away or stopped answering
        raise CodexError("nodaemon") from e
    except (ValueError, KeyError, TypeError, AttributeError) as e:  # an answer of a shape this code does not know
        raise CodexError("codexproto") from e
    finally:
        c.close()


def _held_elsewhere(tid):
    """True if a process other than the daemon has the thread's rollout open: a Codex with its own app-server
    (`codex --no-daemon`, the Claude Code plugin) is writing it, and a second writer would fork its history."""
    daemon, tail = _daemon_pid(), "-%s.jsonl" % tid
    for p in os.listdir("/proc"):
        if not p.isdigit() or int(p) == daemon:
            continue
        try:
            fds = os.listdir("/proc/%s/fd" % p)
        except OSError:
            continue
        for fd in fds:
            try:
                link = os.readlink("/proc/%s/fd/%s" % (p, fd))
            except OSError:
                continue
            if link.endswith(tail) and "/rollout-" in link:
                return True
    return False


def _turn(tid, text, model, effort, images=()):
    # pictures go in as localImage items: the daemon runs on the host, where the board's upload folder has the same path
    p = {"threadId": tid, "input": [{"type": "text", "text": text, "text_elements": []}] + [{"type": "localImage", "path": x} for x in images]}
    if model:  # from this turn on, the thread keeps them
        p["model"] = model
    if effort:
        p["effort"] = effort
    return p


def models():
    """The models the daemon offers, as model/list gives them."""
    return _with(lambda c: c.call("model/list", {}).get("data") or [])


def start(text, cwd, name=None, model=None, effort=None, images=()):
    """A new thread with one message. Returns the thread id. Model and effort are the user's defaults unless given."""
    def go(c):
        t = c.call("thread/start", dict({"cwd": cwd, "approvalPolicy": "never"}, **({"model": model} if model else {})))["thread"]
        if name:
            try:
                c.call("thread/name/set", {"threadId": t["id"], "name": name})
            except CodexError:
                pass
        try:
            c.call("turn/start", _turn(t["id"], text, model, effort, images))
        except (CodexError, OSError):
            try:  # no message went in: do not leave an empty thread behind
                c.call("thread/delete", {"threadId": t["id"]})
            except (CodexError, OSError):
                pass
            raise
        return t["id"]
    return _with(go)


def send(tid, text, model=None, effort=None, images=()):
    """Send a message to a thread. While a turn runs, Codex adds it to that turn."""
    if _held_elsewhere(tid):
        raise CodexError("codexopen")

    def go(c):
        c.call("thread/resume", {"threadId": tid, "excludeTurns": True, "approvalPolicy": "never"})
        c.call("turn/start", _turn(tid, text, model, effort, images))
    return _with(go)


def stop(tid):
    """Interrupt the running turn. Returns False if none was running."""
    def go(c):
        d = c.call("thread/turns/list", {"threadId": tid, "limit": 1}).get("data") or []
        if not d or d[0].get("status") != "inProgress":
            return False
        c.call("turn/interrupt", {"threadId": tid, "turnId": d[0]["id"]})
        return True
    return _with(go)


def available():
    try:
        _socket_path()
        return True
    except (CodexError, OSError):
        return False


def remote_enabled():
    """True if the app-server daemon runs with remote control on, so the ChatGPT app can open its threads."""
    try:
        with open(os.path.join(os.path.expanduser("~"), ".codex", "app-server-daemon", "settings.json"), encoding="utf-8") as fh:
            return bool(json.load(fh).get("remoteControlEnabled")) and available()
    except (OSError, ValueError, AttributeError):
        return False


_HOST = [0, None]


def host_id():
    """The id the ChatGPT app knows this machine by: the environment id of its remote control enrollment (env_..., not
    the server id srv_..., which the app does not take), cached for a minute. Its Android app opens a thread from
    chatgpt.com/codex/remote/thread/<thread>?hostId=<this>."""
    if time.time() - _HOST[0] > 60:
        _HOST[0], _HOST[1] = time.time(), None
        try:
            import sqlite3
            db = os.path.join(os.path.expanduser("~"), ".codex", "state_5.sqlite")
            c = sqlite3.connect("file:%s?mode=ro" % db, uri=True, timeout=2)
            try:
                r = c.execute("SELECT environment_id FROM remote_control_enrollments ORDER BY updated_at DESC LIMIT 1").fetchone()
            finally:
                c.close()
            _HOST[1] = r[0] if r and r[0] else None
        except Exception:  # noqa: BLE001 - a missing table or locked file only drops the Android thread link
            pass
    return _HOST[1]


def rename(tid, name):
    """Set the thread's name, as the Codex app's rename does."""
    return _with(lambda c: c.call("thread/name/set", {"threadId": tid, "name": name}))


def compact(tid):
    """Shorten the thread's context, as /compact does in Codex. Progress shows up in its rollout."""
    if _held_elsewhere(tid):
        raise CodexError("codexopen")

    def go(c):
        c.call("thread/resume", {"threadId": tid, "excludeTurns": True, "approvalPolicy": "never"})
        c.call("thread/compact/start", {"threadId": tid})
    return _with(go)


def side(tid, text, note, secs, stopped):
    """A side question: answered in an ephemeral, read-only fork of the thread, so nothing is saved and the thread
    itself is not touched. Waits on this connection for the answer. stopped() is polled to give up early."""
    def go(c):
        f = c.call("thread/fork", {"threadId": tid, "ephemeral": True, "excludeTurns": True, "approvalPolicy": "never",
                                   "sandbox": "read-only", "developerInstructions": note})
        fid = f["thread"]["id"]
        turn = c.call("turn/start", {"threadId": fid, "input": [{"type": "text", "text": text, "text_elements": []}],
                                     "approvalPolicy": "never", "sandboxPolicy": {"type": "readOnly"}})["turn"]["id"]
        end, parts = time.time() + secs, []
        while True:
            if stopped() or time.time() > end:
                try:
                    c.call("turn/interrupt", {"threadId": fid, "turnId": turn})
                except (CodexError, OSError):
                    pass
                raise CodexError("stopped" if stopped() else "timeout")
            if not c.buf and not select.select([c.s], [], [], 1)[0]:
                continue
            m = c._message()
            p = m.get("params") or {} if isinstance(m, dict) else {}
            if m.get("method") == "item/completed" and (p.get("item") or {}).get("type") == "agentMessage":
                parts.append(str(p["item"].get("text") or ""))
            elif m.get("method") == "turn/completed" and (p.get("turn") or {}).get("id") in (turn, None):
                return "\n\n".join(x for x in parts if x.strip()).strip()
    return _with(go)
