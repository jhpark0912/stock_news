"""Gemini Structured Output으로 메시지 파싱."""

import hashlib
import json
import logging
import re as _re
import time
from typing import Literal

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from .config import ChannelConfig, Config
from .db import get_pending_messages, init_db, reset_parsed, update_parsed
from .utils.ticker_normalize import normalize_tickers

logger = logging.getLogger(__name__)

CALL_DELAY = 5.0        # API 호출 간 딜레이(초) — RPM 15 제한 준수 (60/15=4초, 여유 포함)
MAX_RETRIES = 5         # 429/503 재시도 횟수

KEYWORDS_VOCAB = [
    "반도체", "AI", "이차전지", "조선", "방산", "바이오", "K뷰티",
    "금리", "환율", "유가", "중국", "미국", "관세", "실적", "모멘텀",
    "배당", "자사주", "밸류업", "리밸런싱", "수급",
    "인플레이션", "경기침체", "고용", "소비", "수출",
    "목표가", "컨센서스", "어닝서프라이즈", "어닝쇼크",
    "변동성", "조정", "반등", "저항", "지지", "관망",
    "유동성", "외국인", "기관", "개인",
]

SYSTEM_PROMPT = """당신은 한국 증권사 리서치 메시지를 분석하는 전문가입니다.
주어진 메시지에서 다음 정보를 정확하게 추출하세요.

추출 규칙:
- broker: 증권사명 (예: 메리츠증권, 미래에셋증권, 키움증권, KB증권, 하나증권)
- analyst: 애널리스트 이름 (없으면 빈 문자열)
- sector: 메시지 유형. 반드시 다음 중 하나:
  - 시황: 당일 장 전망, 지수 흐름, 장 마감 리뷰 (예: "오늘 코스피 전망", "장 마감 브리핑")
  - 전략: 중기 투자 전략, 포트폴리오 방향, 스타일 전환 (예: "성장주→가치주 전환", "하반기 전략")
  - 퀀트: 정량 데이터 기반 — 컨센서스 변화, 수급 통계, 팩터 분석 (예: "퀀트 데일리", "컨센서스 상향 종목")
  - 개별종목: 특정 종목 리포트, 목표가, 투자의견 (예: "삼성전자 목표가 상향")
  - 매크로: 해외 경제지표, 글로벌 이벤트, 환율/유가/금리 등 거시 변수 (예: "미국 CPI", "FOMC", "달러 강세")
- tickers: 본문에서 핵심적으로 다루는 종목만 (단순 나열/비교 대상 제외, 없으면 빈 배열)
  ※ 증권사명(메리츠증권, 미래에셋증권, 키움증권, 하나증권 등 리서치 브랜드)은 절대 포함하지 말 것
  ※ 일반명사·테마어(반도체, AI, 금리, 실적, 모멘텀 등)는 tickers가 아닌 keywords에 넣을 것
- keywords: 반드시 아래 키워드 풀에서 3~7개 선택:
  {keywords_vocab}
  ※ 풀에 없지만 반드시 포함해야 할 신규 키워드는 "new:키워드" 형태로 추가 (예: "new:로봇")
- view: 전체적인 투자 시각 (bullish=긍정적, bearish=부정적, neutral=중립, unknown=불명확)
  ※ "단기 조정 후 상승" 같은 혼합 뷰는 핵심 결론 기준으로 판정
- conviction: 확신도 (high/medium/low). 판정 기준:
  - high: 구체적 행동 제시. 목표가, "강력 매수/매도", "적극 비중 확대", 수치적 근거
    예: "삼성전자 목표가 9만원, 적극 매수" → high
    예: "반도체 섹터 비중 확대, 목표 배분 30%" → high
  - medium: 방향성 있으나 조건부 또는 단서 포함
    예: "단기 조정 후 매수 기회, 다만 변동성 주의" → medium
    예: "하반기 긍정적 전망, 단 금리 변수 주시" → medium
  - low: 양면 분석, 관망, 순수 해설, 방향성 불분명
    예: "시장 방향성 불투명, 관망 권고" → low
    예: "미국 CPI 발표 예정, 결과에 따라 변동" → low
- hedging_detected: 헤징 문구 존재 여부 (true/false)
  ※ "다만", "리스크", "주의", "유의", "~에 따라", "불확실" 등이 있으면 true
- action_specificity: 메시지의 구체성 수준. 반드시 다음 중 하나:
  - general_commentary: 시황 해설, 데이터 나열, 방향성 없는 정보 전달
  - sector_call: 특정 섹터/테마에 대한 방향성 의견
  - specific_trade: 특정 종목 매수/매도 의견 (목표가 없이)
  - target_price: 구체적 목표가 또는 밴드 제시
- emerging_topics: 키워드 풀에 없지만 메시지의 핵심 주제인 신규 테마/개념 1~3개
  ※ 기존 keywords 풀에 이미 있는 단어는 제외
  ※ 해당 없으면 빈 배열
  예: ["데이터센터"], ["WGBI", "국채"], ["로봇", "피지컬AI"]
- summary: 메시지 핵심을 50자 이내로 요약

예시 1 (개별종목):
메시지: "[메리츠 박종대] K뷰티 유럽 모멘텀 지속. 에이피알, 코스맥스 상향. 단기 매수 의견."
결과: broker=메리츠증권, analyst=박종대, sector=개별종목, tickers=["에이피알","코스맥스"], keywords=["K뷰티","모멘텀","목표가"], view=bullish, conviction=high, hedging_detected=false, action_specificity=specific_trade, emerging_topics=[], summary="K뷰티 유럽 모멘텀 지속, 에이피알/코스맥스 상향"  # noqa: E501

예시 2 (시황):
메시지: "[미래에셋 서상영] 오늘 시장은 금리 인상 우려로 변동성 확대. 단기 관망 권고."
결과: broker=미래에셋증권, analyst=서상영, sector=시황, tickers=[], keywords=["금리","변동성","관망"], view=neutral, conviction=low, hedging_detected=true, action_specificity=general_commentary, emerging_topics=[], summary="금리 인상 우려로 단기 관망 권고"  # noqa: E501

예시 3 (전략):
메시지: "[키움 한지영] 유동성 축소 + 기술적 저항대. 단기 조정 가능성 높음. 반도체 주의."
결과: broker=키움증권, analyst=한지영, sector=전략, tickers=[], keywords=["유동성","반도체","조정","저항"], view=bearish, conviction=medium, hedging_detected=false, action_specificity=sector_call, emerging_topics=[], summary="유동성 축소 및 기술적 저항으로 단기 조정 경고"  # noqa: E501

예시 4 (퀀트):
메시지: "[미래에셋 퀀트 데일리] 컨센서스 상향 전환: 삼성중공업, 태광. 상향 가속: 삼성전자, SK하이닉스. 하향 전환: 한화오션, KCC."
결과: broker=미래에셋증권, analyst=, sector=퀀트, tickers=["삼성중공업","태광","삼성전자","SK하이닉스","한화오션","KCC"], keywords=["컨센서스","리밸런싱","조선","반도체"], view=neutral, conviction=low, hedging_detected=false, action_specificity=general_commentary, emerging_topics=[], summary="컨센서스 상향 전환 삼성중공업/태광, 하향 전환 한화오션/KCC"  # noqa: E501

예시 5 (매크로):
메시지: "[하나 김효진] 미국 CPI 예상 상회, 연준 금리 인하 시기 불투명. 달러 강세 지속 전망."
결과: broker=하나증권, analyst=김효진, sector=매크로, tickers=[], keywords=["미국","인플레이션","금리","환율"], view=bearish, conviction=medium, hedging_detected=true, action_specificity=sector_call, emerging_topics=[], summary="미국 CPI 상회로 금리 인하 지연, 달러 강세 전망"  # noqa: E501
"""


