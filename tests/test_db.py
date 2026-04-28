"""db.py 단위 테스트 — in-memory SQLite 사용."""

import json

import pytest

from morning_desk.db import (
    check_content_hash,
    cleanup_old,
    get_channel_stats,
    get_latest_msg_id,
    get_messages_range,
    get_pending_messages,
    init_db,
    insert_message,
    update_parsed,
)


@pytest.fixture
def conn():
    """in-memory SQLite 연결."""
    c = init_db(":memory:")
    yield c
    c.close()


def _sample(msg_id=1, channel="test_ch", text="테스트 메시지"):
    return {
        "telegram_msg_id": msg_id,
        "channel_name": channel,
        "original_text": text,
        "original_url": "",
        "has_image": False,
        "message_date": "2026-04-22 00:00:00",
    }


class TestInsertMessage:
    def test_insert_returns_true(self, conn):
        assert insert_message(conn, _sample()) is True

    def test_duplicate_returns_false(self, conn):
        insert_message(conn, _sample())
        assert insert_message(conn, _sample()) is False

    def test_different_channel_not_duplicate(self, conn):
        insert_message(conn, _sample(channel="ch1"))
        assert insert_message(conn, _sample(channel="ch2")) is True


class TestGetLatestMsgId:
    def test_returns_none_when_empty(self, conn):
        assert get_latest_msg_id(conn, "no_channel") is None

    def test_returns_max_id(self, conn):
        insert_message(conn, _sample(msg_id=10))
        insert_message(conn, _sample(msg_id=20))
        insert_message(conn, _sample(msg_id=5))
        assert get_latest_msg_id(conn, "test_ch") == 20


class TestGetPendingMessages:
    def test_returns_pending(self, conn):
        insert_message(conn, _sample())
        rows = get_pending_messages(conn)
        assert len(rows) == 1
        assert rows[0]["parse_status"] == "pending"

    def test_success_not_included(self, conn):
        insert_message(conn, _sample())
        rows = get_pending_messages(conn)
        update_parsed(conn, rows[0]["id"], {
            "broker": "테스트증권", "analyst": "홍길동", "sector": "시황",
            "tickers": json.dumps([]), "keywords": json.dumps(["반도체"]),
            "view": "bullish", "conviction": "medium",
            "hedging_detected": False, "action_specificity": "general_commentary",
            "emerging_topics": "[]", "summary": "테스트 요약",
            "content_hash": "abc123", "parse_status": "success",
        })
        assert get_pending_messages(conn) == []


class TestCleanupOld:
    def test_deletes_old_messages(self, conn):
        conn.execute(
            "INSERT INTO messages (telegram_msg_id, channel_name, parse_status, message_date) "
            "VALUES (999, 'old_ch', 'success', '2020-01-01 00:00:00')"
        )
        conn.commit()
        deleted = cleanup_old(conn, days=7)
        assert deleted >= 1

    def test_keeps_recent_messages(self, conn):
        insert_message(conn, _sample())
        deleted = cleanup_old(conn, days=7)
        assert deleted == 0


class TestCheckContentHash:
    def test_returns_false_when_not_exists(self, conn):
        assert check_content_hash(conn, "nonexistent_hash") is False

    def test_returns_true_after_insert(self, conn):
        insert_message(conn, _sample())
        rows = get_pending_messages(conn)
        update_parsed(conn, rows[0]["id"], {
            "broker": "A", "analyst": "B", "sector": "시황",
            "tickers": "[]", "keywords": "[]",
            "view": "neutral", "conviction": "low",
            "hedging_detected": False, "action_specificity": "general_commentary",
            "emerging_topics": "[]", "summary": "요약",
            "content_hash": "hash_xyz", "parse_status": "success",
        })
        assert check_content_hash(conn, "hash_xyz") is True
