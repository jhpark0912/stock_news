"""Morning Brief LLM 합성 — 대시보드 데이터를 3문장 브리핑으로 요약."""

import logging

from google import genai
from google.genai import types

from .config import Config

logger = logging.getLogger(__name__)

BRIEF_SYSTEM_PROMPT = """당신은 주식 초보 투자자에게 오늘 시장을 쉽게 설명하는 브리핑 작성자입니다.
주어진 데이터를 바탕으로 3문장 이내의 브리핑을 작성하세요.

작성 규칙:
1. 첫 문장: 오늘 시장 분위기를 일상 언어로 — "전문가 대부분이 오늘 시장을 긍정적으로 봅니다" 식
2. 둘째 문장: 가장 주목할 1가지와 '왜 중요한지' — 초보가 이것만 알면 되는 핵심
3. 셋째 문장: 오늘 뉴스에서 많이 나올 키워드와 그 의미 한마디

톤: 주식 시작한 지 1개월 된 친구에게 카톡 보내는 느낌. 전문용어 대신 풀어서.
분량: 총 200자 이내. 줄바꿈 없이 한 문단.
금지: "~할 수 있습니다", "~일 것으로 보입니다" 같은 애매한 표현. 단정적으로."""


def generate_morning_brief(data: dict, config: Config) -> str:
    """대시보드 데이터를 압축 프롬프트로 구성하여 LLM 1회 호출.

    Args:
        data: build_dashboard_data() 반환값
        config: Config 객체 (LLM API 키, 모델 정보)

    Returns:
        3문장 이내의 브리핑 문자열. 실패 시 빈 문자열.
    """
    prompt = _build_prompt(data)
    if not prompt:
        return ""

    try:
        client = genai.Client(api_key=config.gemini_api_key)
        response = client.models.generate_content(
            model=config.llm_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=BRIEF_SYSTEM_PROMPT,
                temperature=0.3,
                max_output_tokens=200,
            ),
        )
        brief = response.text.strip() if response.text else ""
        logger.info("Morning Brief 생성 완료 (%d자)", len(brief))
        return brief
    except Exception as e:
        logger.warning("Morning Brief 생성 실패: %s", e)
        return ""


def _build_prompt(data: dict) -> str:
    """대시보드 데이터를 LLM 입력 프롬프트로 압축."""
    parts = []

    # 뷰 분포
    counts = data.get("view_divergence", {}).get("counts", {})
    parts.append(
        f"뷰 분포: 강세 {counts.get('bullish', 0)} / "
        f"중립 {counts.get('neutral', 0)} / "
        f"약세 {counts.get('bearish', 0)}"
    )

    # 확신도 가중
    header = data.get("header_summary", {})
    if header.get("conviction_dominant"):
        parts.append(f"확신 가중: {header['conviction_detail']} → {header['conviction_dominant']}")

    # 확신도 높은 콜
    high_calls = data.get("high_conviction_calls", [])
    if high_calls:
        calls_str = "; ".join(
            f"{h.get('broker', '')} {h.get('analyst', '')} {h.get('view', '')} \"{h.get('summary', '')}\""
            for h in high_calls[:3]
        )
        parts.append(f"확신도 높은 의견: {calls_str}")

    # 내러티브 전환
    narrative = data.get("narrative_shift", {})
    if narrative.get("shift_summary"):
        parts.append(f"내러티브: {narrative['shift_summary']}")
    if narrative.get("surging"):
        surging_str = ", ".join(
            f"{s['keyword']}({s['today']}회, avg {s['avg']})" for s in narrative["surging"][:3]
        )
        parts.append(f"급등 키워드: {surging_str}")

    # 컨센서스/소수파
    cm = data.get("consensus_minority", {})
    if cm.get("has_consensus"):
        view_kr = {"bullish": "강세", "bearish": "약세"}.get(cm["consensus_view"], "")
        parts.append(f"컨센서스: {cm['consensus_ratio']}명 {view_kr}")
        if cm.get("minority_note"):
            parts.append(cm["minority_note"])

    # 키워드 변동
    kw_changes = header.get("keyword_changes", [])
    if kw_changes:
        kw_str = ", ".join(
            f"{k['keyword']}({'+' if k['change'] >= 0 else ''}{k['change']})"
            for k in kw_changes[:3]
        )
        parts.append(f"키워드 변동(vs 6일평균): {kw_str}")

    # 섹터 흐름
    sector_alerts = data.get("sector_flow", {}).get("alerts", [])
    if sector_alerts:
        alert_str = ", ".join(f"{a['sector']} {a['type']}" for a in sector_alerts)
        parts.append(f"섹터 변화: {alert_str}")

    if not parts:
        return ""

    return "오늘 증시 데이터:\n" + "\n".join(f"- {p}" for p in parts)
