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
    get_ticker_view_stats,
    get_header_summary,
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
        "conviction": "medium",
        "hedging_detected": False,
        "action_specificity": "general_commentary",
        "emerging_topics": "[]",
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
        for field in ("broker", "analyst", "view", "summary", "channel_name",
                      "message_time", "analyst_display", "telegram_msg_id",
                      "is_public_channel", "original_text"):
            assert field in h

    def test_message_time_is_hhmm(self, conn):
        _insert_parsed(conn, 1, "ch1", "메리츠", "박종대", "bullish", "전략", ["K뷰티"])
        today = _kst_today()
        h = get_today_headlines(conn, today)[0]
        assert len(h["message_time"]) == 5 or h["message_time"] == ""
        if h["message_time"]:
            assert h["message_time"][2] == ":"

    def test_analyst_display_with_channel_map(self, conn):
        _insert_parsed(conn, 1, "ch1", "메리츠", "박종대", "bullish", "전략", ["K뷰티"])
        today = _kst_today()
        h = get_today_headlines(conn, today, channel_map={})[0]
        assert h["analyst_display"] == "박종대 (전략)"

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

    def test_by_analyst_contains_entries(self, conn):
        _insert_parsed(conn, 1, "ch1", "메리츠", "박종대", "bullish", "전략", ["X"])
        result = get_view_divergence(conn, _kst_today())
        assert any(b["name"] == "박종대" for b in result["by_analyst"])

    def test_by_analyst_aggregates_same_analyst(self, conn):
        _insert_parsed(conn, 1, "ch1", "메리츠", "박종대", "bullish", "전략", ["X"])
        _insert_parsed(conn, 2, "ch1", "메리츠", "박종대", "neutral", "전략", ["Y"])
        result = get_view_divergence(conn, _kst_today())
        entries = [b for b in result["by_analyst"] if b["name"] == "박종대"]
        assert len(entries) == 1
        assert entries[0]["bullish"] == 1
        assert entries[0]["neutral"] == 1

    def test_by_analyst_excludes_empty_broker(self, conn):
        _insert_parsed(conn, 1, "ch1", "", "", "bullish", "시황", ["X"])
        result = get_view_divergence(conn, _kst_today())
        assert result["by_analyst"] == []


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
    def test_quant_ticker_counted(self, conn):
        _insert_parsed(
            conn, 1, "ch1", "미래에셋", "퀀트팀", "bullish", "퀀트",
            ["AI"], tickers=json.dumps(["삼성전자"])
        )
        result = get_consensus_speed(conn, days=7)
        tickers = [m["ticker"] for m in result["top_mentions"]]
        assert "삼성전자" in tickers

    def test_non_quant_not_counted(self, conn):
        _insert_parsed(
            conn, 1, "ch1", "메리츠", "박종대", "bullish", "전략",
            ["K뷰티"], tickers=json.dumps(["에이피알"])
        )
        result = get_consensus_speed(conn, days=7)
        assert result["top_mentions"] == []


class TestGetHeaderSummary:
    def _make_data(self, bullish=3, neutral=5, bearish=1, trend=None, by_analyst=None):
        return {
            "view_divergence": {
                "counts": {"bullish": bullish, "neutral": neutral, "bearish": bearish, "unknown": 0},
                "by_analyst": by_analyst or [],
            },
            "keyword_trend": trend or {"dates": [], "trend": {}},
        }

    def test_returns_required_keys(self):
        result = get_header_summary(self._make_data())
        for key in ("mood", "mood_detail", "keyword_changes", "consensus_note", "sector_note"):
            assert key in result

    def test_mood_bullish_dominant(self):
        result = get_header_summary(self._make_data(bullish=10, neutral=2, bearish=0))
        assert result["mood"] == "강세 우세"

    def test_mood_bearish_dominant(self):
        result = get_header_summary(self._make_data(bullish=0, neutral=2, bearish=10))
        assert result["mood"] == "약세 우세"

    def test_mood_neutral_dominant(self):
        result = get_header_summary(self._make_data(bullish=1, neutral=10, bearish=1))
        assert result["mood"] == "중립 우세"

    def test_consensus_note_bullish(self):
        analysts = [
            {"name": f"a{i}", "sector": "시황", "bullish": 2, "neutral": 0, "bearish": 0}
            for i in range(8)
        ] + [
            {"name": "z", "sector": "시황", "bullish": 0, "neutral": 1, "bearish": 0}
        ]
        result = get_header_summary(self._make_data(by_analyst=analysts))
        assert "강세 동조" in result["consensus_note"]

    def test_keyword_changes_sorted_by_abs_change(self):
        trend = {
            "dates": [f"2026-04-{i:02d}" for i in range(16, 23)],
            "trend": {
                "반도체": [1, 1, 1, 1, 1, 1, 5],  # change = 5 - 1 = +4
                "AI":    [3, 3, 3, 3, 3, 3, 1],  # change = 1 - 3 = -2
            },
        }
        result = get_header_summary(self._make_data(trend=trend))
        assert result["keyword_changes"][0]["keyword"] == "반도체"

    def test_sector_note_from_headlines(self):
        data = self._make_data(bullish=3, neutral=1, bearish=0)
        data["headlines"] = [
            {"sector": "개별종목", "view": "bullish"},
            {"sector": "개별종목", "view": "bullish"},
            {"sector": "개별종목", "view": "bullish"},
            {"sector": "시황", "view": "neutral"},
        ]
        result = get_header_summary(data)
        assert "개별종목" in result["sector_note"]
        assert "🟢" in result["sector_note"]


