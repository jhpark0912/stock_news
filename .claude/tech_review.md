# Morning Desk — 기술검토 보고서

**작성일**: 2026-04-21  
**대상**: design.md v0.2  
**버전**: v1.1 (검증 피드백 반영)  
**결론**: MVP 구현 가능. Telethon 버전 선택, 봇 MarkdownV2 이스케이프, 스케줄링 방식에 유의 필요.

---

## 1. 검토 요약

| 항목 | 설계안 | 판정 | 비고 |
|---|---|---|---|
| Telethon (텔레그램 수집) | v1 stable | ⚠️ 조건부 채택 | GitHub 아카이브됨, 유지보수 모드 |
| Telegram Bot API (다이제스트 발송) | requests 직접 호출 | ✅ 적합 | 단순 sendMessage 용도에 최적 |
| SQLite | 7일 롤링 | ✅ 적합 | 과분할 정도로 충분 |
| Claude Haiku 4.5 | 구조화 추출 | ✅ 적합 | Structured Output GA, 비용 저렴 |
| Jinja2 + Tailwind CDN | 정적 HTML | ✅ 적합 | 빌드 없이 단일 파일 |
| Chart.js CDN | 차트 | ✅ 적합 | 경량 |
| 스케줄링 | cron / 작업 스케줄러 | ⚠️ 환경별 조정 | Windows → Task Scheduler |
| uv (패키지 관리) | 설계안 언급 | ✅ 추천 | 2026 Python 표준 도구 체인 |

---

## 2. 항목별 상세 검토

### 2.1 Telethon (텔레그램 채널 수집) — ⚠️ 조건부 채택

