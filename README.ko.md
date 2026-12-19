# cc-board (한국어)

한 기기에서 돌아가는 코딩 에이전트를 한 화면에서 보는 직접 설치형 상태판입니다. Claude Code 세션, Codex 대화, Antigravity CLI(agy) 대화를 에이전트마다 탭으로 나눠 보여 줍니다. 사용자의 응답을 기다리는 세션, 방금 작업을 마친 세션, 작업 중인 세션을 카드로 나누고, 확인이 필요하거나 작업이 끝나면 소리와 푸시 알림으로 알립니다. 휴대폰, 태블릿, 브라우저에서 대화를 읽고, 메시지와 사진과 파일을 보내고, 작업을 멈추고, 새 Codex와 agy 대화를 시작하고, Claude, ChatGPT, agy 앱의 그 세션으로 바로 넘어갈 수 있습니다.

English: [README.md](README.md)

![아이패드 미니에 띄운 cc-board](docs/screenshot-ko.png)

스크린숏의 세션은 모두 가짜 데이터입니다.

## 보여 주는 것

- 구역: 확인 필요(빨강) > 방금 끝남(기본 2시간, 주황) > 작업 중(파랑) > 쉬는 중(작은 칩).
- 확인 필요 카드: 승인 필요, 답 필요, 대화창 열림 등 기다리는 이유와 기다린 시간.
- 카드: 세션 이름, 현재 도구, 한 줄 요약, 마지막 요청, 권한 모드, context %, 모델과 effort, 비용과 토큰, 메모리, 실행 중인 서브에이전트 수.
- 화면 위쪽: 구역별 세션 수, 그 탭의 사용량 상자(한도 막대와 지금 속도로 계산한 소진 예상 시각. Claude는 주간 한도와 오늘 토큰, Codex와 agy는 5시간과 주간 한도. 상자 높이는 어느 탭이든 같고 기록이 없으면 —로 표시), 그 아래 기기 상태(메모리, CPU, 디스크, API 잔액. 탭을 바꿔도 그대로). 알림, 소리, 화면 꺼짐 방지 버튼은 세션 수 오른쪽의 설정 버튼 안에 있고, 하나라도 켜져 있으면 설정 버튼에 점이 붙습니다.
- 카드의 Claude 버튼을 누르면 그 세션을 claude.ai/code나 Claude 앱에서 엽니다(원격 세션일 때).
- 카드를 누르면 그 세션의 흐름을 보여 줍니다. 요청 하나마다 "요청"과 "결과" 두 줄로 요약하고(최근 40개, 요약 기능이 켜져 있을 때), "원문" 버튼을 누르면 메시지(요청, 응답, 도구 호출)를 그대로 봅니다. 위로 올리면 이전 메시지를 더 불러옵니다. 요약은 요청마다 한 번 Claude API를 부르고 결과를 `~/.cache/cc-board/flows.json`에 저장합니다. 작업 중인 요청은 끝난 뒤 요약합니다. 서버가 살아 있는 세션들의 요청을 미리 요약해 두므로(20초마다 새 요청 확인), 대화 창을 열면 요약이 대부분 준비되어 있습니다. `CCB_SEND`를 켜면 원문 화면에서 세션에 메시지를 보낼 수도 있습니다(아래). 메시지 전문이 보이므로 접속 키를 꼭 켜 둡니다.
- Codex 대화(`~/.codex`가 있을 때)는 제목 자리의 Claude 옆 Codex 탭에 따로 보여 줍니다. 다른 탭에는 확인이 필요하거나 방금 끝난 세션 수가 붙습니다. Codex 탭에는 Codex의 5시간, 주간 한도가 나옵니다. Codex가 자기 기록 파일에 마지막으로 남긴 사용량이라 Codex를 쓸 때 갱신됩니다.
- Antigravity CLI(agy) 대화(`~/.gemini/antigravity-cli`가 있을 때)도 같은 방식으로 agy 탭에 보여 줍니다. TUI에서 쓰거나 웹, 폰, 상태판에서 보낸 대화를 넣고 `agy -p` 실행은 뺍니다. agy 탭에는 Gemini 모델의 5시간, 주간 한도가 나옵니다. agy 대화가 상태판에 있는 동안 서버가 10분마다 tmux로 호스트에서 `agy usage --json`을 실행해 가져옵니다.
- Codex와 agy 카드: 작업 중인지 끝났는지, 마지막 요청과 답, 모델, effort, context %, 토큰, 실행 중인 서브에이전트 수가 나옵니다. 흐름과 원문도 Claude 세션처럼 열리고, 보내기를 켜면 메시지도 보낼 수 있습니다("메시지 보내기" 참고). `codex exec` 실행은 보여 주지 않습니다.
- 긴 메시지(4KB 넘음)는 키보드로 붙여 넣을 때처럼 한 덩어리로 붙여 넣어 보냅니다. 메시지 하나는 10만 자까지 됩니다.
- 글자 크기는 고정이고, 세션이 한 화면에 다 들어가지 않으면 세로로 스크롤합니다. 기기가 다크 모드면 색만 어둡게 바꿉니다.

