# cc-board

A self-hosted board for the coding agents running on one machine: Claude Code sessions, Codex threads and Antigravity CLI (agy) conversations, each agent in its own tab. It shows which sessions are waiting for you, which just finished, and which are still working, and it chimes or sends a push notification when one needs you or ends. From a phone, tablet or any browser you can also read each conversation, send messages, pictures and files, stop a turn, start new Codex and agy chats, and jump to the session in the Claude, ChatGPT or agy app.

한국어: [README.ko.md](README.ko.md)

![cc-board on an iPad mini, light mode](docs/screenshot.png)

Dark mode: [docs/screenshot-dark.png](docs/screenshot-dark.png). All sessions in the screenshots are made up.

## What it shows

- Sections: Needs you (red) > Just finished (2 h by default, orange) > Working (blue) > Idle (small chips).
- Needs-you cards say why the session is waiting (approval, an answer, an open dialog) and for how long.
- Cards show the session name, the running tool, a one-line summary, the last prompt, the permission mode, context %, model and effort, cost and tokens, memory, and the number of running subagents.
- The header shows counts, then the tab's own usage in a box (limit bars with when you would run out at the current pace: weekly only for Claude, which also shows today's tokens, 5-hour and weekly for Codex and agy; the box keeps the same height on every tab, a dash where nothing is recorded), then the machine (memory, CPU, disk, API balance), which stays in place when you switch tabs. The alert, sound and keep-awake buttons sit behind the settings button at the right of the counts; a dot on it means one of them is on.
- The Claude button on a card opens that session on claude.ai/code or in the Claude app (for remote sessions).
- Tapping a card shows the flow of the session: each request and its result as two short lines (the last 40, when summaries are on). The Messages button switches to the messages themselves (prompts, replies, tool calls); scroll up to load earlier ones. Each request is summarized once with the Claude API and cached in `~/.cache/cc-board/flows.json`; a running request is summarized after it ends. The server summarizes the requests of all live sessions ahead of time (checking every 20 seconds), so the view usually opens with summaries ready. Both views update live. With `CCB_SEND` on, the Messages view also has a box for sending a message to the session (below). This shows full message text, so keep the access key on.
- Codex threads (if `~/.codex` exists) get their own Codex tab next to Claude in the title; the other tab shows how many of its sessions need you or just finished. The Codex tab shows Codex's 5-hour and weekly limits, taken from the last usage Codex recorded in its own files (so they update when Codex runs).
- Antigravity CLI (agy) conversations (if `~/.gemini/antigravity-cli` exists) get an agy tab the same way: conversations typed in the TUI, sent from the web or phone, or started from the board; `agy -p` runs are not shown. Its tab shows the Gemini models' 5-hour and weekly limits, from `agy usage --json`, which the server runs on the host through tmux every 10 minutes while agy conversations are on the board.
- Codex and agy cards show: working or finished, last request and reply, model, effort, context %, tokens, and running sub-agents. Their flow and messages open like Claude sessions; with sending on they take messages too (see "Sending messages"). `codex exec` runs are not shown.
- Long messages (over 4 KB) are pasted into Claude Code as one block, as a paste from the keyboard is; a message can be up to 100,000 characters.
- Text stays the same size; when the sessions do not fit, the page scrolls. Dark mode follows the device.

## Requirements

- A Linux machine that runs Claude Code, Codex or agy (any of them), with Docker (compose v2). The board must run on the same machine as the sessions. Sending to Claude sessions needs them to run inside tmux.
- On macOS or without Docker, see "Running without Docker".
- An Anthropic API key, only if you want summaries.

## Install

1. Clone it.
   ```sh
   git clone https://github.com/wangyu92/cc-board.git ~/cc-board
   ```
2. Hook it into your Claude Code statusline. Context %, cost, and limits are only available through the statusline, so this step is needed. In `~/.claude/settings.json`:
   ```json
   "statusLine": {"type": "command", "command": "~/cc-board/hooks/statusline-tee.sh ~/.claude/statusline.sh"}
   ```
   Replace `~/.claude/statusline.sh` with the statusline command you already use. If you have none, leave it out; your terminal statusline will then be empty.
