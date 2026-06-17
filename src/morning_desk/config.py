"""config.yaml + .env 로딩 및 Config 객체 반환."""

import os
import re
from dataclasses import dataclass
from pathlib import Path

import yaml
from dotenv import load_dotenv


@dataclass
class ChannelConfig:
    name: str
    display_name: str
    category: str
    is_public: bool = True  # False면 텔레그램 딥링크 미노출


@dataclass
class EmailConfig:
    enabled: bool
    gas_url: str
    gas_token: str
    to: str


@dataclass
class Config:
    # Telegram 봇 발송용
    bot_token: str
    bot_target_chat_id: str
    # 채널 목록
    channels: list[ChannelConfig]
    # LLM
    llm_model: str
    gemini_api_key: str
    # 대시보드
    output_path: str
    auto_open: bool
    timezone: str
    rolling_days: int
    # 이메일
    email: EmailConfig
    # DB
    db_path: str


def load_config(config_path: str = "config.yaml") -> Config:
    """config.yaml과 .env를 읽어 Config 반환."""
    load_dotenv()

    path = Path(config_path)
    if not path.exists():
        raise FileNotFoundError(f"config.yaml을 찾을 수 없습니다: {path.resolve()}")

    raw = path.read_text(encoding="utf-8")
    data = yaml.safe_load(_substitute_env(raw))

    tg = data["telegram"]
    llm = data["llm"]
    dashboard = data["dashboard"]
    db = data.get("db", {})

    _require_env("TG_BOT_TOKEN", "TG_MY_CHAT_ID", "GEMINI_API_KEY")

    channels = [
        ChannelConfig(
            name=ch["name"],
            display_name=ch["display_name"],
            category=ch.get("category", ""),
            is_public=ch.get("is_public", True),
        )
        for ch in data.get("channels", [])
    ]

    email_cfg = data.get("email", {})
    email = EmailConfig(
        enabled=email_cfg.get("enabled", False),
        gas_url=str(email_cfg.get("gas_url", "")),
        gas_token=str(email_cfg.get("gas_token", "")),
        to=str(email_cfg.get("to", "")),
    )

    return Config(
        bot_token=str(tg["bot_token"]),
        bot_target_chat_id=str(tg["bot_target_chat_id"]),
        channels=channels,
        llm_model=llm.get("model", "gemini-2.0-flash"),
        gemini_api_key=str(llm["api_key"]),
        output_path=dashboard.get("output_path", "./dashboard.html"),
        auto_open=dashboard.get("auto_open", True),
        timezone=dashboard.get("timezone", "Asia/Seoul"),
        rolling_days=int(dashboard.get("rolling_days", 7)),
        email=email,
        db_path=db.get("path", "./morning_desk.db"),
    )


def _substitute_env(text: str) -> str:
    """${VAR} 형식을 환경변수 값으로 치환."""
    def replacer(m: re.Match) -> str:
        var = m.group(1)
        return os.environ.get(var, m.group(0))

    return re.sub(r"\$\{([^}]+)\}", replacer, text)


def _require_env(*names: str) -> None:
    """필수 환경변수가 없으면 명확한 에러 발생."""
    missing = [n for n in names if not os.environ.get(n)]
    if missing:
        raise EnvironmentError(
            f"필수 환경변수가 설정되지 않았습니다: {', '.join(missing)}\n"
            ".env 파일을 확인하세요. (.env.example 참고)"
        )
