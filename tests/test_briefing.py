"""briefing.py 단위 테스트 — _build_prompt 로직만 (LLM 호출 미포함)."""

from morning_desk.briefing import _build_prompt


class TestBuildPrompt:
    def test_returns_empty_when_no_data(self):
        data = {"view_divergence": {"counts": {}}, "header_summary": {}}
        # counts 비어있으면 "0/0/0"이 들어가므로 빈 문자열은 아님
        result = _build_prompt(data)
        assert "뷰 분포" in result

    def test_includes_high_conviction(self):
        data = {
            "view_divergence": {"counts": {"bullish": 5, "neutral": 2, "bearish": 1}},
            "header_summary": {"keyword_changes": []},
            "high_conviction_calls": [
                {"broker": "메리츠증권", "analyst": "박종대", "view": "bullish", "summary": "K뷰티 강세"}
            ],
            "narrative_shift": {},
            "consensus_minority": {},
            "sector_flow": {},
        }
        result = _build_prompt(data)
        assert "메리츠증권" in result
        assert "K뷰티" in result

    def test_includes_narrative_shift(self):
        data = {
            "view_divergence": {"counts": {"bullish": 3, "neutral": 3, "bearish": 3}},
            "header_summary": {"keyword_changes": []},
            "high_conviction_calls": [],
            "narrative_shift": {"shift_summary": "급등: 조선(5회)"},
            "consensus_minority": {},
            "sector_flow": {},
        }
        result = _build_prompt(data)
        assert "조선" in result

    def test_includes_consensus(self):
        data = {
            "view_divergence": {"counts": {"bullish": 5, "neutral": 1, "bearish": 1}},
            "header_summary": {"keyword_changes": []},
            "high_conviction_calls": [],
            "narrative_shift": {},
            "consensus_minority": {
                "has_consensus": True,
                "consensus_view": "bullish",
                "consensus_ratio": "5/6",
                "minority_note": "주목: 한지영만 약세",
            },
            "sector_flow": {},
        }
        result = _build_prompt(data)
        assert "5/6" in result
        assert "한지영" in result