3. Start it. The first run creates `.env` and an access key, then starts the container.
   ```sh
   ~/cc-board/start.sh
   ```
4. Open `http://127.0.0.1:8791` and enter the access key from `~/.config/cc-board/key`. On a tablet, use Share > Add to Home Screen to run it like an app.

The container uses `restart: unless-stopped`, so it comes back after a reboot. Run `./start.sh` again after changing code or `.env`. If you only change `index.html`, open screens reload within 3 seconds without a restart.

## Settings (.env)

| Name | Default | Meaning |
| --- | --- | --- |
| `CCB_HOME` | `$HOME` of the user running start.sh | Home that holds `~/.claude` |
| `CCB_UID`, `CCB_GID` | `id -u`, `id -g` | User the container runs as |
| `CCB_TZ` | Machine time zone | Day boundary for "today" tokens |
| `CCB_HOST`, `CCB_PORT` | `127.0.0.1`, `8791` | Address and port to bind |
| `CCB_AUTH` | `always` | When to require the access key (below) |
| `CCB_LANG` | `en` | Default screen language and summary language (`en`, `ko`) |
| `CCB_SUMMARY_MODEL` | `claude-opus-5-5` | Model for summaries |
| `CCB_DONE_MIN` | `120` | Minutes a finished session stays in "Just finished" |
| `CCB_OLD_HOURS` | `24` | Hours after which an idle session moves to "Idle, over {h}h" |
| `CCB_REMIND_MIN` | `5` | Minutes between repeat chimes while a session needs you (`0` = once) |
| `CCB_POLL_SEC` | `3` | Seconds between screen refreshes |
| `CCB_PUSH_DONE_MIN` | `1` | Notify about a finished turn only if it took at least this many minutes (`0` = always) |
| `CCB_PUSH_CONTACT` | placeholder | Contact address (`mailto:` or `https:`) that push services see |
| `CCB_NEW_CWD` | your home folder | Folder new Claude, Codex and agy chats from the board work in |
| `CCB_NEW_CMD` | `claude` | Command typed into the new tmux pane to start a Claude chat (your shell's aliases apply) |
| `CCB_NEW_TMUX` | the tmux session most Claude sessions run in | tmux session that gets the new panes |
| `CCB_AGENT_STALE_MIN` | `30` | Minutes without activity after which a subagent counts as finished |

## Access key and remote viewing

The board shows parts of your prompts and replies, so do not leave it open without a key. The key is in `~/.config/cc-board/key`. Enter it once and the device remembers it, or open the board with `?key=...`. Ten wrong keys from one IP within 10 minutes block that IP for 15 minutes. Failed attempts go to `~/.cache/cc-board/access.log` and show at the bottom of the screen.

| `CCB_AUTH` | Behavior |
| --- | --- |
| `always` | Every `/api/` request needs the key. |
| `local` | Direct connections from localhost need no key. Requests carrying `X-Real-IP` or `X-Forwarded-For` (through a reverse proxy) still need it. |
| `off` | Never asks for a key. Use only on a network you trust. |

- For viewing from a tablet, a private network such as Tailscale works well. In userspace mode, Tailscale hands tailnet connections to localhost, so `local` opens them without a key.
- To publish it, put an HTTPS reverse proxy in front and make sure the proxy sets `X-Real-IP` or `X-Forwarded-For`. Keep-awake (Wake Lock) only works over HTTPS.
- If you bind `CCB_HOST=0.0.0.0` on a LAN, keep `always`.

## Sending messages (optional, off by default)

Set `CCB_SEND` in `.env` and run `./start.sh`. The Messages view then has a box at the bottom. The server types the text into the session's tmux pane and presses Enter, so it only works for sessions started inside tmux.

| `CCB_SEND` | Behavior |
| --- | --- |
| `off` | No box (default) |
| `local` | Only direct connections, not ones through a reverse proxy |
| `on` | Anyone with the access key |

**The session acts on whatever it receives, so with `on` the access key is enough to run commands as you on this machine.** Turn it on only if you accept that. Sending always asks for the key, even where `CCB_AUTH` lets a device view without one.

- A message sent while Claude is working waits in Claude Code's queue, the same as typing in the terminal.
- If the session is waiting for a permission or an answer, the message is refused, because Enter would pick one of the options.
- Text already typed but not sent in that terminal goes out together with your message.
- Slash commands work (`/clear`, `/compact`, `/context`, your own commands and skills). Typing `/` lists common ones. After `/clear` the view follows the session to its new id. Commands that open a dialog (`/model`, `/usage`, `/config`) show it in the chat view with arrow, Select and Close buttons. Permission prompts and questions are still answered in Claude only.
- While Claude works or waits for you, the line above the message box says so. While it works there is a Stop button (two taps), the same as Esc in the terminal. A prompt stopped before any answer goes back into the message box. Messages waiting in the queue still run.
- Cancel: a message sent while Claude works has a Cancel button until Claude reads it. The text goes back into the message box if that is empty. Claude Code can only take back all waiting messages at once, so the others are sent again in the same order.
- New Claude chat: with sending on, the Claude tab has a `New chat` button too. The first message opens a new tmux pane next to the running sessions (a window with one pane is split, otherwise a new window opens, in the background), types `CCB_NEW_CMD` into its shell in `CCB_NEW_CWD`, waits for Claude Code's input box, then sends the message. It needs at least one Claude session already running in tmux, since that is how the container reaches the host's tmux server. If Claude Code does not come up within 45 seconds, or shows a dialog first (such as trusting a new folder), the pane is closed and the board says so.
- End a session: the power button next to the pencil, tapped twice within 3 seconds. A Claude session gets SIGTERM, as when its terminal closes (the conversation is kept and can be resumed), and its tmux pane closes when only the shell is left. Codex and agy chats are not processes of their own: a turn the board started is stopped and the chat leaves the board until something new is written to it (`~/.cache/cc-board/hidden.json`).
- Rename: tap the session name or the pencil next to it. It runs `/rename` in the terminal, also while Claude is working, and is refused if that terminal has unsent text.
- Model and effort: the button at the top of the chat (for example "Opus 5.5 · medium") changes them for that session only; the default for new sessions stays. It works the `/model` and `/effort` dialogs in the terminal, and stops if that terminal has unsent text.
- Media: pictures, sound, video and files that Claude sent (SendUserFile), and pictures sent to the session, appear in the Messages view. Pictures open large; sound and video play in place. The server hands out only files sent in the conversation, at signed addresses that expire after one to two days. HTML opens in a sandbox, apart from the board. Pictures Claude only read while working are not shown, and deleted files keep just their name.
- Side chat: the `Side` tab of the Messages view asks about the conversation without interrupting it. Through the session's tmux the server runs `claude -p --resume <session> --fork-session --no-session-persistence` on the host, so Claude Code answers in a copy of the conversation with the same model (subscription usage). Only Read, Grep and Glob are available and nothing reaches the session. Follow-up questions carry the earlier questions and answers; the chat is kept in `~/.cache/cc-board/side/` for 7 days. `Use in the message box` under an answer takes it to the main conversation. It does not share history with the terminal's `/btw` or the Claude app's side chat.
- Codex and agy: with sending on, their tabs have a `New chat` button, and their chats get a message box and a Stop button (pictures and files too; no slash commands, terminal dialogs or side chat, which are Claude terminal features). Pictures go to Codex as `localImage` and to agy as ACP image blocks; files are named by path in the message, as for Claude, and the agent opens them. Codex chats can be renamed with the pencil (`thread/name/set`); agy has no way to set a name from outside, so it has no pencil. New chats work in `CCB_NEW_CWD` (default: your home folder). The model button at the top lists the models the agent offers (Codex `model/list`, `agy models`) with their efforts; the choice goes with your next message, the chat keeps it, and new chats start with the last choice (kept in the browser). Until you pick one, a new chat uses the agent's own default.
  - Codex: the server talks to the Codex app-server daemon that the ChatGPT app's remote control uses (`codex app-server --managed-daemon`), through its socket. Chats started here also appear in the ChatGPT app. Turns run with approval policy `never` (nobody is there to approve) and your default sandbox. A message sent while Codex works joins the running turn. A conversation that a separate Codex process is writing (`codex --no-daemon`, a plugin) is refused. Stop interrupts the turn; a command Codex already started may run to its end.
  - agy: each message runs `agy acp` on the host through tmux (`agy_job.py`, copied to `~/.cache/cc-board/agy/`), at most 3 at a time; a new chat takes a few seconds to appear. agy has no lock per conversation, so a conversation that is open elsewhere (the TUI, the web) is refused: two writers would overwrite each other's steps. Permission prompts are answered `allow once`, never `always`. Stop cancels the turn and the commands it started; a failed message shows as an error on the card.
  - Outside links: in a home screen app, links that leave the board (the agy button, links in answers) open in the device browser instead of a sheet inside the app (iOS `x-safari-https://`, Android intent). claude.ai and chatgpt.com links are left for the Claude and ChatGPT apps.
  - Open in Codex: when the Codex daemon runs with remote control on (`remoteControlEnabled` in `~/.codex/app-server-daemon/settings.json`), Codex cards and chats get a `Codex` button. On iPhone and iPad it links to `https://chatgpt.com/codex/open-app?codex_thread_id=<id>`, which the ChatGPT app opens (universal link). The Android app does not take that link, so on Android the button sends an intent for the ChatGPT app with `https://chatgpt.com/codex/remote/thread/<id>?hostId=<environment id>`; the server reads the environment id (`env_...`, not the server id) from the remote-control enrollment in `~/.codex/state_5.sqlite`. Without the app, the web page opens. The phone must be paired with the host (`codex remote-control pair`).
  - Open in agy: when the host runs the `agy remote-control start` daemon, agy cards and chats get an `agy` button that opens the conversation on antigravity.google.com. The server reads the instance id from the daemon's log. The daemon holds only the presence lock of conversations opened on the web, so that lock alone does not block sending.
- Copy: each message in the Messages and Side views has a copy button next to its time. Answers are copied as their Markdown source; sent messages as shown.
- Replies: select text in the Messages view and press `Reply` below it. A reply box opens right below the quoted text. Collect several and send them together with your message. They are sent in the form the Claude app uses (`<!-- reply N -->` and `> ` quotes).
- Pictures and files: use the `+` button (on Android it opens a menu: camera, photos, files), paste, or drop them on the chat (up to 6 per message). The browser shrinks pictures to 2000 px JPEG; other files go up unchanged, up to 50 MB each. The server saves them in `~/.cache/cc-board/uploads` and deletes them after 7 days. The message carries the file paths and Claude opens them with its Read tool, so a session that is not in bypass mode may ask for permission to read that folder.

## Summaries (optional)

Needs-you and just-finished cards can show a one-line summary of the last prompt and reply, made with the Claude API.

- Summaries turn on when `~/.config/anthropic/api_key` (mode 600) exists. Without Docker, the server also reads `ANTHROPIC_API_KEY`. Without a key the board runs without summaries.
- The last prompt and reply are sent to the Anthropic API, and this costs API credits. Each reply is summarized once. Calls and token counts are logged in `~/.cache/cc-board/summary.log`.
- To show your remaining balance, write your Console balance and its time to `~/.cache/cc-board/balance.json`, for example `{"balance": 12.34, "at": "2026-12-01 09:00:00"}`. The board subtracts summary costs since then.

## Try it with fake data

`python3 docs/demo.py` serves the board with made-up sessions at `http://127.0.0.1:8799`, without reading `~/.claude`. Add `--lang ko` for Korean. The screenshots were made this way.

## Running without Docker

Docker Desktop on macOS cannot see host processes, so every session would look dead. On macOS, or without Docker, run the server directly. Python 3.8 or later is enough; add `pip install anthropic` for summaries.

```sh
CCB_AUTH=always python3 -I ~/cc-board/server.py
```

The memory and CPU bars read Linux `/proc`, so they are missing on macOS. The disk bar shows the disk that holds `~/.claude`. Start-on-boot is up to you (launchd or systemd). This has been tested on Linux only, not yet on macOS.

## Where the data comes from

1. `~/.claude/sessions/*.json`: session name, state (busy, shell, idle, waiting), why it is waiting, remote session ID. Dead pids are skipped.
2. `~/.cache/cc-board/<sessionId>.json`: the statusline JSON saved by the hook (context %, cost, limits, model, effort). It may be missing while a session is quiet; context % is then estimated from the transcript.
3. `~/.claude/projects/*/<sessionId>.jsonl`: the end of the transcript (last prompt, running tool, last reply, permission mode). `tokens.py` counts tokens incrementally (`~/.cache/cc-board/tokens.state`).
4. `<sessionId>/subagents/`: running subagents and workflow agents. Agents with no activity for 30 minutes (`CCB_AGENT_STALE_MIN`) are not counted.

5. `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl` and `~/.codex/session_index.jsonl` (mounted read-only): Codex threads written to in the last `CCB_OLD_HOURS` and their names. A thread is working while its last turn has started and not ended; an unfinished turn in a file untouched for 15 minutes counts as ended.
6. `~/.gemini/antigravity-cli/conversations/<id>.db` (SQLite with protobuf rows, read from a copy so the WAL is included) and `cache/conversation_metadata.json` (titles), both mounted read-only.

Items 1, 3, 5 and 6 are undocumented Claude Code, Codex and agy internals. If either changes its format, some values may go blank; the board is written to keep running anyway.

## Files

| File | Role |
| --- | --- |
| `server.py` | HTTP server, session data, access key |
| `transcript.py` | Reads the end of each transcript |
| `codex.py` | Reads Codex rollout files (optional) |
| `agy.py` | Reads agy conversation files (optional) |
| `codexctl.py` | Starts, continues and stops Codex chats through its app-server daemon |
| `agyctl.py`, `agy_job.py` | Start, continue and stop agy chats (the job runs on the host) |
| `tokens.py` | Token counts per session and per day |
| `summarizer.py` | One-line summaries with the Claude API (optional) |
| `push.py` | Push notifications (optional) |
| `index.html` | The whole UI (no build step) |
| `hooks/statusline-tee.sh` | Saves the statusline JSON |
| `docs/demo.py` | Demo server with fake sessions |
| `start.sh`, `docker-compose.yml`, `Dockerfile` | Running it |

## Screen options

- `?lang=en` or `?lang=ko` switches the language on that device and remembers it. Otherwise `CCB_LANG` decides.
- `?open=app` opens sessions in the Claude desktop app, `?open=web` opens them on claude.ai. Saved on that device. By default Mac and Windows use the app and other devices use the web.
- `?theme=a|c|0` picks another design; `?theme=auto` returns to the default (paper layout that follows dark mode).
- Alerts: push notifications, also with the board closed. They come when a session needs you (not for menus you opened yourself) and when a turn of at least a minute ends (`CCB_PUSH_DONE_MIN`), Codex and agy chats included; turns you stopped are left out. Tapping one opens that session. The button sends a test at once. It needs an https address; on iPhone and iPad, add the board to the Home Screen and turn alerts on in that app (iOS 16.4 or later). The text (session name, last reply) is encrypted for the device and passes through the push service of the browser maker (Apple, Google, Mozilla, Microsoft). Without Docker, run `pip install cryptography`; otherwise the button is hidden.
- Sound: two high notes when a session needs you, one low note when one finishes. While a session still needs you, it chimes again every 5 minutes (`CCB_REMIND_MIN`). Browsers require one tap on the sound button before it can play.

## License

MIT. See [LICENSE](LICENSE).
