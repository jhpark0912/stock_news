"""GAS Web App을 통한 이메일 발송."""

import logging
from pathlib import Path

import requests
from jinja2 import Environment, FileSystemLoader

from .config import Config

logger = logging.getLogger(__name__)

TEMPLATE_DIR = Path(__file__).parent.parent.parent / "templates"


def render_email(config: Config, data: dict) -> str:
    """이메일용 HTML을 렌더링하여 문자열로 반환."""
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=True,
    )
    template = env.get_template("email.html.j2")
    return template.render(**data)


def send_email(config: Config, data: dict) -> None:
    """이메일 렌더 후 GAS Web App으로 발송."""
    email_cfg = config.email
    if not email_cfg.enabled:
        logger.info("이메일 발송 비활성화 (email.enabled=false)")
        return

    if not email_cfg.gas_url or not email_cfg.to:
        logger.warning("이메일 설정 누락 (gas_url 또는 to). 발송 생략.")
        return

    html = render_email(config, data)

    today = data.get("today", "")
    mood = data.get("header_summary", {}).get("mood", "")
    subject = f"Morning Desk · {today}"
    if mood:
        subject += f" · {mood}"

    payload = {
        "token": email_cfg.gas_token,
        "to": email_cfg.to,
        "subject": subject,
        "html": html,
    }

    try:
        resp = requests.post(
            email_cfg.gas_url,
            json=payload,
            timeout=30,
        )
        if resp.ok:
            try:
                result = resp.json()
            except ValueError:
                logger.error("GAS 응답이 JSON이 아님: %s", resp.text[:300])
                return
            if result.get("success"):
                logger.info("이메일 발송 성공: %s → %s", subject, email_cfg.to)
            else:
                logger.error("GAS 응답 실패: %s", result.get("error", "unknown"))
        else:
            logger.error("GAS HTTP 오류 (%d): %s", resp.status_code, resp.text[:300])
    except requests.RequestException as e:
        logger.error("이메일 발송 중 네트워크 오류: %s", e)
