# Agents on Deck

Formerly cc-board. The container, the config and cache folders (`~/.config/cc-board`, `~/.cache/cc-board`) and the `CCB_` settings keep that name, so existing installs keep working.

A self-hosted board for the coding agents running on one machine: Claude Code sessions, Codex threads and Antigravity CLI (agy) conversations, each agent in its own tab. It shows which sessions are waiting for you, which just finished, and which are still working, and it chimes or sends a push notification when one needs you or ends. From a phone, tablet or any browser you can also read each conversation, send messages, pictures and files, stop a turn, start new chats, and jump to the session in the Claude, ChatGPT or agy app.

한국어: [README.ko.md](README.ko.md)

![Agents on Deck in a browser, light mode](docs/screenshot.png)

Dark mode: [docs/screenshot-dark.png](docs/screenshot-dark.png). All sessions in the screenshots are made up.

How it works inside (data formats, tmux tricks, daemon protocols): [docs/INTERNALS.md](docs/INTERNALS.md).

## Why

Several Claude Code sessions (and Codex or agy chats) each stop at some point to wait for you: a permission prompt, a question, or a finished task. Agents on Deck lets you see which one is waiting, and why, away from the terminal, especially on your phone, and reply to the ones that only need a message.

A day with it:

1. In the morning you start a few Claude Code sessions inside tmux on a Linux machine that is always on (a server, a NAS, a desktop).
2. You leave your desk.
3. Your phone shows an alert: a session finished, or needs you.
4. For a finished turn, you send the next instruction from the Messages view. A needs-you card says why (a permission prompt, a question); you answer that in the terminal or with Open in Claude.

It fits you if you run several sessions at once on an always-on Linux machine.

It does not fit you if:

