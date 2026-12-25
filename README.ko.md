# Agents on Deck (한국어)

예전 이름은 cc-board입니다. 컨테이너, 설정과 캐시 폴더(`~/.config/cc-board`, `~/.cache/cc-board`), `CCB_` 설정은 그 이름을 그대로 써서 기존 설치는 그대로 동작합니다.

한 기기에서 돌아가는 코딩 에이전트를 한 화면에서 보는 직접 설치형 상태판입니다. Claude Code 세션, Codex 대화, Antigravity CLI(agy) 대화를 에이전트마다 탭으로 나눠 보여 줍니다. 사용자의 응답을 기다리는 세션, 방금 작업을 마친 세션, 작업 중인 세션을 카드로 나누고, 확인이 필요하거나 작업이 끝나면 소리와 푸시 알림으로 알립니다. 휴대폰, 태블릿, 브라우저에서 대화를 읽고, 메시지와 사진과 파일을 보내고, 작업을 멈추고, 새 대화를 시작하고, Claude, ChatGPT, agy 앱의 그 세션으로 바로 넘어갈 수 있습니다.

English: [README.md](README.md)

![아이패드 미니에 띄운 cc-board](docs/screenshot-ko.png)

다크 모드: [docs/screenshot-dark.png](docs/screenshot-dark.png). 스크린숏의 세션은 모두 가짜 데이터입니다.

내부 동작(데이터 형식, tmux 처리, 데몬 프로토콜)은 [docs/INTERNALS.md](docs/INTERNALS.md)에 있습니다(영어).

## 왜 쓰나

Claude Code 세션 여러 개(그리고 Codex나 agy 대화)는 저마다 어느 순간 멈춰서 사용자를 기다립니다. 승인 요청, 질문, 작업 완료 때문입니다. Agents on Deck은 어느 세션이 왜 기다리는지를 터미널 밖에서, 특히 휴대폰에서 보게 하고, 메시지만 있으면 되는 세션에는 거기서 답하게 해 줍니다.

하루 사용 예:

1. 아침에 늘 켜져 있는 Linux 기기(서버, NAS, 데스크톱)의 tmux 안에서 Claude Code 세션을 몇 개 띄웁니다.
2. 자리를 비웁니다.
3. 휴대폰에 작업이 끝났거나 확인이 필요하다는 알림이 옵니다.
4. 끝난 작업에는 메시지 화면에서 다음 지시를 보냅니다. 확인 필요 카드에는 이유(승인 요청, 질문)가 나오고, 이것은 터미널이나 'Claude에서 열기'로 답합니다.

맞는 사람: 늘 켜진 Linux 기기에서 세션을 동시에 여러 개 돌리는 사람.

맞지 않는 사람:

- 노트북 앞에서 세션 하나만 쓰는 사람(노트북이 잠들면 상태판과 알림도 멈춥니다).
- 승인 요청에 원격으로 답하고 싶은 사람. 상태판에서는 답할 수 없습니다([보내기](#보내기-선택) 참고).

## 필요한 것

| 구성 | 되는 것 | 필요한 것 |
| --- | --- | --- |
| 최소: Claude Code + Docker Engine | 상태 카드, 대화 읽기(흐름과 메시지), context % 어림값 | compose v2가 있는 rootful Docker Engine(Docker Desktop과 rootless Docker는 불가), `~/.claude/sessions` |
| + statusline 훅(권장) | 정확한 context %, 비용, 주간 한도 막대, 모델과 effort | `hooks/statusline-tee.sh`(설치 2단계) |
| + tmux와 `CCB_SEND` | Claude에 보내기, 중단, 이름 바꾸기, 모델 바꾸기, 새 대화, 세션 끄기, 사이드 질문 | 세션이 tmux 안에서 돌아야 함, Linux `/proc` |
| + Codex | Codex 대화 보기 | `~/.codex` |
| + Codex 데몬 | Codex에 보내기, 새 Codex 대화 | Codex app-server 데몬([Codex](#codex) 참고) |
| + agy | agy 대화 보기 | `~/.gemini/antigravity-cli` |
| + agy 조작 | agy에 보내기, 새 agy 대화, 한도 막대와 모델 목록 | tmux 안에서 도는 Claude Code 세션이 하나 이상 |
| + HTTPS | 푸시 알림, 화면 꺼짐 방지, iOS 홈 화면 앱 알림 | `tailscale serve`나 리버스 프록시([휴대폰에서 열기](#휴대폰에서-열기) 참고) |
| + API 키 | 카드 요약과 흐름 요약(유료) | `~/.config/anthropic/api_key` |

상태판은 세션과 같은 기기에서 실행해야 합니다.

지원 수준: Linux + Docker Engine은 확인함. Linux 직접 실행도 확인함. macOS 직접 실행은 시험하지 않았고, 된다 해도 보기만 됩니다([Docker 없이 실행 / macOS](#docker-없이-실행--macos) 참고). Windows는 안 됩니다.

이 README의 옵션과 명령 이름은 Claude Code 2.1.353과 codex-cli 0.175.0의 도움말 출력에서 읽었습니다. 상태판이 읽는 파일은 그 도구들의 내부 파일이라 버전이 바뀌면 달라질 수 있습니다.

## 30초 tmux 안내

tmux는 터미널 창을 닫아도 그 안의 작업이 계속 돌게 해 줍니다. 그 안의 터미널 하나하나를 *pane*이라고 합니다. 상태판은 Claude Code가 도는 pane에 글자를 입력하는 방식으로 메시지를 보내므로, tmux 안에서 띄운 세션에만 보낼 수 있습니다.

```sh
tmux new -s cc      # cc라는 이름의 tmux 세션을 새로 만듦
claude              # 그 안에서 Claude Code 실행
```

Ctrl-b를 누른 뒤 d를 누르면 빠져나오고, `tmux attach -t cc`로 돌아갑니다. 예전 대화를 tmux 안에서 다시 열려면 `claude --resume`을 실행합니다.

tmux 없이도 모든 세션을 볼 수 있습니다. 보내기만 안 됩니다.

## 인터넷에 열기 전에

상태판은 요청과 응답을 보여 줍니다. **인터넷과 이 내용 사이에 있는 것은 접속 키 하나뿐입니다.** **`CCB_SEND=on`이면 세션은 받은 글대로 움직이므로, 접속 키만으로 이 컴퓨터에서 내 권한으로 명령을 실행할 수 있게 됩니다.** 이 점을 받아들일 때만 보내기를 켭니다.

상태판에서 보낸 메시지가 할 수 있는 일(에이전트별):

- Claude: 세션의 지금 권한 모드(어떤 도구를 묻지 않고 실행할지 정하는 설정)를 그대로 따릅니다. `claude`를 `--permission-mode bypassPermissions`나 `--dangerously-skip-permissions`를 붙이는 alias로 띄웠다면, 상태판에서 보낸 메시지도 묻지 않고 도구를 실행합니다.
- Codex: 상태판에서 시작한 턴은 승인 정책 `never`(승인할 사람이 없음)와 기본 샌드박스로 돕니다.
- agy: 권한 질문에 `한 번 허용`으로만 답하고 `항상 허용`은 고르지 않습니다.
- 새 대화는 `CCB_NEW_CWD`(기본은 홈 폴더)에서 시작합니다.

그 밖에:

- `CCB_AUTH=local`과 `CCB_SEND=local`은 `X-Real-IP`나 `X-Forwarded-For` 헤더가 없는 loopback 접속(127.0.0.1이나 ::1에서 온 접속)을 키 없이 받습니다. 같은 기기의 다른 사용자, `ssh -L` 터널, 이 헤더를 붙이지 않는 터널도 여기에 들어갑니다. Tailscale이 userspace 모드면 tailnet 접속도 localhost로 들어오므로 `local`에서 키 없이 열립니다. 남이 닿을 수 있는 주소에는 `always`를 씁니다.
- 원격 접속 권장 순서: ① Tailscale만 ② 앞에 SSO나 접근 게이트웨이를 둔 리버스 프록시 ③ 키만으로 보호하는 공개 주소. ③은 `CCB_SEND=off`일 때만 씁니다.
- 공개 전 점검: 밖에서 `curl -s -o /dev/null -w '%{http_code}' https://<주소>/api/sessions`를 실행해 `401`이 나와야 합니다.
- 같은 IP에서 10분 안에 키를 10번 틀리면 그 IP를 15분 동안 차단합니다. IP는 프록시 헤더에서 읽으므로 보조 장치일 뿐 방어선이 아닙니다. 틀린 시도는 `~/.cache/cc-board/access.log`와 화면 아래에 남습니다.
- `?key=` 링크는 프록시 로그와 링크를 공유한 곳에 남습니다.
- 키 바꾸기: `~/.config/cc-board/key`를 지우고 `./start.sh`를 다시 실행합니다. 서명된 미디어 링크도 함께 무효가 됩니다.
- 미디어 링크(메시지 화면의 사진과 파일)에는 저마다 서명이 붙어 있어서, 링크만 있으면 누구나 그 파일을 열 수 있습니다. 공유하지 않습니다.
- 컨테이너는 격리 장치가 아닙니다. 호스트의 프로세스 목록(`pid: host`)과 네트워크(`network_mode: host`)를 쓰고, 호스트에서 tmux 명령(`run-shell`)을 실행합니다. 세션을 보고 거기에 입력하려면 필요합니다.

데이터가 기기 밖으로 나가는 곳:

| 기능 | 나가는 내용 | 받는 곳 |
| --- | --- | --- |
| 요약 | Claude, Codex, agy 대화 원문 | Anthropic API(내 API 키로 과금) |
| 푸시 알림 | 세션 이름과 마지막 답(기기용으로 암호화) | 브라우저 회사(Apple, Google, Mozilla, Microsoft)의 푸시 서비스 |
| 사이드 질문 | 대화 내용 | Claude Code(Claude 요금제 사용량에 포함) |
| 한국어 화면 글꼴 | 화면을 연 기기의 IP | cdn.jsdelivr.net(화면 언어가 한국어일 때만) |

## 설치

1. 내려받아 실행합니다. 처음 실행하면 `.env.example`을 `.env`로 복사하고(홈 폴더, 사용자와 그룹 id, 시간대를 채움), 접속 키를 만들고, 컨테이너를 시작합니다.
   ```sh
   git clone https://github.com/wangyu92/agents-on-deck.git ~/cc-board
   ~/cc-board/start.sh
   ```
   root가 아니라 `~/.claude`를 가진 사용자로 실행하고, 그 사용자는 `docker` 그룹에 들어 있어야 합니다. macOS와 Docker Desktop에서는 `start.sh`가 안내를 띄우고 멈춥니다.
2. Claude Code statusline에 연결합니다(권장). statusline은 Claude Code가 입력칸 아래에 그리는 한 줄입니다. Claude Code는 여기에 context %, 비용, 한도, 모델, effort가 든 JSON을 넘기며, 이 값들은 여기서만 받을 수 있습니다. 훅이 없으면 한도 막대는 `—`, 비용은 빈칸, context %는 어림값(`~` 표시)이 됩니다. `~/.claude/settings.json`:
   ```json
   "statusLine": {"type": "command", "command": "~/cc-board/hooks/statusline-tee.sh ~/.claude/statusline.sh"}
   ```
   뒤의 `~/.claude/statusline.sh` 자리에 원래 쓰던 statusline 명령을 둡니다. 훅이 JSON을 저장한 뒤 그 명령에 그대로 넘깁니다. 예: `"command": "~/cc-board/hooks/statusline-tee.sh npx ccusage statusline"`. 원래 명령에 파이프 같은 셸 구문이 있으면 `... statusline-tee.sh sh -c '<원래 명령>'`처럼 감쌉니다. 쓰던 명령이 없으면 이 인수를 빼도 되며, 이때 터미널 statusline은 비어 있습니다.
   확인: 아무 세션에서나 다음 답이 나온 뒤 `~/.cache/cc-board/`에 `<세션 id>.json` 파일이 생기면 됩니다(`ls ~/.cache/cc-board/`. 이 폴더에는 `flows.json` 같은 상태판 파일도 있습니다).
3. 이 기기에서 `http://127.0.0.1:8791`을 열고 `~/.config/cc-board/key`에 있는 접속 키를 넣습니다. 한 번 넣으면 그 기기가 기억하고, 주소 끝에 `?key=...`를 붙여 열어도 됩니다. 태블릿이나 휴대폰에서는 공유 메뉴의 '홈 화면에 추가'로 앱처럼 쓸 수 있습니다.
4. 휴대폰에서 열기: 다음 절을 봅니다.

컨테이너는 `restart: unless-stopped` 설정에 따라 재부팅 뒤 자동으로 다시 시작됩니다. 코드나 `.env`를 고친 뒤에는 `./start.sh`를 다시 실행합니다. `index.html`만 고치면 재시작하지 않아도 열려 있는 화면이 3초 안에 새로고침됩니다. `start.sh`가 마지막에 찍는 `auth=… send=… summaries=… new_cwd=…` 줄에 중요한 설정이 나옵니다.

### 휴대폰에서 열기

상태판은 기본으로 127.0.0.1에서만 접속을 받습니다. 다른 기기에서 여는 길은 세 가지입니다.

| 길 | 푸시 알림 | 화면 꺼짐 방지 | iOS 홈 화면 앱 알림(iOS 16.4 이상) |
| --- | --- | --- | --- |
| (a) Tailscale의 `tailscale serve`(HTTPS) | 됨 | 됨 | 됨 |
| (b) 같은 LAN, http | 안 됨 | 안 됨 | 안 됨 |
| (c) 공개 HTTPS 리버스 프록시 | 됨 | 됨 | 됨 |

푸시 알림과 화면 꺼짐 방지(Wake Lock)는 https 주소가 있어야 하므로 (b)에서는 셋 다 안 됩니다.

**(a) Tailscale.** Tailscale은 내 기기끼리 잇는 사설망(*tailnet*)입니다. 상태판이 도는 기기에서:

```sh
tailscale serve --bg --https=443 http://127.0.0.1:8791
```

443을 이미 쓰고 있으면 다른 포트(예: `--https=8443`)를 씁니다. 그다음 휴대폰에서 `https://<기기 이름>.<tailnet 이름>.ts.net`(다른 포트면 `:8443`을 붙임)을 엽니다. `--bg`와 `--https` 옵션은 `tailscale serve --help`에서 확인했습니다. 이 길은 userspace 모드 Tailscale에서 쓴 적이 있고, 커널 모드 Tailscale에서는 시험하지 않았습니다. `serve`가 `X-Forwarded-For`를 붙이는지(붙이면 `CCB_AUTH=local`이어도 키를 묻습니다)도 시험하지 않았으므로 `CCB_AUTH=always`로 둡니다.
`serve` 없이 userspace 모드라면 tailnet에서 `http://<기기 이름>:8791`로도 127.0.0.1에 묶인 상태판에 닿지만, http입니다.

**(b) 같은 LAN.** `.env`에서 `CCB_HOST=0.0.0.0`으로 바꾸고 `CCB_AUTH=always`를 유지한 채 `./start.sh`를 실행한 뒤 `http://<기기의 LAN IP>:8791`을 엽니다.

**(c) 공개 리버스 프록시.** `http://127.0.0.1:8791` 앞에 HTTPS 리버스 프록시를 둡니다. 프록시는 `X-Real-IP`나 `X-Forwarded-For`를 붙여야 합니다. 그래야 `local` 모드가 프록시를 거친 요청을 직접 접속으로 보지 않습니다. 먼저 [인터넷에 열기 전에](#인터넷에-열기-전에)를 읽습니다.

## 매일 쓰기

- 구역: 확인 필요(빨강) > 방금 끝남(기본 2시간, 주황) > 작업 중(파랑) > 쉬는 중(작은 칩).
- 확인 필요 카드: 승인 필요, 답 필요, 대화창 열림 등 기다리는 이유와 기다린 시간.
- 카드: 세션 이름, 현재 도구, 한 줄 요약, 마지막 요청, 권한 모드, context %, 모델과 effort, 비용과 토큰, 메모리, 실행 중인 서브에이전트 수.
- 화면 위쪽: 구역별 세션 수와 낮은 카드 하나. 큰 고리는 그 탭의 주간 한도이고, 고리 위의 짧은 선은 고르게 썼을 때 지금쯤 와 있을 자리입니다. 색이 그 선을 넘으면 빨리 쓰고 있는 것입니다. 옆에 초기화까지 남은 날이 나옵니다. 너무 빨리 쓰고 있으면 소진 예상 시각이 대신 나오고, Codex와 agy는 5시간 한도도 함께 나옵니다. 작은 고리 셋은 기기의 메모리, CPU, 디스크이고 높아지면 노란색, 빨간색이 됩니다. 카드를 누르면 고른 속도의 %, 정확한 초기화 시각, 오늘 Claude 토큰, 스왑, 부하, 디스크 여유, API 잔액이 펼쳐집니다. 알림, 소리, 화면 꺼짐 방지 버튼은 세션 수 오른쪽의 설정 버튼 안에 있고, 하나라도 켜져 있으면 설정 버튼에 점이 붙습니다.
- 탭: Claude, 그리고 Codex(`~/.codex`가 있을 때)와 agy(`~/.gemini/antigravity-cli`가 있을 때). 탭 이름은 그 에이전트의 주간 사용량만큼 왼쪽부터 색이 찹니다. 색은 고리와 같습니다(초록, 초기화 전에 다 쓸 속도면 노랑, 80%부터 빨강). 보고 있지 않은 탭에는 확인이 필요하거나 방금 끝난 세션 수가 붙습니다. `codex exec`와 `agy -p` 실행은 보여 주지 않습니다.
- 카드의 Claude 버튼을 누르면 그 세션을 claude.ai/code나 Claude 앱에서 엽니다(원격 세션, 즉 Remote Control로 claude.ai에 연결된 세션일 때).
- 방금 끝난 카드의 다 봤음 버튼(대화를 열었을 때는 닫기 옆 체크)을 누르면 2시간을 기다리지 않고 바로 쉬는 중으로 옮깁니다. 세션 자체는 건드리지 않고, 모든 기기에 똑같이 보이며, 새 답이 오면 다시 방금 끝남으로 올라옵니다. 되돌리려면 그 세션을 열어 체크를 다시 누릅니다. 보내기가 꺼져 있어도 됩니다.
- 카드를 누르면 그 세션의 화면이 열립니다.
  - **흐름**: 요청 하나마다 요청과 결과 두 줄(최근 40개). 읽기 전용입니다. 요약 기능이 켜져 있으면 Claude API가 만든 줄이고, 아니면 원문을 줄인 글입니다.
  - **메시지**: 메시지(요청, 응답, 도구 호출) 그대로. 위로 올리면 이전 메시지를 더 불러옵니다. 보내기를 켜면 여기서 보냅니다.
  - **사이드**: 작업을 건드리지 않고 그 대화에 대해 묻기(보내기를 켜야 함).
  - 세 화면 모두 실시간으로 갱신됩니다.
- 긴 메시지(4KB 넘음)는 키보드로 붙여 넣을 때처럼 한 덩어리로 붙여 넣어 보냅니다. 메시지 하나는 10만 자까지 됩니다.
- 색 표시: 대화 이름 옆 동그라미를 누르면 그 카드 바탕을 업무 종류에 따라 청록(학교), 보라(연구), 분홍(생활), 초록(개발)으로 칠합니다. 네 이름은 `CCB_MARK_NAMES`로 바꿀 수 있습니다. 세션을 업무별로 한눈에 가르는 표시입니다. 서버(`~/.cache/cc-board/marks.json`)에 저장되어 모든 기기에 똑같이 보이고, 세션이 끝나도 '없음'으로 바꿀 때까지 남습니다. 보내기가 꺼져 있어도 됩니다.
- 복사: 메시지와 사이드 화면의 메시지마다 시각 옆에 복사 버튼이 있습니다. 답은 마크다운 원문 그대로, 보낸 메시지는 화면에 보이는 글을 복사합니다. 답 안의 코드 블록은 오른쪽 위의 버튼으로 코드만 따로 복사합니다.
- 글자 크기는 고정이고, 세션이 한 화면에 다 들어가지 않으면 세로로 스크롤합니다. 기기가 다크 모드면 색만 어둡게 바꿉니다.

화면 옵션(주소 끝에 붙임, 그 기기에 저장됨):

- `?lang=ko` 또는 `?lang=en`으로 화면 언어를 바꿉니다. 고른 적이 없으면 `CCB_LANG`을 따릅니다.
- `?open=app`은 세션을 Claude 데스크톱 앱에서, `?open=web`은 claude.ai에서 엽니다. 고른 적이 없으면 맥과 윈도우는 앱, 다른 기기는 웹으로 엽니다.
- `?theme=a|c|0`으로 다른 디자인을 고르고, `?theme=auto`로 기본(종이 배치, 다크 모드 따라감)으로 돌아옵니다.

가짜 데이터로 미리 보기: `python3 docs/demo.py --lang ko`를 실행하면 `~/.claude`를 읽지 않고 가짜 세션으로 상태판을 `http://127.0.0.1:8799`에 보여 줍니다. `--lang ko`를 빼면 영어입니다. 스크린숏도 이 방법으로 찍었습니다.

## 알림과 소리

- 알림: 상태판을 닫아 두어도 오는 푸시 알림입니다. 세션이 확인을 기다릴 때(직접 연 메뉴는 제외)와 1분(`CCB_PUSH_DONE_MIN`) 이상 걸린 작업이 끝났을 때 오고(Codex와 agy 대화 포함), 직접 중단한 작업은 알리지 않습니다. 알림을 누르면 그 세션이 열립니다. 버튼을 켜면 시험 알림이 바로 옵니다.
- 알림에는 https 주소가 필요합니다. 아이폰과 아이패드는 홈 화면에 추가한 앱에서 켜야 합니다(iOS 16.4 이상). 내용(세션 이름, 마지막 답)은 그 기기만 풀 수 있게 암호화되어 브라우저 회사의 푸시 서버를 거칩니다.
- Docker 없이 쓸 때는 `pip install cryptography`가 필요합니다. 알림을 쓸 수 없으면 버튼이 흐리게 나오고, 누르면 이유를 알려 줍니다.
- 소리: 확인 필요가 되면 높은 음 두 번, 끝나면 낮은 음 하나. 확인 필요가 남아 있으면 5분(`CCB_REMIND_MIN`)마다 다시 울립니다. 브라우저 정책 때문에 소리 버튼을 한 번 눌러야 켜집니다.
- 화면 꺼짐 방지는 상태판을 열어 둔 동안 화면을 켜 둡니다(https에서만).

## 보내기 (선택)

**승인 요청과 질문에는 상태판에서 답할 수 없습니다.** Enter가 선택지 하나를 골라 버리므로, 기다리는 중인 세션에는 메시지를 보내지 않습니다. 터미널이나 Remote Control(claude.ai/code)에서 답하거나, 믿는 도구는 Claude Code 설정의 `permissions.allow`로 미리 허용해 둡니다. 상태판에서 보낸 파일은 `~/.cache/cc-board/uploads`에 저장되므로, 이 폴더를 `permissions.additionalDirectories`에 넣으면 세션이 묻지 않고 읽습니다. Claude Code가 아직 신뢰하지 않은 폴더에서는 새 대화가 폴더 신뢰 창에서 실패하므로, `CCB_NEW_CWD`를 이미 신뢰한 작업 폴더로 정합니다.

`.env`에 `CCB_SEND`를 정하고 `./start.sh`를 실행하면 메시지 화면 아래에 입력칸이 생깁니다. 서버가 그 세션의 tmux pane에 글을 입력하고 Enter를 누르는 방식이라, tmux 안에서 띄운 세션에만 보낼 수 있습니다. 입력칸이 없을 때는 그 자리에 이유가 한 줄 나옵니다.

| `CCB_SEND` | 동작 |
| --- | --- |
| `off` | 입력칸 없음(기본값) |
| `local` | 이 기기에서 직접 접속한 경우만. 리버스 프록시를 거친 접속은 안 됨 |
| `on` | 접속 키가 있으면 누구나 |

보낼 때는 `CCB_AUTH` 설정으로 키 없이 볼 수 있는 기기에서도 항상 키를 확인합니다. 보내기에는 Linux `/proc`이 필요합니다. 없으면 서버가 `send disabled: no /proc`를 남기고 보내기를 끈 채로 둡니다.

할 수 있는 것:

- 작업 중인 세션에 보낸 글은 터미널에서 친 것과 같이 Claude Code의 대기열에 들어갑니다. 그 터미널에 치다 만 글이 있으면 보낸 글과 합쳐져 나갑니다.
- 슬래시 명령도 됩니다(`/clear`, `/compact`, `/context`, 직접 만든 명령과 스킬). `/`를 치면 자주 쓰는 명령이 나옵니다. `/clear` 뒤에는 새 세션 ID로 자동으로 따라갑니다. 창을 여는 명령(`/model`, `/usage`, `/config`)은 그 창을 대화 화면에 보여 주고 화살표, 선택, 닫기 버튼으로 조작합니다.
- Claude 세션에 글을 쓰는 동안 입력칸 위에 `ultrathink`, `ultracode` 버튼이 나옵니다. 켜 두면 그 메시지 끝에 단어가 붙고, 보내고 나면 꺼집니다. 슬래시 명령을 쓸 때는 숨습니다. 약 4KB가 넘어 터미널에 붙여넣기로 들어가는 글은 단어만 뒤에 따로 칩니다. Claude Code가 붙여넣은 글 안의 `ultracode`는 무시하기 때문입니다.
- 중단: 세션이 작업 중이거나 답을 기다리면 입력칸 위 줄에 그 상태가 나옵니다. 작업 중에는 중단 버튼이 생기고, 두 번 누르면 터미널의 Esc처럼 멈춥니다. 답이 시작되기 전에 멈춘 요청은 입력칸으로 돌아옵니다. 대기열에 넣어 둔 메시지는 멈춘 뒤에 이어서 실행됩니다.
- 메시지 취소: 작업 중에 보내 Claude가 아직 읽지 않은 메시지에는 취소 버튼이 나옵니다. 취소한 글은 입력칸이 비어 있으면 그리로 돌아옵니다. 함께 기다리던 나머지 메시지는 같은 순서로 다시 보냅니다.
- Claude 새 대화: Claude 탭에 `새 대화` 버튼이 생깁니다. 첫 메시지를 보내면 tmux 창을 새로 열고(`CCB_NEW_LAYOUT=split`이면 pane이 하나뿐인 마지막 창을 나눔), `CCB_NEW_CWD`에서 셸에 `CCB_NEW_CMD`를 입력한 뒤, Claude Code 입력칸이 뜨면 메시지를 보냅니다. 모델과 effort는 새 대화 위쪽 버튼에서 고릅니다. 메시지를 보내기 전에 그 세션에 적용하고, 적용하지 못하면 메시지를 보내지 않고 그 pane을 닫습니다. 고른 값은 그 기기의 다음 새 대화에도 쓰입니다. tmux 안에서 도는 Claude 세션이 하나 이상 있어야 합니다. 45초 안에 Claude Code가 뜨지 않거나 먼저 설정 창(새 폴더 신뢰 등)이 뜨면 그 pane을 닫고 이유를 알려 줍니다.
- 세션 끄기: 연필 옆 전원 버튼을 3초 안에 두 번 누릅니다. Claude 세션은 터미널을 닫을 때처럼 끝나고, 대화는 남아 `claude --resume`으로 이어 갈 수 있습니다. Codex와 agy 대화는 따로 도는 프로세스가 없으므로, 상태판이 시작한 턴이 있으면 멈추고 새 기록이 생길 때까지 상태판에서 뺍니다.
- 이름 바꾸기: 대화 창 위의 이름이나 연필 버튼을 누릅니다. 터미널에서 `/rename`을 실행하는 방식이라 작업 중에도 되고, 그 터미널에 치다 만 글이 있으면 바꾸지 않습니다.
- 모델과 effort: 대화 창 위쪽의 버튼(예: "Opus 5.5 · medium")에서 그 세션에만 바꿉니다. 새 세션의 기본값은 그대로입니다. 모델 버튼은 그 세션의 Claude Code에서 /model을 열면 나오는 목록 그대로입니다. 목록은 Claude Code 버전마다 많아야 6시간에 한 번 터미널에서 다시 읽으므로, 메뉴를 열 때 가끔 몇 초 걸릴 수 있습니다. 그 터미널에 치다 만 글이 있으면 바꾸지 않습니다.
- 미디어: 클로드가 보낸(SendUserFile) 사진, 음성, 비디오, 파일과, 세션에 올린 사진이 메시지 화면에 나옵니다. 음성과 비디오는 그 자리에서 재생됩니다. 파일은 종류와 크기가 적힌 카드로 나오고, 공유 버튼(브라우저가 공유하지 못하는 종류는 다운로드 버튼. Chrome은 오피스 파일 공유를 막으므로 PDF로 공유하고 원본은 다운로드 버튼으로 받음)과 한 메시지의 파일을 모두 받는 버튼이 있습니다. 클로드가 작업하며 읽거나 찍은 그림은 도구 줄 아래에 작은 그림 한 줄로 나옵니다. 링크는 하루나 이틀 뒤 만료되고, 지워진 파일은 이름만 남습니다.
- 뷰어: 사진이나 파일을 누르면 대화 위에서 열립니다. 옆으로 밀어 다음 것을 보고, 두 손가락이나 두 번 누르기로 확대하고, 뒤로 가기로 닫습니다. 사진, PDF, 마크다운, 텍스트, HTML(상태판과 분리된 환경)을 보여 줍니다. PDF는 함께 들어 있는 pdf.js로 그립니다.
- 오피스 파일(pptx, docx, xlsx, hwp 등)은 호스트의 `~/.config/cc-board/office2pdf`에 변환 프로그램을 두면 페이지로 열립니다. LibreOffice를 쓰는 예시 [docs/office2pdf.example](docs/office2pdf.example)를 복사하고 실행 권한을 주세요. 없거나 `CCB_SEND=off`이면 다운로드만 됩니다. 만든 PDF는 `~/.cache/cc-board/office`에 두고 마지막으로 쓴 지 일주일 뒤 지웁니다.
- 사이드 질문: `사이드` 탭에서 작업을 멈추지 않고 그 대화에 대해 물어봅니다. Claude Code가 대화를 복사한 곳에서 같은 모델로 답하고, 파일은 읽을 수 있지만 고치지 못하며, 세션에는 아무것도 들어가지 않습니다. 질문마다 Claude Code가 한 번 실행되어 요금제 사용량에 포함됩니다. 이어지는 질문에는 앞 질문과 답을 함께 넘기고, 기록은 7일 동안 둡니다. 답 아래 `메시지 칸에 넣기`로 본 대화에 넘길 수 있습니다. 터미널의 `/btw`나 클로드 앱의 사이드 채팅과는 기록을 나누지 않습니다.
- 답글: 메시지 화면에서 글을 선택하면 옆에 `인용` 버튼이 나옵니다. 누르면 그 자리에 작은 질문 칸이 열리고, 화살표를 누르면 메시지 칸 위에 한 줄로 붙습니다. 여러 개를 모아 메시지와 함께 한 번에 보냅니다. 줄을 누르면 고치고 ×를 누르면 뺍니다. 클로드 앱이 답글을 보내는 형식과 같습니다. `사이드 채팅에서 질문`을 누르면 인용한 글을 `사이드` 탭으로 가져가 물어봅니다. 키보드에서는 Tab이 네 칸 들여쓰고 Shift+Tab이 내어씁니다.
- 사진과 파일: `+` 버튼(안드로이드에서는 카메라, 사진, 파일 메뉴가 열림), 붙여넣기, 끌어 놓기로 넣습니다(한 번에 6개까지). 사진은 브라우저가 긴 변 2000픽셀 JPEG로 줄여 올리고, 다른 파일은 50MB까지 그대로 올립니다. 보낸 메시지에서 누르면 다시 볼 수 있고, Claude 앱에서 보낸 파일도 같습니다. 7일 뒤 지웁니다. 메시지에는 파일 경로가 붙고 Claude가 Read 도구로 엽니다.
- 링크: 메시지 속 주소는 그냥 글자로 적혔거나 코드 안에 있어도 눌립니다. 안드로이드에서는 상태판 위에 뜨는 Chrome 탭으로, iOS 홈 화면 앱에서는 Safari로 엽니다. 다른 페이지에서 뒤로 오거나 화면을 새로 불러와도 열려 있던 대화가 보던 보기, 읽던 위치, 쓰던 글과 함께 다시 나옵니다.
- Claude 메모리: 설정 버튼 안의 `Claude 메모리`는 Claude Code가 다음 세션을 위해 적어 둔 메모(`~/.claude/projects/*/memory`)를 모든 폴더에서 모아 보여 줍니다. 본문까지 검색하고, 내용과 그 메모를 언급한 곳을 보고, 하나씩 또는 여러 개를 골라 지웁니다. 지우면 새 세션이 시작할 때 읽는 목록 `MEMORY.md`의 줄도 함께 빠집니다. 지운 메모는 상태판 휴지통(`~/.cache/cc-board/memory-trash`)에 30일 동안 남아 되돌릴 수 있습니다. 이미 열려 있는 세션은 읽은 내용을 계속 기억합니다. `CCB_SEND=off`이면 보기만 됩니다.

## Codex

Codex 대화(`~/.codex`)는 Codex 탭에 나오고, 흐름과 메시지도 Claude 세션처럼 열립니다. 탭에는 Codex의 5시간, 주간 한도도 함께 나옵니다. Codex가 자기 기록 파일에 마지막으로 남긴 사용량이라 Codex를 쓸 때 갱신됩니다. 카드에는 작업 중인지 끝났는지, 마지막 요청과 답, 모델, effort, context %, 토큰, 실행 중인 서브에이전트 수가 나옵니다.

Codex에 보내기와 새 Codex 대화는 Codex app-server 데몬을 거칩니다. ChatGPT 앱 원격 제어도 쓰는, 뒤에서 도는 Codex 프로세스입니다. codex-cli 0.175의 `codex app-server daemon --help`에 따르면 이렇게 띄웁니다.

```sh
codex app-server daemon start         # 떠 있지 않으면 띄움
codex remote-control start            # 또는: 원격 제어를 켠 채로 띄움(ChatGPT 앱용)
codex app-server daemon bootstrap     # 관리되는 데몬으로 등록(ChatGPT 앱도 쓰려면 --remote-control 추가)
```

이 README를 쓰면서 이 명령들을 실행해 보지는 않았습니다. 상태판은 `codex app-server ... --managed-daemon` 프로세스가 떠 있는지 봅니다. 없으면 Codex 대화는 보기만 되고, 입력칸 자리에 그 이유가 나옵니다.

- 보내기를 켜면 Codex 탭에 `새 대화` 버튼이 생기고, Codex 대화에 입력칸과 중단 버튼이 생깁니다(사진과 파일도 보냄). 슬래시 명령은 `/compact`만 되고, Codex 자체의 대화 압축으로 처리합니다. 명령 창은 Claude 기능이라 없습니다. 사이드 질문은 Claude처럼 됩니다. Codex가 대화의 읽기 전용 임시 사본(`thread/fork`의 `ephemeral`)에서 답하므로 대화에는 아무것도 남지 않습니다. 파일은 Claude처럼 메시지에 경로를 적어 Codex가 직접 엽니다. 여기서 시작한 대화는 ChatGPT 앱에도 뜹니다.
- Codex가 작업 중일 때 보낸 메시지는 진행 중인 턴에 합쳐집니다. 별도 Codex 프로세스(`codex --no-daemon`, 플러그인)가 쓰고 있는 대화에는 보내지 않습니다. 중단하면 턴은 멈추지만 이미 시작한 명령은 끝까지 돌 수 있습니다.
- 연필 버튼으로 이름을 바꿉니다. 모델 버튼에는 Codex가 제공하는 모델과 effort가 나옵니다. 고른 값은 다음 메시지와 함께 적용되고 대화가 기억하며, 새 대화는 마지막으로 고른 값(브라우저에 저장)으로 시작합니다. 고르기 전에는 Codex의 기본값을 씁니다.
- Codex에서 열기: 데몬이 원격 제어를 켠 채로 돌면(`~/.codex/app-server-daemon/settings.json`의 `remoteControlEnabled`) Codex 카드와 대화 창에 `Codex` 버튼이 생겨 그 대화를 ChatGPT 앱(앱이 없으면 웹)에서 엽니다. 휴대폰이 호스트와 연결(`codex remote-control pair`)되어 있어야 합니다.

## agy

Antigravity CLI(agy) 대화(`~/.gemini/antigravity-cli`)는 agy 탭에 나옵니다. TUI에서 쓰거나 웹, 폰, 상태판에서 보낸 대화입니다. 흐름과 메시지이 Claude 세션처럼 열리고, 카드에는 Codex 카드와 같은 항목이 나옵니다. agy 탭에는 Gemini 모델의 5시간, 주간 한도가 나옵니다. agy 대화가 상태판에 있는 동안 서버가 10분마다 호스트에서 `agy usage --json`을 실행해 가져옵니다. 이 명령과 모델 목록용 `agy models`는 `CCB_SEND`가 `off`가 아닐 때만 실행합니다. 그래서 보기 전용 상태판은 호스트에서 아무것도 실행하지 않고, agy 한도 막대도 나오지 않습니다.

**agy를 실행하는 기능(보내기, 새 대화, 한도 막대, 모델 목록)은 모두 tmux 안에서 도는 Claude Code 세션이 하나 이상 있어야 합니다.** 컨테이너가 그 세션을 통해 호스트에 닿기 때문입니다. 서버는 `CCB_AGY_BIN`의 agy를, 비어 있으면 tmux 서버 PATH의 `agy`를 실행합니다.

- 보내기를 켜면 agy 탭에 `새 대화` 버튼이 생기고, agy 대화에 입력칸과 중단 버튼이 생깁니다(사진과 파일도 보냄. 파일은 메시지에 경로를 적어 agy가 직접 엶). agy 메시지는 동시에 3개까지 돌고, 새 대화는 몇 초 뒤에 나타납니다.
- 다른 곳(TUI, 웹)에 열려 있는 대화에는 보내지 않습니다. agy에는 대화별 잠금이 없어서 둘이 동시에 쓰면 기록이 서로 덮어써집니다.
- 권한 질문에는 `한 번 허용`으로만 답하고 `항상 허용`은 고르지 않습니다. 중단하면 턴과 그 턴이 띄운 명령이 함께 멈추고, 실패한 메시지는 카드에 오류로 뜹니다.
- agy는 밖에서 이름을 바꿀 방법이 없어 연필 버튼이 없습니다. 모델 버튼에는 Codex처럼 `agy models`의 모델과 effort가 나옵니다.
- agy에서 열기: 호스트에서 agy 원격 제어 데몬(`agy remote-control start`)이 돌고 있으면 agy 카드와 대화 창에 `agy` 버튼이 생겨 그 대화를 antigravity.google.com에서 엽니다.

새 Codex와 agy 대화는 `CCB_NEW_CWD`(기본은 홈 폴더)에서 작업합니다.

## 요약 (선택, 유료)

**요약 기능은 대화 원문을 Anthropic API로 보내고, 내 API 키로 과금됩니다.**

- 키 파일 `~/.config/anthropic/api_key`(권한 600)가 있으면 켜집니다(기본값 `CCB_SUMMARY=auto`). `CCB_SUMMARY=off`면 키가 있어도 끕니다. `CCB_SUMMARY=on`이면 `ANTHROPIC_API_KEY` 환경변수도 읽지만, Docker 없이 실행할 때만입니다(컨테이너에는 넘어가지 않습니다). 키가 없으면 요약 없이 작동합니다.
- 요약하는 것:
  - 확인 필요와 방금 끝남 카드: 마지막 요청과 답의 한 줄 요약. 같은 답은 한 번만 요약합니다.
  - 연 대화(Claude, Codex, agy)의 흐름 화면: 최근 40개 가운데 끝난 요청마다 한 번씩. `~/.cache/cc-board/flows.json`에 저장합니다. 작업 중인 요청은 끝난 뒤 요약합니다. 요청마다 보내는 글은 수천 자로 자릅니다.
  - `CCB_SUMMARY_PREWARM=on`이면: 살아 있는 모든 Claude 세션의 요청을 미리 요약합니다(20초마다 확인). 흐름 화면을 열면 요약이 준비되어 있지만, 아무도 열지 않는 대화에도 API를 부릅니다. 기본은 off입니다.
- 모델: `CCB_SUMMARY_MODEL`, 기본값 `claude-haiku-5-5`.
- 비용: 호출과 토큰 수는 모두 `~/.cache/cc-board/summary.log`에 남습니다. 화면 위쪽의 API 금액은 이 기록에 `server.py`의 토큰당 가격(`PRICE`)을 곱한 어림값이고, 같은 키를 다른 곳에서 쓴 비용은 들어가지 않습니다.
- 잔액을 보이려면 `~/.cache/cc-board/balance.json`에 `{"balance": 12.34, "at": "2026-12-01 09:00:00"}`처럼 Console 잔액과 그 시각을 적습니다. 그 뒤 요약 비용을 빼서 보여 줍니다.

## 설정 (.env)

`.env`는 처음 `./start.sh`를 실행할 때 `.env.example`에서 만들어집니다. 빈 값은 기본값을 뜻합니다. 공백이 든 값은 따옴표로 감쌉니다. 고친 뒤에는 `./start.sh`를 다시 실행합니다.

| 이름 | 기본값 | 뜻 |
| --- | --- | --- |
| `CCB_HOME` | start.sh를 실행한 사용자의 `$HOME` | `~/.claude`가 있는 홈 |
| `CCB_UID`, `CCB_GID` | `id -u`, `id -g` | 컨테이너를 실행할 사용자 |
| `CCB_TZ` | 기기 시간대 | "오늘 토큰"을 세는 기준 |
| `CCB_HOST`, `CCB_PORT` | `127.0.0.1`, `8791` | 서버가 접속을 받을 주소와 포트(LAN에 열려면 `0.0.0.0`, 이때 `CCB_AUTH=always` 유지) |
| `CCB_AUTH` | `always` | 접속 키를 언제 요구할지(아래) |
| `CCB_LANG` | `en` | 화면 기본 언어와 요약 언어(`en`, `ko`) |
| `CCB_SEND` | `off` | 입력칸, 새 대화, 세션 끄기: `off`, `local`, `on`([보내기](#보내기-선택) 참고) |
| `CCB_NEW_CWD` | 홈 폴더 | 상태판에서 시작한 Claude, Codex, agy 새 대화의 작업 폴더. Claude Code가 이미 신뢰한 폴더로 정함 |
| `CCB_NEW_CMD` | `claude` | Claude 새 대화를 열 때 새 tmux pane의 셸에 입력할 명령(셸 alias가 적용됨). `"claude --permission-mode acceptEdits"`는 파일 편집만 자동 승인 |
| `CCB_NEW_TMUX` | Claude 세션이 가장 많이 도는 tmux 세션 | Claude 새 대화를 열 tmux 세션 |
| `CCB_NEW` | `on` | `off`: 보내기를 켜도 `새 대화` 버튼을 두지 않음 |
| `CCB_END` | `on` | `off`: 보내기를 켜도 전원 버튼(세션 끄기)을 두지 않음 |
| `CCB_MARK_NAMES` | (비어 있음) | 카드 색 청록, 보라, 분홍, 초록의 이름을 쉼표로 구분. 비우면 학교, 연구, 생활, 개발 |
| `CCB_NEW_LAYOUT` | `window` | `window`: Claude 새 대화마다 tmux 창을 새로 엶. `split`: pane이 하나뿐인 마지막 창을 나눔 |
| `CCB_AGY_BIN` | 빈 값(tmux 서버 PATH의 `agy`) | 호스트에서 실행할 agy 실행 파일 |
| `CCB_SUMMARY` | `auto` | `auto`(키 파일이 있으면 켬), `on`, `off` |
| `CCB_SUMMARY_PREWARM` | `off` | `on`: 살아 있는 모든 세션의 요청을 미리 요약 |
| `CCB_SUMMARY_MODEL` | `claude-haiku-5-5` | 요약에 쓸 모델 |
| `CCB_DONE_MIN` | `120` | 끝난 세션을 "방금 끝남"에 두는 시간(분) |
| `CCB_OLD_HOURS` | `24` | 쉬는 세션을 마지막 구역으로 옮기는 기준(시간). Codex 대화를 보여 주는 기간이기도 함 |
| `CCB_REMIND_MIN` | `5` | 확인 필요가 남아 있을 때 다시 울리는 간격(분, `0`이면 한 번만) |
| `CCB_POLL_SEC` | `3` | 화면을 새로 고치는 간격(초) |
| `CCB_AGENT_STALE_MIN` | `30` | 이 시간(분) 동안 기록이 없는 서브에이전트는 끝난 것으로 봄 |
| `CCB_PUSH_DONE_MIN` | `1` | 이 시간(분) 이상 걸린 작업이 끝났을 때만 알림(`0`이면 항상) |
| `CCB_PUSH_CONTACT` | 임시 주소 | 푸시 서버에 보이는 연락처(`mailto:` 또는 `https:`) |

`CCB_AUTH`:

| 값 | 동작 |
| --- | --- |
| `always` | 모든 `/api/` 요청에 키를 요구합니다. |
| `local` | localhost에서 온 직접 접속만 키 없이 엽니다. `X-Real-IP`나 `X-Forwarded-For`가 붙은 요청(리버스 프록시 경유)은 키를 요구합니다. [인터넷에 열기 전에](#인터넷에-열기-전에)의 경고를 봅니다. |
| `off` | 키를 묻지 않습니다. 믿을 수 있는 망에서만 씁니다. |

## 문제 해결

보내기 오류는 화면에 문장으로 나옵니다. 둘째 칸은 서버가 돌려주는 단어입니다(`docker logs cc-board`에 보일 수 있음).

| 보이는 것 | 단어 | 원인과 조치 |
| --- | --- | --- |
| "아직 Claude Code 세션이 없습니다" | | `.env`의 `CCB_HOME`과 그 아래 `~/.claude/sessions`가 있는지 확인. `claude`를 실행하고 몇 초 기다림 |
| "세션 파일은 있지만 모든 프로세스가 꺼진 것으로 보입니다" | | Docker Desktop이나 macOS는 호스트 프로세스를 못 봄. [Docker 없이 실행 / macOS](#docker-없이-실행--macos) 참고 |
| `start.sh`가 macOS나 Docker Desktop에서는 안 된다고 함 | | 같은 이유. Docker 없이 실행 |
| `start.sh`가 "Not up after 2 minutes"를 찍음 | | `docker logs cc-board`를 봄 |
| 주간 한도가 `—`, context %에 `~`가 붙음 | | statusline 훅이 없거나 아직 답이 없음(설치 2단계) |
| 입력칸 대신 한 줄 안내가 나옴 | | 이유가 적혀 있음: 보내기 꺼짐, `local` 모드, tmux 밖 세션, Codex 데몬 없음, tmux 없는 agy |
| "상태판은 tmux를 거쳐 세션에 닿는데, 닿을 수 있는 tmux가 없습니다" | `notmux` | tmux 안에서 Claude Code를 띄움(`tmux new -s cc` 다음 `claude`) |
| "이 세션의 tmux pane이 없습니다" | `nopane` | pane이 닫혔거나 다른 tmux 서버로 옮겨짐. tmux 안에서 세션을 다시 띄움 |
| "이 기능은 tmux 안에서 실행 중인 Claude Code 세션이 하나 있어야 합니다" | `nohostrunner` | agy 조작에는 tmux 안의 Claude Code 세션이 필요 |
| "세션이 확인이나 선택을 기다리고 있습니다" | `waiting` | 터미널이나 'Claude에서 열기'로 답함 |
| "터미널에 치다 만 글이 있습니다" | `draft` | 그 터미널의 글을 지우거나 보냄 |
| "Claude Code가 처음 실행 확인 창(폴더 신뢰 등)을 띄웠습니다" | `newdialog` | 터미널에서 그 폴더를 한 번 열어 신뢰하거나, `CCB_NEW_CWD`를 신뢰한 폴더로 바꿈 |
| "Claude Code 세션이 제시간에 등록되지 않았습니다" | `nosession` | `CCB_NEW_CMD`(기본 `claude`)가 tmux 서버의 셸에서 실행되는지 확인. `docker logs cc-board`를 봄 |
| "Claude Code가 떴지만 입력칸이 나타나지 않아 닫았습니다" | `noinput` | tmux pane에서 `CCB_NEW_CMD`를 직접 실행해 무엇이 뜨는지 봄 |
| "Codex app-server 데몬이 떠 있지 않습니다" | `nodaemon` | 데몬을 띄움([Codex](#codex) 참고) |
| "다른 Codex 프로세스가 이 대화를 쓰고 있습니다" | `codexopen` | 그 프로세스에서 보냄 |
| "이 대화가 다른 곳(TUI나 웹)에 열려 있습니다" | `agyopen` | 그 대화를 연 agy TUI나 웹 페이지를 닫음 |
| "tmux 서버의 PATH에서 agy를 찾지 못했습니다" | `agynobin` | `.env`의 `CCB_AGY_BIN`에 agy 실행 파일 경로를 적음 |
| agy 한도 막대나 모델 목록이 계속 비어 있음 | | 같은 원인이 여기서는 오류 없이 나타남. `CCB_AGY_BIN`을 지정하고, tmux 안에서 Claude Code 세션이 도는지 확인 |
| "터미널에 입력하지 못했습니다" | `tmux` | tmux 명령이 실패함. `docker logs cc-board`를 봄 |
| 로그에 `send disabled: no /proc` | | Linux `/proc`이 없음(macOS). 그 환경에서는 보내기를 쓸 수 없음 |
| "키가 맞지 않습니다." | | `~/.config/cc-board/key`에서 키를 다시 복사 |
| "키를 여러 번 틀려 차단됨" | `blocked` | 15분 기다림 |
| 알림 버튼이 흐림 | | https 주소가 필요하고, Docker 없이 쓰면 `pip install cryptography`도 필요 |
| 그 밖 | | `docker logs cc-board` |

## Docker 없이 실행 / macOS

Docker Desktop(macOS, Windows, Linux)은 컨테이너를 가상 머신 안에서 돌리므로 호스트 프로세스를 볼 수 없어 세션이 모두 꺼진 것으로 보입니다. 이런 환경이나 Docker가 없는 기기에서는 Python 3.8 이상으로 서버를 직접 실행합니다. 선택 패키지는 `anthropic`(요약)과 `cryptography`(알림)이고, 가상 환경(venv)에 넣으면 시스템 Python과 섞이지 않습니다.

```sh
python3 -m venv ~/cc-board/.venv
~/cc-board/.venv/bin/pip install anthropic cryptography   # 둘 다 선택
CCB_AUTH=always ~/cc-board/.venv/bin/python -I ~/cc-board/server.py
```

`-I`는 사용자 site-packages와 현재 폴더를 무시하게 합니다. venv에 설치한 패키지는 그대로 읽습니다. PEP 668을 따르는 Linux 배포판과 Homebrew Python은 그냥 `pip install`을 거부하므로 venv를 씁니다.

- 직접 실행할 때 서버는 `.env`를 읽지 않습니다. 같은 `CCB_*` 이름을 환경변수로 넘깁니다. 처음 실행하면 서버가 `~/.config/cc-board/key`를 직접 만듭니다.
- `CCB_ANTHROPIC_KEY_FILE`로 다른 API 키 파일을 지정할 수 있습니다(기본 `~/.config/anthropic/api_key`).
- macOS(시험하지 않음): 보기만 된다고 봐야 합니다. 보내기, 새 대화, 세션 끄기, 사이드 질문, Codex와 agy 조작은 Linux `/proc`이 필요합니다. 메모리와 CPU 막대도 `/proc`을 읽으므로 macOS에서는 빠집니다. 디스크 막대는 `~/.claude`가 있는 디스크의 사용량입니다.
- 재부팅 뒤 자동 실행은 launchd나 systemd에 직접 등록합니다.

## 업데이트 / 삭제

업데이트:

```sh
cd ~/cc-board && git pull && ./start.sh
```

삭제:

1. `cd ~/cc-board && docker compose down && docker rmi cc-board:local`
2. `~/.claude/settings.json`의 `statusLine` 명령을 원래 명령으로 되돌립니다. 폴더를 지운 뒤에도 훅을 남겨 두면 터미널 statusline까지 사라집니다.
3. `rm -rf ~/.cache/cc-board ~/.config/cc-board`. `~/.config/anthropic`은 다른 도구와 같이 쓸 수 있으니 확인한 뒤 지웁니다.
4. 각 기기에서 홈 화면 앱과 알림 권한을 지웁니다.

## 데이터 출처

1. `~/.claude/sessions/*.json`: 세션 이름, 상태(busy, shell, idle, waiting), 기다리는 이유, 원격 세션 ID. 프로세스가 종료된 세션은 건너뜁니다.
2. `~/.cache/cc-board/<sessionId>.json`: statusline 훅이 저장한 JSON(context %, 비용, 한도, 모델, effort). 세션에 한동안 활동이 없으면 이 파일이 없을 수 있고, 이때 context %는 transcript로 어림합니다.
3. `~/.claude/projects/*/<sessionId>.jsonl`: transcript 끝부분(마지막 요청, 현재 도구, 마지막 응답, 권한 모드). 토큰은 `tokens.py`가 읽은 위치부터 이어 읽어 셉니다(`~/.cache/cc-board/tokens.state`).
   `~/.claude` 가운데 `projects`만 쓰기 가능으로 연결하며, 메모리를 지울 때만 씁니다(`memory.py`). transcript에는 쓰지 않습니다.
4. `<sessionId>/subagents/`: 실행 중인 서브에이전트와 workflow 에이전트 수. 30분(`CCB_AGENT_STALE_MIN`) 넘게 기록이 없는 에이전트는 뺍니다.
5. `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`과 `~/.codex/session_index.jsonl`(읽기 전용으로 연결): 최근 `CCB_OLD_HOURS` 안에 기록된 Codex 대화와 그 이름.
6. `~/.gemini/antigravity-cli/conversations/<id>.db`와 `cache/conversation_metadata.json`(제목). 둘 다 읽기 전용으로 연결합니다.

1번, 3번, 5번, 6번은 Claude Code, Codex, agy의 공개되지 않은 내부 파일입니다. 형식이 바뀌면 일부 값이 비어 보일 수 있지만, 상태판은 계속 작동합니다. 자세한 내용은 [docs/INTERNALS.md](docs/INTERNALS.md)에 있습니다.

## 파일

| 파일 | 하는 일 |
| --- | --- |
| `server.py` | HTTP 서버, 세션 정보 모으기, 접속 키 |
| `memory.py` | Claude Code 메모리 목록, 삭제, 되돌리기 |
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
| `docs/INTERNALS.md` | 내부 동작 설명 |
| `start.sh`, `docker-compose.yml`, `Dockerfile`, `.env.example` | 실행 |

## 라이선스

MIT. [LICENSE](LICENSE)를 보세요.

`pdfjs/`는 Mozilla의 pdf.js(Apache 2.0)이며 라이선스 파일이 함께 들어 있습니다.