## 필요한 것

- Claude Code, Codex, agy 가운데 하나 이상을 쓰는 Linux 기기와 Docker(compose v2). 상태판은 세션과 같은 기기에서 실행해야 합니다. Claude 세션에 메시지를 보내려면 그 세션이 tmux 안에서 돌아야 합니다.
- macOS에서 쓰거나 Docker 없이 쓰려면 아래 "Docker 없이 실행"을 봅니다.
- 요약 기능을 쓰려면 Anthropic API 키(선택).

## 설치

1. 내려받습니다.
   ```sh
   git clone https://github.com/wangyu92/cc-board.git ~/cc-board
   ```
2. Claude Code statusline 명령에 저장 스크립트를 등록합니다. context %, 비용, 한도는 statusline으로만 받을 수 있어서 필요합니다. `~/.claude/settings.json`:
   ```json
   "statusLine": {"type": "command", "command": "~/cc-board/hooks/statusline-tee.sh ~/.claude/statusline.sh"}
   ```
   뒤의 `~/.claude/statusline.sh` 자리에 원래 쓰던 statusline 명령을 둡니다. 쓰던 명령이 없으면 이 인수를 빼도 되며, 이때 터미널 statusline은 비어 있습니다.
3. 상태판을 실행합니다. 처음 실행하면 `.env`와 접속 키를 만들고 컨테이너를 시작합니다.
   ```sh
   ~/cc-board/start.sh
   ```
4. 브라우저로 `http://127.0.0.1:8791`을 열고 접속 키(`~/.config/cc-board/key`)를 넣습니다. 태블릿에서는 사파리의 공유 메뉴에서 '홈 화면에 추가'를 고르면 앱처럼 쓸 수 있습니다.

컨테이너는 `restart: unless-stopped` 설정에 따라 기기를 재부팅한 뒤 자동으로 다시 시작됩니다. 코드나 `.env`를 고친 뒤에는 `./start.sh`를 다시 실행합니다. `index.html`만 고치면 재시작하지 않아도 열려 있는 화면이 3초 안에 새로고침됩니다.

## 설정 (.env)

| 이름 | 기본값 | 뜻 |
| --- | --- | --- |
| `CCB_HOME` | 실행한 사용자의 `$HOME` | `~/.claude`가 있는 홈 |
| `CCB_UID`, `CCB_GID` | `id -u`, `id -g` | 컨테이너를 실행할 사용자 |
| `CCB_TZ` | 기기 시간대 | "오늘 토큰"을 세는 기준 |
| `CCB_HOST`, `CCB_PORT` | `127.0.0.1`, `8791` | 서버가 접속을 받을 주소와 포트 |
| `CCB_AUTH` | `always` | 접속 키를 언제 요구할지(아래) |
| `CCB_LANG` | `en` | 화면 기본 언어와 요약 언어(`en`, `ko`) |
| `CCB_SUMMARY_MODEL` | `claude-opus-5-5` | 요약에 쓸 모델 |
| `CCB_DONE_MIN` | `120` | 끝난 세션을 "방금 끝남"에 두는 시간(분) |
| `CCB_OLD_HOURS` | `24` | 쉬는 세션을 마지막 구역으로 옮기는 기준(시간) |
| `CCB_REMIND_MIN` | `5` | 확인 필요가 남아 있을 때 다시 울리는 간격(분, `0`이면 한 번만) |
| `CCB_POLL_SEC` | `3` | 화면을 새로 고치는 간격(초) |
| `CCB_PUSH_DONE_MIN` | `1` | 이 시간(분) 이상 걸린 작업이 끝났을 때만 알림을 보냅니다(`0`이면 항상) |
| `CCB_PUSH_CONTACT` | 임시 주소 | 푸시 서버에 보이는 연락처(`mailto:` 또는 `https:`) |
| `CCB_NEW_CWD` | 홈 폴더 | 상태판에서 시작한 Claude, Codex, agy 새 대화의 작업 폴더 |
| `CCB_NEW_CMD` | `claude` | Claude 새 대화를 열 때 새 tmux pane의 셸에 입력할 명령(셸 alias가 적용됨) |
| `CCB_NEW_TMUX` | Claude 세션이 가장 많이 도는 tmux 세션 | 새 pane을 만들 tmux 세션 |
| `CCB_AGENT_STALE_MIN` | `30` | 이 시간(분) 동안 기록이 없는 서브에이전트는 끝난 것으로 봅니다 |

