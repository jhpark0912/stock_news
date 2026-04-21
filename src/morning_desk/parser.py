"""Claude Haiku Structured Output으로 메시지 파싱."""

import hashlib
import json
import logging
import time
from typing import Literal

from anthropic import Anthropic
from pydantic import BaseModel, Field

from .config import Config
from .db import get_pending_messages, init_db, update_parsed

logger = logging.getLogger(__name__)

CALL_DELAY = 0.5  # API 호출 간 딜레이(초)

SYSTEM_PROMPT = """당신은 한국 증권사 리서치 메시지를 분석하는 전문가입니다.
주어진 메시지에서 다음 정보를 정확하게 추출하세요.

추출 규칙:
- broker: 증권사명 (예: 메리츠증권, 미래에셋증권, 키움증권, KB증권, 하나증권)
- analyst: 애널리스트 이름 (없으면 빈 문자열)
- sector: 메시지 유형 (시황/전략/퀀트/개별종목/매크로 중 하나)
- tickers: 언급된 종목 코드나 이름 목록 (없으면 빈 배열)
- keywords: 핵심 키워드 목록 (AI, 반도체, 금리, 유가, 환율, 조선, K뷰티 등 3~7개)
- view: 전체적인 투자 시각 (bullish=긍정적, bearish=부정적, neutral=중립, unknown=불명확)
- summary: 메시지 핵심을 50자 이내로 요약

예시 1:
메시지: "[메리츠 박종대] K뷰티 유럽 모멘텀 지속. 에이피알, 코스맥스 상향. 단기 매수 의견."
결과: broker=메리츠증권, analyst=박종대, sector=개별종목, tickers=["에이피알","코스맥스"], keywords=["K뷰티","유럽","모멘텀"], view=bullish, summary="K뷰티 유럽 모멘텀 지속, 에이피알/코스맥스 상향"  # noqa: E501

예시 2:
메시지: "[미래에셋 서상영] 오늘 시장은 금리 인상 우려로 변동성 확대. 단기 관망 권고."
결과: broker=미래에셋증권, analyst=서상영, sector=시황, tickers=[], keywords=["금리","변동성","관망"], view=neutral, summary="금리 인상 우려로 단기 관망 권고"  # noqa: E501

예시 3:
메시지: "[키움 한지영] 유동성 축소 + 기술적 저항대. 단기 조정 가능성 높음. 반도체 주의."
결과: broker=키움증권, analyst=한지영, sector=전략, tickers=[], keywords=["유동성","반도체","조정","저항"], view=bearish, summary="유동성 축소 및 기술적 저항으로 단기 조정 경고"  # noqa: E501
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
    summary: str = Field(description="50자 이내 핵심 요약")


def parse_pending(config: Config) -> dict:
    """parse_status='pending' 메시지를 모두 파싱. 통계 반환."""
    conn = init_db(config.db_path)
    client = Anthropic(api_key=config.anthropic_api_key)
    stats = {"success": 0, "failed": 0, "skipped": 0}

    pending = get_pending_messages(conn)
    logger.info("파싱 대기 메시지: %d건", len(pending))

    for msg in pending:
        text = msg.get("original_text", "").strip()
        if not text:
            _mark_failed(conn, msg["id"], "원문 없음")
            stats["failed"] += 1
            continue

        try:
            analysis = _parse_single(client, config.llm_model, text)
            content_hash = _compute_hash(analysis)

            update_parsed(conn, msg["id"], {
                "broker": analysis.broker,
                "analyst": analysis.analyst,
                "sector": analysis.sector,
                "tickers": json.dumps(analysis.tickers, ensure_ascii=False),
                "keywords": json.dumps(analysis.keywords, ensure_ascii=False),
                "view": analysis.view,
                "summary": analysis.summary,
                "content_hash": content_hash,
                "parse_status": "success",
            })
            stats["success"] += 1
            logger.debug("파싱 성공: [%s] %s", analysis.broker, analysis.summary[:30])

        except Exception as e:
            logger.warning("파싱 실패 (id=%d): %s", msg["id"], e)
            _mark_failed(conn, msg["id"], str(e))
            stats["failed"] += 1

        time.sleep(CALL_DELAY)

    conn.close()
    return stats


def _parse_single(client: Anthropic, model: str, text: str) -> MessageAnalysis:
    """단일 메시지를 LLM으로 파싱."""
    response = client.messages.create(
        model=model,
        max_tokens=1024,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": f"다음 증권사 메시지를 분석해주세요:\n\n{text}"}],
        output_config={
            "format": {
                "type": "json_schema",
                "schema": MessageAnalysis.model_json_schema(),
            }
        },
    )
    raw = response.content[0].text
    return MessageAnalysis.model_validate_json(raw)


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
