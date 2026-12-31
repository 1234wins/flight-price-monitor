"""生成滚动窗口内的可出行日期：周末 + 法定节假日及前后各一天，写入 config.yaml 的每条路线。

默认滚动 14 天（约 5~6 个可出行日），每天自动刷新，即可全年不断档地捡漏，
同时把单轮请求量控制在云端 60 分钟内跑完。
想一次扫全年可设 --lookahead 365，但 160 条航线下请求量会爆炸，不推荐。
"""
import argparse
from datetime import date, timedelta
from pathlib import Path

import yaml
import holidays


def travel_dates(lookahead: int, today: date | None = None) -> list[str]:
    today = today or date.today()
    cn = holidays.country_holidays("CN", years=range(today.year - 1, today.year + 3))
    allowed = set()
    for i in range(1, lookahead + 1):
        d = today + timedelta(days=i)
        is_weekend = d.weekday() >= 5
        # 节假日当天、前一天、后一天
        near_holiday = any((d + timedelta(days=off)) in cn for off in (-1, 0, 1))
        if is_weekend or near_holiday:
            allowed.add(d)
    return [d.isoformat() for d in sorted(allowed)]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--lookahead", type=int, default=14,
                    help="滚动天数，默认 14 天；全年一次扫完可设 365（不推荐）")
    args = ap.parse_args()

    path = Path(args.config)
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    dates = travel_dates(args.lookahead)
    if not dates:
        raise SystemExit("未生成任何出行日期，请检查 --lookahead 参数")

    routes = cfg.get("routes", [])
    for route in routes:
        route["dates"] = dates

    path.write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    print(f"已写入 {len(dates)} 个出行日期 × {len(routes)} 条航线 -> {args.config}")


if __name__ == "__main__":
    main()