## 접속 키와 외부 접속

상태판은 세션의 요청과 응답 일부를 보여 주므로 키 없이 열어 두지 않습니다. 키는 `~/.config/cc-board/key`에 있고, 한 번 입력하면 그 기기에 저장됩니다. `?key=...`로 열어도 됩니다. 같은 IP에서 10분 안에 키를 10번 틀리면 그 IP를 15분 동안 차단하고, 틀린 시도는 `~/.cache/cc-board/access.log`와 화면 아래에 남습니다.

| `CCB_AUTH` | 동작 |
| --- | --- |
| `always` | 모든 `/api/` 요청에 키를 요구합니다. |
| `local` | localhost에서 온 직접 접속만 키 없이 엽니다. `X-Real-IP`나 `X-Forwarded-For`가 붙은 요청(리버스 프록시 경유)은 키를 요구합니다. |
| `off` | 키를 묻지 않습니다. 믿을 수 있는 망에서만 씁니다. |

- 태블릿에서 보려면 Tailscale 같은 사설망을 권합니다. Tailscale이 userspace 모드면 tailnet 접속이 localhost를 거쳐 들어오므로 `local`에서 키 없이 열립니다.
- 공개 주소로 열려면 HTTPS 리버스 프록시를 앞에 두고, 프록시가 `X-Real-IP`나 `X-Forwarded-For`를 붙이는지 확인합니다. 화면 꺼짐 방지(Wake Lock)는 HTTPS에서만 작동합니다.
- `CCB_HOST=0.0.0.0`으로 같은 망에 열 때는 `always`로 둡니다.

## 메시지 보내기 (선택, 기본은 꺼짐)

`.env`에 `CCB_SEND`를 정하고 `./start.sh`를 실행하면 원문 화면 아래에 입력칸이 생깁니다. 서버가 그 세션의 tmux 창에 글을 입력하고 Enter를 누르는 방식이라, tmux 안에서 띄운 세션에만 보낼 수 있습니다.

| `CCB_SEND` | 동작 |
| --- | --- |
| `off` | 입력칸 없음(기본값) |
| `local` | 직접 접속한 기기만. 리버스 프록시를 거친 접속은 안 됨 |
| `on` | 접속 키가 있으면 누구나 |

**세션은 받은 글대로 움직입니다. `on`이면 접속 키만으로 이 컴퓨터에서 내 권한으로 명령을 실행할 수 있게 됩니다.** 이 점을 받아들일 때만 켭니다. 보낼 때는 `CCB_AUTH` 설정으로 키 없이 볼 수 있는 기기에서도 항상 키를 확인합니다.

