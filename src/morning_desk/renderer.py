"""Jinja2 템플릿으로 HTML 대시보드 생성 및 브라우저 오픈."""

import logging
import os
import subprocess
import sys
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from .config import Config

logger = logging.getLogger(__name__)

# 템플릿 디렉토리: pyproject.toml 기준 프로젝트 루트/templates
TEMPLATE_DIR = Path(__file__).parent.parent.parent / "templates"


def render_dashboard(config: Config, data: dict) -> str:
    """데이터로 대시보드 HTML을 렌더링하고 파일로 저장. 저장 경로 반환."""
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=True,
    )
    template = env.get_template("dashboard.html.j2")
    html = template.render(**data)

    output_path = Path(config.output_path).resolve()
    output_path.write_text(html, encoding="utf-8")
    logger.info("대시보드 저장: %s (%d bytes)", output_path, len(html))
    return str(output_path)


def open_dashboard(path: str) -> None:
    """OS별 브라우저 자동 오픈."""
    try:
        if sys.platform == "win32":
            os.startfile(path)
        elif sys.platform == "darwin":
            subprocess.run(["open", path], check=True)
        else:
            subprocess.run(["xdg-open", path], check=True)
    except Exception as e:
        logger.warning("브라우저 오픈 실패: %s", e)