- you use one session at a time in front of a laptop (when the laptop sleeps, the board and its alerts stop too), or
- you want to answer permission prompts remotely. The board cannot do that (see [Sending](#sending-optional)).

## What you need

| Setup | What works | What it needs |
| --- | --- | --- |
| Minimum: Claude Code + Docker Engine | Status cards, reading conversations (Flow and Messages), estimated context % | rootful Docker Engine with compose v2 (not Docker Desktop, not rootless Docker), `~/.claude/sessions` |
| + statusline hook (recommended) | Exact context %, cost, weekly limit bar, model and effort | `hooks/statusline-tee.sh` (Install step 2) |
| + tmux and `CCB_SEND` | Sending to Claude, Stop, rename, model change, new chat, ending a session, side questions | Sessions running inside tmux, Linux `/proc` |
| + Codex | Codex threads | `~/.codex` |
| + Codex daemon | Sending to Codex, new Codex chats | The Codex app-server daemon (see [Codex](#codex)) |
| + agy | agy conversations | `~/.gemini/antigravity-cli` |
| + agy control | Sending to agy, new agy chats, its limit bars and model list | At least one Claude Code session running inside tmux |
| + HTTPS | Push alerts, keep-awake, alerts in the iOS home screen app | `tailscale serve` or a reverse proxy (see [Open it from your phone](#open-it-from-your-phone)) |
| + API key | Card summaries and flow summaries (paid) | `~/.config/anthropic/api_key` |

The board must run on the same machine as the sessions.

Support: Linux + Docker Engine: tested. Linux without Docker: tested. macOS without Docker: untested, and view-only at best (see [Running without Docker / macOS](#running-without-docker--macos)). Windows: no.

Flag and command names in this README were read from the help output of Claude Code 2.1.353 and codex-cli 0.175.0. The files the board reads are internal to those tools and can change between versions.

## tmux in 30 seconds

tmux keeps terminal sessions running after you close the terminal window. Each terminal inside it is a *pane*. The board sends messages by typing into the pane a Claude Code session runs in, so only sessions started inside tmux can receive messages.

```sh
tmux new -s cc      # a new tmux session named cc
claude              # start Claude Code inside it
```

Detach with Ctrl-b then d; come back with `tmux attach -t cc`. To reopen an earlier conversation inside tmux, run `claude --resume`.

Without tmux the board still shows every session; only sending is missing.

## Before you put it on the internet

The board shows your prompts and replies. **The access key is the only thing between the internet and this.** **With `CCB_SEND=on`, the session acts on whatever it receives, so the access key is enough to run commands as you on this machine.** Turn sending on only if you accept that.

What a message from the board can do, per agent:

- Claude: the session keeps its current permission mode (the setting that decides which tools run without asking). If you start `claude` with an alias that adds `--permission-mode bypassPermissions` or `--dangerously-skip-permissions`, messages from the board run tools without asking.
- Codex: turns started from the board run with approval policy `never` (nobody is there to approve) and your default sandbox.
- agy: permission questions are answered `allow once`, never `always`.
- New chats start in `CCB_NEW_CWD` (default: your home folder).

Other points:

- `CCB_AUTH=local` and `CCB_SEND=local` let in any loopback connection (from 127.0.0.1 or ::1) that carries no `X-Real-IP` or `X-Forwarded-For` header, without a key. That includes other users on the same machine, an `ssh -L` tunnel, and tunnels that do not add those headers. With Tailscale in userspace mode, tailnet connections also arrive on localhost, so `local` opens them without a key. Use `always` for any address others can reach.
- Recommended order for remote access: (1) Tailscale only; (2) a reverse proxy with single sign-on or an access gateway in front; (3) a public address protected only by the key, and then only with `CCB_SEND=off`.
- Check before you go public: from outside, `curl -s -o /dev/null -w '%{http_code}' https://<your address>/api/sessions` must print `401`.
- Ten wrong keys from one IP within 10 minutes block that IP for 15 minutes. The IP comes from the proxy headers, so this is a backup, not a defense. Failed attempts go to `~/.cache/cc-board/access.log` and show at the bottom of the screen.
- A `?key=` link ends up in proxy logs and in whatever you shared it through.
- Rotate the key: delete `~/.config/cc-board/key` and run `./start.sh` again. Signed media links stop working at the same time.
- Media links (pictures and files in the Messages view) carry their own signature. Anyone with such a link can open that file, so do not share them.
- The container is not a sandbox: it uses the host's process list (`pid: host`) and network (`network_mode: host`) and runs tmux commands on the host (`run-shell`). These are needed to see sessions and to type into them.

Where data leaves the machine:

| Feature | What leaves | Where it goes |
| --- | --- | --- |
| Summaries | Claude, Codex and agy conversation text | Anthropic API, billed to your API key |
| Push alerts | Session name and last reply, encrypted for the device | The push service of the browser maker (Apple, Google, Mozilla, Microsoft) |
| Side questions | The conversation | Claude Code, counted against your Claude plan usage |
| Korean screen font | The viewing device's IP | cdn.jsdelivr.net (only when the screen language is Korean) |

## Install

1. Clone it and start it. The first run copies `.env.example` to `.env` (filling in your home folder, user and group ids and time zone), creates an access key, and starts the container.
   ```sh
   git clone https://github.com/wangyu92/agents-on-deck.git ~/cc-board
   ~/cc-board/start.sh
   ```
   Run it as the user who owns `~/.claude`, not as root; that user must be in the `docker` group. `start.sh` stops with a message on macOS and on Docker Desktop.
2. Hook it into your Claude Code statusline (recommended). The statusline is the line Claude Code draws under its input box; Claude Code passes it a JSON with context %, cost, limits, model and effort, and this is the only place those values come from. Without the hook, the weekly limit shows `—`, cost is missing, and context % is an estimate (marked `~`). In `~/.claude/settings.json`:
   ```json
   "statusLine": {"type": "command", "command": "~/cc-board/hooks/statusline-tee.sh ~/.claude/statusline.sh"}
   ```
   Replace `~/.claude/statusline.sh` with the statusline command you already use; the hook saves the JSON and passes it on. For example, `"command": "~/cc-board/hooks/statusline-tee.sh npx ccusage statusline"`. If your old command has pipes or other shell syntax, wrap it: `... statusline-tee.sh sh -c '<old command>'`. If you have none, leave it out; your terminal statusline will then be empty.
   To check it: after the next reply in any session, a file named `<session id>.json` appears in `~/.cache/cc-board/` (`ls ~/.cache/cc-board/`; the folder also holds the board's own files such as `flows.json`).
3. Open `http://127.0.0.1:8791` on this machine and enter the access key from `~/.config/cc-board/key`. Each device remembers the key once entered; you can also open the board with `?key=...` in the address. On a tablet or phone, use Share > Add to Home Screen to run it like an app.
4. Open it from your phone: see the next section.

The container uses `restart: unless-stopped`, so it comes back after a reboot. Run `./start.sh` again after changing code or `.env`. If you only change `index.html`, open screens reload within 3 seconds without a restart. The last line `start.sh` prints shows the settings that matter most: `auth=… send=… summaries=… new_cwd=…`.

### Open it from your phone

The board listens on 127.0.0.1 only by default. Three ways to reach it from another device:

| Route | Push alerts | Keep-awake | iOS home screen app alerts (iOS 16.4+) |
| --- | --- | --- | --- |
| (a) Tailscale with `tailscale serve` (HTTPS) | yes | yes | yes |
| (b) Same LAN, plain http | no | no | no |
| (c) Public HTTPS reverse proxy | yes | yes | yes |

Push alerts and keep-awake (Wake Lock) need an https address; that is why route (b) has none of them.

**(a) Tailscale.** Tailscale is a private network between your own devices (a *tailnet*). On the board's machine:

```sh
tailscale serve --bg --https=443 http://127.0.0.1:8791
```

Use another port (for example `--https=8443`) if 443 is taken. Then open `https://<machine name>.<tailnet name>.ts.net` (add `:8443` for another port) on the phone. The `--bg` and `--https` flags are from `tailscale serve --help`. This route has been used with Tailscale in userspace mode; it is untested with kernel-mode Tailscale. Whether `serve` adds `X-Forwarded-For` (which makes `CCB_AUTH=local` ask for the key) is also untested, so keep `CCB_AUTH=always`.
Without `serve`, in userspace mode, `http://<machine name>:8791` on the tailnet also reaches a board bound to 127.0.0.1, but over plain http.

**(b) Same LAN.** In `.env`, set `CCB_HOST=0.0.0.0` and keep `CCB_AUTH=always`, run `./start.sh`, and open `http://<machine's LAN IP>:8791`.

**(c) Public reverse proxy.** Put an HTTPS reverse proxy in front of `http://127.0.0.1:8791`. It must set `X-Real-IP` or `X-Forwarded-For`, so that `local` modes do not treat proxied requests as local. Read [Before you put it on the internet](#before-you-put-it-on-the-internet) first.

## Daily use

- Sections: Needs you (red) > Just finished (2 h by default, orange) > Working (blue) > Idle (small chips).
- Needs-you cards say why the session is waiting (approval, an answer, an open dialog) and for how long.
- Cards show the session name, the running tool, a one-line summary, the last prompt, the permission mode, context %, model and effort, cost and tokens, memory, and the number of running subagents.
- The header shows counts, then one low card. Its large ring is the tab's weekly limit; the tick on it is where even use would be now, so colour past the tick means you are ahead of pace. Next to it are the days left until it resets, or when you would run out if you are using it too fast; Codex and agy add their 5-hour limit. Its three small rings are the machine: memory, CPU and disk, which turn amber and red when high. Tap the card for the even-pace figure, the exact reset time, today's Claude tokens, swap, load, free disk and the API balance. The alert, sound and keep-awake buttons sit behind the settings button at the right of the counts; a dot on it means one of them is on.
- Tabs: Claude, plus Codex (if `~/.codex` exists) and agy (if `~/.gemini/antigravity-cli` exists). Each name fills with colour from the left up to that agent's weekly use, in the colour of the ring (green, yellow when it would run out before the reset, red from 80%). A tab you are not on shows how many of its sessions need you or just finished. `codex exec` and `agy -p` runs are not shown.
- The Claude button on a card opens that session on claude.ai/code or in the Claude app (for remote sessions, the ones connected to claude.ai through Remote Control).
- Seen, on a just-finished card (or the check next to Close in its open chat), moves it to Idle at once instead of after 2 hours. The session itself is not touched, every device shows the change, and the next reply brings the card back. To undo it, open the session and tap the check again. It works with sending off too.
- Tapping a card opens the session's views:
  - **Flow**: each request and its result as two short lines (the last 40). Read-only; with summaries on, the lines are made by the Claude API, otherwise they are shortened original text.
  - **Messages**: the messages themselves (prompts, replies, tool calls); scroll up to load earlier ones. With sending on, this is where you send.
  - **Side**: ask about the conversation without touching it (needs sending on).
  - All views update live.
- Long messages (over 4 KB) are pasted into Claude Code as one block, as a paste from the keyboard is; a message can be up to 100,000 characters.
- Colour mark: the circle next to a chat's name tints its card by kind of work: teal (Work), violet (Research), pink (Personal) or green (Dev). Rename the four with `CCB_MARK_NAMES`. Marks are kept on the server (`~/.cache/cc-board/marks.json`), so every device shows them, and they stay after the session ends until you set None. They work with sending off too.
- Copy: each message in the Messages and Side views has a copy button next to its time. Answers are copied as their Markdown source; sent messages as shown. Each code block in an answer has its own button in the top right corner, which copies just the code.
- Text stays the same size; when the sessions do not fit, the page scrolls. Dark mode follows the device.

Screen options (add to the address; each is remembered on that device):

- `?lang=en` or `?lang=ko` switches the language. Otherwise `CCB_LANG` decides.
- `?open=app` opens sessions in the Claude desktop app, `?open=web` on claude.ai. By default Mac and Windows use the app and other devices use the web.
- `?theme=a|c|0` picks another design; `?theme=auto` returns to the default (paper layout that follows dark mode).

Try it with fake data: `python3 docs/demo.py` serves the board with made-up sessions at `http://127.0.0.1:8799`, without reading `~/.claude`. Add `--lang ko` for Korean. The screenshots were made this way.

## Alerts and sound

- Alerts: push notifications, also with the board closed. They come when a session needs you (not for menus you opened yourself) and when a turn of at least a minute ends (`CCB_PUSH_DONE_MIN`), Codex and agy chats included; turns you stopped are left out. Tapping one opens that session. Turning the button on sends a test at once.
- Alerts need an https address. On iPhone and iPad, add the board to the Home Screen and turn alerts on in that app (iOS 16.4 or later). The text (session name, last reply) is encrypted for the device and passes through the push service of the browser maker.
- Without Docker, alerts need `pip install cryptography`. When alerts are not available, the button is dimmed and says why when tapped.
- Sound: two high notes when a session needs you, one low note when one finishes. While a session still needs you, it chimes again every 5 minutes (`CCB_REMIND_MIN`). Browsers require one tap on the sound button before it can play.
- Keep-awake keeps the screen on while the board is open (https only).

## Sending (optional)

**Permission prompts and questions cannot be answered from the board.** Enter would pick one of the options, so a message to a session that is waiting is refused. Answer them in the terminal or with Remote Control (claude.ai/code), or allow the tools you trust ahead of time with `permissions.allow` in Claude Code's settings. Files you send from the board are saved in `~/.cache/cc-board/uploads`; add that folder to `permissions.additionalDirectories` so sessions can read them without asking. A new chat in a folder Claude Code does not trust yet fails at the trust dialog, so set `CCB_NEW_CWD` to a work folder you already trust.

Set `CCB_SEND` in `.env` and run `./start.sh`. The Messages view then has a box at the bottom. The server types the text into the session's tmux pane and presses Enter, so it only works for sessions started inside tmux. When the box is missing, a line in its place says why.

| `CCB_SEND` | Behavior |
| --- | --- |
| `off` | No box (default) |
| `local` | Only direct connections from this machine, not ones through a reverse proxy |
| `on` | Anyone with the access key |

Sending always asks for the key, even where `CCB_AUTH` lets a device view without one. Sending needs Linux `/proc`; without it the server logs `send disabled: no /proc` and keeps sending off.

What you can do:

- A message sent while Claude is working waits in Claude Code's queue, the same as typing in the terminal. Text already typed but not sent in that terminal goes out together with your message.
- Slash commands work (`/clear`, `/compact`, `/context`, your own commands and skills). Typing `/` lists common ones. After `/clear` the view follows the session to its new id. Commands that open a dialog (`/model`, `/usage`, `/config`) show it in the chat view with arrow, Select and Close buttons.
- `ultrathink` and `ultracode` buttons appear above the message box while you write to a Claude session. A button that is on adds its word to the end of that one message, then turns off. They are hidden for slash commands. In messages over about 4 KB, which are pasted into the terminal, the word is typed after the paste, because Claude Code ignores a pasted `ultracode`.
- Stop: while Claude works or waits for you, the line above the message box says so. While it works there is a Stop button (two taps), the same as Esc in the terminal. A prompt stopped before any answer goes back into the message box. Messages waiting in the queue still run.
- Cancel: a message sent while Claude works has a Cancel button until Claude reads it. The text goes back into the message box if that is empty. The other waiting messages are sent again in the same order.
- New Claude chat: the Claude tab has a `New chat` button. The first message opens a new tmux window (or, with `CCB_NEW_LAYOUT=split`, splits the last window when it has one pane), types `CCB_NEW_CMD` into its shell in `CCB_NEW_CWD`, waits for Claude Code's input box, then sends the message. The button at the top of the new chat chooses the model and effort: they are set in that session before the message goes out, and if that fails nothing is sent and the pane is closed. The choice is remembered for the next new chat on that device. It needs at least one Claude session already running in tmux. If Claude Code does not come up within 45 seconds, or shows a dialog first (such as trusting a new folder), the pane is closed and the board says why.
- End a session: the power button next to the pencil, tapped twice within 3 seconds. A Claude session ends as when its terminal closes; the conversation is kept and can be resumed with `claude --resume`. Codex and agy chats are not processes of their own: a turn the board started is stopped and the chat leaves the board until something new is written to it.
- Rename: tap the session name or the pencil next to it. It runs `/rename` in the terminal, also while Claude is working, and is refused if that terminal has unsent text.
- Model and effort: the button at the top of the chat (for example "Opus 5.5 · medium") changes them for that session only; the default for new sessions stays. The model buttons are that session's /model list as Claude Code shows it (read from the terminal at most every 6 hours per Claude Code version, so opening the menu may sometimes take a few seconds). It stops if that terminal has unsent text.
- Media: pictures, sound, video and files that Claude sent (SendUserFile), and pictures sent to the session, appear in the Messages view. Sound and video play in place. Files are cards with their kind and size, a share button (download where the browser cannot share that kind; Chrome refuses Office files, so there they are shared as PDF, with a download button for the original), and one button that downloads all files of a message. Pictures Claude read or took while working are a row of small ones under the tool line. Links expire after one to two days, and deleted files keep just their name.
- Viewer: tapping a picture or a file opens it over the chat. Swipe to the next one, pinch or double-tap to zoom, Back to close. It shows pictures, PDF, Markdown, text, and HTML in a sandbox apart from the board. PDF pages are drawn by a bundled pdf.js.
- Office files (pptx, docx, xlsx, hwp and others) open as pages if you put a converter on the host at `~/.config/cc-board/office2pdf`: copy [docs/office2pdf.example](docs/office2pdf.example), which uses LibreOffice, and make it executable. Without it, or with `CCB_SEND=off`, they can only be downloaded. The PDFs are kept in `~/.cache/cc-board/office` and removed a week after their last use.
- Side questions: the `Side` tab asks about the conversation without interrupting it. Claude Code answers in a copy of the conversation with the same model, can read files but not change them, and nothing reaches the session. Each question runs Claude Code once and counts against your plan usage. Follow-up questions carry the earlier ones; the chat is kept for 7 days. `Use in the message box` under an answer takes it to the main conversation. It does not share history with the terminal's `/btw` or the Claude app's side chat.
- Replies: select text in the Messages view and press `Quote` next to it. Write your question in the small box that opens there; the arrow puts it above the message box as one line. Collect several and send them together with your message, in the form the Claude app uses. Tap a line to edit it, × to leave it out. `Ask in side chat` takes the quote to the `Side` tab instead. With a keyboard, Tab indents the text by four spaces and Shift+Tab takes that back.
- Pictures and files: use the `+` button (on Android it opens a menu: camera, photos, files), paste, or drop them on the chat (up to 6 per message). The browser shrinks pictures to 2000 px JPEG; other files go up unchanged, up to 50 MB each. Tap one in a sent message to look at it again; files sent from the Claude app open the same way. They are deleted after 7 days. The message carries the file paths and Claude opens them with its Read tool.
- Links: addresses in messages can be tapped, also when written as plain text or inside code. On Android they open in a Chrome tab over the board, in the iOS home screen app in Safari. After Back from another page or a reload, the chat that was open returns with its view, reading position and unsent text.
- Claude memory: `Claude memory` behind the settings button lists what Claude Code noted down for later sessions (`~/.claude/projects/*/memory`), for all folders. Search the full text, read a note and where it is mentioned, and delete one or several. Deleting also takes the line out of `MEMORY.md`, the list a new session starts from. Deleted notes stay in the board's trash (`~/.cache/cc-board/memory-trash`) for 30 days and can be put back. Sessions already open still know what they read. With `CCB_SEND=off` the notes can only be read.

## Codex

Codex threads (from `~/.codex`) appear in the Codex tab and open in Flow and Messages like Claude sessions. The tab shows Codex's 5-hour and weekly limits, taken from the last usage Codex recorded in its own files (so they update when Codex runs). Cards show working or finished, last request and reply, model, effort, context %, tokens and running sub-agents.

Sending to Codex and starting Codex chats go through the Codex app-server daemon, a background Codex process that the ChatGPT app's remote control also uses. According to `codex app-server daemon --help` in codex-cli 0.175, it is started with:

```sh
codex app-server daemon start         # start it if it is not running
codex remote-control start            # or: start it with remote control on (for the ChatGPT app)
codex app-server daemon bootstrap     # set it up to be managed for you (add --remote-control for the ChatGPT app)
```

These commands were not run while writing this README. The board looks for a running `codex app-server ... --managed-daemon` process. Without it, Codex chats are read-only and the message box says so.

- With sending on, the Codex tab has a `New chat` button, and Codex chats get a message box and a Stop button (pictures and files too). Of the slash commands only `/compact` works, through Codex's own compaction; terminal dialogs are a Claude feature. Side questions work as for Claude: Codex answers in a temporary, read-only copy of the thread (`thread/fork` with `ephemeral`), so nothing is saved to the thread. Files are named by path in the message, as for Claude, and Codex opens them. Chats started here also appear in the ChatGPT app.
- A message sent while Codex works joins the running turn. A conversation that a separate Codex process is writing (`codex --no-daemon`, a plugin) is refused. Stop interrupts the turn; a command Codex already started may run to its end.
- Rename with the pencil. The model button lists the models Codex offers with their efforts; the choice goes with your next message, the chat keeps it, and new chats start with the last choice (kept in the browser). Until you pick one, a new chat uses Codex's own default.
- Open in Codex: when the daemon runs with remote control on (`remoteControlEnabled` in `~/.codex/app-server-daemon/settings.json`), Codex cards and chats get a `Codex` button that opens the thread in the ChatGPT app (or on the web without the app). The phone must be paired with the host (`codex remote-control pair`).

## agy

Antigravity CLI (agy) conversations (from `~/.gemini/antigravity-cli`) appear in the agy tab: conversations typed in the TUI, sent from the web or phone, or started from the board. They open in Flow and Messages like Claude sessions, and their cards show the same fields as Codex cards. The tab shows the Gemini models' 5-hour and weekly limits from `agy usage --json`, which the server runs on the host every 10 minutes while agy conversations are on the board. That command, and `agy models` for the model menu, run only when `CCB_SEND` is not `off`, so a view-only board runs nothing on the host and shows no agy limit bars.

**Everything that runs agy (sending, new chats, the limit bars and the model list) needs at least one Claude Code session running inside tmux**, because that is how the container reaches the host. The server runs the agy binary from `CCB_AGY_BIN`, or `agy` on the tmux server's PATH.

- With sending on, the agy tab has a `New chat` button, and agy chats get a message box and a Stop button (pictures and files too; files are named by path in the message and agy opens them). At most 3 agy messages run at a time; a new chat takes a few seconds to appear.
- A conversation that is open elsewhere (the TUI, the web) is refused: agy has no lock per conversation, and two writers would overwrite each other's steps.
- Permission questions are answered `allow once`, never `always`. Stop cancels the turn and the commands it started; a failed message shows as an error on the card.
- agy has no way to set a name from outside, so it has no pencil. The model button lists `agy models` with their efforts, as for Codex.
- Open in agy: when the host runs the agy remote-control daemon (`agy remote-control start`), agy cards and chats get an `agy` button that opens the conversation on antigravity.google.com.

New Codex and agy chats work in `CCB_NEW_CWD` (default: your home folder).

## Summaries (optional, paid)

**Summaries send conversation text to the Anthropic API, billed to your API key.**

- They turn on when `~/.config/anthropic/api_key` (mode 600) exists (`CCB_SUMMARY=auto`, the default). `CCB_SUMMARY=off` turns them off even with a key. `CCB_SUMMARY=on` also accepts the `ANTHROPIC_API_KEY` environment variable, but only when running without Docker (the container does not receive it). Without a key the board runs without summaries.
- What is summarized:
  - Needs-you and just-finished cards: a one-line summary of the last prompt and reply. Each reply is summarized once.
  - The Flow view of a chat you open (Claude, Codex or agy): each finished request of the last 40, once each, cached in `~/.cache/cc-board/flows.json`. A running request is summarized after it ends. The text sent per request is cut to a few thousand characters.
  - With `CCB_SUMMARY_PREWARM=on`: the requests of every live Claude session ahead of time (checking every 20 seconds), so Flow views open with summaries ready. This calls the API for chats nobody opens. Default: off.
- Model: `CCB_SUMMARY_MODEL`, default `claude-haiku-5-5`.
- Cost: every call and its token counts are logged in `~/.cache/cc-board/summary.log`. The header's API figure is an estimate made from that log with the per-token prices in `server.py` (`PRICE`); spending with the same key elsewhere is not counted.
- To show your remaining balance, write your Console balance and its time to `~/.cache/cc-board/balance.json`, for example `{"balance": 12.34, "at": "2026-12-01 09:00:00"}`. The board subtracts summary costs since then.

## Settings (.env)

`.env` is created from `.env.example` on the first `./start.sh` run. Empty values mean the default. Quote values that have spaces. Run `./start.sh` again after editing.

| Name | Default | Meaning |
| --- | --- | --- |
| `CCB_HOME` | `$HOME` of the user running start.sh | Home that holds `~/.claude` |
| `CCB_UID`, `CCB_GID` | `id -u`, `id -g` | User the container runs as |
| `CCB_TZ` | Machine time zone | Day boundary for "today" tokens |
| `CCB_HOST`, `CCB_PORT` | `127.0.0.1`, `8791` | Address and port to bind (`0.0.0.0` for the LAN; keep `CCB_AUTH=always` then) |
| `CCB_AUTH` | `always` | When to require the access key (below) |
| `CCB_LANG` | `en` | Default screen language and summary language (`en`, `ko`) |
| `CCB_SEND` | `off` | Message box, new chats, ending sessions: `off`, `local`, `on` (see [Sending](#sending-optional)) |
| `CCB_NEW_CWD` | your home folder | Folder new Claude, Codex and agy chats from the board work in; pick one Claude Code already trusts |
| `CCB_NEW_CMD` | `claude` | Command typed into the new tmux pane to start a Claude chat (your shell's aliases apply). `"claude --permission-mode acceptEdits"` auto-approves file edits only |
| `CCB_NEW_TMUX` | the tmux session most Claude sessions run in | tmux session that gets new Claude chats |
| `CCB_NEW` | `on` | `off`: no `New chat` buttons, even with sending on |
| `CCB_END` | `on` | `off`: no power button (ending sessions), even with sending on |
| `CCB_MARK_NAMES` | (empty) | Names of the four card colours, teal, violet, pink and green, comma-separated. Empty: Work, Research, Personal, Dev |
| `CCB_NEW_LAYOUT` | `window` | `window`: each new Claude chat gets its own tmux window. `split`: split the last window when it has one pane |
| `CCB_AGY_BIN` | empty (`agy` on the tmux server's PATH) | agy binary run on the host |
| `CCB_SUMMARY` | `auto` | `auto` (on when the key file exists), `on`, `off` |
| `CCB_SUMMARY_PREWARM` | `off` | `on`: summarize every live session's requests ahead of time |
| `CCB_SUMMARY_MODEL` | `claude-haiku-5-5` | Model for summaries |
| `CCB_DONE_MIN` | `120` | Minutes a finished session stays in "Just finished" |
| `CCB_OLD_HOURS` | `24` | Hours after which an idle session moves to "Idle, over {h}h"; also how far back Codex threads are shown |
| `CCB_REMIND_MIN` | `5` | Minutes between repeat chimes while a session needs you (`0` = once) |
| `CCB_POLL_SEC` | `3` | Seconds between screen refreshes |
| `CCB_AGENT_STALE_MIN` | `30` | Minutes without activity after which a subagent counts as finished |
| `CCB_PUSH_DONE_MIN` | `1` | Notify about a finished turn only if it took at least this many minutes (`0` = always) |
| `CCB_PUSH_CONTACT` | placeholder | Contact address (`mailto:` or `https:`) that push services see |

`CCB_AUTH`:

| Value | Behavior |
| --- | --- |
| `always` | Every `/api/` request needs the key. |
| `local` | Direct connections from localhost need no key. Requests carrying `X-Real-IP` or `X-Forwarded-For` (through a reverse proxy) still need it. See the warning in [Before you put it on the internet](#before-you-put-it-on-the-internet). |
| `off` | Never asks for a key. Use only on a network you trust. |

## Troubleshooting

Errors from sending appear on screen as sentences; the word in the second column is what the server returns (and what `docker logs cc-board` may show).

| What you see | Word | Cause and fix |
| --- | --- | --- |
| "No Claude Code sessions yet" | | Check `CCB_HOME` in `.env` and that `~/.claude/sessions` exists under it; start `claude` and wait a few seconds |
| "Session files exist but every process looks stopped" | | Docker Desktop or macOS cannot see host processes; see [Running without Docker / macOS](#running-without-docker--macos) |
| `start.sh` says macOS or Docker Desktop cannot run cc-board | | The same reason; run it without Docker |
| `start.sh` says "Not up after 2 minutes" | | Read `docker logs cc-board` |
| The weekly limit shows `—`, context % starts with `~` | | The statusline hook is not set up, or no reply came yet (Install step 2) |
| A line instead of the message box | | It names the reason: sending off, `local` mode, session outside tmux, no Codex daemon, or agy without a tmux runner |
| "The board reaches sessions through tmux, and none is reachable" | `notmux` | Start Claude Code inside tmux (`tmux new -s cc`, then `claude`) |
| "The tmux pane of this session is gone" | `nopane` | The pane was closed or moved to another tmux server; restart the session in tmux |
| "this needs one Claude Code session already running inside tmux" | `nohostrunner` | agy control needs a Claude Code session in tmux |
| "the session is waiting for an answer to a prompt" | `waiting` | Answer it in the terminal or with Open in Claude |
| "there is unsent text in that terminal" | `draft` | Clear or send the typed text in that terminal |
| "Claude Code showed a first-run dialog" | `newdialog` | Open that folder once in a terminal and trust it, or set `CCB_NEW_CWD` to a trusted folder |
| "Claude Code did not register a session in time" | `nosession` | Check that `CCB_NEW_CMD` (default `claude`) runs in a shell of the tmux server; read `docker logs cc-board` |
| "Claude Code started but its input box did not appear" | `noinput` | Start `CCB_NEW_CMD` by hand in a tmux pane and see what it shows |
| "the Codex app-server daemon is not running" | `nodaemon` | Start the daemon (see [Codex](#codex)) |
| "another Codex process is writing this conversation" | `codexopen` | Send from that process |
| "this conversation is open in agy elsewhere" | `agyopen` | Close the agy TUI or web page for that conversation |
| "agy was not found on the tmux server's PATH" | `agynobin` | Set `CCB_AGY_BIN` in `.env` to the agy binary |
| agy limit bars or model list stay empty | | The same cause can be silent here: set `CCB_AGY_BIN`, and check that a Claude Code session runs inside tmux |
| "could not type into the terminal" | `tmux` | A tmux command failed; read `docker logs cc-board` |
| `send disabled: no /proc` in the log | | No Linux `/proc` (macOS); sending is not available there |
| "That key did not work." | | Copy the key again from `~/.config/cc-board/key` |
| "too many wrong keys" | `blocked` | Wait 15 minutes |
| Alerts button dimmed | | Needs an https address and, without Docker, `pip install cryptography` |
| Anything else | | `docker logs cc-board` |

## Running without Docker / macOS

Docker Desktop (macOS, Windows, and Linux) runs containers in a virtual machine that cannot see host processes, so every session would look dead. There, or anywhere without Docker, run the server directly with Python 3.8 or later. The optional packages are `anthropic` (summaries) and `cryptography` (alerts); a virtual environment keeps them apart from the system Python:

```sh
python3 -m venv ~/cc-board/.venv
~/cc-board/.venv/bin/pip install anthropic cryptography   # both optional
CCB_AUTH=always ~/cc-board/.venv/bin/python -I ~/cc-board/server.py
```

`-I` makes Python ignore user site-packages and the current folder; the venv's own packages still load. Linux distributions that follow PEP 668 and Homebrew's Python refuse a plain `pip install`, which is why a venv is used.

- The server does not read `.env` when run directly. Set the same `CCB_*` names as environment variables. On first run it creates `~/.config/cc-board/key` itself.
- `CCB_ANTHROPIC_KEY_FILE` points at another API key file (default `~/.config/anthropic/api_key`).
- macOS (untested): expect view only. Sending, new chats, ending sessions, side questions and Codex and agy control need Linux `/proc`. The memory and CPU bars read `/proc` too, so they are missing on macOS. The disk bar shows the disk that holds `~/.claude`.
- Start-on-boot is up to you (launchd or systemd).

## Update / Uninstall

Update:

```sh
cd ~/cc-board && git pull && ./start.sh
```

Uninstall:

1. `cd ~/cc-board && docker compose down && docker rmi cc-board:local`
2. Put the `statusLine` command in `~/.claude/settings.json` back to your original command. If you leave the hook there after deleting the folder, your terminal statusline disappears too.
3. `rm -rf ~/.cache/cc-board ~/.config/cc-board`. `~/.config/anthropic` may be shared with other tools; check before deleting it.
4. Remove the home screen app and its notification permission on your devices.

## Where the data comes from

1. `~/.claude/sessions/*.json`: session name, state (busy, shell, idle, waiting), why it is waiting, remote session ID. Dead pids are skipped.
2. `~/.cache/cc-board/<sessionId>.json`: the statusline JSON saved by the hook (context %, cost, limits, model, effort). It may be missing while a session is quiet; context % is then estimated from the transcript.
3. `~/.claude/projects/*/<sessionId>.jsonl`: the end of the transcript (last prompt, running tool, last reply, permission mode). `tokens.py` counts tokens incrementally (`~/.cache/cc-board/tokens.state`).
   Of `~/.claude`, only `projects` is mounted writable, for deleting memories (`memory.py`); transcripts are never written.
4. `<sessionId>/subagents/`: running subagents and workflow agents. Agents with no activity for 30 minutes (`CCB_AGENT_STALE_MIN`) are not counted.
5. `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl` and `~/.codex/session_index.jsonl` (mounted read-only): Codex threads written to in the last `CCB_OLD_HOURS` and their names.
6. `~/.gemini/antigravity-cli/conversations/<id>.db` and `cache/conversation_metadata.json` (titles), both mounted read-only.

Items 1, 3, 5 and 6 are undocumented Claude Code, Codex and agy internals. If one of them changes its format, some values may go blank; the board is written to keep running anyway. Details: [docs/INTERNALS.md](docs/INTERNALS.md).

## Files

| File | Role |
| --- | --- |
| `server.py` | HTTP server, session data, access key |
| `memory.py` | Lists, deletes and restores Claude Code memories |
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
| `docs/INTERNALS.md` | How the board works inside |
| `start.sh`, `docker-compose.yml`, `Dockerfile`, `.env.example` | Running it |

## License

MIT. See [LICENSE](LICENSE).

`pdfjs/` holds pdf.js by Mozilla (Apache 2.0) with its own license files.