- 작업 중인 세션에 보낸 글은 터미널에서 친 것과 같이 Claude Code의 대기열에 들어갑니다.
- 세션이 승인이나 답을 기다리는 중이면 보내지 않습니다. Enter가 선택지 하나를 골라 버리기 때문입니다.
- 그 터미널에 치다 만 글이 있으면 보낸 글과 합쳐져 나갑니다.
- 슬래시 명령도 됩니다(`/clear`, `/compact`, `/context`, 직접 만든 명령과 스킬). `/`를 치면 자주 쓰는 명령이 나옵니다. `/clear` 뒤에는 새 세션 ID로 자동으로 따라갑니다. 창을 여는 명령(`/model`, `/usage`, `/config`)은 그 창을 대화 화면에 보여 주고 화살표, 선택, 닫기 버튼으로 조작합니다. 승인 요청과 질문은 지금처럼 Claude에서만 답합니다.
- 세션이 작업 중이거나 답을 기다리면 입력칸 위 줄에 그 상태가 나옵니다. 작업 중에는 중단 버튼이 생기고, 두 번 누르면 터미널의 Esc처럼 멈춥니다. 답이 시작되기 전에 멈춘 요청은 입력칸으로 돌아옵니다. 대기열에 넣어 둔 메시지는 멈춘 뒤에 이어서 실행됩니다.
- Claude 새 대화: 보내기를 켜면 Claude 탭에도 `새 대화` 버튼이 생깁니다. 첫 메시지를 보내면 돌고 있는 세션 옆에 tmux pane을 새로 열고(pane이 하나뿐인 창은 나누고, 아니면 새 창을 뒤쪽에 엶) `CCB_NEW_CWD`에서 셸에 `CCB_NEW_CMD`를 입력한 뒤, Claude Code 입력칸이 뜨면 메시지를 보냅니다. 컨테이너는 돌고 있는 세션을 통해 호스트의 tmux 서버에 닿으므로, tmux 안에서 도는 Claude 세션이 하나 이상 있어야 합니다. 45초 안에 Claude Code가 뜨지 않거나 먼저 설정 창(새 폴더 신뢰 등)이 뜨면 그 pane을 닫고 알려 줍니다.
- 세션 끄기: 연필 옆 전원 버튼을 3초 안에 두 번 누릅니다. Claude 세션은 터미널을 닫을 때처럼 SIGTERM을 받아 끝나고(대화는 남아 이어서 열 수 있음), 셸만 남은 tmux pane도 닫습니다. Codex와 agy 대화는 따로 도는 프로세스가 없으므로, 상태판이 시작한 턴이 있으면 멈추고 새 기록이 생길 때까지 상태판에서 뺍니다(`~/.cache/cc-board/hidden.json`).
- 메시지 취소: 작업 중에 보내 Claude가 아직 읽지 않은 메시지에는 취소 버튼이 나옵니다. 취소한 글은 입력칸이 비어 있으면 그리로 돌아옵니다. Claude Code는 대기 중인 메시지를 한꺼번에만 되돌리므로, 나머지는 같은 순서로 다시 보냅니다.
- 세션 이름은 대화 창 위의 이름이나 연필 버튼을 눌러 바꿉니다. 터미널에서 `/rename`을 실행하는 방식이라 작업 중에도 되고, 그 터미널에 치다 만 글이 있으면 바꾸지 않습니다.
- 모델과 effort는 대화 창 위쪽의 버튼(예: "Opus 5.5 · medium")에서 바꿉니다. 그 세션에만 적용되고 새 세션의 기본값은 그대로입니다. 터미널의 `/model`, `/effort` 창을 대신 조작하는 방식이라, 그 터미널에 치다 만 글이 있으면 바꾸지 않습니다.
- 미디어: 클로드가 보낸(SendUserFile) 사진, 음성, 비디오, 파일과, 세션에 올린 사진이 원문 화면에 나옵니다. 사진은 누르면 크게 보이고 음성과 비디오는 그 자리에서 재생됩니다. 서버는 대화에서 보낸 파일만 내주고, 주소마다 하루나 이틀 뒤 만료되는 서명을 붙입니다. HTML은 상태판과 분리된 환경에서 열립니다. 클로드가 작업하며 읽은 사진은 나오지 않고, 지운 파일은 이름만 남습니다.
- 사이드 채팅: 원문 화면의 `사이드` 탭에서 작업을 멈추지 않고 그 대화에 대해 물어봅니다. 서버가 세션의 tmux로 호스트에서 `claude -p --resume <세션> --fork-session --no-session-persistence`를 실행해, 대화를 복사한 곳에서 같은 모델로 답하게 합니다(구독 사용량). 도구는 Read, Grep, Glob만 쓰고 세션에는 아무것도 들어가지 않습니다. 이어지는 질문에는 앞 질문과 답을 함께 넘기고, 기록은 `~/.cache/cc-board/side/`에 두었다가 7일 뒤 지웁니다. 답 아래 `원문 입력칸에 넣기`로 본 대화에 이어 물을 수 있습니다. 터미널의 `/btw`나 클로드 앱의 사이드 채팅과는 기록을 나누지 않습니다.
- Codex와 agy: 보내기를 켜면 두 탭에 `새 대화` 버튼이 생기고, 대화 창에 입력칸과 중단 버튼이 생깁니다(사진과 파일도 보냄. Claude 터미널 기능인 슬래시 명령, 명령 창, 사이드 채팅은 없음). 사진은 Codex에는 `localImage`, agy에는 ACP 이미지로 넘기고, 파일은 Claude처럼 메시지에 경로를 적어 에이전트가 직접 엽니다. Codex 대화는 연필 버튼으로 이름을 바꿀 수 있습니다(`thread/name/set`). agy는 밖에서 이름을 바꿀 방법이 없어 버튼이 없습니다. 새 대화는 `CCB_NEW_CWD`(기본은 홈 폴더)에서 작업합니다. 위쪽 모델 버튼에는 에이전트가 제공하는 모델(Codex `model/list`, `agy models`)과 effort가 나옵니다. 고른 값은 다음 메시지와 함께 적용되고 대화가 기억하며, 새 대화는 마지막으로 고른 값(브라우저에 저장)으로 시작합니다. 고르기 전에는 에이전트의 기본값을 씁니다.
  - Codex: ChatGPT 앱 원격 제어가 쓰는 Codex app-server 데몬(`codex app-server --managed-daemon`)에 소켓으로 붙습니다. 여기서 시작한 대화는 ChatGPT 앱에도 뜹니다. 턴은 승인 정책 `never`(승인할 사람이 없음)와 기본 샌드박스로 돕니다. Codex가 작업 중일 때 보낸 메시지는 진행 중인 턴에 합쳐집니다. 별도 Codex 프로세스(`codex --no-daemon`, 플러그인)가 쓰고 있는 대화에는 보내지 않습니다. 중단하면 턴은 멈추지만 이미 시작한 명령은 끝까지 돌 수 있습니다.
  - agy: 메시지마다 tmux로 호스트에서 `agy acp`를 실행합니다(`agy_job.py`, `~/.cache/cc-board/agy/`에 복사). 동시에 3개까지이고, 새 대화는 몇 초 뒤에 나타납니다. agy에는 대화별 잠금이 없어서 다른 곳(TUI, 웹)에 열려 있는 대화에는 보내지 않습니다. 둘이 동시에 쓰면 기록이 서로 덮어써집니다. 권한 질문에는 `한 번 허용`으로만 답하고 `항상 허용`은 고르지 않습니다. 중단하면 턴과 그 턴이 띄운 명령이 함께 멈추고, 실패한 메시지는 카드에 오류로 뜹니다.
  - 바깥 링크: 홈 화면에 추가한 앱에서는 상태판 밖으로 나가는 링크(agy 버튼, 답 속 링크)를 앱 안 창이 아니라 기기 브라우저로 엽니다(iOS `x-safari-https://`, 안드로이드 intent). claude.ai와 chatgpt.com 링크는 Claude 앱과 ChatGPT 앱이 받도록 그대로 둡니다.
  - Codex에서 열기: Codex 데몬이 원격 제어를 켠 채로 돌면(`~/.codex/app-server-daemon/settings.json`의 `remoteControlEnabled`) Codex 카드와 대화 창에 `Codex` 버튼이 생깁니다. 아이폰과 아이패드에서는 `https://chatgpt.com/codex/open-app?codex_thread_id=<id>`로 연결하고, ChatGPT 앱이 받아서 엽니다(유니버설 링크). 안드로이드 앱은 이 링크를 받지 않아서, 안드로이드에서는 `https://chatgpt.com/codex/remote/thread/<id>?hostId=<environment id>`를 ChatGPT 앱 intent로 보냅니다. environment id(`env_...`, server id 아님)는 서버가 `~/.codex/state_5.sqlite`의 원격 제어 등록 정보에서 읽습니다. 앱이 없으면 웹 페이지가 열립니다. 휴대폰이 호스트와 연결(`codex remote-control pair`)되어 있어야 합니다.
  - agy에서 열기: 호스트에서 `agy remote-control start` 데몬이 돌고 있으면 agy 카드와 대화 창에 `agy` 버튼이 생겨 그 대화를 antigravity.google.com에서 엽니다. 인스턴스 ID는 서버가 데몬 로그에서 읽습니다. 데몬은 웹에서 연 대화의 presence 잠금만 잡고 있으므로, 그 잠금만으로는 보내기를 막지 않습니다.
