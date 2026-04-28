"""notifier.py 단위 테스트 — escape_md2 + 다이제스트 포맷 테스트."""

import pytest

from morning_desk.config import ChannelConfig, Config
from morning_desk.notifier import (
    escape_md2,
    filter_and_format_for_digest,
    format_digest,
    truncate_words,
    MAX_MSG_LENGTH,
)


class TestEscapeMd2:
    """escape_md2 — MarkdownV2 특수문자 이스케이프."""

    def test_dot_escaped(self):
        assert escape_md2("POSCO홀딩스.") == r"POSCO홀딩스\."

    def test_parentheses_escaped(self):
        assert escape_md2("(7일)") == r"\(7일\)"

    def test_percentage_escaped(self):
        assert escape_md2("4.5%") == r"4\.5%"

    def test_hyphen_escaped(self):
        assert escape_md2("SK하이닉스-우") == r"SK하이닉스\-우"

    def test_exclamation_escaped(self):
        assert escape_md2("매수!") == r"매수\!"

    def test_underscore_escaped(self):
        assert escape_md2("test_value") == r"test\_value"

    def test_asterisk_escaped(self):
        assert escape_md2("3*2") == r"3\*2"

    def test_korean_not_changed(self):
        # 한글은 이스케이프 불필요
        text = "삼성전자"
        assert escape_md2(text) == text

    def test_empty_string(self):
        assert escape_md2("") == ""

    def test_number_with_dot(self):
        assert escape_md2("3.2조") == r"3\.2조"

    def test_multiple_special_chars(self):
        result = escape_md2("수익률(YTD): +15.3%")
        assert "\\(" in result
        assert "\\." in result
        assert "\\+" in result

    def test_emoji_passthrough(self):
        # 이모지는 그대로 통과
        assert escape_md2("🟢") == "🟢"

    def test_already_escaped_backslash(self):
        # 백슬래시 자체도 이스케이프
        assert "\\\\" in escape_md2("a\\b")


def _make_config() -> Config:
    """테스트용 Config 생성."""
    return Config(
        bot_token="", bot_target_chat_id="",
        channels=[
            ChannelConfig(name="meritz", display_name="메리츠증권 리서치", category="종합"),
            ChannelConfig(name="kiwoom", display_name="키움증권 한지영", category="전략"),
            ChannelConfig(name="ehdwl", display_name="미래에셋증권 서상영", category="시황"),
        ],
        llm_model="", gemini_api_key="",
        output_path="", auto_open=False, timezone="Asia/Seoul",
        rolling_days=7, db_path="",
    )


class TestTruncateWords:
    def test_short_text_unchanged(self):
        assert truncate_words("짧은 텍스트", 40) == "짧은 텍스트"

    def test_long_text_cut_at_word_boundary(self):
        text = "This is a somewhat longer sentence that exceeds the limit"
        result = truncate_words(text, 30)
        assert len(result) <= 30
        assert not result.endswith(" ")

    def test_korean_no_space(self):
        text = "가나다라마바사아자차카타파하가나다라마바사아자차카타파하가나다라마바사아자차카타파하"
        result = truncate_words(text, 20)
        assert len(result) == 20


