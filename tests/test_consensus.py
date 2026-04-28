"""consensus/minority (analyzer.get_consensus_minority) 단위 테스트."""

from morning_desk.analyzer import get_consensus_minority


def _make_data(by_analyst):
    return {
        "view_divergence": {"by_analyst": by_analyst, "counts": {}},
    }


class TestGetConsensusMinority:
    def test_no_consensus_with_few_analysts(self):
        data = _make_data([
            {"name": "A", "sector": "시황", "bullish": 2, "neutral": 0, "bearish": 0},
            {"name": "B", "sector": "시황", "bullish": 0, "neutral": 0, "bearish": 2},
        ])
        result = get_consensus_minority(data)
        assert result["has_consensus"] is False

    def test_consensus_bullish(self):
        analysts = [
            {"name": f"a{i}", "sector": "시황", "bullish": 2, "neutral": 0, "bearish": 0}
            for i in range(5)
        ] + [
            {"name": "minority_guy", "sector": "전략", "bullish": 0, "neutral": 0, "bearish": 2},
        ]
        result = get_consensus_minority(_make_data(analysts))
        assert result["has_consensus"] is True
        assert result["consensus_view"] == "bullish"
        assert "5/6" == result["consensus_ratio"]
        assert len(result["minority_analysts"]) == 1
        assert result["minority_analysts"][0]["name"] == "minority_guy"
        assert "minority_guy" in result["minority_note"]

    def test_consensus_bearish(self):
        analysts = [
            {"name": f"b{i}", "sector": "시황", "bullish": 0, "neutral": 0, "bearish": 3}
            for i in range(4)
        ] + [
            {"name": "bull_guy", "sector": "전략", "bullish": 3, "neutral": 0, "bearish": 0},
        ]
        result = get_consensus_minority(_make_data(analysts))
        assert result["has_consensus"] is True
        assert result["consensus_view"] == "bearish"

    def test_no_consensus_when_split(self):
        analysts = [
            {"name": "a", "sector": "시황", "bullish": 2, "neutral": 0, "bearish": 0},
            {"name": "b", "sector": "시황", "bullish": 2, "neutral": 0, "bearish": 0},
            {"name": "c", "sector": "전략", "bullish": 0, "neutral": 0, "bearish": 2},
            {"name": "d", "sector": "전략", "bullish": 0, "neutral": 0, "bearish": 2},
        ]
        result = get_consensus_minority(_make_data(analysts))
        assert result["has_consensus"] is False

    def test_neutral_only_no_consensus(self):
        analysts = [
            {"name": f"n{i}", "sector": "시황", "bullish": 0, "neutral": 5, "bearish": 0}
            for i in range(5)
        ]
        result = get_consensus_minority(_make_data(analysts))
        assert result["has_consensus"] is False

    def test_minority_note_single(self):
        analysts = [
            {"name": f"a{i}", "sector": "시황", "bullish": 3, "neutral": 0, "bearish": 0}
            for i in range(4)
        ] + [
            {"name": "한지영", "sector": "전략", "bullish": 0, "neutral": 0, "bearish": 2},
        ]
        result = get_consensus_minority(_make_data(analysts))
        assert "한지영만" in result["minority_note"]
        assert "약세" in result["minority_note"]