- 복사: 원문과 사이드 화면의 메시지마다 시각 옆에 복사 버튼이 있습니다. 답은 마크다운 원문 그대로, 보낸 메시지는 화면에 보이는 글을 복사합니다.
- 답글: 원문 화면에서 글을 선택하면 그 아래에 `답글 달기` 버튼이 나옵니다. 누르면 인용한 글 바로 아래에 답글 칸이 생기고, 여러 개를 모아 메시지와 함께 한 번에 보냅니다. 클로드 앱이 답글을 보내는 형식(`<!-- reply N -->`와 `> ` 인용)과 같습니다.
- 사진과 파일은 `+` 버튼(안드로이드에서는 카메라, 사진, 파일 메뉴가 열림), 붙여넣기, 끌어 놓기로 넣습니다(한 번에 6개까지). 사진은 브라우저가 긴 변 2000픽셀 JPEG로 줄여 올리고, 다른 파일은 50MB까지 그대로 올립니다. 서버는 `~/.cache/cc-board/uploads`에 저장했다가 7일 뒤 지웁니다. 메시지에는 파일 경로가 붙고 Claude가 Read 도구로 엽니다. 모두 허용이 아닌 세션은 그 폴더를 읽어도 되는지 물을 수 있습니다.

## 요약 (선택)

