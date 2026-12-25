#!/usr/bin/env python3
"""Serve the board with made-up sessions, for screenshots and trying the UI without Claude Code.

    python3 docs/demo.py [--lang en|ko] [--port 8799]

Nothing is read from ~/.claude; every session below is fake.
"""
import argparse, json, os, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript", ".png": "image/png",
         ".mp4": "video/mp4", ".webmanifest": "application/manifest+json"}
MIN = 60 * 1000

# (name, state, minutes since state change, model, effort, ctx %, cost $, tokens, MB, mode, extra)
TEXT = {
    "en": [
        ("billing-api", "ask", 2, "Opus 5.5", "high", 41, 12.80, 38e6, 412, "acceptEdits",
         {"waitingFor": "permission prompt", "aiSummary": "Q: run the DB migration on staging now?",
          "lastPrompt": "Add proration to the invoice endpoint and migrate old invoices"}),
        ("docs-site", "ask", 7, "Sonnet 5.5", "medium", 18, 2.10, 6e6, 288, "default",
         {"waitingFor": "input needed", "aiSummary": "Q: keep the old /v1 pages or redirect them?",
          "lastPrompt": "Restructure the API reference by resource"}),
        ("flaky-tests", "done", 4, "Opus 5.5", "medium", 33, 8.45, 21e6, 356, "auto",
         {"aiSummary": "Login race fixed, all 412 tests pass",
          "lastPrompt": "Find out why test_login fails one run in ten"}),
        ("release-notes", "done", 22, "Haiku 5.5", "low", 9, 0.31, 1.2e6, 201, "default",
         {"aiSummary": "Draft for v2.4 ready, 3 items need owner check",
          "lastPrompt": "Write release notes from the merged PRs since v2.3"}),
        ("mobile-app", "busy", 11, "Opus 5.5", "high", 57, 21.30, 64e6, 498, "acceptEdits",
         {"currentTool": "Bash: Run iOS UI tests on simulator", "agents": 2,
          "lastPrompt": "Make the onboarding screens work offline"}),
        ("data-pipeline", "busy", 3, "Sonnet 5.5", "medium", 24, 4.75, 15e6, 330, "plan",
         {"currentTool": "Read: etl/jobs/daily_rollup.py",
          "lastPrompt": "Plan how to backfill March without double counting"}),
        ("infra", "shell", 26, "Opus 5.5", "medium", 46, 9.90, 30e6, 377, "default",
         {"lastText": "Terraform apply is running in the background. I will report when it finishes.",
          "lastPrompt": "Move the worker pool to the new subnet"}),
    ],
    "ko": [
        ("결제 API", "ask", 2, "Opus 5.5", "high", 41, 12.80, 38e6, 412, "acceptEdits",
         {"waitingFor": "permission prompt", "aiSummary": "질문: 스테이징 DB 마이그레이션 지금 실행할지",
          "lastPrompt": "청구서 API에 일할 계산 넣고 예전 청구서도 옮겨 줘"}),
        ("문서 사이트", "ask", 7, "Sonnet 5.5", "medium", 18, 2.10, 6e6, 288, "default",
         {"waitingFor": "input needed", "aiSummary": "질문: 옛 /v1 문서를 둘지, 새 주소로 넘길지",
          "lastPrompt": "API 문서를 리소스별로 다시 묶어 줘"}),
        ("불안정한 테스트", "done", 4, "Opus 5.5", "medium", 33, 8.45, 21e6, 356, "auto",
         {"aiSummary": "로그인 경쟁 조건 고침, 테스트 412개 통과",
          "lastPrompt": "test_login이 열 번에 한 번 실패하는 원인 찾아 줘"}),
        ("릴리스 노트", "done", 22, "Haiku 5.5", "low", 9, 0.31, 1.2e6, 201, "default",
         {"aiSummary": "v2.4 초안 완료, 3건은 담당자 확인 필요",
          "lastPrompt": "v2.3 이후 머지된 PR로 릴리스 노트 써 줘"}),
        ("모바일 앱", "busy", 11, "Opus 5.5", "high", 57, 21.30, 64e6, 498, "acceptEdits",
         {"currentTool": "Bash: Run iOS UI tests on simulator", "agents": 2,
          "lastPrompt": "온보딩 화면이 오프라인에서도 되게 해 줘"}),
        ("데이터 파이프라인", "busy", 3, "Sonnet 5.5", "medium", 24, 4.75, 15e6, 330, "plan",
         {"currentTool": "Read: etl/jobs/daily_rollup.py",
          "lastPrompt": "3월 데이터를 중복 없이 다시 채울 계획 세워 줘"}),
        ("인프라", "shell", 26, "Opus 5.5", "medium", 46, 9.90, 30e6, 377, "default",
         {"lastText": "Terraform apply를 백그라운드에서 실행 중입니다. 끝나면 알려 드리겠습니다.",
          "lastPrompt": "워커 풀을 새 서브넷으로 옮겨 줘"}),
    ],
}
IDLE = {"en": ["blog-post", "landing-page", "search-index", "auth-service", "ci-cache", "design-tokens", "old-prototype", "q3-report"],
        "ko": ["블로그 글", "랜딩 페이지", "검색 색인", "인증 서비스", "CI 캐시", "디자인 토큰", "옛 시제품", "3분기 보고서"]}