class TestFilterAndFormatForDigest:
    def test_unknown_view_excluded(self):
        headlines = [
            {"broker": "A증권", "analyst": "김", "view": "unknown",
             "summary": "테스트", "sector": "시황", "channel_name": "ch1"},
        ]
        channel_map = {}
        lines, neutral, excluded = filter_and_format_for_digest(headlines, channel_map)
        assert len(lines) == 0
        assert excluded == 1

    def test_empty_broker_excluded(self):
        headlines = [
            {"broker": "", "analyst": "김", "view": "bullish",
             "summary": "테스트", "sector": "시황", "channel_name": "ch1"},
        ]
        lines, _, excluded = filter_and_format_for_digest(headlines, {})
        assert excluded == 1

    def test_bullish_before_bearish(self):
        headlines = [
            {"broker": "A증권", "analyst": "김", "view": "bearish",
             "summary": "하락", "sector": "시황", "channel_name": "ch1"},
            {"broker": "B증권", "analyst": "이", "view": "bullish",
             "summary": "상승", "sector": "전략", "channel_name": "ch2"},
        ]
        lines, _, _ = filter_and_format_for_digest(headlines, {})
        assert "🟢" in lines[0]
        assert "🔴" in lines[1]

    def test_neutral_count_only(self):
        headlines = [
            {"broker": "A증권", "analyst": "김", "view": "neutral",
             "summary": "중립", "sector": "시황", "channel_name": "ch1"},
            {"broker": "B증권", "analyst": "이", "view": "neutral",
             "summary": "중립2", "sector": "전략", "channel_name": "ch2"},
        ]
        lines, neutral, _ = filter_and_format_for_digest(headlines, {})
        assert neutral == 2
        # 중립은 카운트 요약 한 줄만
        assert any("중립 2건" in line for line in lines)

    def test_name_fallback_to_display_name(self):
        headlines = [
            {"broker": "미래에셋증권", "analyst": "", "view": "bullish",
             "summary": "시황", "sector": "시황", "channel_name": "ehdwl"},
        ]
        channel_map = {"ehdwl": ChannelConfig(name="ehdwl", display_name="미래에셋증권 서상영", category="시황")}
        lines, _, _ = filter_and_format_for_digest(headlines, channel_map)
        assert "미래에셋증권 서상영" in lines[0]

    def test_parse_failed_added_to_excluded(self):
        _, _, excluded = filter_and_format_for_digest([], {}, parse_failed_count=5)
        assert excluded == 5


class TestFormatDigest:
    def _make_data(self, headlines=None, bullish=3, neutral=2, bearish=1):
        return {
            "today": "2026-04-22",
            "total_messages": bullish + neutral + bearish,
            "total_channels": 5,
            "parse_failed_count": 0,
            "view_divergence": {
                "counts": {"bullish": bullish, "neutral": neutral, "bearish": bearish, "unknown": 0},
                "by_broker": [],
            },
            "keyword_trend": {
                "dates": ["2026-04-16", "2026-04-17", "2026-04-18", "2026-04-19",
                          "2026-04-20", "2026-04-21", "2026-04-22"],
                "trend": {"반도체": [1, 2, 3, 2, 1, 2, 4], "AI": [0, 1, 1, 2, 3, 2, 1]},
            },
            "consensus_speed": {
                "upgrades": [{"ticker": "삼성전자", "count": 3}],
                "downgrades": [{"ticker": "현대차", "count": 2}],
            },
            "headlines": headlines or [
                {"broker": "메리츠증권", "analyst": "박종대", "view": "bullish",
                 "summary": "K뷰티 유럽 모멘텀", "sector": "개별종목",
                 "channel_name": "meritz", "original_url": ""},
                {"broker": "키움증권", "analyst": "한지영", "view": "bearish",
                 "summary": "단기 조정 경고", "sector": "전략",
                 "channel_name": "kiwoom", "original_url": ""},
            ],
        }

    def test_returns_string(self):
        result = format_digest(self._make_data(), _make_config())
        assert isinstance(result, str)

    def test_within_telegram_limit(self):
        result = format_digest(self._make_data(), _make_config())
        assert len(result) <= MAX_MSG_LENGTH

    def test_contains_header(self):
        result = format_digest(self._make_data(), _make_config())
        assert "Morning Desk" in result

    def test_contains_view_section(self):
        result = format_digest(self._make_data(), _make_config())
        assert "뷰 분포" in result

    def test_contains_headlines_section(self):
        result = format_digest(self._make_data(), _make_config())
        assert "한 줄 뷰" in result

    def test_special_chars_in_analyst_name_escaped(self):
        data = self._make_data(headlines=[
            {"broker": "A증권", "analyst": "김.홍길동", "view": "bullish",
             "summary": "테스트 (내용)", "sector": "시황",
             "channel_name": "ch", "original_url": ""},
        ])
        result = format_digest(data, _make_config())
        assert "Morning Desk" in result

    def test_many_neutral_compressed(self):
        many = [
            {"broker": f"증권{i}", "analyst": f"애널{i}", "view": "neutral",
             "summary": f"요약{i}", "sector": "시황",
             "channel_name": f"ch{i}", "original_url": ""}
            for i in range(20)
        ]
        result = format_digest(self._make_data(headlines=many), _make_config())
        # neutral은 모두 카운트 요약으로 압축되므로 길이 제한 내
        assert len(result) <= MAX_MSG_LENGTH
        assert "중립" in result