확인 필요와 방금 끝남 카드는 마지막 요청과 응답을 Claude API로 한 줄 요약해 보여 줍니다.

- 키 파일 `~/.config/anthropic/api_key`(권한 600)가 있으면 켜집니다. Docker 없이 실행할 때는 `ANTHROPIC_API_KEY` 환경변수도 읽습니다. 키가 없으면 요약 기능 없이 작동합니다.
- 마지막 요청과 응답 원문을 Anthropic API로 보내며 API 요금이 듭니다. 같은 응답은 한 번만 요약하고, 호출과 토큰 수는 `~/.cache/cc-board/summary.log`에 남습니다.
- 화면 위쪽에 잔액을 보이려면 `~/.cache/cc-board/balance.json`에 `{"balance": 12.34, "at": "2026-12-01 09:00:00"}`처럼 Console 잔액과 그 시각을 적습니다. 그 뒤 요약 비용을 빼서 보여 줍니다.

## 가짜 데이터로 미리 보기

`python3 docs/demo.py --lang ko`를 실행하면 `~/.claude`를 읽지 않고 가짜 세션으로 상태판을 `http://127.0.0.1:8799`에 보여 줍니다. 스크린숏도 이 방법으로 찍었습니다.

## Docker 없이 실행

macOS의 Docker Desktop은 호스트 프로세스를 볼 수 없어 세션이 모두 꺼진 것으로 보입니다. macOS나 Docker가 없는 기기에서는 서버를 직접 실행합니다. 직접 실행은 Linux에서만 확인했고, macOS에서는 아직 시험하지 않았습니다. Python 3.8 이상이 필요하고, 요약을 쓰려면 `pip install anthropic`으로 패키지를 설치합니다.

```sh
CCB_AUTH=always python3 -I ~/cc-board/server.py
```

메모리와 CPU 막대는 Linux `/proc`을 읽으므로 macOS에서는 빠집니다. 디스크 막대는 `~/.claude`가 있는 디스크의 사용량입니다. 재부팅 뒤 자동 실행은 launchd나 systemd에 직접 등록합니다.

## 데이터 출처

1. `~/.claude/sessions/*.json`: 세션 이름, 상태(busy, shell, idle, waiting), 기다리는 이유, 원격 세션 ID. 프로세스가 종료된 세션은 건너뜁니다.
2. `~/.cache/cc-board/<sessionId>.json`: statusline 스크립트가 저장한 JSON(context %, 비용, 한도, 모델, effort). 세션에 한동안 활동이 없으면 이 파일이 없을 수 있고, 이때 context %는 transcript로 어림합니다.
3. `~/.claude/projects/*/<sessionId>.jsonl`: transcript 끝부분(마지막 요청, 현재 도구, 마지막 응답, 권한 모드). 토큰은 `tokens.py`가 읽은 위치부터 이어 읽어 셉니다(`~/.cache/cc-board/tokens.state`).
4. `<sessionId>/subagents/`: 실행 중인 서브에이전트와 workflow 에이전트 수. 30분(`CCB_AGENT_STALE_MIN`) 넘게 기록이 없는 에이전트는 뺍니다.

