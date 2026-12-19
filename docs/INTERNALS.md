# cc-board internals

How the board works inside. For installing and using it, see the [README](../README.md). This file is in English only.

Most of what is described here depends on undocumented files and behaviour of Claude Code, Codex and agy. The Codex protocol field names were checked against codex-cli 0.175 (see `codexctl.py`); Claude Code and agy file formats were not checked against a specific version.

## Container and host

- `docker-compose.yml` uses `pid: host` so the server can tell whether session processes are alive, and `network_mode: host` so it can bind to localhost. Docker Desktop runs containers in a VM, where both reach the VM instead of the machine.
- Data folders are mounted at the same paths as on the host, so paths inside session files still work. Code (`/app`) and `~/.claude` are read-only; `~/.cache/cc-board` is writable.
- `start.sh` creates the mounted folders before `docker compose up`; otherwise Docker would create them owned by root. It reads only the keys it needs from `.env` (it does not source it, because compose accepts unquoted values with spaces and the shell does not) and exports them so compose sees the same values.
- `start.sh` sets these for compose; they are not meant for `.env`:
  - `CCB_CODEX`: `~/.codex`, or an empty placeholder folder under `~/.cache/cc-board/no-codex` when Codex is not installed.
  - `CCB_AGY_CONV`, `CCB_AGY_CACHE`: agy's `conversations` and `cache` folders, or the placeholder `~/.cache/cc-board/no-agy`.
  - `CCB_HAS_AGY`: `1` or `0`. The server cannot tell the placeholder from a real folder, so with `0` it treats agy as not installed. When unset (running without Docker), the folder check alone decides.
- tmux is not mounted. The server finds a session's tmux socket through `/proc/<pid>/root`, which also avoids Docker creating the socket folder as root after a reboot. Commands that must run on the host (agy, side questions, `agy usage`) go through tmux `run-shell` on the tmux server of a live Claude session. That is why agy control needs at least one Claude Code session inside tmux (`nohostrunner` otherwise).
- When `/proc/self` is missing (macOS), the server prints `send disabled: no /proc` and forces `CCB_SEND` to off, and the page's CONFIG says `send: false`.

## Snapshot (`/api/sessions`)

Besides sessions, the snapshot carries:

