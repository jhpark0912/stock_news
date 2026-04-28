"""텔레그램 봇 다이제스트 발송."""

import logging
import re
import socket
from collections import Counter

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .config import ChannelConfig, Config
from .utils.name_format import format_analyst_name

logger = logging.getLogger(__name__)

MAX_MSG_LENGTH = 4096

VIEW_EMOJI = {
    "bullish": "🟢",
    "bearish": "🔴",
    "neutral": "⚪",
    "unknown": "⬜",
}

# 뷰 정렬 우선순위 (낮을수록 먼저)
_VIEW_ORDER = {"bullish": 0, "bearish": 1, "neutral": 2, "unknown": 3}
# 섹터 정렬 우선순위
_SECTOR_ORDER = {"시황": 0, "매크로": 1, "전략": 2, "퀀트": 3, "개별종목": 4}
# 방향성 뷰 최대 표시 개수
_DIRECTIONAL_MAX = 10


def escape_md2(text: str) -> str:
    """MarkdownV2 특수문자 이스케이프.

    주의: 구조 마크업(*bold*, _italic_ 등)에는 적용하면 안 된다.
    동적으로 삽입되는 값(종목명, 숫자, 애널리스트명)에만 적용할 것.
    """
    return re.sub(r"([_*\[\]()~`>#+=|{}.!\\-])", r"\\\1", text)


def truncate_words(text: str, max_len: int = 40) -> str:
    """단어 경계 기준으로 텍스트를 max_len 이하로 절단."""
    if len(text) <= max_len:
        return text
    # max_len 위치에서 마지막 공백 찾기
    cut = text[:max_len].rfind(" ")
    if cut <= 0:
        # 공백이 없으면 (한국어 등) 그냥 max_len에서 자르기
        return text[:max_len]
    return text[:cut]


def filter_and_format_for_digest(
    headlines: list[dict],
    channel_map: dict[str, ChannelConfig],
    parse_failed_count: int = 0,
) -> tuple[list[str], int, int]:
    """D1+D2+D3 통합: 헤드라인 필터링·정렬·포맷.

    Returns:
        (formatted_lines, neutral_count, total_excluded)
        - formatted_lines: 방향성 뷰 헤드라인 문자열 리스트
        - neutral_count: 중립 메시지 수 (섹터별 카운트용)
        - total_excluded: 파싱 실패 취급 메시지 수
    """
    directional = []  # (sort_key, formatted_line)
    neutral_sectors: Counter = Counter()
    excluded = 0

    for h in headlines:
        view = h.get("view", "unknown")
        broker = h.get("broker", "").strip()
        analyst = h.get("analyst", "").strip()
        sector = h.get("sector", "")
        summary = h.get("summary", "")
        channel_name = h.get("channel_name", "")

        # 필터링: view=unknown 또는 broker 비어있으면 파싱 실패 취급
        if view == "unknown" or not broker:
            excluded += 1
            continue

        # 이름 표시 폴백 (공통 유틸)
        name = format_analyst_name(analyst, broker, sector, channel_name, channel_map, include_broker=True)
        if name is None:
            excluded += 1
            continue

        # neutral은 카운트만
        if view == "neutral":
            neutral_sectors[sector or "기타"] += 1
            continue

        # 방향성 뷰 포맷 (확신도 강조: high → 이모지 반복)
        emoji = VIEW_EMOJI.get(view, "⬜")
        conviction = h.get("conviction", "low")
        if conviction == "high":
            emoji = emoji * 3  # 🟢🟢🟢 or 🔴🔴🔴
        elif conviction == "medium":
            emoji = emoji * 2
        truncated = truncate_words(summary, 40)
        line = f"• {escape_md2(name)} {emoji} {escape_md2(truncated)}"
        sort_key = (_VIEW_ORDER.get(view, 9), _SECTOR_ORDER.get(sector, 9))
        directional.append((sort_key, line))

    # 정렬: 뷰 우선 → 섹터 우선
    directional.sort(key=lambda x: x[0])

    # 상위 N개만
    formatted = [line for _, line in directional[:_DIRECTIONAL_MAX]]

    if len(directional) > _DIRECTIONAL_MAX:
        omitted = len(directional) - _DIRECTIONAL_MAX
        formatted.append(f"  _\\.\\.\\. 외 {escape_md2(str(omitted))}건_")

    total_excluded = excluded + parse_failed_count
    neutral_count = sum(neutral_sectors.values())

    # 중립 요약 라인
    if neutral_count > 0:
        sector_parts = ", ".join(
            f"{escape_md2(s)} {escape_md2(str(c))}"
            for s, c in neutral_sectors.most_common()
        )
        formatted.append(f"⚪ 중립 {escape_md2(str(neutral_count))}건 \\({sector_parts}\\)")

    return formatted, neutral_count, total_excluded