5. `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`과 `~/.codex/session_index.jsonl`(읽기 전용으로 연결): 최근 `CCB_OLD_HOURS` 안에 기록된 Codex 대화와 그 이름. 마지막 턴이 시작되고 끝나지 않았으면 작업 중으로 봅니다. 끝나지 않은 턴이라도 파일이 15분 넘게 그대로면 끝난 것으로 봅니다.
6. `~/.gemini/antigravity-cli/conversations/<id>.db`(protobuf 행이 든 SQLite, WAL까지 읽으려고 사본으로 읽음)와 `cache/conversation_metadata.json`(제목). 둘 다 읽기 전용으로 연결합니다.

1번, 3번, 5번, 6번은 Claude Code, Codex, agy의 공개되지 않은 내부 파일입니다. 형식이 바뀌면 일부 값이 비어 보일 수 있지만, 상태판은 계속 작동합니다.

## 파일

| 파일 | 하는 일 |
| --- | --- |
| `server.py` | HTTP 서버, 세션 정보 모으기, 접속 키 |
| `transcript.py` | transcript 끝부분 읽기 |
| `codex.py` | Codex 기록 파일 읽기(선택) |
| `agy.py` | agy 대화 파일 읽기(선택) |
| `codexctl.py` | app-server 데몬으로 Codex 대화 시작, 이어 보내기, 중단 |
| `agyctl.py`, `agy_job.py` | agy 대화 시작, 이어 보내기, 중단(작업은 호스트에서 실행) |
| `tokens.py` | 세션별, 날짜별 토큰 세기 |
| `summarizer.py` | Claude API 한 줄 요약(선택) |
| `push.py` | 푸시 알림(선택) |
| `index.html` | 화면 전부(빌드 없음) |
| `hooks/statusline-tee.sh` | statusline JSON 저장 |
| `docs/demo.py` | 가짜 세션을 보여 주는 미리 보기 서버 |
| `start.sh`, `docker-compose.yml`, `Dockerfile` | 실행 |

## 화면 옵션

- 주소 끝 `?lang=ko` 또는 `?lang=en`으로 이 기기의 화면 언어를 바꾸고, 고른 언어를 이 기기에 저장합니다. 고른 적이 없으면 `CCB_LANG`을 따릅니다.

- 주소 끝 `?open=app`으로 세션을 Claude 데스크톱 앱에서, `?open=web`으로 claude.ai에서 엽니다. 이 기기에 저장되고, 고른 적이 없으면 맥과 윈도우는 앱, 다른 기기는 웹으로 엽니다.
- 주소 끝 `?theme=a|c|0`으로 다른 디자인을 고르고, `?theme=auto`로 기본(종이 배치, 다크 모드 따라감)으로 돌아옵니다.
- 알림: 상태판을 닫아 두어도 오는 푸시 알림입니다. 세션이 확인을 기다릴 때(직접 연 메뉴는 제외)와 1분(`CCB_PUSH_DONE_MIN`) 이상 걸린 작업이 끝났을 때 오고(Codex와 agy 대화 포함), 직접 중단한 작업은 알리지 않습니다. 알림을 누르면 그 세션이 열립니다. 버튼을 켜면 시험 알림이 바로 옵니다. https 주소가 필요하고, 아이폰과 아이패드는 홈 화면에 추가한 앱에서 켜야 합니다(iOS 16.4 이상). 내용(세션 이름, 마지막 답)은 그 기기만 풀 수 있게 암호화되어 브라우저 회사(Apple, Google, Mozilla, Microsoft)의 푸시 서버를 거칩니다. Docker 없이 쓸 때는 `pip install cryptography`가 필요하고, 없으면 버튼이 나오지 않습니다.
- 소리: 확인 필요가 되면 높은 음 두 번, 끝나면 낮은 음 하나. 확인 필요가 남아 있으면 5분(`CCB_REMIND_MIN`)마다 다시 울립니다. 브라우저 정책 때문에 화면의 소리 버튼을 한 번 눌러야 켜집니다.

## 라이선스

MIT. [LICENSE](LICENSE)를 보세요.
