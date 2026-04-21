"""Morning Desk CLI 진입점."""

import argparse
import sys


def main():
    parser = argparse.ArgumentParser(
        prog="morning_desk",
        description="증권사 리서치 시황 교차 분석 도구",
    )
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("collect", help="텔레그램 메시지 수집")
    sub.add_parser("parse", help="LLM 파싱")
    sub.add_parser("render", help="HTML 대시보드 생성")
    sub.add_parser("digest", help="텔레그램 봇 다이제스트 발송")
    sub.add_parser("run", help="전체 파이프라인 실행")

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    print(f"[{args.command}] 아직 구현되지 않았습니다.")


if __name__ == "__main__":
    main()
