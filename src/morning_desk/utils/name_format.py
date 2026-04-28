"""애널리스트 표시 이름 포맷 — digest와 dashboard 공유."""


def format_analyst_name(
    analyst: str,
    broker: str,
    sector: str,
    channel_name: str,
    channel_map: dict,
    *,
    include_broker: bool = True,
) -> str | None:
    """이름 표시 우선순위 (Phase 2 규칙).

    - broker 없으면 None 반환 (파싱 실패 취급)
    - analyst 있음 + include_broker=True  → '{analyst} ({broker}, {sector})' or '{analyst} ({broker})'
    - analyst 있음 + include_broker=False → '{analyst} ({sector})' or '{analyst}'
    - analyst 없음  → '{display_name} ({sector})' or '{display_name}'
    """
    analyst = (analyst or "").strip()
    broker = (broker or "").strip()
    sector = (sector or "").strip()

    if not broker:
        return None

    ch_config = channel_map.get(channel_name)

    if analyst:
        if include_broker:
            return f"{analyst} ({broker}, {sector})" if sector else f"{analyst} ({broker})"
        else:
            return f"{analyst} ({sector})" if sector else analyst
    else:
        display = ch_config.display_name if ch_config else broker
        return f"{display} ({sector})" if sector else display