class MessageAnalysis(BaseModel):
    broker: str = Field(description="증권사명")
    analyst: str = Field(description="애널리스트 이름 (없으면 빈 문자열)")
    sector: str = Field(description="시황/전략/퀀트/개별종목/매크로 중 하나")
    tickers: list[str] = Field(description="언급된 종목 목록")
    keywords: list[str] = Field(description="핵심 키워드 목록 3~7개")
    view: Literal["bullish", "bearish", "neutral", "unknown"] = Field(
        description="투자 시각"
    )
    conviction: Literal["high", "medium", "low"] = Field(
        description="확신도: high=구체적 액션/목표가, medium=방향성+조건부, low=해설/관망"
    )
    hedging_detected: bool = Field(
        description="헤징 문구 존재 여부 (다만/리스크/주의/유의/불확실 등)"
    )
    action_specificity: Literal[
        "general_commentary", "sector_call", "specific_trade", "target_price"
    ] = Field(description="메시지 구체성 수준")
    emerging_topics: list[str] = Field(
        description="키워드 풀에 없는 신규 테마 1~3개 (없으면 빈 배열)"
    )
    summary: str = Field(description="50자 이내 핵심 요약")


def parse_pending(config: Config, *, force: bool = False) -> dict:
    """parse_status='pending' 메시지를 모두 파싱. force=True면 기존 성공 건도 재파싱."""
    conn = init_db(config.db_path)

    if force:
        reset_count = reset_parsed(conn)
        logger.info("재파싱 모드: %d건 리셋", reset_count)

    # 채널명 → ChannelConfig 매핑 구축
    channel_map = {ch.name: ch for ch in config.channels}

    client = genai.Client(api_key=config.gemini_api_key)
    stats = {"success": 0, "failed": 0, "skipped": 0}

    pending = get_pending_messages(conn)
    total = len(pending)
    logger.info("파싱 대기 메시지: %d건", total)

    for idx, msg in enumerate(pending, 1):
        text = msg.get("original_text", "").strip()
        if not text:
            if msg.get("has_image"):
                _mark_skipped(conn, msg["id"])
                stats["skipped"] += 1
            else:
                _mark_failed(conn, msg["id"], "원문 없음")
                stats["failed"] += 1
            continue

        ch_config = channel_map.get(msg.get("channel_name"))

        logger.info("[%d/%d] 파싱 중... (남은 건수: %d)", idx, total, total - idx)

        try:
            analysis = _parse_single(client, config.llm_model, text, ch_config)
            _postprocess(analysis, ch_config)
            content_hash = _compute_hash(analysis)

            update_parsed(conn, msg["id"], {
                "broker": analysis.broker,
                "analyst": analysis.analyst,
                "sector": analysis.sector,
                "tickers": json.dumps(analysis.tickers, ensure_ascii=False),
                "keywords": json.dumps(analysis.keywords, ensure_ascii=False),
                "view": analysis.view,
                "conviction": analysis.conviction,
                "hedging_detected": analysis.hedging_detected,
                "action_specificity": analysis.action_specificity,
                "emerging_topics": json.dumps(
                    analysis.emerging_topics, ensure_ascii=False
                ),
                "summary": analysis.summary,
                "content_hash": content_hash,
                "parse_status": "success",
            })
            stats["success"] += 1
            logger.debug("파싱 성공: [%s/%s] %s",
                         analysis.broker, analysis.analyst, analysis.summary[:30])

        except Exception as e:
            logger.warning("파싱 실패 (id=%d): %s", msg["id"], e)
            _mark_failed(conn, msg["id"], str(e))
            stats["failed"] += 1

        time.sleep(CALL_DELAY)

    conn.close()
    return stats