IDLE_MIN = [45, 130, 260, 480, 700, 1100, 2900, 5800]
# Codex threads and agy conversations: (agent, name, status, minutes, model, effort, ctx %, last prompt, last reply)
OTHER = {
    "en": [("codex", "payments-webhooks", "busy", 6, "gpt-6.2-sol", "high", 34, "Retry failed Stripe webhooks with backoff", None),
           ("codex", "cli-flags", "idle", 18, "gpt-6.2-sol", "medium", 12, "Add --json output to every list command", "Done: 9 commands print JSON, tests updated."),
           ("codex", "perf-profile", "idle", 140, "gpt-6.2-sol", "high", 51, "Profile the search endpoint under load", "p95 went from 840 ms to 210 ms; details in PERF.md."),
           ("agy", "ui-polish", "busy", 2, "Gemini 3.5 Pro", "high", 22, "Tighten spacing on the settings screens", None),
           ("agy", "translations", "idle", 75, "Gemini 3.5 Flash", "medium", 8, "Fill in missing German strings", "Added 64 strings; 3 need a native check.")],
    "ko": [("codex", "결제 웹훅", "busy", 6, "gpt-6.2-sol", "high", 34, "실패한 Stripe 웹훅을 간격을 늘려 가며 다시 보내게 해 줘", None),
           ("codex", "CLI 옵션", "idle", 18, "gpt-6.2-sol", "medium", 12, "목록 명령마다 --json 출력 넣어 줘", "명령 9개가 JSON을 출력하고 테스트도 고쳤습니다."),
           ("codex", "성능 측정", "idle", 140, "gpt-6.2-sol", "high", 51, "검색 API를 부하 상태에서 측정해 줘", "p95가 840ms에서 210ms로 줄었습니다. 자세한 내용은 PERF.md에 있습니다."),
           ("agy", "화면 다듬기", "busy", 2, "Gemini 3.5 Pro", "high", 22, "설정 화면 간격 좁혀 줘", None),
           ("agy", "번역", "idle", 75, "Gemini 3.5 Flash", "medium", 8, "빠진 독일어 문구 채워 줘", "문구 64개를 넣었고 3개는 원어민 확인이 필요합니다.")],
}


