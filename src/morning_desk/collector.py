"""Telethon을 이용한 텔레그램 채널 메시지 수집."""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from telethon import TelegramClient
from telethon.errors import FloodWaitError
from telethon.tl.types import MessageMediaDocument, MessageMediaPhoto

from .config import ChannelConfig, Config
from .db import cleanup_old, get_latest_msg_id, init_db, insert_message

logger = logging.getLogger(__name__)

# 채널 간 딜레이 (FloodWait 예방)
CHANNEL_DELAY = 2.0
# 초기 백필 기간
BACKFILL_DAYS = 7


async def collect_all(config: Config) -> dict:
    """모든 채널에서 메시지를 수집하고 DB에 저장. 통계 dict 반환."""
    conn = init_db(config.db_path)
    stats = {"total": 0, "new": 0, "skipped": 0, "errors": 0}

    client = TelegramClient(
        config.session_file,
        config.api_id,
        config.api_hash,
    )

    async with client:
        for ch in config.channels:
            try:
                ch_stats = await _collect_channel(client, conn, ch)
                stats["total"] += ch_stats["total"]
                stats["new"] += ch_stats["new"]
                stats["skipped"] += ch_stats["skipped"]
                logger.info(
                    "[%s] 수집 완료: 신규 %d건 / 전체 %d건",
                    ch.display_name, ch_stats["new"], ch_stats["total"],
                )
            except Exception as e:
                logger.error("[%s] 수집 실패: %s", ch.display_name, e)
                stats["errors"] += 1

            await asyncio.sleep(CHANNEL_DELAY)

    deleted = cleanup_old(conn, config.rolling_days)
    if deleted:
        logger.info("오래된 메시지 %d건 삭제 (보존: %d일)", deleted, config.rolling_days)

    conn.close()
    return stats


async def _collect_channel(client: TelegramClient, conn, ch: ChannelConfig) -> dict:
    """단일 채널 수집. 증분(최신 msg_id 이후) 또는 초기 백필."""
    stats = {"total": 0, "new": 0, "skipped": 0}

    latest_id = get_latest_msg_id(conn, ch.name)

    if latest_id is None:
        # 첫 실행: 최근 BACKFILL_DAYS일치 수집
        offset_date = datetime.now(timezone.utc) - timedelta(days=BACKFILL_DAYS)
        messages = await _fetch_with_backoff(
            client, ch.name, min_id=0, offset_date=offset_date
        )
        logger.info("[%s] 초기 백필: %d건", ch.display_name, len(messages))
    else:
        # 증분 수집: 마지막 저장 ID 이후
        messages = await _fetch_with_backoff(client, ch.name, min_id=latest_id)

    for msg in messages:
        if not msg.text and not msg.media:
            continue

        stats["total"] += 1
        has_image = isinstance(msg.media, (MessageMediaPhoto, MessageMediaDocument))
        original_url = _extract_url(msg.text or "")

        inserted = insert_message(conn, {
            "telegram_msg_id": msg.id,
            "channel_name": ch.name,
            "original_text": msg.text or "",
            "original_url": original_url,
            "has_image": has_image,
            "message_date": msg.date.strftime("%Y-%m-%d %H:%M:%S"),
        })

        if inserted:
            stats["new"] += 1
        else:
            stats["skipped"] += 1

    return stats


async def _fetch_with_backoff(
    client: TelegramClient,
    channel: str,
    min_id: int = 0,
    offset_date: datetime | None = None,
    limit: int = 200,
) -> list:
    """FloodWaitError 발생 시 자동 대기 후 재시도."""
    try:
        kwargs = {"limit": limit}
        if min_id:
            kwargs["min_id"] = min_id
        if offset_date:
            kwargs["offset_date"] = offset_date
        return await client.get_messages(channel, **kwargs)
    except FloodWaitError as e:
        wait = e.seconds + 5
        logger.warning("FloodWait: %d초 대기 후 재시도 (채널: %s)", wait, channel)
        await asyncio.sleep(wait)
        return await _fetch_with_backoff(client, channel, min_id, offset_date, limit)
    except Exception as e:
        logger.error("메시지 조회 실패 (채널: %s): %s", channel, e)
        return []


def _extract_url(text: str) -> str:
    """텍스트에서 첫 번째 URL 추출."""
    import re
    m = re.search(r"https?://\S+", text)
    return m.group(0) if m else ""