def _parse_single(
    client: genai.Client,
    model: str,
    text: str,
    ch_config: ChannelConfig | None = None,
) -> MessageAnalysis:
    """단일 메시지를 Gemini로 파싱. 429 시 retryDelay 대기 후 재시도."""
    prompt = SYSTEM_PROMPT.format(keywords_vocab=", ".join(KEYWORDS_VOCAB))

    # 채널 컨텍스트 힌트 주입
    channel_hint = ""
    if ch_config:
        channel_hint = (
            f"\n\n[채널 정보] 이 메시지는 '{ch_config.display_name}' 채널"
            f"(카테고리: {ch_config.category})에서 수집되었습니다. "
            "broker와 analyst를 추출할 때 참고하세요. "
            "메시지 본문에서 명시적으로 확인되지 않더라도, "
            "이 채널의 display_name에서 증권사와 애널리스트 정보를 유추할 수 있습니다."
        )

    for attempt in range(MAX_RETRIES):
        try:
            response = client.models.generate_content(
                model=model,
                contents=(
                    f"다음 증권사 메시지를 분석해주세요:{channel_hint}\n\n{text}"
                ),
                config=types.GenerateContentConfig(
                    system_instruction=prompt,
                    response_mime_type="application/json",
                    response_json_schema=MessageAnalysis.model_json_schema(),
                ),
            )
            result = MessageAnalysis.model_validate_json(response.text)
            result.keywords = _normalize_keywords(result.keywords)
            return result
        except Exception as e:
            err_str = str(e)
            retryable = "429" in err_str or "503" in err_str
            if not retryable or attempt == MAX_RETRIES - 1:
                raise
            m = _re.search(r"retryDelay['\"]:\s*['\"](\d+)s", err_str)
            base_wait = int(m.group(1)) + 2 if m else 30
            # 지수 백오프: 30초 → 60초 → 120초 ...
            wait = base_wait * (2 ** attempt)
            logger.warning("일시 오류(%s). %d초 대기 후 재시도 (%d/%d)",
                           "429" if "429" in err_str else "503", wait, attempt + 1, MAX_RETRIES)
            time.sleep(wait)


