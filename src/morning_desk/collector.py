"""텔레그램 공개 채널 웹 프리뷰 기반 메시지 수집.

t.me/s/채널명 페이지를 HTTP로 가져와 HTML 파싱.
Telethon(MTProto) 불필요 — 계정 동결 위험 없음.
"""

import logging
import random
import re
import time
from datetime import datetime, timedelta, timezone

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .config import ChannelConfig, Config
from .db import cleanup_old, get_latest_msg_id, init_db, insert_message

logger = logging.getLogger(__name__)

# 채널 간 랜덤 딜레이 범위 (초)
CHANNEL_DELAY_MIN = 3.0
CHANNEL_DELAY_MAX = 7.0
# 파이프라인 시작 전 랜덤 지연 (초) — 정시 실행 패턴 회피
STARTUP_DELAY_MIN = 0.0
STARTUP_DELAY_MAX = 60.0
# 초기 백필 기간
BACKFILL_DAYS = 7
# 백필 시 최대 페이지네이션 횟수
MAX_BACKFILL_PAGES = 10
# HTTP 요청 타임아웃 (초)
REQUEST_TIMEOUT = 20

BASE_URL = "https://t.me/s"


def _make_session() -> requests.Session:
    """재시도 설정이 포함된 requests 세션."""
    session = requests.Session()
    retry = Retry(total=3, backoff_factor=2, status_forcelist=[500, 502, 503, 504])
    session.mount("https://", HTTPAdapter(max_retries=retry))
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
        "Accept-Language": "ko-KR,ko;q=0.9",
    })
    return session


def _parse_messages(html: str, channel_name: str) -> list[dict]:
    """HTML에서 메시지 목록을 파싱.

    Returns:
        msg_id 오름차순 정렬된 메시지 dict 리스트.
        각 dict 키: msg_id, text, datetime_str, has_image, original_url
    """
    messages = []

    # data-post="채널명/ID" 단위로 메시지 블록 분할
    pattern = rf'data-post="{re.escape(channel_name)}/(\d+)"'
    post_ids = re.findall(pattern, html)

    for post_id in post_ids:
        msg_id = int(post_id)

        # 해당 메시지 블록 범위 추출 (현재 data-post부터 다음 data-post 또는 끝까지)
        block_start = html.find(f'data-post="{channel_name}/{post_id}"')
        if block_start == -1:
            continue

        # 다음 메시지 블록 시작점 찾기
        next_block = html.find('data-post="', block_start + 1)
        block = html[block_start:next_block] if next_block != -1 else html[block_start:]

        # datetime 추출
        dt_match = re.search(r'<time datetime="([^"]+)"', block)
        datetime_str = dt_match.group(1) if dt_match else ""

        # 본문 텍스트 추출
        text_match = re.search(
            r'class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>',
            block,
            re.DOTALL,
        )
        if text_match:
            text_html = text_match.group(1)
            text = _html_to_text(text_html)
        else:
            text = ""

        # 이미지 감지
        has_image = bool(
            re.search(r'tgme_widget_message_photo_wrap', block)
            or re.search(r'tgme_widget_message_document', block)
        )

        # URL 추출 (본문 내 첫 번째 외부 링크)
        url_match = re.search(r'href="(https?://(?!t\.me)[^\s"]+)"', block)
        original_url = url_match.group(1) if url_match else ""

        messages.append({
            "msg_id": msg_id,
            "text": text,
            "datetime_str": datetime_str,
            "has_image": has_image,
            "original_url": original_url,
        })

    # msg_id 오름차순 정렬
    messages.sort(key=lambda m: m["msg_id"])
    return messages


def _html_to_text(html: str) -> str:
    """메시지 HTML을 plain text로 변환."""
    text = re.sub(r'<br\s*/?>', '\n', html)
    text = re.sub(r'<[^>]+>', '', text)
    # HTML 엔티티 디코딩
    text = text.replace('&amp;', '&')
    text = text.replace('&lt;', '<')
    text = text.replace('&gt;', '>')
    text = text.replace('&quot;', '"')
    text = text.replace('&#39;', "'")
    return text.strip()


def _get_before_id(html: str) -> int | None:
    """페이지네이션용 before ID 추출. 없으면 None."""
    match = re.search(r'data-before="(\d+)"', html)
    return int(match.group(1)) if match else None


