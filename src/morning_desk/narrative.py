"""내러티브 전환 감지 — 키워드 분포 변화·속도·섹터 관심 흐름."""

import math
from collections import Counter
from datetime import datetime, timedelta, timezone

from .db import get_messages_range


def detect_narrative_shift(conn, days: int = 7) -> dict:
    """오늘 키워드 분포 vs 이전 평균 비교. 전환 이벤트 감지.

    Returns:
        cosine_sim: 오늘 vs 6일 평균 코사인 유사도 (0~1)
        is_shift: cosine_sim < 0.7 → 내러티브 전환 플래그
        surging: [{keyword, today, avg, velocity}] — 급등 키워드 (2배 초과)
        fading: [keyword] — 퇴장 키워드 (오늘 0, 이전 2회+ 평균)
        shift_summary: 전환 요약 문자열 (없으면 빈 문자열)
    """
    rows = get_messages_range(conn, days)
    kst_now = datetime.now(timezone.utc) + timedelta(hours=9)
    today_str = kst_now.strftime("%Y-%m-%d")

    # 날짜별 키워드 카운트
    daily_counts: dict[str, Counter] = {}
    for i in range(days):
        day = (kst_now - timedelta(days=days - 1 - i)).strftime("%Y-%m-%d")
        daily_counts[day] = Counter()

    for row in rows:
        msg_date = row.get("message_date", "")
        if not msg_date:
            continue
        try:
            dt = datetime.strptime(msg_date[:19], "%Y-%m-%d %H:%M:%S")
            kst_date = (dt + timedelta(hours=9)).strftime("%Y-%m-%d")
        except ValueError:
            continue
        if kst_date not in daily_counts:
            continue
        for kw in row.get("keywords", []):
            daily_counts[kst_date][kw] += 1

    today_counts = daily_counts.get(today_str, Counter())
    past_days = [d for d in sorted(daily_counts.keys()) if d != today_str]

    # 과거 평균 벡터
    past_avg: Counter = Counter()
    for d in past_days:
        past_avg.update(daily_counts[d])
    n_past = len(past_days) or 1
    avg_vec = {kw: cnt / n_past for kw, cnt in past_avg.items()}

    # 코사인 유사도
    cosine_sim = _cosine_similarity(today_counts, avg_vec)
    is_shift = cosine_sim < 0.7

    # 급등 키워드: 오늘 > 평균 * 2 (최소 평균 1회 이상)
    surging = []
    for kw, today_cnt in today_counts.items():
        avg = avg_vec.get(kw, 0)
        if avg >= 1 and today_cnt > avg * 2:
            surging.append({
                "keyword": kw,
                "today": today_cnt,
                "avg": round(avg, 1),
                "velocity": round(today_cnt / avg, 1),
            })
        elif avg == 0 and today_cnt >= 3:
            # 완전 신규이면서 3회 이상
            surging.append({
                "keyword": kw,
                "today": today_cnt,
                "avg": 0,
                "velocity": float("inf"),
            })
    surging.sort(key=lambda x: x["today"], reverse=True)
    surging = surging[:5]

    # 퇴장 키워드: 이전 평균 2회+ → 오늘 0
    fading = [
        kw for kw, avg in avg_vec.items()
        if avg >= 2 and today_counts.get(kw, 0) == 0
    ]
    fading.sort(key=lambda kw: avg_vec[kw], reverse=True)
    fading = fading[:5]

    # 전환 요약 문자열 생성
    shift_summary = _build_shift_summary(is_shift, surging, fading)

    return {
        "cosine_sim": round(cosine_sim, 3),
        "is_shift": is_shift,
        "surging": surging,
        "fading": fading,
        "shift_summary": shift_summary,
    }


def detect_sector_flow(conn, days: int = 7) -> dict:
    """섹터별 메시지 비중 일별 추적. 관심 집중/이탈 감지.

    Returns:
        dates: [YYYY-MM-DD, ...]
        sectors: {sector: [share_day0, ...]} — 비중 (0~1)
        alerts: [{sector, type, today_share}] — 집중(>0.3) 또는 이탈(<0.1)
    """
    rows = get_messages_range(conn, days)
    kst_now = datetime.now(timezone.utc) + timedelta(hours=9)

    # 날짜별 섹터 카운트
    daily_sector: dict[str, Counter] = {}
    for i in range(days):
        day = (kst_now - timedelta(days=days - 1 - i)).strftime("%Y-%m-%d")
        daily_sector[day] = Counter()

    for row in rows:
        msg_date = row.get("message_date", "")
        if not msg_date:
            continue
        try:
            dt = datetime.strptime(msg_date[:19], "%Y-%m-%d %H:%M:%S")
            kst_date = (dt + timedelta(hours=9)).strftime("%Y-%m-%d")
        except ValueError:
            continue
        if kst_date not in daily_sector:
            continue
        sector = row.get("sector") or "기타"
        daily_sector[kst_date][sector] += 1

    dates = sorted(daily_sector.keys())
    all_sectors = set()
    for dc in daily_sector.values():
        all_sectors.update(dc.keys())

    sectors: dict[str, list[float]] = {}
    for sector in all_sectors:
        shares = []
        for d in dates:
            total = sum(daily_sector[d].values())
            share = daily_sector[d].get(sector, 0) / total if total > 0 else 0
            shares.append(round(share, 3))
        sectors[sector] = shares

    # 오늘 알림: 비중 30%+ 또는 10% 미만 (과거 평균 15%+ 였는데)
    today_str = dates[-1] if dates else ""
    alerts = []
    for sector, shares in sectors.items():
        if not shares:
            continue
        today_share = shares[-1]
        past_avg = sum(shares[:-1]) / len(shares[:-1]) if len(shares) > 1 else 0
        if today_share >= 0.3:
            alerts.append({"sector": sector, "type": "집중", "today_share": today_share})
        elif today_share < 0.1 and past_avg >= 0.15:
            alerts.append({"sector": sector, "type": "이탈", "today_share": today_share})

    return {
        "dates": dates,
        "sectors": sectors,
        "alerts": alerts,
    }


def _cosine_similarity(vec_a: Counter | dict, vec_b: dict) -> float:
    """두 벡터 간 코사인 유사도. 키워드를 차원으로 사용."""
    all_keys = set(vec_a.keys()) | set(vec_b.keys())
    if not all_keys:
        return 1.0  # 둘 다 비어있으면 동일 취급

    dot = sum(vec_a.get(k, 0) * vec_b.get(k, 0) for k in all_keys)
    mag_a = math.sqrt(sum(vec_a.get(k, 0) ** 2 for k in all_keys))
    mag_b = math.sqrt(sum(vec_b.get(k, 0) ** 2 for k in all_keys))

    if mag_a == 0 or mag_b == 0:
        return 0.0
    return dot / (mag_a * mag_b)


def _build_shift_summary(is_shift: bool, surging: list[dict], fading: list[str]) -> str:
    """전환 요약 한 줄 문자열."""
    if not is_shift and not surging:
        return ""

    parts = []
    if surging:
        top = surging[:3]
        kw_parts = [f"{s['keyword']}({s['today']}회)" for s in top]
        parts.append(f"급등: {', '.join(kw_parts)}")
    if fading:
        parts.append(f"퇴장: {', '.join(fading[:3])}")
    if is_shift and not parts:
        parts.append("키워드 분포 전환 감지")

    return " / ".join(parts)
