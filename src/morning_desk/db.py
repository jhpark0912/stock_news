"""SQLite 스키마 및 쿼리 모음."""

import json
import sqlite3


def init_db(db_path: str) -> sqlite3.Connection:
    """DB 초기화 및 연결 반환. 테이블/인덱스가 없으면 생성."""
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    _create_schema(conn)
    return conn


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS messages (
            id                INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_msg_id   INTEGER NOT NULL,
            channel_name      TEXT    NOT NULL,
            broker            TEXT,
            analyst           TEXT,
            sector            TEXT,
            tickers           TEXT,           -- JSON array
            keywords          TEXT,           -- JSON array
            view              TEXT,           -- bullish / bearish / neutral / unknown
            summary           TEXT,
            original_text     TEXT,
            original_url      TEXT,
            has_image         BOOLEAN DEFAULT FALSE,
            parse_status      TEXT    DEFAULT 'pending',  -- pending / success / failed
            content_hash      TEXT,
            message_date      DATETIME,
            collected_at      DATETIME DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(telegram_msg_id, channel_name)
        );

        CREATE INDEX IF NOT EXISTS idx_message_date   ON messages(message_date);
        CREATE INDEX IF NOT EXISTS idx_channel        ON messages(channel_name);
        CREATE INDEX IF NOT EXISTS idx_content_hash   ON messages(content_hash);
        CREATE INDEX IF NOT EXISTS idx_parse_status   ON messages(parse_status);
    """)
    conn.commit()


def insert_message(conn: sqlite3.Connection, data: dict) -> bool:
    """메시지 삽입. 이미 존재하면 False 반환."""
    sql = """
        INSERT OR IGNORE INTO messages
            (telegram_msg_id, channel_name, original_text, original_url,
             has_image, parse_status, message_date)
        VALUES (:telegram_msg_id, :channel_name, :original_text, :original_url,
                :has_image, 'pending', :message_date)
    """
    cur = conn.execute(sql, data)
    conn.commit()
    return cur.rowcount > 0


def update_parsed(conn: sqlite3.Connection, msg_id: int, parsed: dict) -> None:
    """파싱 결과를 메시지 레코드에 업데이트."""
    sql = """
        UPDATE messages SET
            broker       = :broker,
            analyst      = :analyst,
            sector       = :sector,
            tickers      = :tickers,
            keywords     = :keywords,
            view         = :view,
            summary      = :summary,
            content_hash = :content_hash,
            parse_status = :parse_status
        WHERE id = :id
    """
    conn.execute(sql, {**parsed, "id": msg_id})
    conn.commit()


def get_latest_msg_id(conn: sqlite3.Connection, channel_name: str) -> int | None:
    """채널의 가장 최신 telegram_msg_id 반환. 없으면 None."""
    row = conn.execute(
        "SELECT MAX(telegram_msg_id) FROM messages WHERE channel_name = ?",
        (channel_name,),
    ).fetchone()
    return row[0] if row and row[0] is not None else None


def get_pending_messages(conn: sqlite3.Connection) -> list[dict]:
    """파싱 대기 중인 메시지 목록 반환."""
    rows = conn.execute(
        "SELECT * FROM messages WHERE parse_status = 'pending' ORDER BY message_date",
    ).fetchall()
    return [dict(r) for r in rows]


def get_messages_by_date(conn: sqlite3.Connection, date: str) -> list[dict]:
    """특정 날짜(YYYY-MM-DD, KST)의 메시지 반환."""
    rows = conn.execute(
        """
        SELECT * FROM messages
        WHERE date(message_date, '+9 hours') = ?
          AND parse_status = 'success'
        ORDER BY message_date
        """,
        (date,),
    ).fetchall()
    return [_row_to_dict(r) for r in rows]


def get_messages_range(conn: sqlite3.Connection, days: int = 7) -> list[dict]:
    """최근 N일간의 메시지 반환 (parse_status=success만)."""
    rows = conn.execute(
        """
        SELECT * FROM messages
        WHERE message_date >= datetime('now', ? || ' days')
          AND parse_status = 'success'
        ORDER BY message_date DESC
        """,
        (f"-{days}",),
    ).fetchall()
    return [_row_to_dict(r) for r in rows]


def check_content_hash(conn: sqlite3.Connection, hash_val: str) -> bool:
    """동일 content_hash가 이미 존재하면 True."""
    row = conn.execute(
        "SELECT 1 FROM messages WHERE content_hash = ? AND parse_status = 'success'",
        (hash_val,),
    ).fetchone()
    return row is not None


def cleanup_old(conn: sqlite3.Connection, days: int = 7) -> int:
    """N일 이전 메시지 삭제. 삭제된 행 수 반환."""
    cur = conn.execute(
        "DELETE FROM messages WHERE message_date < datetime('now', ? || ' days')",
        (f"-{days}",),
    )
    conn.commit()
    return cur.rowcount


def get_channel_stats(conn: sqlite3.Connection, days: int = 7) -> list[dict]:
    """채널별 최근 N일 메시지 수 + 마지막 수신 시각."""
    rows = conn.execute(
        """
        SELECT
            channel_name,
            COUNT(*) AS msg_count,
            MAX(message_date) AS last_message_at
        FROM messages
        WHERE message_date >= datetime('now', ? || ' days')
        GROUP BY channel_name
        ORDER BY msg_count DESC
        """,
        (f"-{days}",),
    ).fetchall()
    return [dict(r) for r in rows]


def _row_to_dict(row: sqlite3.Row) -> dict:
    """sqlite3.Row → dict, JSON 컬럼은 파싱."""
    d = dict(row)
    for col in ("tickers", "keywords"):
        if d.get(col):
            try:
                d[col] = json.loads(d[col])
            except (json.JSONDecodeError, TypeError):
                d[col] = []
        else:
            d[col] = []
    return d
