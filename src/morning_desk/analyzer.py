"""4개 위젯 데이터 집계 — LLM 호출 없는 순수 SQL+Python."""

import logging
from collections import Counter
from datetime import datetime, timedelta, timezone

from .config import Config
from .db import get_channel_stats, get_messages_by_date, get_messages_range, init_db

logger = logging.getLogger(__name__)

TOP_KEYWORDS = 8  # 키워드 트렌드에 표시할 최대 키워드 수


def build_dashboard_data(config: Config) -> dict:
    """모든 위젯 데이터를 통합하여 반환."""
    conn = init_db(config.db_path)

    # KST 기준 오늘 날짜
    kst_now = datetime.now(timezone.utc) + timedelta(hours=9)
    today = kst_now.strftime("%Y-%m-%d")

    data = {
        "generated_at": kst_now.strftime("%Y-%m-%d %H:%M"),
        "today": today,
        "headlines": get_today_headlines(conn, today),
        "view_divergence": get_view_divergence(conn, today),
        "keyword_trend": get_keyword_trend(conn, config.rolling_days),
        "consensus_speed": get_consensus_speed(conn, config.rolling_days),
        "channel_stats": get_channel_stats(conn, config.rolling_days),
    }

    # 요약 통계
    data["total_messages"] = len(data["headlines"])
    data["total_channels"] = len({h["channel_name"] for h in data["headlines"]})
    data["parse_failed_count"] = _count_parse_failed(conn, today)

    conn.close()
    return data


def get_today_headlines(conn, date: str) -> list[dict]:
    """오늘의 한 줄 뷰 카드 목록."""
    rows = get_messages_by_date(conn, date)
    return [
        {
            "channel_name": r["channel_name"],
            "broker": r.get("broker") or "",
            "analyst": r.get("analyst") or "",
            "view": r.get("view") or "unknown",
            "summary": r.get("summary") or "",
            "original_url": r.get("original_url") or "",
            "message_date": r.get("message_date") or "",
        }
        for r in rows
    ]


def get_view_divergence(conn, date: str) -> dict:
    """bullish/bearish/neutral 분포 + 증권사별 입장."""
    rows = get_messages_by_date(conn, date)
    counts = Counter(r.get("view") or "unknown" for r in rows)

    by_broker = [
        {"broker": r.get("broker") or r["channel_name"], "view": r.get("view") or "unknown"}
        for r in rows
        if r.get("broker")
    ]

    return {
        "counts": {
            "bullish": counts.get("bullish", 0),
            "neutral": counts.get("neutral", 0),
            "bearish": counts.get("bearish", 0),
            "unknown": counts.get("unknown", 0),
        },
        "by_broker": by_broker,
    }


def get_keyword_trend(conn, days: int = 7) -> dict:
    """최근 N일간 키워드 등장 횟수 시계열. {keyword: [day0_count, ..., dayN_count]}."""
    rows = get_messages_range(conn, days)

    # 날짜별로 키워드 집계
    date_keyword_counts: dict[str, Counter] = {}
    kst_now = datetime.now(timezone.utc) + timedelta(hours=9)

    for i in range(days):
        day = (kst_now - timedelta(days=days - 1 - i)).strftime("%Y-%m-%d")
        date_keyword_counts[day] = Counter()

    for row in rows:
        msg_date = row.get("message_date", "")
        if not msg_date:
            continue
        # UTC → KST 변환 후 날짜 추출
        try:
            dt = datetime.strptime(msg_date[:19], "%Y-%m-%d %H:%M:%S")
            kst_date = (dt + timedelta(hours=9)).strftime("%Y-%m-%d")
        except ValueError:
            continue

        if kst_date not in date_keyword_counts:
            continue

        for kw in row.get("keywords", []):
            date_keyword_counts[kst_date][kw] += 1

    # 전체 기간 총 빈도 기준 Top N 키워드 선택
    total_counts: Counter = Counter()
    for day_counts in date_keyword_counts.values():
        total_counts.update(day_counts)
    top_keywords = [kw for kw, _ in total_counts.most_common(TOP_KEYWORDS)]

    dates = sorted(date_keyword_counts.keys())
    trend = {kw: [date_keyword_counts[d].get(kw, 0) for d in dates] for kw in top_keywords}

    return {"dates": dates, "trend": trend}


def get_consensus_speed(conn, days: int = 7) -> dict:
    """퀀트 채널의 종목별 상향/하향 언급 집계."""
    rows = get_messages_range(conn, days)
    upgrade_counts: Counter = Counter()
    downgrade_counts: Counter = Counter()

    for row in rows:
        if row.get("sector") != "퀀트":
            continue
        view = row.get("view")
        tickers = row.get("tickers", [])
        if not tickers:
            continue

        for ticker in tickers:
            if view == "bullish":
                upgrade_counts[ticker] += 1
            elif view == "bearish":
                downgrade_counts[ticker] += 1

    return {
        "upgrades": [{"ticker": t, "count": c} for t, c in upgrade_counts.most_common(10)],
        "downgrades": [{"ticker": t, "count": c} for t, c in downgrade_counts.most_common(10)],
    }


def _count_parse_failed(conn, date: str) -> int:
    """오늘 파싱 실패 메시지 수."""
    row = conn.execute(
        """
        SELECT COUNT(*) FROM messages
        WHERE date(message_date, '+9 hours') = ?
          AND parse_status = 'failed'
        """,
        (date,),
    ).fetchone()
    return row[0] if row else 0
