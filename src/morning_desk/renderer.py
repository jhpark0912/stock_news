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


def render_infographic(config: Config, data: dict) -> str:
    """데이터로 인포그래픽 HTML을 렌더링하고 파일로 저장. 저장 경로 반환.

    대시보드와 달리 모든 데이터를 펼쳐서 표시하며,
    JS 차트 대신 CSS 바 차트 + 테이블을 사용하여 PDF 변환에 적합.
    """
    env = Environment(
        loader=FileSystemLoader(str(TEMPLATE_DIR)),
        autoescape=True,
    )
    template = env.get_template("infographic.html.j2")
    html = template.render(**data)

    # dashboard 출력 경로에서 infographic 경로 생성
    dashboard_path = Path(config.output_path).resolve()
    infographic_path = dashboard_path.parent / dashboard_path.name.replace(
        "dashboard", "infographic"
    )
    # 파일명에 dashboard가 없는 경우 fallback
    if infographic_path == dashboard_path:
        infographic_path = dashboard_path.with_stem(dashboard_path.stem + "_infographic")

    infographic_path.write_text(html, encoding="utf-8")
    logger.info("인포그래픽 저장: %s (%d bytes)", infographic_path, len(html))
    return str(infographic_path)


def convert_to_pdf(html_path: str) -> str:
    """Playwright로 HTML → PDF 변환. PDF 경로 반환. 파일명에 mmdd- 접두사 추가."""
    from datetime import datetime

    from playwright.sync_api import sync_playwright

    html_file = Path(html_path).resolve()
    date_prefix = datetime.now().strftime("%m%d")
    pdf_path = html_file.parent / f"{date_prefix}-infographic.pdf"

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(html_file.as_uri())
        page.wait_for_load_state("networkidle")
        page.pdf(
            path=str(pdf_path),
            format="A4",
            print_background=True,
            margin={"top": "20px", "bottom": "20px", "left": "20px", "right": "20px"},
        )
        browser.close()

    logger.info("PDF 변환 완료: %s", pdf_path)
    return str(pdf_path)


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
