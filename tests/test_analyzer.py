"""analyzer.py 단위 테스트 — fixture 데이터 사용."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from morning_desk.db import init_db, insert_message, update_parsed
from morning_desk.analyzer import (
    get_today_headlines,
    get_view_divergence,
    get_keyword_trend,
    get_consensus_speed,
)


@pytest.fixture
def conn():
    c = init_db(":memory:")
    yield c
    c.close()


def _kst_today() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=9)).strftime("%Y-%m-%d")


def _kst_now_utc() -> str:
    """KST 오늘을 UTC로 변환한 datetime 문자열 (DB 저장용)."""
    kst_now = datetime.now(timezone.utc) + timedelta(hours=9)
    utc_dt = kst_now - timedelta(hours=9)
    return utc_dt.strftime("%Y-%m-%d %H:%M:%S")


def _insert_parsed(conn, msg_id, channel, broker, analyst, view, sector, keywords, tickers="[]"):
    insert_message(conn, {
        "telegram_msg_id": msg_id,
        "channel_name": channel,
        "original_text": "테스트",
        "original_url": "",
        "has_image": False,
        "message_date": _kst_now_utc(),
    })
    rows = conn.execute(
        "SELECT id FROM messages WHERE telegram_msg_id=? AND channel_name=?",
        (msg_id, channel),
    ).fetchone()
    update_parsed(conn, rows["id"], {
        "broker": broker,
        "analyst": analyst,
        "sector": sector,
        "tickers": tickers,
        "keywords": json.dumps(keywords, ensure_ascii=False),
        "view": view,
        "summary": f"{broker} 테스트 요약",
        "content_hash": f"hash_{msg_id}",
        "parse_status": "success",
    })


class TestGetTodayHeadlines:
    def test_returns_todays_messages(self, conn):
        _insert_parsed(conn, 1, "ch1", "메리츠", "박종대", "bullish", "전략", ["K뷰티"])
        _insert_parsed(conn, 2, "ch2", "키움", "한지영", "bearish", "시황", ["반도체"])
        today = _kst_today()
        headlines = get_today_headlines(conn, today)
        assert len(headlines) == 2

    def test_all_required_fields_present(self, conn):
        _insert_parsed(conn, 1, "ch1", "메리츠", "박종대", "bullish", "전략", ["K뷰티"])
        today = _kst_today()
        h = get_today_headlines(conn, today)[0]
        for field in ("broker", "analyst", "view", "summary", "channel_name"):
            assert field in h

    def test_empty_when_no_messages(self, conn):
        assert get_today_headlines(conn, _kst_today()) == []


class TestGetViewDivergence:
    def test_counts_views(self, conn):
        _insert_parsed(conn, 1, "ch1", "A", "a", "bullish", "시황", ["X"])
        _insert_parsed(conn, 2, "ch2", "B", "b", "bullish", "시황", ["Y"])
        _insert_parsed(conn, 3, "ch3", "C", "c", "bearish", "시황", ["Z"])
        result = get_view_divergence(conn, _kst_today())
        assert result["counts"]["bullish"] == 2
        assert result["counts"]["bearish"] == 1
        assert result["counts"]["neutral"] == 0

    def test_by_broker_contains_entries(self, conn):
        _insert_parsed(conn, 1, "ch1", "메리츠", "박종대", "bullish", "시황", ["X"])
        result = get_view_divergence(conn, _kst_today())
        assert any(b["broker"] == "메리츠" for b in result["by_broker"])


class TestGetKeywordTrend:
    def test_returns_trend_structure(self, conn):
        _insert_parsed(conn, 1, "ch1", "A", "a", "bullish", "전략", ["반도체", "AI"])
        result = get_keyword_trend(conn, days=7)
        assert "dates" in result
        assert "trend" in result
        assert len(result["dates"]) == 7

    def test_keyword_appears_in_trend(self, conn):
        _insert_parsed(conn, 1, "ch1", "A", "a", "bullish", "전략", ["반도체"])
        result = get_keyword_trend(conn, days=7)
        assert "반도체" in result["trend"]

    def test_trend_values_are_counts(self, conn):
        _insert_parsed(conn, 1, "ch1", "A", "a", "bullish", "전략", ["반도체"])
        _insert_parsed(conn, 2, "ch2", "B", "b", "neutral", "전략", ["반도체"])
        result = get_keyword_trend(conn, days=7)
        assert sum(result["trend"]["반도체"]) == 2


class TestGetConsensusSpeed:
    def test_upgrades_from_quant_bullish(self, conn):
        _insert_parsed(
            conn, 1, "ch1", "미래에셋", "퀀트팀", "bullish", "퀀트",
            ["AI"], tickers=json.dumps(["삼성전자"])
        )
        result = get_consensus_speed(conn, days=7)
        tickers = [u["ticker"] for u in result["upgrades"]]
        assert "삼성전자" in tickers

    def test_non_quant_not_counted(self, conn):
        _insert_parsed(
            conn, 1, "ch1", "메리츠", "박종대", "bullish", "전략",
            ["K뷰티"], tickers=json.dumps(["에이피알"])
        )
        result = get_consensus_speed(conn, days=7)
        assert result["upgrades"] == []
