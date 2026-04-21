# Morning Desk

증권사 리서치 시황 교차 분석 도구. 텔레그램 채널에서 메시지를 자동 수집하고, AI로 분석하여 텔레그램 봇 다이제스트(폰) + HTML 대시보드(PC)로 전달.

## 빠른 시작

### 1. 환경 설정

```bash
# 의존성 설치
uv sync

# .env 파일 생성 (.env.example 참고)
copy .env.example .env
# 편집기로 열어 5개 환경변수 입력
```

**.env 필수 항목:**
- `TG_API_ID` / `TG_API_HASH` — https://my.telegram.org 에서 발급
- `TG_BOT_TOKEN` — BotFather에서 봇 생성 후 발급
- `TG_MY_CHAT_ID` — 봇에 메시지 전송 후 `/getUpdates` API로 확인
- `ANTHROPIC_API_KEY` — https://console.anthropic.com 에서 발급

**config.yaml 채널 이름 설정:**  
`channels[].name` 항목을 실제 텔레그램 채널 username(@ 없이)으로 교체.

### 2. 첫 실행 (Telethon 인증)

```bash
# 터미널에서 직접 실행 — SMS 인증 대화형 입력 필요
uv run python -m morning_desk collect
```

session 파일이 생성되면 이후 자동 로그인.

### 3. 전체 파이프라인 실행

```bash
uv run python -m morning_desk run
```

---

## 개별 커맨드

```bash
uv run python -m morning_desk collect   # 텔레그램 메시지 수집
uv run python -m morning_desk parse     # LLM 파싱 (pending 메시지)
uv run python -m morning_desk digest    # 텔레그램 봇 다이제스트 발송
uv run python -m morning_desk render    # HTML 대시보드 생성
uv run python -m morning_desk run       # 전체 파이프라인
```

---

## Windows Task Scheduler 등록 (매일 08:00 자동 실행)

**주의: 절대 경로 사용 필수** — Task Scheduler는 사용자 PATH를 상속하지 않아 조용히 실패할 수 있음.

PowerShell (관리자)에서 실행:

```powershell
schtasks /create /tn "MorningDesk" `
  /tr "C:\Exception\0.STUDY\03.newsletter\.venv\Scripts\python.exe -m morning_desk run" `
  /sc daily /st 08:00 `
  /sd TODAY `
  /f
```

**추가 설정 (Task Scheduler GUI):**
1. "작업 스케줄러" 열기 → MorningDesk 작업 우클릭 → 속성
2. "조건" 탭 → "이 작업을 실행하기 위해 컴퓨터의 절전 모드를 해제합니다" 체크
3. "일반" 탭 → "사용자가 로그온한 경우에만 실행" 선택

**전원 설정:**
- 설정 → 시스템 → 전원 → 절전 → "절전 모드 전환 안 함" 으로 설정

---

## 파일 구조

```
morning-desk/
├── src/morning_desk/
│   ├── __main__.py      # CLI 진입점
│   ├── config.py        # 설정 로딩
│   ├── collector.py     # Telethon 수집
│   ├── parser.py        # Claude Haiku 파싱
│   ├── analyzer.py      # 4개 위젯 데이터 집계
│   ├── db.py            # SQLite 스키마 + 쿼리
│   ├── renderer.py      # HTML 렌더링
│   └── notifier.py      # 텔레그램 봇 발송
├── templates/
│   └── dashboard.html.j2
├── tests/
├── config.yaml          # 채널 설정
├── .env                 # 비밀 환경변수 (커밋 금지)
└── morning_desk.log     # 실행 로그 (자동 생성)
```

---

## 보안 주의사항

- `*.session` 파일 — 텔레그램 계정 탈취 위험. 절대 커밋 금지.
- `.env` — 봇 토큰/API 키. 절대 커밋 금지.
- `morning_desk.db` — 수집 데이터. 로컬 전용.

수집 데이터는 본인 로컬 소비만 허용. 재배포 금지 (증권사 저작권).

---

## 테스트

```bash
uv run pytest tests/ -v
```