def collect_all(config: Config) -> dict:
    """모든 채널에서 메시지를 수집하고 DB에 저장. 통계 dict 반환."""
    conn = init_db(config.db_path)
    stats = {"total": 0, "new": 0, "skipped": 0, "errors": 0}
    session = _make_session()

    # 시작 전 랜덤 지연
    startup_delay = random.uniform(STARTUP_DELAY_MIN, STARTUP_DELAY_MAX)
    logger.info("수집 시작 지연: %.0f초", startup_delay)
    time.sleep(startup_delay)

    # 채널 순서 랜덤화
    channels = list(config.channels)
    random.shuffle(channels)

    for ch in channels:
        try:
            ch_stats = _collect_channel(session, conn, ch)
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

        delay = random.uniform(CHANNEL_DELAY_MIN, CHANNEL_DELAY_MAX)
        time.sleep(delay)

    deleted = cleanup_old(conn, config.rolling_days)
    if deleted:
        logger.info("오래된 메시지 %d건 삭제 (보존: %d일)", deleted, config.rolling_days)

    conn.close()
    return stats


def _collect_channel(
    session: requests.Session,
    conn,
    ch: ChannelConfig,
) -> dict:
    """단일 채널 수집. 증분(최신 msg_id 이후) 또는 초기 백필."""
    stats = {"total": 0, "new": 0, "skipped": 0}

    latest_id = get_latest_msg_id(conn, ch.name)

    if latest_id is None:
        # 첫 실행: 7일치 백필 (페이지네이션)
        cutoff = datetime.now(timezone.utc) - timedelta(days=BACKFILL_DAYS)
        messages = _fetch_with_pagination(session, ch.name, cutoff=cutoff)
        logger.info("[%s] 초기 백필: %d건", ch.display_name, len(messages))
    else:
        # 증분 수집: 최신 페이지에서 latest_id 이후만
        messages = _fetch_page(session, ch.name)
        messages = [m for m in messages if m["msg_id"] > latest_id]

    for msg in messages:
        if not msg["text"] and not msg["has_image"]:
            continue

        stats["total"] += 1

        # datetime 파싱 (ISO 8601 → YYYY-MM-DD HH:MM:SS)
        message_date = _parse_datetime(msg["datetime_str"])

        inserted = insert_message(conn, {
            "telegram_msg_id": msg["msg_id"],
            "channel_name": ch.name,
            "original_text": msg["text"],
            "original_url": msg["original_url"],
            "has_image": msg["has_image"],
            "message_date": message_date,
        })

        if inserted:
            stats["new"] += 1
        else:
            stats["skipped"] += 1

    return stats


def _fetch_page(
    session: requests.Session,
    channel_name: str,
    before_id: int | None = None,
) -> list[dict]:
    """단일 페이지 요청 및 파싱. 실패 시 빈 리스트 반환."""
    url = f"{BASE_URL}/{channel_name}"
    if before_id:
        url += f"?before={before_id}"

    try:
        resp = session.get(url, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        return _parse_messages(resp.text, channel_name)
    except requests.RequestException as e:
        logger.error("페이지 요청 실패 (채널: %s, before: %s): %s", channel_name, before_id, e)
        return []


def _fetch_with_pagination(
    session: requests.Session,
    channel_name: str,
    cutoff: datetime,
) -> list[dict]:
    """백필용 페이지네이션. cutoff 이후 메시지를 모두 수집."""
    all_messages: dict[int, dict] = {}

    before_id = None
    for page in range(MAX_BACKFILL_PAGES):
        messages = _fetch_page(session, channel_name, before_id)
        if not messages:
            break

        reached_cutoff = False
        for msg in messages:
            dt = _parse_datetime_utc(msg["datetime_str"])
            if dt and dt < cutoff:
                reached_cutoff = True
                continue
            all_messages[msg["msg_id"]] = msg

        if reached_cutoff:
            break

        # 다음 페이지
        url = f"{BASE_URL}/{channel_name}"
        if before_id:
            url += f"?before={before_id}"
        try:
            resp = session.get(url, timeout=REQUEST_TIMEOUT)
            new_before = _get_before_id(resp.text)
        except requests.RequestException:
            break

        if not new_before or new_before == before_id:
            break
        before_id = new_before

        # 페이지 간 딜레이
        time.sleep(random.uniform(1.0, 3.0))

    result = list(all_messages.values())
    result.sort(key=lambda m: m["msg_id"])
    return result


def _parse_datetime(dt_str: str) -> str:
    """ISO 8601 datetime → 'YYYY-MM-DD HH:MM:SS' (UTC)."""
    if not dt_str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    try:
        dt = datetime.fromisoformat(dt_str)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _parse_datetime_utc(dt_str: str) -> datetime | None:
    """ISO 8601 datetime → datetime 객체 (비교용)."""
    if not dt_str:
        return None
    try:
        return datetime.fromisoformat(dt_str)
    except ValueError:
        return None
