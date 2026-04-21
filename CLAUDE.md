# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**Morning Desk** — 증권사 리서치 시황 교차 분석 도구. 텔레그램 채널에서 증권사 애널리스트 메시지를 수집하고, AI로 교차 분석하여 2단계로 전달하는 개인용 툴.

- **1차 전달 (폰)**: 텔레그램 봇 다이제스트 — 30초 안에 "오늘 대시보드 볼 가치가 있나?" 판단
- **2차 전달 (PC)**: HTML 대시보드 — 위젯별 심화 분석

핵심 가치: 개별 메시지 요약이 아닌 **복수 메시지 교차 패턴 추출** (공통 키워드, 뷰 분기, 주간 테마 이동).

## Tech Stack

- **Language**: Python 3.11+
- **Package Manager**: uv
- **Telegram 수집**: Telethon v1 (MTProto API) — 본인 계정으로 채널 메시지 읽기. cryptg 설치하지 않음
- **Telegram 발송**: requests (Bot API 직접 호출) — 다이제스트 발송
- **Storage**: SQLite — 7일 롤링 윈도우
- **LLM**: Claude Haiku 4.5 Structured Output (파싱), 필요 시 Sonnet 승격
- **Template**: Jinja2 + Tailwind CSS (CDN)
- **Chart**: Chart.js (CDN)
- **Scheduling**: Windows Task Scheduler (매일 08:00)

## Build & Run

```bash
# 환경 설정
uv sync

# 전체 파이프라인 (수집 → 파싱 → 분석 → 다이제스트 발송 → HTML 렌더)
uv run python -m morning_desk run

# 개별 단계
uv run python -m morning_desk collect    # 텔레그램 메시지 수집
uv run python -m morning_desk parse      # LLM 파싱
uv run python -m morning_desk render     # HTML 대시보드 생성
uv run python -m morning_desk digest     # 텔레그램 봇 다이제스트 발송
```

## Architecture

평탄한 모듈 구조. 개별 모듈이 300줄 넘기면 그때 서브패키지로 분리.

```
src/morning_desk/
  __main__.py       # CLI 진입점
  config.py         # config.yaml + .env 로딩
  collector.py      # Telethon 수집
  parser.py         # Claude Structured Output
  analyzer.py       # 4개 위젯 데이터 집계
  db.py             # SQLite 스키마 + 쿼리
  renderer.py       # Jinja2 → dashboard.html
  notifier.py       # Bot API 다이제스트 발송
templates/
  dashboard.html.j2
```

### Data Flow

```
텔레그램 채널 7개
    │ (Telethon, MTProto)
    ▼
원시 메시지 → LLM 파싱 → SQLite 구조화 레코드
    │
    ├─→ 위젯 집계 → Jinja2 렌더 → dashboard.html → PC 브라우저 자동 오픈
    └─→ 다이제스트 포맷 → Bot API → 폰 텔레그램 알림
```

### 4개 핵심 위젯

1. **오늘의 한 줄 뷰** — 채널별 메시지 카드 (뷰 분류 색상 태그 + 원문 링크)
2. **뷰 Divergence** — bullish/bearish/neutral 분포 + 증권사별 입장
3. **7일 키워드 트렌드** — 주요 키워드 Top N 시계열
4. **컨센서스 속도** — 종목별 상향/하향 전환 7일 누적

## Key Design Decisions

- **2단계 전달**: 폰은 "읽을 가치 판단"용, PC는 "깊게 파보기"용
- **봇 발송은 requests 직접 호출**: python-telegram-bot은 과잉, sendMessage 1회면 충분
- **MarkdownV2 이스케이프 필수**: 동적 값(종목명/숫자/애널리스트명)에만 `escape_md2()` 적용. 구조 마크업은 이스케이프하면 안 됨
- **SQLite**: 7일치 수천 레코드에 충분, 단일 파일 백업
- **LLM 파싱 우선**: 메시지 형식이 다양하므로 정규식보다 Claude Structured Output이 유지보수에 유리
- **중복 판정**: 증권사명 + 애널리스트명 + 키워드 해시로 forward 중복 제거

## Security Notes

- `session` 파일(텔레그램 세션)은 절대 커밋 금지 — `.gitignore` 필수
- `bot_token` 유출 시 임의 메시지 발송 가능 — `.env` 격리
- 수집 데이터는 로컬 소비만 허용, 재배포 금지 (증권사 저작권)
- 환경변수: `TG_API_ID`, `TG_API_HASH`, `TG_BOT_TOKEN`, `TG_MY_CHAT_ID`, `ANTHROPIC_API_KEY`

## Scope Boundaries

**하지 않는 것**: 실시간 업데이트, 자동 매매, 종목 추천, 다중 사용자, 클라우드 배포, 모바일 레이아웃