# broker 폴백이 필요한 비정상 값 목록
_BAD_BROKER_VALUES = frozenset({"", "알 수 없음", "기타", "없음", "증권사 리서치", "미상"})


def _postprocess(analysis: MessageAnalysis, ch_config: ChannelConfig | None) -> None:
    """파싱 결과 후처리: broker 폴백, analyst 정규화, ticker 정규화."""
    # 0) tickers 정규화 — 증권사명·일반명사 제거
    before = analysis.tickers
    analysis.tickers = normalize_tickers(analysis.tickers)
    removed = set(before) - set(analysis.tickers)
    if removed:
        logger.debug("tickers 정규화: 제거 %s", removed)

    # 1) broker 폴백 — 비정상 값이면 채널 display_name에서 증권사명 추출
    if analysis.broker.strip() in _BAD_BROKER_VALUES and ch_config:
        fallback_broker = _extract_broker_from_display(ch_config.display_name)
        if fallback_broker:
            logger.debug("broker 폴백: '%s' → '%s'", analysis.broker, fallback_broker)
            analysis.broker = fallback_broker

    # 2) analyst 멀티값 정규화 — "김진영/조호준" → "김진영"
    if analysis.analyst and _re.search(r"[/,]", analysis.analyst):
        first = _re.split(r"[/,]", analysis.analyst)[0].strip()
        logger.debug("analyst 정규화: '%s' → '%s'", analysis.analyst, first)
        analysis.analyst = first

    # 3) analyst 빈값 폴백 — 채널 display_name에서 애널리스트명 추출
    if not analysis.analyst.strip() and ch_config:
        fallback_analyst = _extract_analyst_from_display(ch_config.display_name)
        if fallback_analyst:
            logger.debug("analyst 폴백: '' → '%s'", fallback_analyst)
            analysis.analyst = fallback_analyst


def _extract_broker_from_display(display_name: str) -> str:
    """display_name에서 증권사명 추출. 예: '미래에셋증권 서상영' → '미래에셋증권'"""
    # display_name 첫 토큰이 '~증권' 패턴이면 증권사명
    parts = display_name.split()
    if parts and "증권" in parts[0]:
        return parts[0]
    return ""


_NOT_NAME = frozenset({
    "리서치", "리서치센터", "전략", "퀀트", "매크로", "시황",
    "자산배분", "주식전략", "종합", "데일리", "센터",
})

_KOREAN_NAME_PAT = _re.compile(r"^[가-힣]{2,4}$")


def _extract_analyst_from_display(display_name: str) -> str:
    """display_name에서 개인 애널리스트명 추출.
    예: '미래에셋증권 서상영' → '서상영'
    예: '키움증권 리서치센터' → '' (개인이 아님)
    예: '하나증권 주식전략 이재만/이경수' → '이재만' (첫 번째만)
    예: '미래에셋증권 전략/퀀트 (유명간)' → '유명간'
    """
    parts = display_name.split()
    for part in parts[1:]:  # 첫 토큰(증권사명) 건너뛰기
        # 괄호 제거: "(유명간)" → "유명간"
        cleaned = part.strip("()")
        # "/" 구분자로 여러 항목이 있으면 각각 검사
        for sub in cleaned.split("/"):
            candidate = sub.strip()
            if candidate in _NOT_NAME:
                continue
            if _KOREAN_NAME_PAT.match(candidate):
                return candidate
    return ""


def _normalize_keywords(keywords: list[str]) -> list[str]:
    """new: 접두사 제거 및 키워드 정규화."""
    normalized = []
    for kw in keywords:
        clean = kw.removeprefix("new:").strip()
        if clean:
            normalized.append(clean)
    return normalized


def _compute_hash(analysis: MessageAnalysis) -> str:
    """증권사 + 애널리스트 + 정렬된 키워드로 중복 판정 해시 계산."""
    key = f"{analysis.broker}|{analysis.analyst}|{'|'.join(sorted(analysis.keywords))}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _mark_failed(conn, msg_id: int, reason: str) -> None:
    conn.execute(
        "UPDATE messages SET parse_status = 'failed', summary = ? WHERE id = ?",
        (f"파싱 실패: {reason[:100]}", msg_id),
    )
    conn.commit()


def _mark_skipped(conn, msg_id: int) -> None:
    conn.execute(
        "UPDATE messages SET parse_status = 'skipped', summary = '이미지 메시지 (텍스트 없음)' WHERE id = ?",
        (msg_id,),
    )
    conn.commit()
