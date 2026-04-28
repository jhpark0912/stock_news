"""4개 위젯 데이터 집계 — LLM 호출 없는 순수 SQL+Python."""

import logging
from collections import Counter
from datetime import datetime, timedelta, timezone

from .config import Config
from .db import get_channel_stats, get_messages_by_date, get_messages_range, init_db
from .narrative import detect_narrative_shift, detect_sector_flow
from .utils.name_format import format_analyst_name

logger = logging.getLogger(__name__)

TOP_KEYWORDS = 8  # 키워드 트렌드에 표시할 최대 키워드 수

_SECTOR_DISPLAY_ORDER = ["시황", "매크로", "전략", "퀀트", "개별종목"]


def build_dashboard_data(config: Config) -> dict:
    """모든 위젯 데이터를 통합하여 반환."""
    conn = init_db(config.db_path)

    # KST 기준 오늘 날짜
    kst_now = datetime.now(timezone.utc) + timedelta(hours=9)
    today = kst_now.strftime("%Y-%m-%d")

    channel_map = {ch.name: ch for ch in config.channels}

    headlines = get_today_headlines(conn, today, channel_map)

    data = {
        "generated_at": kst_now.strftime("%Y-%m-%d %H:%M"),
        "today": today,
        "headlines": headlines,
        "headlines_by_sector": _group_headlines_by_sector(headlines),
        "view_divergence": get_view_divergence(conn, today, channel_map),
        "keyword_trend": get_keyword_trend(conn, config.rolling_days),
        "consensus_speed": get_consensus_speed(conn, config.rolling_days),
        "ticker_view_stats": get_ticker_view_stats(conn, config.rolling_days),
        "channel_stats": get_channel_stats(conn, config.rolling_days),
        "high_conviction_calls": get_high_conviction_calls(headlines),
        "emerging_themes": get_emerging_themes(conn, days=3),
        "narrative_shift": detect_narrative_shift(conn, days=config.rolling_days),
        "sector_flow": detect_sector_flow(conn, days=config.rolling_days),
    }

    # 요약 통계
    data["total_messages"] = len(data["headlines"])
    data["total_channels"] = len({h["channel_name"] for h in data["headlines"]})
    data["parse_failed_count"] = _count_parse_failed(conn, today)
    data["image_messages"] = get_today_image_messages(conn, today, channel_map)
    data["image_skipped_count"] = len(data["image_messages"])

    # B-2: 컨센서스 vs 소수파
    data["consensus_minority"] = get_consensus_minority(data)

    # 헤더 하이라이트 + 다이제스트 한마디 (H4/D5 공유)
    data["header_summary"] = get_header_summary(data)

    # B-3: Morning Brief (LLM 합성 — 별도 호출 필요)
    # briefing.generate_morning_brief()는 __main__.py에서 호출 후 data에 주입

    conn.close()
    return data


def get_today_headlines(conn, date: str, channel_map: dict = None) -> list[dict]:
    """오늘의 한 줄 뷰 카드 목록."""
    if channel_map is None:
        channel_map = {}
    rows = get_messages_by_date(conn, date)
    return [
        {
            "channel_name": r["channel_name"],
            "telegram_msg_id": r.get("telegram_msg_id") or 0,
            "is_public_channel": channel_map.get(r["channel_name"], None) is not None
                and getattr(channel_map.get(r["channel_name"]), "is_public", True),
            "broker": r.get("broker") or "",
            "analyst": r.get("analyst") or "",
            "sector": r.get("sector") or "",
            "view": r.get("view") or "unknown",
            "conviction": r.get("conviction") or "low",
            "hedging_detected": bool(r.get("hedging_detected")),
            "action_specificity": r.get("action_specificity") or "general_commentary",
            "emerging_topics": r.get("emerging_topics") or [],
            "summary": r.get("summary") or "",
            "original_url": r.get("original_url") or "",
            "message_date": r.get("message_date") or "",
            "original_text": r.get("original_text") or "",
            "message_time": _extract_kst_time(r.get("message_date") or ""),
            "analyst_display": format_analyst_name(
                r.get("analyst") or "", r.get("broker") or "",
                r.get("sector") or "", r["channel_name"], channel_map,
                include_broker=False,
            ) or "",
        }
        for r in rows
    ]


