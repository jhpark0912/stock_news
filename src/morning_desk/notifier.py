"""텔레그램 봇 다이제스트 발송."""

import logging
import re

import requests

from .config import Config

logger = logging.getLogger(__name__)

MAX_MSG_LENGTH = 4096
MAX_HEADLINES = 7  # 한 줄 뷰 카드 최대 표시 수

VIEW_EMOJI = {
    "bullish": "🟢",
    "bearish": "🔴",
    "neutral": "⚪",
    "unknown": "⬜",
}


def escape_md2(text: str) -> str:
    """MarkdownV2 특수문자 이스케이프.

    주의: 구조 마크업(*bold*, _italic_ 등)에는 적용하면 안 된다.
    동적으로 삽입되는 값(종목명, 숫자, 애널리스트명)에만 적용할 것.
    """
    return re.sub(r"([_*\[\]()~`>#+=|{}.!\\-])", r"\\\1", text)


def format_digest(data: dict) -> str:
    """대시보드 데이터를 MarkdownV2 텍스트로 포맷."""
    today = data.get("today", "")
    total_msgs = data.get("total_messages", 0)
    total_channels = data.get("total_channels", 0)
    parse_failed = data.get("parse_failed_count", 0)

    lines = []

    # 헤더
    lines.append(f"🌅 *Morning Desk* · {escape_md2(today)}")
    lines.append("━━━━━━━━━━━━━━━━━━")
    lines.append(
        f"오늘 {escape_md2(str(total_msgs))}개 메시지 / {escape_md2(str(total_channels))}개 채널"
    )
    lines.append("")

    # 뷰 분포
    div = data.get("view_divergence", {})
    counts = div.get("counts", {})
    bullish = counts.get("bullish", 0)
    neutral = counts.get("neutral", 0)
    bearish = counts.get("bearish", 0)
    lines.append("📊 *뷰 분포*")
    b = escape_md2(str(bullish))
    n = escape_md2(str(neutral))
    r = escape_md2(str(bearish))
    lines.append(f"🟢 {b}  ⚪ {n}  🔴 {r}")
    lines.append("")

    # 키워드 트렌드
    trend_data = data.get("keyword_trend", {})
    trend = trend_data.get("trend", {})
    dates = trend_data.get("dates", [])
    if trend and len(dates) >= 2:
        lines.append("🔥 *키워드 \\(어제 대비\\)*")
        for kw, counts_list in list(trend.items())[:5]:
            today_cnt = counts_list[-1] if counts_list else 0
            yesterday_cnt = counts_list[-2] if len(counts_list) >= 2 else 0
            if today_cnt > yesterday_cnt + 1:
                arrow = "↑↑"
            elif today_cnt > yesterday_cnt:
                arrow = "↑"
            elif today_cnt < yesterday_cnt:
                arrow = "↓"
            else:
                arrow = "—"
            lines.append(f"{escape_md2(kw)} {escape_md2(arrow)}")
        lines.append("")

    # 컨센서스 속도
    consensus = data.get("consensus_speed", {})
    upgrades = consensus.get("upgrades", [])
    downgrades = consensus.get("downgrades", [])
    if upgrades or downgrades:
        lines.append("⚡ *컨센서스 가속 \\(7일\\)*")
        if upgrades:
            up_text = ", ".join(escape_md2(u["ticker"]) for u in upgrades[:5])
            lines.append(f"↑ {up_text}")
        if downgrades:
            dn_text = ", ".join(escape_md2(d["ticker"]) for d in downgrades[:5])
            lines.append(f"↓ {dn_text}")
        lines.append("")

    # 오늘의 한 줄 뷰
    headlines = data.get("headlines", [])
    lines.append("📌 *오늘의 한 줄 뷰*")
    shown = headlines[:MAX_HEADLINES]
    for h in shown:
        broker = escape_md2(h.get("broker") or h.get("channel_name", ""))
        analyst = escape_md2(h.get("analyst", ""))
        view_emoji = VIEW_EMOJI.get(h.get("view", "unknown"), "⬜")
        summary = escape_md2(h.get("summary", "")[:40])
        name = f"{broker} {analyst}".strip() if analyst else broker
        lines.append(f"• {name} {view_emoji} {summary}")

    remaining = len(headlines) - len(shown)
    if remaining > 0:
        lines.append(f"\\.\\.\\. 외 {escape_md2(str(remaining))}건")

    if parse_failed > 0:
        lines.append(f"⚠️ 파싱 실패 {escape_md2(str(parse_failed))}건")

    lines.append("")
    lines.append("💻 상세는 PC dashboard\\.html")

    msg = "\n".join(lines)

    # 길이 초과 시 한 줄 뷰 축소
    if len(msg) > MAX_MSG_LENGTH:
        logger.warning("다이제스트 길이 초과 (%d자), 한 줄 뷰 5건으로 제한", len(msg))
        return _trim_headlines(data, max_headlines=5)

    return msg


def _trim_headlines(data: dict, max_headlines: int) -> str:
    """MAX_HEADLINES를 줄여서 재포맷."""
    trimmed = {**data, "headlines": data.get("headlines", [])[:max_headlines]}
    # 재귀 방지: 직접 잘라낸 데이터로 재포맷
    global MAX_HEADLINES
    old = MAX_HEADLINES
    MAX_HEADLINES = max_headlines
    result = format_digest(trimmed)
    MAX_HEADLINES = old
    return result


def send_digest(bot_token: str, chat_id: str, text: str) -> dict:
    """텔레그램 봇 API로 다이제스트 발송."""
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    resp = requests.post(
        url,
        json={
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "MarkdownV2",
        },
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()


def notify(config: Config, data: dict) -> None:
    """다이제스트 포맷 후 봇 발송."""
    text = format_digest(data)
    logger.debug("다이제스트 길이: %d자", len(text))
    result = send_digest(config.bot_token, config.bot_target_chat_id, text)
    if not result.get("ok"):
        logger.error("발송 실패: %s", result)
    else:
        msg_id = result.get("result", {}).get("message_id")
        logger.info("다이제스트 발송 성공 (message_id=%s)", msg_id)