- `diag`: `sessDir` (the session registry folder exists), `sessFiles` (registry `*.json` count), `alive` (live ones), `statusline` (statusline JSONs in `~/.cache/cc-board` that carry `session_id`), `tmux` (a tmux runner exists). The page uses it for the empty-state hints.
- `codexDaemon`: the Codex daemon socket is reachable.
- `agyRunner`: agy is installed and a tmux runner exists.
- `newChat`: the agents that can start a new chat (`claude` only with a tmux runner, `agy` only when `agyRunner`).
- Optional parts (other limits, agent models, Codex remote, agy, API spend, memory, CPU, disk, today's tokens) are built one by one; a part that fails becomes empty and its error is logged once (again only when it changes).

## Claude Code

- `~/.claude/sessions/*.json` is the session registry: name, state (busy, shell, idle, waiting), why it is waiting, remote session ID, pid and tmux pane. Dead pids are skipped.
- `~/.claude/projects/*/<sessionId>.jsonl` is the transcript. `transcript.py` reads its end; `tokens.py` counts tokens incrementally (`~/.cache/cc-board/tokens.state`).
- Context % without statusline data is estimated from the transcript: the last context token count divided by the session's context size, the last size seen, or 200,000. The page marks it with `~`.
- The flow view uses the last 40 request/answer pairs of the transcript.
- `<sessionId>/subagents/`: running subagents and workflow agents; no activity for `CCB_AGENT_STALE_MIN` minutes counts as finished.

### Typing into a session

- The server types into the session's tmux pane with `send-keys` and presses Enter. Messages over 4,000 bytes are loaded into a tmux buffer and pasted with `paste-buffer -p` (bracketed paste), because tmux refuses a command over about 16 KB; Claude Code takes them as one block, as a paste from the keyboard.
- A message is refused while the session waits (`waitingFor` in the registry, or a dialog on screen), because Enter would pick an option.
- Cancel: Claude Code can only take back all waiting messages at once, so the board takes them all back and sends the others again in the same order.
- Slash-command dialogs (`/model`, `/usage`, `/config`) are read from `capture-pane` and driven with arrow keys, Enter and Esc. Model and effort changes work the `/model` and `/effort` dialogs; rename runs `/rename`.
- Ending a session sends SIGTERM, as when its terminal closes, and closes the tmux pane when only the shell is left.

### New Claude chat

The container reaches the host's tmux server through a running Claude session. With `CCB_NEW_LAYOUT=window` (default) the new pane is a new background window in `CCB_NEW_TMUX`; with `split`, the last window is split when it has one pane, otherwise a new window opens. The server types `CCB_NEW_CMD` in `CCB_NEW_CWD` (home if that folder does not exist on the host) and waits up to 45 seconds:

- no registry record naming the pane appears: `nosession`
- a dialog shows first (such as trusting the folder): `newdialog`
- a record but no input box: `noinput`
- a tmux or OS error: `tmux`

In each case it kills only the pane it made.

### Side questions

Through the session's tmux the server runs `claude -p --resume <session> --fork-session --no-session-persistence` on the host, with the session's model and effort, so Claude Code answers in a copy of the conversation (subscription usage). Only Read, Grep and Glob are allowed. Follow-up questions carry the earlier questions and answers; the chat is kept in `~/.cache/cc-board/side/` for 7 days.

Codex threads: the server connects to the app-server daemon, calls `thread/fork` with `ephemeral: true`, `sandbox: read-only` and the side note as `developerInstructions`, starts a turn with a read-only sandbox policy, and waits on that connection for `item/completed` (agent messages) until `turn/completed`. Stop sends `turn/interrupt` to the fork. Nothing is written to a rollout. `/compact` in a Codex chat calls `thread/resume` then `thread/compact/start`.

### Media

- Pictures and files Claude sent (SendUserFile) and pictures sent to the session are served from `/api/media` at signed addresses. The signature is an HMAC of the session, the file reference and the day, keyed with the access key, so links expire after one to two days and a new key invalidates them. Files the session sent are served only while that session is alive, since the server finds them through its process.
- HTML opens in a sandbox, apart from the board.
- Uploads from the board go to `~/.cache/cc-board/uploads` and are deleted after 7 days. Pictures are shrunk by the browser to 2000 px JPEG; other files go up unchanged, up to 50 MB.
- Replies are sent in the form the Claude app uses (`<!-- reply N -->` and `> ` quotes).

### Ending Codex and agy chats

They are not processes of their own: a turn the board started is stopped, and the chat is hidden (`~/.cache/cc-board/hidden.json`) until something new is written to it.

## Codex

- Threads: `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl` and `~/.codex/session_index.jsonl` (names), mounted read-only. A thread is working while its last turn has started and not ended; an unfinished turn in a file untouched for 15 minutes counts as ended. Limits come from the last usage Codex recorded in these files.
- Control (`codexctl.py`): the app-server daemon (`codex app-server --listen unix:// --managed-daemon`) listens on a unix socket that speaks WebSocket, one JSON-RPC 2.0 message per text frame. `~/.codex/app-server-control/app-server-control.sock` links to the socket, which lies in the daemon's `/tmp`; the container reaches it through `/proc/<daemon pid>/root`. Each action opens a short connection and closes it; a turn keeps running after the client disconnects, and the board follows it in the rollout files.
- Server-to-client requests (approvals, token refresh) are never answered, so turns run with approval policy `never`.
- Pictures go to Codex as `localImage` items (the daemon runs on the host, where the upload folder has the same path). Rename uses `thread/name/set`; the model list comes from `model/list`.
- Open in Codex: on iPhone and iPad the button links to `https://chatgpt.com/codex/open-app?codex_thread_id=<id>`, which the ChatGPT app opens (universal link). The Android app does not take that link, so on Android the button sends an intent for the ChatGPT app with `https://chatgpt.com/codex/remote/thread/<id>?hostId=<environment id>`. The server reads the environment id (not the server id) from the remote-control enrollment in `~/.codex/state_5.sqlite`. Without the app, the web page opens.

## agy

- Conversations: `~/.gemini/antigravity-cli/conversations/<id>.db` (SQLite with protobuf rows, read from a copy so the WAL is included) and `cache/conversation_metadata.json` (titles), both mounted read-only. `agy -p` runs are not shown.
- Each message runs `agy acp` on the host through tmux (`agy_job.py`, copied to `~/.cache/cc-board/agy/`), at most 3 at a time. The binary is `CCB_AGY_BIN`, otherwise `agy` on the tmux server's PATH; the container's environment is not visible on the host, so `agyctl.py` writes the binary into the job folder, and the job reports `agynobin` when it is not found.
- Pictures go to agy as ACP image blocks. Permission prompts are answered `allow once`.
- Limits: `agy usage --json`, run through tmux every 10 minutes while agy conversations are on the board. Models: `agy models`.
- Open in agy: the server reads the instance id from the log of the `agy remote-control` daemon. The daemon holds only the presence lock of conversations opened on the web, so that lock alone does not block sending.

## Page

- Outside links: in a home screen app, links that leave the board (the agy button, links in answers) open in the device browser instead of a sheet inside the app (iOS `x-safari-https://`, Android intent). claude.ai and chatgpt.com links are left for the Claude and ChatGPT apps.
- The header's usage box keeps the same height on every tab, with a dash where nothing is recorded; the machine bars stay in place when you switch tabs.
- The Korean web font (Pretendard, from cdn.jsdelivr.net) is loaded only when the screen language is Korean; otherwise the system font is used.

## Summaries

- `summarizer.py` reads the key from `CCB_ANTHROPIC_KEY_FILE` (default `~/.config/anthropic/api_key`); `ANTHROPIC_API_KEY` only with `CCB_SUMMARY=on`. If a `workspace_id` file sits next to the key file, it is sent as the `anthropic-workspace-id` header.
- Card summaries are cached in `~/.cache/cc-board/summaries.json`, flow summaries in `flows.json`, so a restart does not call the API again. Each call is one line in `summary.log`.
- Flow summaries have their own queue with 4 workers. Priority 0 is a chat view someone has open, 1 is summarizing ahead (`CCB_SUMMARY_PREWARM=on`, every 20 seconds, recently active sessions first).
- Input per flow request: the prompt up to 2,500 characters, the last reply up to 5,000, earlier replies up to 600 each and 2,500 together.
- The API balance in the header: the balance in `balance.json` minus the cost of the calls in `summary.log` since its time, priced with `PRICE` in `server.py`. There is no balance API, so this is an estimate.

## Push

`push.py` sends Web Push. The server's identity is `~/.cache/cc-board/push/vapid.pem`; deleting it means every device has to turn alerts on again. The text is encrypted for each device (aes128gcm).
