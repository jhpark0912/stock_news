"""narrative.py 단위 테스트."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from morning_desk.db import init_db, insert_message, update_parsed
from morning_desk.narrative import (
    _cosine_similarity,
    detect_narrative_shift,
    detect_sector_flow,
)


@pytest.fixture
def conn():
    c = init_db(":memory:")
    yield c
    c.close()


def _kst_now_utc() -> str:
    kst_now = datetime.now(timezone.utc) + timedelta(hours=9)
    utc_dt = kst_now - timedelta(hours=9)
    return utc_dt.strftime("%Y-%m-%d %H:%M:%S")


def _days_ago_utc(days: int) -> str:
    kst_now = datetime.now(timezone.utc) + timedelta(hours=9)
    target = kst_now - timedelta(days=days)
    utc_dt = target - timedelta(hours=9)
    return utc_dt.strftime("%Y-%m-%d %H:%M:%S")


def _insert(conn, msg_id, channel, keywords, sector="시황", days_ago=0):
    msg_date = _days_ago_utc(days_ago) if days_ago else _kst_now_utc()
    insert_message(conn, {
        "telegram_msg_id": msg_id,
        "channel_name": channel,
        "original_text": "테스트",
        "original_url": "",
        "has_image": False,
        "message_date": msg_date,
    })
    rows = conn.execute(
        "SELECT id FROM messages WHERE telegram_msg_id=? AND channel_name=?",
        (msg_id, channel),
    ).fetchone()
    update_parsed(conn, rows["id"], {
        "broker": "테스트증권", "analyst": "테스트", "sector": sector,
        "tickers": "[]", "keywords": json.dumps(keywords, ensure_ascii=False),
        "view": "bullish", "conviction": "medium",
        "hedging_detected": False, "action_specificity": "general_commentary",
        "emerging_topics": "[]", "summary": "테스트 요약",
        "content_hash": f"hash_{msg_id}_{channel}", "parse_status": "success",
    })


class TestCosimeSimilarity:
    def test_identical_vectors(self):
        a = {"반도체": 3, "AI": 2}
        b = {"반도체": 3, "AI": 2}
        assert _cosine_similarity(a, b) == pytest.approx(1.0)

    def test_orthogonal_vectors(self):
        a = {"반도체": 3, "AI": 0}
        b = {"반도체": 0, "AI": 3}
        assert _cosine_similarity(a, b) == pytest.approx(0.0)

    def test_empty_vectors(self):
        assert _cosine_similarity({}, {}) == 1.0

    def test_partial_overlap(self):
        a = {"반도체": 3, "AI": 1}
        b = {"반도체": 1, "조선": 3}
        sim = _cosine_similarity(a, b)
        assert 0 < sim < 1


class TestDetectNarrativeShift:
    def test_returns_structure(self, conn):
        result = detect_narrative_shift(conn, days=7)
        for key in ("cosine_sim", "is_shift", "surging", "fading", "shift_summary"):
            assert key in result

    def test_no_shift_when_consistent(self, conn):
        # 7일간 동일 키워드
        for day in range(7):
            _insert(conn, day * 10 + 1, "ch1", ["반도체", "AI"], days_ago=day)
            _insert(conn, day * 10 + 2, "ch2", ["반도체", "AI"], days_ago=day)
        result = detect_narrative_shift(conn, days=7)
        assert result["is_shift"] is False

    def test_surging_detected(self, conn):
        # 과거: 반도체만
        for day in range(1, 7):
            _insert(conn, day * 10, "ch1", ["반도체"], days_ago=day)
        # 오늘: 조선 급등
        for i in range(5):
            _insert(conn, 100 + i, f"ch{i}", ["조선"], days_ago=0)
        result = detect_narrative_shift(conn, days=7)
        surging_kws = [s["keyword"] for s in result["surging"]]
        assert "조선" in surging_kws


class TestDetectSectorFlow:
    def test_returns_structure(self, conn):
        result = detect_sector_flow(conn, days=7)
        for key in ("dates", "sectors", "alerts"):
            assert key in result

    def test_concentration_alert(self, conn):
        # 오늘 시황 메시지만 5개 (100%)
        for i in range(5):
            _insert(conn, 200 + i, f"ch{i}", ["금리"], sector="시황", days_ago=0)
        # 과거에는 다양한 섹터
        _insert(conn, 300, "ch1", ["반도체"], sector="전략", days_ago=1)
        _insert(conn, 301, "ch2", ["AI"], sector="퀀트", days_ago=1)
        result = detect_sector_flow(conn, days=7)
        alert_sectors = [a["sector"] for a in result["alerts"]]
        assert "시황" in alert_sectors
