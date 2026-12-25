"""Claude Code's auto memory for the board: ~/.claude/projects/<folder>/memory/*.md, and MEMORY.md, the list a new
session reads at its start.

Deleting a memory also takes its line out of MEMORY.md. What was deleted is kept in the board's own trash for 30 days,
where Claude Code does not look, so that it can be put back.
"""
import json, os, re, secrets, stat, threading, time

INDEX = "MEMORY.md"
KEEP_DAYS = 30
SIZE_MAX = 1000000
_LINK = re.compile(r"\]\(([^()\s]+\.md)\)")
_ID = re.compile(r"[0-9a-f]{24}\Z")
_LOCK = threading.Lock()


class Refused(Exception):
    pass


def _read(path):
    with open(path, encoding="utf-8", errors="surrogateescape", newline="") as fh:
        return fh.read(SIZE_MAX)


def _write(path, text):  # in place, so that the file keeps its owner, mode and ACL
    with open(path, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write(text)


def _clean(text):  # what goes to the page must be valid UTF-8
    return text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def _head(text):
    """(fields of the frontmatter, the rest). Only the plain "key: value" lines Claude Code writes are understood."""
    m = re.match(r"---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", text, re.S)
    if not m:
        return {}, text
    out = {}
    for line in m.group(1).splitlines():
        k, sep, v = line.strip().partition(":")
        v = v.strip()
        if sep and v and k not in out:
            if v[0] == '"' and v[-1] == '"' and len(v) > 1:
                try:
                    v = str(json.loads(v))
                except ValueError:
                    v = v[1:-1]
            elif v[0] == "'" and v[-1] == "'" and len(v) > 1:
                v = v[1:-1].replace("''", "'")
            out[k] = v
    return out, text[m.end():]


def _target(line):  # the file a line of MEMORY.md is about: its first link
    m = _LINK.search(line)
    return re.sub(r"^\./", "", m.group(1)) if m else None


class Memory:
    def __init__(self, projects, trash):
        self.projects, self.trash, self._cwd = projects, trash, {}

    def _dirs(self):
        """{folder name: real path of its memory folder}. Linked folders are listed once, under their real name;
        a folder that leads out of ~/.claude/projects is left out."""
        out, root = {}, os.path.realpath(self.projects)
        try:
            names = os.listdir(root)
        except OSError:
            return out
        for n in names:
            real = os.path.realpath(os.path.join(root, n, "memory"))
            if os.path.isdir(real) and real.startswith(root + os.sep) and os.path.basename(real) == "memory":
                out[os.path.basename(os.path.dirname(real))] = real
        return out

    def _files(self, d):
        out = []
        for e in os.scandir(d):
            if e.name.endswith(".md") and e.name[0] != "." and e.name != INDEX and e.is_file(follow_symlinks=False):
                out.append((e.name, e.stat().st_mtime))
        return out

    def _index(self, d):
        try:
            return _read(os.path.join(d, INDEX))
        except OSError:
            return ""

    def _folder(self, name, d):  # the working folder: the folder name itself is lossy, so it is read from a transcript
        if name in self._cwd:
            return self._cwd[name]
        top, got = os.path.dirname(d), None
        try:
            logs = sorted((e for e in os.scandir(top) if e.name.endswith(".jsonl")), key=lambda e: -e.stat().st_mtime)[:3]
            for e in logs:
                with open(e.path, "rb") as fh:
                    m = re.search(rb'"cwd":("(?:[^"\\]|\\.)+")', fh.read(200000))
                if m and re.sub(r"[^A-Za-z0-9]", "-", json.loads(m.group(1))) == name:
                    got = json.loads(m.group(1))
                    break
        except (OSError, ValueError):
            pass
        if got:
            home = os.path.expanduser("~")
            for h in (home, os.path.realpath(home), re.sub(r"^/var/services/homes", "/volume1/homes", home)):
                if got == h or got.startswith(h + "/"):
                    got = "~" + got[len(h):]
                    break
            self._cwd[name] = got
        if got:
            return got
        for h in (os.path.realpath(os.path.expanduser("~")), re.sub(r"^/var/services/homes", "/volume1/homes", os.path.expanduser("~"))):  # no transcript left
            h = re.sub(r"[^A-Za-z0-9]", "-", h) + "-"
            if name.startswith(h):
                return "~/" + name[len(h):]
        return name

    def view(self):
        dirs = []
        for name, d in self._dirs().items():
            try:
                files = self._files(d)
            except OSError:
                continue
            index = self._index(d)
            lines, have, listed = index.splitlines(), {f for f, _ in files}, {}
            rows = []
            for line in lines:
                f = _target(line)
                if f in have:
                    listed.setdefault(f, line)
                elif re.match(r"\s*[-*+]\s+\S", line):  # known to new sessions, though there is no file
                    rows.append({"line": _clean(line)})
            for f, at in files:
                try:
                    head, body = _head(_clean(_read(os.path.join(d, f))))
                except OSError:
                    continue
                rows.append({"f": f, "name": head.get("name") or f[:-3], "desc": head.get("description", ""), "type": head.get("type", ""),
                             "at": int(at * 1000), "text": body.strip(), "listed": _clean(listed.get(f, ""))})
            if rows:
                dirs.append({"id": name, "path": self._folder(name, d), "items": rows, "lines": len(lines), "bytes": len(index.encode("utf-8", "surrogateescape"))})
        dirs.sort(key=lambda x: (-len(x["items"]), x["id"]))
        return {"dirs": dirs, "trash": self._trashed(), "days": KEEP_DAYS}

    def _trashed(self):
        out = []
        try:
            names = os.listdir(self.trash)
        except OSError:
            return out
        for n in names:
            p = os.path.join(self.trash, n)
            if not (n.endswith(".json") and _ID.match(n[:-5])):
                continue
            try:
                t = json.loads(_read(p))
                if time.time() * 1000 - t["at"] > KEEP_DAYS * 86400000:
                    os.remove(p)
                    continue
                head = _head(t["text"])[0] if t.get("f") else {}
                out.append({"id": n[:-5], "dir": t["dir"], "at": t["at"], "f": t.get("f"), "name": _clean(head.get("name") or (t.get("f") or "")[:-3]),
                            "listed": _clean(t["lines"][0][1]) if t["lines"] else ""})
            except (OSError, ValueError, KeyError, TypeError, IndexError):
                continue
        return sorted(out, key=lambda x: -x["at"])

    def _dir(self, name):
        d = self._dirs().get(name)
        if not d:
            raise Refused("memgone")
        return d

    def _delete(self, x):
        name = str(x["dir"])
        d, f, want = self._dir(name), x.get("f"), x.get("line")
        lines, text, at = self._index(d).splitlines(keepends=True), None, None
        if f is not None:
            f = str(f)
            path = os.path.join(d, f)
            if "/" in f or "\0" in f or not f.endswith(".md") or f == INDEX or f[0] == ".":
                raise Refused("memgone")
            try:
                st = os.lstat(path)
                if not stat.S_ISREG(st.st_mode):
                    raise Refused("memgone")
                if st.st_size > SIZE_MAX // 4:
                    raise Refused("big")
                text, at = _read(path), st.st_mtime
            except FileNotFoundError:
                raise Refused("memgone")
            gone = [i for i, l in enumerate(lines) if _target(l) == f]
        else:
            gone = [i for i, l in enumerate(lines) if _clean(l.rstrip("\r\n")) == str(want)][:1]
            if not gone or not str(want).strip():
                raise Refused("memgone")
        # the copy first: nothing is lost if a later step fails. Each line is kept with the one above it, to find its place again
        os.makedirs(self.trash, mode=0o700, exist_ok=True)
        tid = secrets.token_hex(12)
        keep = {"dir": name, "f": f, "at": int(time.time() * 1000), "text": text, "mtime": at,
                "lines": [[i, lines[i].rstrip("\r\n"), lines[i - 1].rstrip("\r\n") if i else None] for i in gone]}
        fd = os.open(os.path.join(self.trash, tid + ".json"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(keep, fh)  # ASCII, so broken bytes survive too
        try:
            if gone:
                _write(os.path.join(d, INDEX), "".join(l for i, l in enumerate(lines) if i not in gone))
            if f is not None:
                os.remove(path)
        except OSError:
            if gone:
                try:
                    _write(os.path.join(d, INDEX), "".join(lines))
                except OSError:
                    return tid  # the copy stays: it is the only full one
            os.remove(os.path.join(self.trash, tid + ".json"))
            raise
        return tid

    def _item(self, tid):
        if not _ID.match(tid):
            raise Refused("memgone")
        return os.path.join(self.trash, tid + ".json")

    def _restore(self, tid):
        p = self._item(tid)
        try:
            t = json.loads(_read(p))
        except FileNotFoundError:
            raise Refused("memgone")
        d = self._dir(t["dir"])
        if t.get("f"):
            path = os.path.join(d, t["f"])
            try:
                with open(path, "x", encoding="utf-8", errors="surrogateescape", newline="") as fh:
                    fh.write(t["text"])
            except FileExistsError:  # Claude wrote a new memory under this name since
                raise Refused("memthere")
            os.utime(path, (t["mtime"], t["mtime"]))
        lines = self._index(d).splitlines(keepends=True)
        for i, line, above in t["lines"]:
            if any(l.rstrip("\r\n") == line for l in lines):
                continue
            near = [k + 1 for k, l in enumerate(lines) if l.rstrip("\r\n") == above]
            at = near[0] if near else min(i, len(lines))
            if at and not lines[at - 1].endswith("\n"):
                lines[at - 1] += "\n"
            lines.insert(at, line + "\n")
        if t["lines"]:
            _write(os.path.join(d, INDEX), "".join(lines))
        os.remove(p)

    def change(self, req):
        """{"del": [{"dir", "f"} or {"dir", "line"}]}, {"restore": [ids]} or {"purge": [ids]}. Returns {"ids", "err"}:
        what was done, and the first error if something was not."""
        what = next((k for k in ("del", "restore", "purge") if k in req), None)
        if not what or not isinstance(req[what], list) or not 0 < len(req[what]) <= 1000:
            raise ValueError("bad")
        ids, err = [], ""
        with _LOCK:
            for x in req[what]:
                try:
                    if what == "del":
                        ids.append(self._delete(x))
                    elif what == "restore":
                        self._restore(str(x))
                        ids.append(str(x))
                    else:
                        os.remove(self._item(str(x)))
                        ids.append(str(x))
                except Refused as e:
                    err = err or str(e)
                except OSError as e:
                    print("memory %s:" % what, repr(e)[:200], flush=True)
                    err = err or "memfail"
        return {"ids": ids, "err": err}
