"""Morning Desk CLI 진입점."""

import argparse
import logging
import sys
from logging.handlers import RotatingFileHandler

logger = logging.getLogger(__name__)


def _setup_logging(log_path: str = "morning_desk.log") -> None:
    """콘솔 + 파일(로테이팅) 핸들러 설정."""
    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)

    # 콘솔
    ch = logging.StreamHandler()
    ch.setFormatter(fmt)
    root.addHandler(ch)

    # 파일 (최대 5MB × 3개 롤링)
    fh = RotatingFileHandler(log_path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)


def _load_config():
    from .config import load_config
    return load_config()


def cmd_collect(args):
    from .collector import collect_all
    config = _load_config()
    stats = collect_all(config)
    logger.info(
        "수집 완료: 신규 %d건 / 전체 %d건 / 에러 %d건",
        stats["new"], stats["total"], stats["errors"],
    )


def cmd_parse(args):
    from .parser import parse_pending
    config = _load_config()
    stats = parse_pending(config, force=args.force)
    logger.info(
        "파싱 완료: 성공 %d건 / 이미지 스킵 %d건 / 실패 %d건",
        stats["success"], stats["skipped"], stats["failed"],
    )


def cmd_render(args):
    from .analyzer import build_dashboard_data
    from .briefing import generate_morning_brief
    from .renderer import open_dashboard, render_dashboard
    config = _load_config()
    data = build_dashboard_data(config)
    data["morning_brief"] = generate_morning_brief(data, config)
    path = render_dashboard(config, data)
    logger.info("대시보드 생성: %s", path)
    if config.auto_open:
        open_dashboard(path)


def cmd_infographic(args):
    from .analyzer import build_dashboard_data
    from .briefing import generate_morning_brief
    from .renderer import convert_to_pdf, open_dashboard, render_infographic
    config = _load_config()
    data = build_dashboard_data(config)
    data["morning_brief"] = generate_morning_brief(data, config)
    html_path = render_infographic(config, data)
    pdf_path = convert_to_pdf(html_path)
    logger.info("인포그래픽 PDF 생성: %s", pdf_path)
    if config.auto_open:
        open_dashboard(pdf_path)


def cmd_digest(args):
    from .analyzer import build_dashboard_data
    from .briefing import generate_morning_brief
    from .notifier import notify
    config = _load_config()
    data = build_dashboard_data(config)
    data["morning_brief"] = generate_morning_brief(data, config)
    notify(config, data)
    logger.info("다이제스트 발송 완료")


def cmd_email(args):
    from .analyzer import build_dashboard_data
    from .briefing import generate_morning_brief
    from .mailer import send_email
    config = _load_config()
    data = build_dashboard_data(config)
    data["morning_brief"] = generate_morning_brief(data, config)
    send_email(config, data)
    logger.info("이메일 발송 완료")


def cmd_run(args):
    """전체 파이프라인: 수집 → 파싱 → 다이제스트 → 대시보드 → 인포그래픽 PDF → 이메일."""
    from .analyzer import build_dashboard_data
    from .briefing import generate_morning_brief
    from .collector import collect_all
    from .mailer import send_email
    from .notifier import notify
    from .parser import parse_pending
    from .renderer import convert_to_pdf, open_dashboard, render_dashboard, render_infographic

    config = _load_config()

    logger.info("=== Morning Desk 파이프라인 시작 ===")

    stats = collect_all(config)
    logger.info("[1/6] 수집: 신규 %d건", stats["new"])

    p_stats = parse_pending(config)
    logger.info(
        "[2/6] 파싱: 성공 %d건 / 이미지 스킵 %d건 / 실패 %d건",
        p_stats["success"], p_stats["skipped"], p_stats["failed"],
    )

    data = build_dashboard_data(config)
    data["morning_brief"] = generate_morning_brief(data, config)

    no_messages = data.get("total_messages", 0) == 0

    if no_messages:
        logger.warning("[3/6] 수집된 메시지가 없어 다이제스트 발송 생략")
    else:
        notify(config, data)
        logger.info("[3/6] 다이제스트 발송 완료")

    path = render_dashboard(config, data)
    logger.info("[4/6] 대시보드 생성: %s", path)

    infographic_path = render_infographic(config, data)
    pdf_path = convert_to_pdf(infographic_path)
    logger.info("[5/6] 인포그래픽 PDF 생성: %s", pdf_path)

    if no_messages:
        logger.warning("[6/6] 수집된 메시지가 없어 이메일 발송 생략")
    else:
        send_email(config, data)
        logger.info("[6/6] 이메일 발송 완료")

    if config.auto_open:
        open_dashboard(path)

    logger.info("=== 파이프라인 완료 ===")


def main():
    _setup_logging()

    parser = argparse.ArgumentParser(
        prog="morning_desk",
        description="증권사 리서치 시황 교차 분석 도구",
    )
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("collect", help="텔레그램 메시지 수집")
    p_parse = sub.add_parser("parse", help="LLM 파싱")
    p_parse.add_argument("--force", action="store_true", help="기존 성공 건 포함 전체 재파싱")
    sub.add_parser("render", help="HTML 대시보드 생성")
    sub.add_parser("infographic", help="NotebookLM용 인포그래픽 HTML 생성")
    sub.add_parser("digest", help="텔레그램 봇 다이제스트 발송")
    sub.add_parser("email", help="이메일 발송 (GAS Web App)")
    sub.add_parser("run", help="전체 파이프라인 실행")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    dispatch = {
        "collect": cmd_collect,
        "parse": cmd_parse,
        "render": cmd_render,
        "infographic": cmd_infographic,
        "digest": cmd_digest,
        "email": cmd_email,
        "run": cmd_run,
    }
    dispatch[args.command](args)


if __name__ == "__main__":
    main()
