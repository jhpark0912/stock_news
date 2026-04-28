"""종목 티커 정규화 — 오염 값 제거."""

# LLM이 tickers에 잘못 넣는 일반명사 (parser.py KEYWORDS_VOCAB과 동기화)
_GENERIC_NOUNS = frozenset({
    "반도체", "AI", "이차전지", "조선", "방산", "바이오", "K뷰티",
    "금리", "환율", "유가", "중국", "미국", "관세", "실적", "모멘텀",
    "배당", "자사주", "밸류업", "리밸런싱", "수급",
    "인플레이션", "경기침체", "고용", "소비", "수출",
    "목표가", "컨센서스", "어닝서프라이즈", "어닝쇼크",
    "변동성", "조정", "반등", "저항", "지지", "관망",
    "유동성", "외국인", "기관", "개인",
    # 추가 일반명사
    "섹터", "업종", "지수", "코스피", "코스닥", "나스닥", "S&P500",
})

# 리포트 발행 증권사명 — 분석 대상이 아님에도 tickers에 들어오는 오염 값
# ※ KB금융·미래에셋 등 상장된 금융지주는 별도 상장사이므로 제외 대상이 아님.
#   여기서는 "~증권" 형태의 리서치 브랜드명만 필터링.
_BROKER_NAMES = frozenset({
    "메리츠증권", "미래에셋증권", "키움증권", "하나증권",
    "KB증권", "삼성증권", "NH투자증권", "신한투자증권",
    "대신증권", "교보증권", "한국투자증권", "유진투자증권",
    "흥국증권", "IBK투자증권",
})


def _is_too_short_korean(ticker: str) -> bool:
    """한글 2자 이하 단편 필터.

    '테스' 같이 한글 음절 1~2자로만 구성된 경우 LLM이 종목명을 잘못 분리한 가능성이 높음.
    단, 기아·농심·인텔(한글 표기)처럼 실제 상장사 2자 이름도 걸리므로,
    정말 짧은 단일 음절(1자)만 필터링하고 2자는 호출 측에서 판단하도록 분리함.
    현재는 한글 1자만 필터(단일 음절은 종목명으로 쓰이지 않음).
    """
    korean_len = sum(1 for c in ticker if '\uAC00' <= c <= '\uD7A3')
    return korean_len >= 1 and len(ticker) == 1


def normalize_tickers(tickers: list[str]) -> list[str]:
    """일반명사·증권사명·단편 음절을 제거하고 유효한 종목만 반환."""
    result = []
    for t in tickers:
        t = t.strip()
        if not t:
            continue
        if t in _GENERIC_NOUNS:
            continue
        if t in _BROKER_NAMES:
            continue
        if _is_too_short_korean(t):
            continue
        result.append(t)
    return result
