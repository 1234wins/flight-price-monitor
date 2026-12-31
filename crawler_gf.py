"""基于 Google Flights(fast-flights) 的抓取内核，替代原项目 main.py --once。

复用 config.yaml 的 routes / output.db_path，写入与原项目一致的 flight_prices 表，
因此 gen_dates.py、split_config.py、daily_report.py 均无需改动。
GitHub Actions 海外 IP 访问 Google Flights 畅通，覆盖国内+国际航线含税人民币价，
免滑块、免登录、不受国内 OTA 风控影响。
"""
import argparse
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

import yaml
from fast_flights import FlightQuery, Passengers, create_query, get_flights

SCHEMA = """
CREATE TABLE IF NOT EXISTS flight_prices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    platform TEXT NOT NULL,
    from_city TEXT NOT NULL,
    to_city TEXT NOT NULL,
    depart_date TEXT NOT NULL,
    price REAL NOT NULL,
    airline TEXT,
    flight_no TEXT,
    depart_time TEXT,
    arrive_time TEXT,
    fetched_at TEXT NOT NULL,
    extra TEXT,
    checked_kg INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_route_date
    ON flight_prices(from_city, to_city, depart_date, platform);
CREATE INDEX IF NOT EXISTS idx_fetched_at ON flight_prices(fetched_at);
"""


def parse_price(v) -> float | None:
    """从 '¥1,234' / 'CNY 1234' / 1234 中提取数值。"""
    if v is None:
        return None
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(v))
    return float(m.group().replace(",", "")) if m else None


def fetch_one(route: dict, date_str: str, delay: float = 0) -> dict | None:
    """查询单条航线单日最低价，返回记录 dict 或 None。"""
    if delay > 0:
        time.sleep(delay)
    try:
        query = create_query(
            flights=[FlightQuery(
                date=date_str,
                from_airport=route["from"],
                to_airport=route["to"],
            )],
            seat="economy",
            trip="one-way",
            passengers=Passengers(adults=1),
            currency="CNY",
        )
        res = get_flights(query)
    except Exception as e:
        print(f"[gf] {route['from']}->{route['to']} {date_str} 查询失败: {e}", flush=True)
        return None

    flights = getattr(res, "flights", None) or []
    price = parse_price(getattr(res, "current_price", None))
    fl = None

    # 兼容不同版本返回结构：优先 current_price，再从 flights 里取最低价与航班信息
    cheapest = None
    for f in flights:
        p = parse_price(getattr(f, "price", None))
        if p is not None and (cheapest is None or p < cheapest[0]):
            cheapest = (p, f)
    if price is None and cheapest:
        price, fl = cheapest
    elif cheapest:
        fl = cheapest[1]
    if price is None or price <= 0:
        return None

    return {
        "platform": "google_flights",
        "from_city": route["from"],
        "to_city": route["to"],
        "depart_date": date_str,
        "price": price,
        "airline": getattr(fl, "airline", "") or "" if fl else "",
        "flight_no": getattr(fl, "flight_no", "") or "" if fl else "",
        "depart_time": getattr(fl, "departure", "") or "" if fl else "",
        "arrive_time": getattr(fl, "arrival", "") or "" if fl else "",
        "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "extra": "",
        "checked_kg": 0,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("-c", "--config", default="config.yaml")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 个查询，0=全部（诊断用）")
    ap.add_argument("--delay", type=float, default=0, help="每次查询前的秒数间隔（降限流）")
    args = ap.parse_args()

    cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    db_path = cfg.get("output", {}).get("db_path", "data/prices.db")
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)

    routes = cfg.get("routes", [])
    tasks = [(r, d) for r in routes for d in (r.get("dates") or [])]
    if args.limit > 0:
        tasks = tasks[: args.limit]
    print(f"[gf] 共 {len(tasks)} 次查询（{len(routes)} 航线），并发 {args.workers}，间隔 {args.delay}s", flush=True)

    ok = 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(fetch_one, r, d, args.delay): (r, d) for r, d in tasks}
        for fut in as_completed(futs):
            rec = fut.result()
            if rec:
                conn.execute(
                    """INSERT INTO flight_prices
                       (platform, from_city, to_city, depart_date, price, airline,
                        flight_no, depart_time, arrive_time, fetched_at, extra, checked_kg)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (rec["platform"], rec["from_city"], rec["to_city"], rec["depart_date"],
                     rec["price"], rec["airline"], rec["flight_no"], rec["depart_time"],
                     rec["arrive_time"], rec["fetched_at"], rec["extra"], rec["checked_kg"]),
                )
                ok += 1
    conn.commit()
    conn.close()
    print(f"[gf] 完成：成功 {ok}/{len(tasks)} 条 -> {db_path}", flush=True)


if __name__ == "__main__":
    main()