def format_digest(data: dict, config: Config) -> str:
    """대시보드 데이터를 MarkdownV2 텍스트로 포맷."""
    today = data.get("today", "")
    total_msgs = data.get("total_messages", 0)
    total_channels = data.get("total_channels", 0)
    parse_failed = data.get("parse_failed_count", 0)

    # 채널 매핑 구축
    channel_map = {ch.name: ch for ch in config.channels}

    lines = []

    # B-3: Morning Brief (LLM 합성 최상단)
    morning_brief = data.get("morning_brief", "")
    if morning_brief:
        lines.append(f"🧠 _{escape_md2(morning_brief)}_")
        lines.append("")
    else:
        # 폴백: 기존 한마디 로직
        header_summary = data.get("header_summary", {})
        mood = header_summary.get("mood", "")
        consensus_note = header_summary.get("consensus_note", "")
        sector_note = header_summary.get("sector_note", "")
        if mood:
            parts = [escape_md2(mood)]
            if sector_note:
                parts.append(escape_md2(sector_note))
            elif consensus_note:
                parts.append(escape_md2(consensus_note))
            one_liner = " · ".join(parts)
            lines.append(f"💬 _{one_liner}_")
            lines.append("")

    header_summary = data.get("header_summary", {})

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

    # 확신도 가중 뷰
    conviction_dominant = header_summary.get("conviction_dominant", "")
    conviction_detail = header_summary.get("conviction_detail", "")
    if conviction_dominant:
        lines.append(
            f"확신 가중: {escape_md2(conviction_detail)} → _{escape_md2(conviction_dominant)}_"
        )
    lines.append("")

    # 확신도 높은 콜 하이라이트
    high_calls = data.get("high_conviction_calls", [])
    if high_calls:
        lines.append("🎯 *확신도 높은 의견*")
        for hc in high_calls[:5]:
            hc_name = format_analyst_name(
                hc.get("analyst", ""), hc.get("broker", ""),
                hc.get("sector", ""), hc.get("channel_name", ""),
                channel_map, include_broker=True,
            ) or escape_md2(hc.get("broker", ""))
            hc_emoji = VIEW_EMOJI.get(hc.get("view", ""), "⬜")
            hc_summary = truncate_words(hc.get("summary", ""), 35)
            lines.append(f"• {escape_md2(hc_name)} {hc_emoji}{hc_emoji}{hc_emoji} {escape_md2(hc_summary)}")
        lines.append("")

    # 신규 테마 레이더
    emerging = data.get("emerging_themes", [])
    if emerging:
        lines.append("🛸 *신규 테마 감지*")
        theme_parts = []
        for et in emerging[:5]:
            theme_parts.append(
                f"{escape_md2(et['topic'])} "
                f"\\({escape_md2(str(et['count']))}회/{escape_md2(str(et['channels']))}채널\\)"
            )
        lines.append(", ".join(theme_parts))
        lines.append("")

    # B-1: 내러티브 전환 (급등/퇴장 키워드)
    narrative = data.get("narrative_shift", {})
    if narrative.get("shift_summary"):
        lines.append("📡 *내러티브 전환*")
        lines.append(escape_md2(narrative["shift_summary"]))
        lines.append("")

    # B-2: 컨센서스 vs 소수파
    cm = data.get("consensus_minority", {})
    if cm.get("has_consensus"):
        view_emoji = {"bullish": "🟢", "bearish": "🔴"}.get(cm["consensus_view"], "⚪")
        lines.append(
            f"🤝 컨센서스 {view_emoji} "
            f"{escape_md2(cm['consensus_ratio'])}명"
        )
        if cm.get("minority_note"):
            lines.append(f"  _{escape_md2(cm['minority_note'])}_")
        lines.append("")

    # D4: 키워드 트렌드 — 명시적 숫자 표기
    kw_changes = header_summary.get("keyword_changes", [])
    if kw_changes:
        lines.append("🔥 *키워드 \\(6일 평균 대비\\)*")
        for item in kw_changes:
            kw = item["keyword"]
            today_cnt = item["today"]
            avg = item["avg"]
            change = item["change"]
            sign = "\\+" if change >= 0 else ""
            lines.append(
                f"{escape_md2(kw)} {escape_md2(str(today_cnt))}회 "
                f"\\({sign}{escape_md2(str(change))}회 vs 평균 {escape_md2(str(avg))}회\\)"
            )
        lines.append("")

    # 퀀트 종목 언급 빈도
    consensus = data.get("consensus_speed", {})
    top_mentions = consensus.get("top_mentions", [])
    if top_mentions:
        lines.append("⚡ *퀀트 종목 언급 \\(7일\\)*")
        mention_text = ", ".join(
            f"{escape_md2(m['ticker'])}\\({escape_md2(str(m['count']))}\\)"
            for m in top_mentions[:7]
        )
        lines.append(mention_text)
        lines.append("")

    # 오늘의 한 줄 뷰 — 필터링·정렬·포맷 통합
    headlines = data.get("headlines", [])
    formatted, neutral_count, total_excluded = filter_and_format_for_digest(
        headlines, channel_map, parse_failed,
    )

    lines.append("📌 *오늘의 한 줄 뷰*")
    lines.extend(formatted)

    if total_excluded > 0:
        lines.append(f"⚠️ 파싱 실패 {escape_md2(str(total_excluded))}건")

    lines.append("")
    lines.append("💻 상세는 PC dashboard\\.html")

    return "\n".join(lines)