def get_view_divergence(conn, date: str, channel_map: dict = None) -> dict:
    """bullish/bearish/neutral 분포 + 애널리스트별 집계 입장."""
    if channel_map is None:
        channel_map = {}
    rows = get_messages_by_date(conn, date)
    counts = Counter(r.get("view") or "unknown" for r in rows)

    # 애널리스트별 뷰 집계 (같은 사람은 1개 태그로 합산)
    analyst_agg: dict[str, dict] = {}
    for r in rows:
        broker = r.get("broker") or ""
        if not broker:
            continue
        analyst = r.get("analyst") or ""
        sector = r.get("sector") or ""
        channel_name = r["channel_name"]
        view = r.get("view") or "unknown"
        if view == "unknown":
            continue

        ch_config = channel_map.get(channel_name)
        name = analyst if analyst else (ch_config.display_name if ch_config else broker)

        if name not in analyst_agg:
            analyst_agg[name] = {
                "name": name,
                "sector": sector,
                "bullish": 0,
                "neutral": 0,
                "bearish": 0,
                "_sector_counts": Counter(),
            }
        analyst_agg[name][view] = analyst_agg[name].get(view, 0) + 1
        analyst_agg[name]["_sector_counts"][sector] += 1

    by_analyst = []
    for entry in analyst_agg.values():
        top_sector = entry["_sector_counts"].most_common(1)[0][0] if entry["_sector_counts"] else ""
        by_analyst.append({
            "name": entry["name"],
            "sector": top_sector,
            "bullish": entry["bullish"],
            "neutral": entry["neutral"],
            "bearish": entry["bearish"],
        })
    by_analyst.sort(key=lambda x: -(x["bullish"] + x["neutral"] + x["bearish"]))

    return {
        "counts": {
            "bullish": counts.get("bullish", 0),
            "neutral": counts.get("neutral", 0),
            "bearish": counts.get("bearish", 0),
            "unknown": counts.get("unknown", 0),
        },
        "by_analyst": by_analyst,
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
    """퀀트 채널 종목 언급 빈도 Top 10. 7일간 가장 자주 언급된 종목."""
    rows = get_messages_range(conn, days)
    mention_counts: Counter = Counter()

    for row in rows:
        if row.get("sector") != "퀀트":
            continue
        for ticker in row.get("tickers", []):
            mention_counts[ticker] += 1

    return {
        "top_mentions": [
            {"ticker": t, "count": c} for t, c in mention_counts.most_common(10)
        ],
    }


_TICKER_DISPLAY_CAP = 20  # 위젯 D 최대 표시 종목 수


def get_ticker_view_stats(conn, days: int = 7) -> dict:
    """전 메시지 종목×뷰 집계. 2회 이상 상위 20개를 3블록으로 분류."""
    rows = get_messages_range(conn, days)
    ticker_views: dict[str, Counter] = {}

    for row in rows:
        view = row.get("view") or "unknown"
        if view == "unknown":
            continue
        for ticker in row.get("tickers", []):
            if ticker not in ticker_views:
                ticker_views[ticker] = Counter()
            ticker_views[ticker][view] += 1

    # 2회 이상 → 언급수 내림차순 → 상위 20개
    candidates = []
    for ticker, views in ticker_views.items():
        count = sum(views.values())
        if count < 2:
            continue
        candidates.append({
            "ticker": ticker,
            "count": count,
            "bullish": views.get("bullish", 0),
            "bearish": views.get("bearish", 0),
            "neutral": views.get("neutral", 0),
        })
    candidates.sort(key=lambda x: x["count"], reverse=True)
    top = candidates[:_TICKER_DISPLAY_CAP]

    # 3블록 분류 (우선순위: divergence > consensus > 중립)
    block_positive: list[dict] = []
    block_negative: list[dict] = []
    block_divergence: list[dict] = []
    block_neutral: list[dict] = []

    for t in top:
        b, bear, n, total = t["bullish"], t["bearish"], t["neutral"], t["count"]
        if b >= 1 and bear >= 1:
            block_divergence.append(t)
        elif b >= bear + 1 and n / total < 0.5:
            block_positive.append(t)
        elif bear >= b + 1 and n / total < 0.5:
            block_negative.append(t)
        else:
            block_neutral.append(t)

    return {
        "block_positive": block_positive,
        "block_negative": block_negative,
        "block_divergence": block_divergence,
        "block_neutral": block_neutral,
        "has_divergence": len(block_divergence) > 0,
        "total_count": len(top),
    }


def get_header_summary(data: dict) -> dict:
    """헤더 하이라이트 + 다이제스트 한마디 공통 로직. data는 build_dashboard_data 반환값.

    Returns:
        mood: 지배적 경향 한 단어 ("강세 우세" / "약세 우세" / "중립 우세")
        mood_detail: "🟢5 ⚪10 🔴3" 형식 카운트
        keyword_changes: [{keyword, today, avg, change}] — |change| 내림차순 Top 5
        consensus_note: "애널리스트 N/M명 강세 동조" (없으면 빈 문자열)
    """
    counts = data.get("view_divergence", {}).get("counts", {})
    bullish = counts.get("bullish", 0)
    bearish = counts.get("bearish", 0)
    neutral = counts.get("neutral", 0)
    total = bullish + bearish + neutral

    # 분위기 한 단어
    if total == 0:
        mood = ""
    elif bullish >= bearish and bullish >= neutral:
        mood = "강세 우세"
    elif bearish > bullish and bearish >= neutral:
        mood = "약세 우세"
    else:
        mood = "중립 우세"
    mood_detail = f"🟢{bullish} ⚪{neutral} 🔴{bearish}"

    # 키워드 변동 (D4 규칙: 6일 평균 대비 오늘 변화)
    trend_data = data.get("keyword_trend", {})
    dates = trend_data.get("dates", [])
    trend = trend_data.get("trend", {})
    keyword_changes = []
    if len(dates) >= 2:
        for kw, counts_list in trend.items():
            today_cnt = counts_list[-1] if counts_list else 0
            past = counts_list[-7:-1] if len(counts_list) >= 7 else counts_list[:-1]
            avg = sum(past) / len(past) if past else 0
            change = today_cnt - avg
            keyword_changes.append({
                "keyword": kw,
                "today": today_cnt,
                "avg": round(avg, 1),
                "change": round(change, 1),
            })
        keyword_changes.sort(key=lambda x: abs(x["change"]), reverse=True)
        keyword_changes = keyword_changes[:5]

    # 주목 포인트: 70%+ 애널리스트가 같은 뷰
    by_analyst = data.get("view_divergence", {}).get("by_analyst", [])
    consensus_note = ""
    if by_analyst:
        n = len(by_analyst)
        b_dom = sum(1 for a in by_analyst if a["bullish"] > a["bearish"] and a["bullish"] > a["neutral"])
        r_dom = sum(1 for a in by_analyst if a["bearish"] > a["bullish"] and a["bearish"] > a["neutral"])
        if b_dom >= n * 0.7:
            consensus_note = f"애널리스트 {b_dom}/{n}명 강세 동조"
        elif r_dom >= n * 0.7:
            consensus_note = f"애널리스트 {r_dom}/{n}명 약세 동조"

    # 섹터×뷰 교차: 방향성 뷰가 가장 집중된 섹터
    headlines = data.get("headlines", [])
    sector_directional: Counter = Counter()
    sector_view_dominant: dict[str, str] = {}
    for h in headlines:
        sector = h.get("sector") or "기타"
        view = h.get("view") or "unknown"
        if view in ("bullish", "bearish"):
            sector_directional[sector] += 1
            # 같은 섹터에서 나중 뷰가 있으면 덮어쓰지 말고, 가장 많은 쪽으로
            sector_view_dominant[sector] = view  # 마지막 값이 아닌, 별도 집계
    # 섹터별 bullish/bearish 카운트
    sector_b: Counter = Counter()
    sector_r: Counter = Counter()
    for h in headlines:
        sector = h.get("sector") or "기타"
        view = h.get("view") or "unknown"
        if view == "bullish":
            sector_b[sector] += 1
        elif view == "bearish":
            sector_r[sector] += 1

    sector_note = ""
    if sector_directional:
        top_sector = sector_directional.most_common(1)[0][0]
        b_cnt = sector_b.get(top_sector, 0)
        r_cnt = sector_r.get(top_sector, 0)
        if b_cnt >= r_cnt:
            sector_note = f"{top_sector} 🟢{b_cnt}건"
        else:
            sector_note = f"{top_sector} 🔴{r_cnt}건"

    # 확신도 가중 뷰 (Phase A 추가)
    conviction_view = get_conviction_weighted_view(headlines)

    return {
        "mood": mood,
        "mood_detail": mood_detail,
        "keyword_changes": keyword_changes,
        "consensus_note": consensus_note,
        "sector_note": sector_note,
        "conviction_dominant": conviction_view["dominant"],
        "conviction_detail": (
            f"🟢{conviction_view['weighted_bullish']} "
            f"⚪{conviction_view['weighted_neutral']} "
            f"🔴{conviction_view['weighted_bearish']}"
        ),
    }


def _group_headlines_by_sector(headlines: list[dict]) -> list[dict]:
    """섹터별 그룹핑. 순서: 시황→매크로→전략→퀀트→개별종목→기타."""
    groups: dict[str, list] = {}
    for h in headlines:
        sector = h.get("sector") or "기타"
        groups.setdefault(sector, []).append(h)

    ordered = []
    for s in _SECTOR_DISPLAY_ORDER:
        if s in groups:
            ordered.append({"sector": s, "headlines": groups[s]})
    # 알 수 없는 섹터 및 기타 처리
    for s, hs in groups.items():
        if s not in _SECTOR_DISPLAY_ORDER:
            ordered.append({"sector": s, "headlines": hs})
    return ordered


def _extract_kst_time(message_date: str) -> str:
    """message_date (UTC 문자열) → HH:MM (KST)."""
    if not message_date:
        return ""
    try:
        dt = datetime.strptime(message_date[:19], "%Y-%m-%d %H:%M:%S")
        kst = dt + timedelta(hours=9)
        return kst.strftime("%H:%M")
    except ValueError:
        return ""


def get_today_image_messages(conn, date: str, channel_map: dict = None) -> list[dict]:
    """오늘의 이미지 메시지 목록 (skipped 상태). 텔레그램 딥링크용."""
    if channel_map is None:
        channel_map = {}
    rows = conn.execute(
        """
        SELECT channel_name, telegram_msg_id, message_date
        FROM messages
        WHERE date(message_date, '+9 hours') = ?
          AND parse_status = 'skipped'
          AND has_image = 1
        ORDER BY message_date
        """,
        (date,),
    ).fetchall()
    result = []
    for r in rows:
        ch_name = r["channel_name"]
        ch_config = channel_map.get(ch_name)
        result.append({
            "channel_name": ch_name,
            "telegram_msg_id": r["telegram_msg_id"] or 0,
            "is_public_channel": ch_config is not None and getattr(ch_config, "is_public", True),
            "message_time": _extract_kst_time(r["message_date"] or ""),
            "display_name": ch_config.display_name if ch_config else ch_name,
        })
    return result


def _count_parse_failed(conn, date: str) -> int:
    """오늘 파싱 실패 메시지 수 (이미지 스킵 제외)."""
    row = conn.execute(
        """
        SELECT COUNT(*) FROM messages
        WHERE date(message_date, '+9 hours') = ?
          AND parse_status = 'failed'
        """,
        (date,),
    ).fetchone()
    return row[0] if row else 0


# ── Phase A 신규 함수 ──────────────────────────────────────────


_CONVICTION_WEIGHT = {"high": 3, "medium": 2, "low": 1}


def get_high_conviction_calls(headlines: list[dict]) -> list[dict]:
    """확신도 high인 메시지만 필터. 다이제스트 강조용."""
    return [
        h for h in headlines
        if h.get("conviction") == "high"
        and h.get("view") in ("bullish", "bearish")
    ]


def get_conviction_weighted_view(headlines: list[dict]) -> dict:
    """확신도 가중 뷰 집계. 단순 카운트 대비 확신도 반영된 균형 제공.

    Returns:
        weighted_bullish, weighted_bearish, weighted_neutral: 가중 합산 점수
        dominant: "강세 확신 우위" / "약세 확신 우위" / "확신 균형" / ""
    """
    w_bullish = w_bearish = w_neutral = 0
    for h in headlines:
        view = h.get("view") or "unknown"
        if view == "unknown":
            continue
        weight = _CONVICTION_WEIGHT.get(h.get("conviction", "low"), 1)
        if view == "bullish":
            w_bullish += weight
        elif view == "bearish":
            w_bearish += weight
        else:
            w_neutral += weight

    total = w_bullish + w_bearish + w_neutral
    if total == 0:
        dominant = ""
    elif w_bullish > w_bearish * 1.5 and w_bullish > w_neutral:
        dominant = "강세 확신 우위"
    elif w_bearish > w_bullish * 1.5 and w_bearish > w_neutral:
        dominant = "약세 확신 우위"
    else:
        dominant = "확신 균형"

    return {
        "weighted_bullish": w_bullish,
        "weighted_bearish": w_bearish,
        "weighted_neutral": w_neutral,
        "dominant": dominant,
    }


def get_emerging_themes(conn, days: int = 3) -> list[dict]:
    """최근 N일간 emerging_topics 집계. 2개+ 채널에서 3회+ 등장 시 '주목 테마'.

    Returns:
        list of {topic, count, channels, first_seen}
    """
    rows = get_messages_range(conn, days)

    topic_info: dict[str, dict] = {}
    for row in rows:
        topics = row.get("emerging_topics") or []
        channel = row.get("channel_name") or ""
        msg_date = row.get("message_date") or ""
        for topic in topics:
            topic = topic.strip()
            if not topic:
                continue
            if topic not in topic_info:
                topic_info[topic] = {
                    "topic": topic,
                    "count": 0,
                    "channels": set(),
                    "first_seen": msg_date,
                }
            topic_info[topic]["count"] += 1
            topic_info[topic]["channels"].add(channel)
            if msg_date < topic_info[topic]["first_seen"]:
                topic_info[topic]["first_seen"] = msg_date

    # 필터: 2개+ 채널 AND 3회+ 등장
    themes = []
    for info in topic_info.values():
        if info["count"] >= 3 and len(info["channels"]) >= 2:
            themes.append({
                "topic": info["topic"],
                "count": info["count"],
                "channels": len(info["channels"]),
                "first_seen": info["first_seen"][:10],
            })
    themes.sort(key=lambda x: x["count"], reverse=True)
    return themes


def get_consensus_minority(data: dict) -> dict:
    """컨센서스 vs 소수파 감지. 70%+ 같은 뷰면 컨센서스, 소수파 명시.

    Returns:
        has_consensus: bool
        consensus_view: "bullish" / "bearish" / "" (합의 뷰)
        consensus_ratio: "5/6" 형식
        majority_analysts: [{name, sector, view}]
        minority_analysts: [{name, sector, view}] — 소수파
        minority_note: "주목: 한지영만 bearish" (다이제스트용)
    """
    by_analyst = data.get("view_divergence", {}).get("by_analyst", [])
    if len(by_analyst) < 3:
        return {
            "has_consensus": False, "consensus_view": "",
            "consensus_ratio": "", "majority_analysts": [],
            "minority_analysts": [], "minority_note": "",
        }

    # 각 애널리스트의 지배적 뷰 결정
    analyst_views = []
    for a in by_analyst:
        b, n, bear = a["bullish"], a["neutral"], a["bearish"]
        if b > bear and b > n:
            dominant = "bullish"
        elif bear > b and bear > n:
            dominant = "bearish"
        else:
            dominant = "neutral"
        analyst_views.append({
            "name": a["name"], "sector": a["sector"], "view": dominant,
        })

    # 뷰별 카운트 (neutral 제외하고 방향성만)
    view_counts = Counter(a["view"] for a in analyst_views if a["view"] != "neutral")
    total_directional = sum(view_counts.values())

    if total_directional < 3:
        return {
            "has_consensus": False, "consensus_view": "",
            "consensus_ratio": "", "majority_analysts": [],
            "minority_analysts": [], "minority_note": "",
        }

    # 70%+ 합의 확인
    consensus_view = ""
    for view, cnt in view_counts.most_common(1):
        if cnt / total_directional >= 0.7:
            consensus_view = view

    if not consensus_view:
        return {
            "has_consensus": False, "consensus_view": "",
            "consensus_ratio": "", "majority_analysts": [],
            "minority_analysts": [], "minority_note": "",
        }

    majority = [a for a in analyst_views if a["view"] == consensus_view]
    minority = [a for a in analyst_views if a["view"] != "neutral" and a["view"] != consensus_view]

    # 소수파 메모
    minority_note = ""
    if minority:
        names = ", ".join(a["name"] for a in minority)
        opp_view = minority[0]["view"]
        view_kr = {"bullish": "강세", "bearish": "약세"}.get(opp_view, opp_view)
        if len(minority) == 1:
            minority_note = f"주목: {names}만 {view_kr}"
        else:
            minority_note = f"주목: {names} {view_kr} 소수 의견"

    return {
        "has_consensus": True,
        "consensus_view": consensus_view,
        "consensus_ratio": f"{len(majority)}/{total_directional}",
        "majority_analysts": majority,
        "minority_analysts": minority,
        "minority_note": minority_note,
    }


