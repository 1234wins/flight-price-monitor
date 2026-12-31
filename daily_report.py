"""读取当日抓取结果，筛出低于各路线好价线的票价，合并成 1 条 Server酱日报推送。

依赖开源项目 core/storage.py 建立的 flight_prices 表；兼容单库 data/prices.db 与
分片并行产生的 data/prices_1.db ... data/prices_N.db，读取全部库合并出日报。
"""
import os
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import requests
import yaml

SERVERCHAN_URL = "https://sctapi.ftqq.com/{key}.send"
BJT = timezone(timedelta(hours=8))


def load_thresholds(cfg: dict) -> dict[tuple[str, str], float]:
    """构建 (出发地, 目的地) -> 阈值；兼容三字码与中文城市名两种存储口径。"""
    th: dict[tuple[str, str], float] = {}
    for r in cfg.get("routes", []):
        t = float(r.get("alert_threshold") or 0)
        if t <= 0:
            continue
        for f in {r.get("from"), r.get("from_name")}:
            for d in {r.get("to"), r.get("to_name")}:
                if f and d:
                    th[(f, d)] = t
    return th


def build_view_url(platform: str, from_city: str, to_city: str, depart_date: str) -> str:
    """返回对应平台的订票详情页链接（与开源项目 alerter._build_view_url 口径一致）。"""
    from urllib.parse import quote
    return {
        "google_flights": (
            "https://www.google.com/travel/flights?q="
            + quote(f"Flights from {from_city} to {to_city} on {depart_date}")
        ),
        "ctrip": f"https://m.ctrip.com/html5/flight/swift/domestic/{from_city}/{to_city}/{depart_date}",
        "qunar": f"https://m.qunar.com/flight/{from_city}-{to_city}-{depart_date}",
        "tongcheng": f"https://m.ly.com/flight/{from_city}-{to_city}-{depart_date}",
        "tuniu": f"https://m.tuniu.com/flight/{from_city}-{to_city}-{depart_date}",
    }.get(platform, f"https://s.fliggy.com/flight/search.htm?dep={from_city}&arr={to_city}&depDate={depart_date}")


def main() -> None:
    key = os.environ.get("SERVERCHAN_KEY", "").strip()
    if not key:
        raise SystemExit("缺少 SERVERCHAN_KEY 环境变量，无法推送")

    cfg = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
    thresholds = load_thresholds(cfg)
    default_db = Path(cfg.get("output", {}).get("db_path", "data/prices.db"))
    db_dir = default_db.parent
    db_files = sorted(db_dir.glob("prices*.db")) if db_dir.exists() else []
    if not db_files:
        raise SystemExit(f"未找到抓取数据库：{db_dir}/prices*.db，请先运行 main.py")

    # fetched_at 由 runner 本地时间写入（UTC），筛选须用同一时区
    run_day = date.today().isoformat()
    report_day = datetime.now(BJT).date().isoformat()

    rows = []
    for db in db_files:
        conn = sqlite3.connect(db)
        conn.row_factory = sqlite3.Row
        try:
            rows.extend(conn.execute(
                """
                SELECT platform, from_city, to_city, depart_date,
                       MIN(price) AS price, airline, flight_no, depart_time
                FROM flight_prices
                WHERE substr(fetched_at, 1, 10) = ? AND checked_kg = 0
                GROUP BY from_city, to_city, depart_date, platform
                ORDER BY price ASC
                """,
                (run_day,),
            ).fetchall())
        except sqlite3.OperationalError:
            # 跳过尚未建表的空库
            pass
        finally:
            conn.close()

    # 每个 (出发地, 目的地, 出发日) 取全平台最低价
    best: dict[tuple[str, str, str], sqlite3.Row] = {}
    for r in rows:
        k = (r["from_city"], r["to_city"], r["depart_date"])
        if k not in best or r["price"] < best[k]["price"]:
            best[k] = r

    deals = []
    for (fc, tc, dd), r in best.items():
        t = thresholds.get((fc, tc))
        if t is not None and r["price"] <= t:
            deals.append((r["price"], fc, tc, dd, r["platform"], t, r["airline"], r["flight_no"], r["depart_time"]))

    if not deals:
        print(f"{report_day} 无命中好价，跳过推送")
        return

    deals.sort(key=lambda x: x[0])
    lines = [
        f"## 上海出发周末捡漏日报 · {report_day}",
        "",
        f"共 **{len(deals)}** 条好价（PVG / SHA 出发，周末及节假日），按价格升序：",
        "",
    ]
    for price, fc, tc, dd, platform, t, airline, flight_no, depart_time in deals:
        extra = f" · {airline} {flight_no} {depart_time}" if airline else ""
        url = build_view_url(platform, fc, tc, dd)
        lines.append(
            f"- **{fc}→{tc} {dd}：¥{price:.0f}**"
            f"（好价线 ¥{t:.0f} · {platform}{extra}）[订票]({url})"
        )

    title = f"✈️ 机票好价日报 {report_day}：{len(deals)} 条"
    resp = requests.post(
        SERVERCHAN_URL.format(key=key),
        data={"title": title[:32], "desp": "\n".join(lines)},
        timeout=20,
    )
    resp.raise_for_status()
    print(f"已推送日报：{title}")


if __name__ == "__main__":
    main()