def _split_message(text: str) -> list[str]:
    """텔레그램 메시지 길이 제한(4096자)에 맞춰 줄 단위로 분할."""
    if len(text) <= MAX_MSG_LENGTH:
        return [text]

    parts = []
    current_lines = []
    current_len = 0

    for line in text.split("\n"):
        line_len = len(line) + 1  # +1 for newline
        if current_len + line_len > MAX_MSG_LENGTH and current_lines:
            parts.append("\n".join(current_lines))
            current_lines = []
            current_len = 0
        current_lines.append(line)
        current_len += line_len

    if current_lines:
        parts.append("\n".join(current_lines))

    return parts


def _make_session() -> requests.Session:
    """IPv4 강제 + 재시도 설정 세션."""
    # IPv6 우선 시도로 인한 타임아웃 방지: IPv4만 사용
    orig_getaddrinfo = socket.getaddrinfo

    def ipv4_only(host, port, family=0, *args, **kwargs):
        return orig_getaddrinfo(host, port, socket.AF_INET, *args, **kwargs)

    socket.getaddrinfo = ipv4_only

    session = requests.Session()
    retry = Retry(total=3, backoff_factor=1, status_forcelist=[500, 502, 503, 504])
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def send_digest(bot_token: str, chat_id: str, text: str) -> dict:
    """텔레그램 봇 API로 다이제스트 발송."""
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    session = _make_session()
    resp = session.post(
        url,
        json={
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "MarkdownV2",
        },
        timeout=30,
    )
    if not resp.ok:
        # 토큰 노출 방지: URL 대신 상태코드와 응답 본문만 로깅
        body = resp.text[:500]
        logger.error("Bot API 발송 실패 (HTTP %d): %s", resp.status_code, body)
        return {"ok": False, "error_code": resp.status_code, "description": body}
    return resp.json()


def notify(config: Config, data: dict) -> None:
    """다이제스트 포맷 후 봇 발송. 길이 초과 시 분할 발송."""
    text = format_digest(data, config)
    parts = _split_message(text)
    logger.debug("다이제스트 길이: %d자 → %d건 발송", len(text), len(parts))

    for i, part in enumerate(parts):
        result = send_digest(config.bot_token, config.bot_target_chat_id, part)
        if not result.get("ok"):
            logger.error("발송 실패 (%d/%d): %s", i + 1, len(parts), result)
        else:
            msg_id = result.get("result", {}).get("message_id")
            logger.info("다이제스트 발송 성공 (%d/%d, message_id=%s)", i + 1, len(parts), msg_id)