**현황**
- Telethon v1 (1.43.1)이 PyPI 최신 stable
- GitHub 저장소 **2026-02-21 아카이브됨** (read-only)
- 개발 거점 [Codeberg](https://codeberg.org/Lonami/Telethon)로 이전
- v2는 **alpha (2.0.0a0)**, 안정 릴리스 시점 불명
- v1 → v2 호환성 없음 (완전 재작성)

**판정: v1 stable 사용**

- 채널 메시지 읽기(`client.get_messages`)는 v1에서 완벽 지원
- **일상 운영**(하루 1회, 7개 채널)에서는 Rate Limit 문제 없음
- Pure Python이므로 Windows 정상 동작
- **cryptg는 설치하지 않는다** — 하루 1회 폴링 규모에서 암호화 성능 차이 무의미하고, C 확장이라 Windows에서 Visual C++ Build Tools 없으면 설치 실패함

**리스크**
- v1 Layer 업데이트 중단 시 장기적으로 동작 불가 (확률 낮음, 1년 내)
- 대안: [Pyrogram](https://pyrogram.org/) (활발한 MTProto 클라이언트)

**⚠️ 초기 백필 시 FloodWait 주의**

첫 실행 시 7일치 × 7채널 히스토리를 한 번에 긁어오면 텔레그램이 `FloodWaitError`를 발생시킬 수 있다. 일상 운영(24시간분 폴링)과 초기 백필은 별개 시나리오.

대응:
- 채널별 순차 수집 + `asyncio.sleep(2)` 딜레이
- `FloodWaitError` 발생 시 `e.seconds`만큼 대기 후 재시도

```python
from telethon.errors import FloodWaitError
import asyncio

async def collect_with_backoff(client, channel, limit):
    try:
        messages = await client.get_messages(channel, limit=limit)
        return messages
    except FloodWaitError as e:
        print(f"FloodWait: {e.seconds}초 대기")
        await asyncio.sleep(e.seconds)
        return await client.get_messages(channel, limit=limit)
```

**인증 주의사항**
- 최초 1회 SMS/Telegram 앱 인증 필요 (대화형 입력)
- `session` 파일 생성 후 자동 로그인. `.gitignore` 필수
- **세션 파일은 단일 기기에서만 사용** — 여러 기기에서 번갈아 쓰면 세션 충돌로 재인증 루프 발생. PC 상주 방식이므로 실무에서는 문제없으나 환경 이전 시 주의

---

### 2.2 Telegram Bot API (다이제스트 발송) — ✅ 적합

**설계안**: `requests` 직접 호출 또는 `python-telegram-bot`

**판정: `requests` 직접 호출 추천**

| 근거 | 설명 |
|---|---|
| 용도가 단순 | `sendMessage` 1회 호출이 전부 |
| 의존성 최소화 | `python-telegram-bot`은 풀 프레임워크, 이 프로젝트에 과잉 |
| 구현 간결 | 10줄 미만으로 완성 가능 |

```python
import requests

def send_digest(bot_token: str, chat_id: str, text: str) -> dict:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    resp = requests.post(url, json={
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "MarkdownV2",
    })
    resp.raise_for_status()
    return resp.json()
```

**⚠️ MarkdownV2 이스케이프 — 핵심 주의사항**

MarkdownV2에서 반드시 `\`로 이스케이프해야 하는 특수문자:

```
_ * [ ] ( ) ~ ` > # + - = | { } . !
```

**이 프로젝트에서 특히 위험한 패턴**:
- 종목명에 `.` 포함 (예: `POSCO홀딩스`)
- 숫자 뒤 `.` (예: `4.5%`, `3.2조`)
- 괄호 사용 (예: `(7일)`, `(↑)`)
- 이모지 뒤 특수문자 조합

**필수 유틸 함수** — Phase 3 초기에 먼저 구현할 것:

```python
import re

def escape_md2(text: str) -> str:
    """MarkdownV2 특수문자 이스케이프.
    
    주의: 구조 마크업(*bold*, _italic_ 등)에는 적용하면 안 된다.
    동적으로 삽입되는 값(종목명, 숫자, 애널리스트명)에만 적용할 것.
    """
    return re.sub(r'([_*\[\]()~`>#+=|{}.!\\-])', r'\\\1', text)
```

**적용 원칙: 구조 마크업은 직접 작성, 동적 값만 이스케이프**

```python
# 나쁜 예 — 전체를 이스케이프하면 마크업이 깨진다
send_digest(token, chat_id, escape_md2(f"*{stock}*: {price}"))

# 좋은 예 — 동적 부분만 이스케이프
send_digest(token, chat_id, f"*{escape_md2(stock)}*: {escape_md2(str(price))}")
```

**다이제스트 메시지 길이 검증**
- 텔레그램 메시지 한도: 4096자
- 설계안 예시 기준 800~1200자 → 충분히 여유
- 채널 7개 × 한 줄 뷰 = 최대 ~2000자 추정 → 안전

---

### 2.3 Claude Haiku 4.5 (LLM 파싱) — ✅ 적합

**현황**
- Claude Haiku 4.5 Structured Output **GA** (General Availability)
- `output_config.format`으로 JSON 스키마 강제 (constrained decoding)
- Beta 헤더 불필요. Pydantic 모델 + SDK `.parse()` 지원

**비용 추정**

| 항목 | 수치 |
|---|---|
| 일 메시지 수 | ~20개 |
| 월 호출 수 | ~1,200회 (20개 × 2회 × 30일) |
| 월 입력 토큰 | ~60만 (1,200 × 500) |
| 월 출력 토큰 | ~24만 (1,200 × 200) |
| 입력 비용 | ~$0.6 ($1/1M 토큰) |
| 출력 비용 | ~$1.2 ($5/1M 토큰) |
| **월 합계** | **$1~2** |

**구현 방식 추천**

```python
from anthropic import Anthropic
from pydantic import BaseModel

class MessageAnalysis(BaseModel):
    broker: str           # 증권사명
    analyst: str          # 애널리스트명
    sector: str           # 시황/전략/퀀트/개별종목
    tickers: list[str]    # 언급 종목
    keywords: list[str]   # 주요 키워드
    view: str             # bullish / bearish / neutral
    summary: str          # 한 줄 요약 (50자 이내)

client = Anthropic()
response = client.messages.create(
    model="claude-haiku-4-5-20251001",
    max_tokens=1024,
    messages=[{"role": "user", "content": f"다음 증권사 리서치 메시지를 분석해주세요:\n\n{message_text}"}],
    output_config={
        "format": {
            "type": "json_schema",
            "schema": MessageAnalysis.model_json_schema()
        }
    }
)
```

> **v1.1 수정**: `output_config.format` 내부 키가 ~~`json_schema`~~ → `schema`로 정정. 공식 문서 확인 완료.

**리스크 & 대응**
- 파싱 정확도 부족 → few-shot 예시 프롬프트, Sonnet 승격
- 파싱 실패 → 원문 저장 + "파싱 실패" 태그. 다이제스트에는 실패 건수만 표기

---

### 2.4 SQLite — ✅ 적합

설계안 그대로 채택.

**스키마 초안**

```sql
CREATE TABLE messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_msg_id INTEGER NOT NULL,
    channel_name TEXT NOT NULL,
    broker TEXT,
    analyst TEXT,
    sector TEXT,
    tickers TEXT,             -- JSON array
    keywords TEXT,            -- JSON array
    view TEXT,                -- bullish / bearish / neutral / unknown
    summary TEXT,
    original_text TEXT,
    original_url TEXT,
    has_image BOOLEAN DEFAULT FALSE,
    parse_status TEXT DEFAULT 'success',  -- success / failed
    content_hash TEXT,        -- 중복 판정용 (증권사+애널리스트+키워드 해시)
    message_date DATETIME,
    collected_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(telegram_msg_id, channel_name)
);

CREATE INDEX idx_message_date ON messages(message_date);
CREATE INDEX idx_channel ON messages(channel_name);
CREATE INDEX idx_content_hash ON messages(content_hash);
```

> **v1.1 수정**: `dedup_hashes` 별도 테이블을 폐기하고 `messages.content_hash` 컬럼으로 통합. 7일 × ~140레코드 규모에서 별도 테이블 + 조인은 과잉.

---

### 2.5 Jinja2 + Tailwind + Chart.js — ✅ 적합

설계안 그대로 채택. CDN 사용 (데스크톱 상시 온라인 환경).

**브라우저 자동 오픈** (v0.2 신규 요구사항)

```python
import subprocess, sys, os

def open_dashboard(path: str):
    if sys.platform == "win32":
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.run(["open", path])
    else:
        subprocess.run(["xdg-open", path])
```

---

### 2.6 스케줄링 — ⚠️ 환경별 조정

**v0.2 확정사항**: PC 밤새 가동, 매일 08:00 실행.

**Windows 환경 (현재 개발 환경)**

Task Scheduler 등록 시 **절대 경로 사용 필수**. 스케줄러는 사용자 PATH를 상속하지 않을 수 있어 `uv: command not found`로 조용히 실패하는 경우가 있다.

```powershell
# 권장 — venv Python 절대경로 직접 지정
schtasks /create /tn "MorningDesk" ^
  /tr "C:\path\to\morning-desk\.venv\Scripts\python.exe -m morning_desk run" ^
  /sc daily /st 08:00

# 대안 — uv 절대경로 + --directory
schtasks /create /tn "MorningDesk" ^
  /tr "C:\Users\<user>\.local\bin\uv.exe run --directory C:\path\to\morning-desk python -m morning_desk run" ^
  /sc daily /st 08:00
```

- 전원 옵션에서 "절전 안 함" 설정 필요
- 또는 Task Scheduler의 "컴퓨터의 절전 모드를 해제하여 이 작업 실행" 옵션 활용

**macOS/Linux (향후 이전 시)**
- cron + `caffeinate` (macOS) 또는 `systemd-inhibit` (Linux)

---

### 2.7 프로젝트 구조 & 패키지 관리 — ✅ uv 추천

```bash
uv init morning-desk
cd morning-desk
uv add telethon anthropic jinja2 pyyaml requests
uv add --dev ruff pytest
```

**디렉토리 구조**

MVP 500~800줄 규모에서는 평탄한 모듈 구조로 시작. 개별 모듈이 300줄을 넘기면 그때 서브패키지로 분리.

```
morning-desk/
├── pyproject.toml
├── uv.lock
├── config.yaml
├── .env.example
├── .gitignore
├── src/
│   └── morning_desk/
│       ├── __init__.py
│       ├── __main__.py       # CLI 진입점
│       ├── config.py         # config.yaml + .env 로딩
│       ├── collector.py      # Telethon 수집
│       ├── parser.py         # Claude Structured Output
│       ├── analyzer.py       # 4개 위젯 데이터 집계
│       ├── db.py             # SQLite 스키마 + 쿼리
│       ├── renderer.py       # Jinja2 → dashboard.html
│       └── notifier.py       # Bot API 다이제스트 발송
├── templates/
│   └── dashboard.html.j2
└── tests/
```

> **v1.1 수정**: 6개 서브패키지(`collector/`, `parser/`, ...) → 평탄한 모듈 8개로 단순화. `__init__.py` 7개 제거.

---

## 3. 기술 리스크 종합

| 리스크 | 영향 | 확률 | 대응 |
|---|---|---|---|
| **MarkdownV2 이스케이프 실패** | 다이제스트 발송 에러 | **높음** | `escape_md2` 유틸 Phase 3 최우선. 동적 값만 이스케이프 |
| **초기 백필 FloodWait** | 첫 실행 시 수집 차단 | **중간** | 채널별 순차 수집 + `asyncio.sleep(2)` 딜레이 |
| **Task Scheduler PATH 누락** | 스케줄 실행 조용히 실패 | **중간** | venv Python 절대경로로 등록 |
| 다이제스트 4096자 초과 | 발송 실패 | 낮음 | 한 줄 뷰 Top 7 제한 |
| 봇 토큰 유출 | 임의 메시지 발송 가능 | 낮음 | `.env` 격리 + `.gitignore` |
| PC 절전 진입으로 실행 누락 | 당일 다이제스트 미발송 | 중간 | 전원 옵션 "절전 안 함" + 절전 해제 옵션 |
| Telethon v1 장기 지원 중단 | 수집 불가 | 낮음 (1년 내) | Pyrogram 대안 |
| LLM 파싱 정확도 부족 | 분석 품질 저하 | 중간 | few-shot 프롬프트, Sonnet 승격 |
| 메시지 형식 변경 | 파싱 실패 증가 | 높음 | 파싱 실패 모니터링 + 프롬프트 조정 |

---

## 4. 구현 우선순위 (Phase별 조정안)

### Phase 0 — 환경 세팅 (0.5일)
1. `uv init` + 의존성 추가
2. `.env.example` + `config.yaml` 템플릿
3. `.gitignore` (session, .env, *.db, dashboard.html)
4. Ruff 린터 설정
5. **BotFather 봇 생성 + `chat_id` 확인**

### Phase 1 — 수집 (1~2일)
1. Telethon 인증 스크립트
2. 채널 메시지 수집 → SQLite 저장
3. 증분 수집 + 7일 초과 정리
4. **초기 백필: 채널별 순차 + FloodWait 대응**

### Phase 2 — 파싱 (2~3일)
1. Claude Haiku Structured Output 구현
2. 샘플 20개 정확도 검증 (목표 90%)
3. content_hash 기반 중복 판정 + 파싱 실패 핸들링

### Phase 3 — 출력 (2일)
1. **`escape_md2` 유틸 함수 먼저 구현**
2. **텔레그램 봇 다이제스트 포맷 + 발송**
3. Jinja2 + Tailwind HTML 대시보드
4. Chart.js 시각화 (위젯 C, D)
5. 브라우저 자동 오픈

### Phase 4 — 운영 (1주)
1. Windows Task Scheduler 등록 (**venv Python 절대경로**) + 절전 방지 설정
2. 1주 연속 무오류 동작 검증
3. **폰 다이제스트 ↔ PC 대시보드 동일 데이터 교차 확인**

---

## 5. 결론 및 권고

1. **즉시 착수 가능** — 심각한 blocker 없음
2. **Telethon v1** 사용, cryptg는 설치하지 않음. v2 stable 릴리스 시 마이그레이션 검토
3. **봇 발송은 `requests` 직접 호출**로 충분 (`python-telegram-bot` 불필요)
4. **MarkdownV2 이스케이프가 가장 높은 실무 리스크** — `escape_md2`를 Phase 3 최우선으로 구현하고, 동적 값에만 적용 (구조 마크업은 이스케이프하면 안 됨)
5. **uv + Ruff**로 프로젝트 관리
6. Phase 0부터 순차 진행. Phase 1 완료 시점에서 실제 메시지로 Phase 2 파싱 정확도 조기 검증
7. **Task Scheduler 등록 시 절대경로 사용** — PATH 미상속 문제 방지

---

## 6. v1.1 변경 이력

| 항목 | v1.0 | v1.1 | 사유 |
|---|---|---|---|
| Claude API 키 이름 | `"json_schema"` | `"schema"` | 공식 문서와 불일치 — 400 에러 유발 |
| 중복 판정 구조 | `dedup_hashes` 별도 테이블 | `messages.content_hash` 컬럼 | 140레코드 규모에 별도 테이블은 과잉 |
| 패키지 구조 | 서브패키지 6개 | 평탄한 모듈 8개 | MVP 500~800줄에 `__init__.py` 7개는 과잉 |
| 비용 추정 | 월 $0.5 미만 | 월 $1~2 | 출력 토큰 단가($5/1M) 누락 |
| FloodWait 경고 | 없음 | 추가 | 초기 백필 시 Rate Limit 별개 시나리오 |
| Task Scheduler PATH | `uv run` 명령 | 절대경로 권장 | PATH 미상속으로 조용히 실패 가능 |
| cryptg | "설치 시 성능 향상 (선택)" | "설치하지 않는다" | Windows C 확장 빌드 실패 리스크, 성능 차이 무의미 |
| 세션 파일 제약 | 없음 | 단일 기기 명시 | 복수 기기 사용 시 세션 충돌 |
| escape_md2 적용 범위 | docstring만 | 좋은 예/나쁜 예 추가 | 구조 마크업 이스케이프 시 깨짐 위험 |

---

## Sources

- [Telethon PyPI](https://pypi.org/project/Telethon/)
- [Telethon Codeberg](https://codeberg.org/Lonami/Telethon)
- [Telethon v2 Migration Guide](https://docs.telethon.dev/en/v2/developing/migration-guide.html)
- [Claude Structured Outputs 공식 문서](https://platform.claude.com/docs/en/build-with-claude/structured-outputs)
- [Telegram Bot API](https://core.telegram.org/bots/api)
- [uv 공식 문서 — Working on Projects](https://docs.astral.sh/uv/guides/projects/)
- [Python Project Setup 2026 — KDnuggets](https://www.kdnuggets.com/python-project-setup-2026-uv-ruff-ty-polars)