class TestGetTickerViewStats:
    def test_returns_structure(self, conn):
        result = get_ticker_view_stats(conn, days=7)
        for key in ("block_positive", "block_negative", "block_divergence", "block_neutral", "has_divergence", "total_count"):
            assert key in result

    def test_single_mention_excluded(self, conn):
        _insert_parsed(
            conn, 1, "ch1", "메리츠", "박종대", "bullish", "전략",
            [], tickers=json.dumps(["에이피알"])
        )
        result = get_ticker_view_stats(conn, days=7)
        assert result["total_count"] == 0

    def test_two_mentions_included(self, conn):
        _insert_parsed(
            conn, 1, "ch1", "메리츠", "박종대", "bullish", "전략",
            [], tickers=json.dumps(["삼성전자"])
        )
        _insert_parsed(
            conn, 2, "ch2", "키움", "한지영", "bullish", "시황",
            [], tickers=json.dumps(["삼성전자"])
        )
        result = get_ticker_view_stats(conn, days=7)
        all_tickers = (
            result["block_positive"] + result["block_negative"] +
            result["block_divergence"] + result["block_neutral"]
        )
        assert any(t["ticker"] == "삼성전자" for t in all_tickers)

    def test_divergence_detected(self, conn):
        _insert_parsed(
            conn, 1, "ch1", "메리츠", "박종대", "bullish", "전략",
            [], tickers=json.dumps(["SK하이닉스"])
        )
        _insert_parsed(
            conn, 2, "ch2", "키움", "한지영", "bearish", "시황",
            [], tickers=json.dumps(["SK하이닉스"])
        )
        result = get_ticker_view_stats(conn, days=7)
        assert result["has_divergence"] is True
        assert any(t["ticker"] == "SK하이닉스" for t in result["block_divergence"])

    def test_consensus_positive(self, conn):
        # bullish 2, neutral 0, bearish 0 → 긍정 합의
        _insert_parsed(conn, 1, "ch1", "메리츠", "박종대", "bullish", "전략", [], tickers=json.dumps(["오리온"]))
        _insert_parsed(conn, 2, "ch2", "키움", "한지영", "bullish", "시황", [], tickers=json.dumps(["오리온"]))
        result = get_ticker_view_stats(conn, days=7)
        assert any(t["ticker"] == "오리온" for t in result["block_positive"])

    def test_neutral_dominant(self, conn):
        # neutral만 → 중립 우세
        _insert_parsed(conn, 1, "ch1", "메리츠", "박종대", "neutral", "전략", [], tickers=json.dumps(["애플"]))
        _insert_parsed(conn, 2, "ch2", "키움", "한지영", "neutral", "시황", [], tickers=json.dumps(["애플"]))
        result = get_ticker_view_stats(conn, days=7)
        assert any(t["ticker"] == "애플" for t in result["block_neutral"])

    def test_unknown_view_excluded(self, conn):
        _insert_parsed(conn, 1, "ch1", "", "", "unknown", "시황", [], tickers=json.dumps(["테슬라"]))
        _insert_parsed(conn, 2, "ch2", "키움", "한지영", "unknown", "시황", [], tickers=json.dumps(["테슬라"]))
        result = get_ticker_view_stats(conn, days=7)
        assert result["total_count"] == 0