def snapshot(lang):
    now = int(time.time() * 1000)
    out = []
    for i, (name, state, ago, model, effort, ctx, cost, tok, mb, mode, extra) in enumerate(TEXT[lang]):
        s = {"id": "demo-%d" % i, "name": name, "fresh": False, "since": now - ago * MIN, "modelName": model, "effort": effort,
             "ctxPct": ctx, "costUsd": cost, "rssMB": mb, "permMode": mode, "lastTurnSec": 40 + i * 37,
             "tokens": [int(tok * .002), int(tok * .05), int(tok * .94), int(tok * .008)],
             "status": {"ask": "waiting", "done": "idle", "busy": "busy", "shell": "shell"}[state]}
        if state == "busy":
            s["turnStartedAt"] = now - ago * MIN
        s.update(extra)
        out.append(s)
    for i, name in enumerate(IDLE[lang]):
        out.append({"id": "idle-%d" % i, "name": name, "status": "idle", "since": now - IDLE_MIN[i] * MIN,
                    "rssMB": 180 + i * 9, "modelName": "Sonnet 5.5"})
    for i, (agent, name, st, ago, model, effort, ctx, prompt, reply) in enumerate(OTHER[lang]):
        out.append({"id": "%s-%d" % (agent, i), "agent": agent, "name": name, "status": st, "since": now - ago * MIN,
                    "modelName": model, "model": model, "effort": effort, "ctxPct": ctx, "lastPrompt": prompt, "lastText": reply,
                    "turnStartedAt": now - ago * MIN if st == "busy" else None, "lastTurnSec": 90 + i * 41,
                    "tokens": [40000 + i * 9000, 0, 900000 + i * 150000, 6000 + i * 900], "lastWriteAt": now - ago * MIN})
    hour = 3600
    t = time.time()
    return {"now": now, "sessions": out, "uiVer": 1, "sec": {}, "api": None,
            "limits": {"five_hour": {"used_percentage": 46, "resets_at": t + 2.2 * hour},
                       "seven_day": {"used_percentage": 61, "resets_at": t + 2.5 * 24 * hour}},
            "mem": {"pct": 58, "usedGB": 9.3, "totalGB": 16, "swapPct": 4},
            "cpu": {"pct": 23, "load": 1.8, "cores": 8}, "disk": {"pct": 41, "freeGB": 1180},
            "otherLimits": {"codex": {"five_hour": {"used_percentage": 38, "resets_at": t + 3.1 * hour},
                                      "seven_day": {"used_percentage": 27, "resets_at": t + 4.2 * 24 * hour}},
                            "agy": {"five_hour": {"used_percentage": 12, "resets_at": t + 1.4 * hour},
                                    "seven_day": {"used_percentage": 44, "resets_at": t + 3 * 24 * hour}}},
            "newChat": ["claude", "codex", "agy"], "codexDaemon": True, "agyRunner": True,
            "tokensToday": [210000, 9800000, 402000000, 2600000]}


def _memory(*notes):
    return {"dirs": [{"id": "demo", "path": "~/projects/shop", "lines": len(notes) + 2, "bytes": 0, "items": [
        {"f": f + ".md", "name": f, "desc": hook, "type": kind, "at": 1766700000000 - i * 90000000, "text": text, "listed": "- [%s](%s.md) — %s" % (title, f, hook)}
        for i, (f, kind, title, hook, text) in enumerate(notes)]}], "trash": [], "days": 30, "canEdit": False}


MEMORY = {
    "en": _memory(("test-command", "project", "Running the tests", "make test-fast, the full suite takes 20 minutes", "Use `make test-fast` while working. See [[short-answers]]."),
                  ("short-answers", "feedback", "Short answers", "result first, details after", "Start with the result.")),
    "ko": _memory(("test-command", "project", "테스트 실행", "make test-fast, 전체는 20분 걸림", "작업 중에는 `make test-fast`를 씁니다. [[short-answers]] 참고."),
                  ("short-answers", "feedback", "짧은 답", "결과 먼저, 설명은 뒤에", "결과부터 씁니다.")),
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lang", default="en", choices=["en", "ko"])
    ap.add_argument("--port", type=int, default=8799)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *x):
            pass

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path == "/api/sessions":
                body, ctype = json.dumps(snapshot(a.lang), ensure_ascii=False).encode(), "application/json"
            elif path == "/api/memory":
                body, ctype = json.dumps(MEMORY[a.lang], ensure_ascii=False).encode(), "application/json"
            else:
                name = "index.html" if path == "/" else path.lstrip("/")
                f = os.path.join(ROOT, name)
                if "/" in name or not os.path.isfile(f):
                    self.send_response(404); self.end_headers(); return
                body = open(f, "rb").read()
                if name == "index.html":
                    body = body.replace(b"__CCB_LANG__", a.lang.encode())
                ctype = TYPES.get(os.path.splitext(name)[1], "application/octet-stream")
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    print("demo on http://%s:%d (lang=%s)" % (a.host, a.port, a.lang), flush=True)
    ThreadingHTTPServer((a.host, a.port), H).serve_forever()


if __name__ == "__main__":
    main()
