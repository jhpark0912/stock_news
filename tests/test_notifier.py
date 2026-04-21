"""notifier.py 단위 테스트 — escape_md2 집중 테스트."""

import pytest

from morning_desk.notifier import escape_md2, format_digest, MAX_MSG_LENGTH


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
                {"broker": "메리츠", "analyst": "박종대", "view": "bullish",
                 "summary": "K뷰티 유럽 모멘텀", "channel_name": "meritz", "original_url": ""},
                {"broker": "키움", "analyst": "한지영", "view": "bearish",
                 "summary": "단기 조정 경고", "channel_name": "kiwoom", "original_url": ""},
            ],
        }

    def test_returns_string(self):
        result = format_digest(self._make_data())
        assert isinstance(result, str)

    def test_within_telegram_limit(self):
        result = format_digest(self._make_data())
        assert len(result) <= MAX_MSG_LENGTH

    def test_contains_header(self):
        result = format_digest(self._make_data())
        assert "Morning Desk" in result

    def test_contains_view_section(self):
        result = format_digest(self._make_data())
        assert "뷰 분포" in result

    def test_contains_headlines_section(self):
        result = format_digest(self._make_data())
        assert "한 줄 뷰" in result

    def test_special_chars_in_analyst_name_escaped(self):
        data = self._make_data(headlines=[
            {"broker": "A증권", "analyst": "김.홍길동", "view": "bullish",
             "summary": "테스트 (내용)", "channel_name": "ch", "original_url": ""},
        ])
        result = format_digest(data)
        # 마크업 에러 없이 포맷되어야 함
        assert "Morning Desk" in result

    def test_many_headlines_truncated(self):
        many = [
            {"broker": f"증권{i}", "analyst": f"애널{i}", "view": "neutral",
             "summary": f"요약{i}", "channel_name": f"ch{i}", "original_url": ""}
            for i in range(20)
        ]
        result = format_digest(self._make_data(headlines=many))
        assert len(result) <= MAX_MSG_LENGTH
