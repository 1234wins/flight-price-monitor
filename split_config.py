"""把 config.yaml 的 routes 均分成 N 份，生成 config_1.yaml ... config_N.yaml，
供多个 main.py 进程并行抓取；每份使用独立的数据库与日志，避免并发写冲突。
"""
import argparse
import copy
from pathlib import Path

import yaml


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.yaml")
    ap.add_argument("--shards", type=int, default=4)
    args = ap.parse_args()

    cfg = yaml.safe_load(Path(args.config).read_text(encoding="utf-8"))
    routes = cfg.get("routes", [])
    shards = max(1, args.shards)

    # 轮询均分，保证各分片负载接近
    buckets: list[list] = [[] for _ in range(shards)]
    for i, r in enumerate(routes):
        buckets[i % shards].append(r)

    out_dir = Path(cfg.get("output", {}).get("db_path", "data/prices.db")).parent
    log_dir = Path(cfg.get("output", {}).get("log_path", "logs/monitor.log")).parent

    for idx, bucket in enumerate(buckets, start=1):
        part = copy.deepcopy(cfg)
        part["routes"] = bucket
        part["output"] = {
            "db_path": str(out_dir / f"prices_{idx}.db"),
            "log_path": str(log_dir / f"monitor_{idx}.log"),
        }
        target = Path(f"config_{idx}.yaml")
        target.write_text(yaml.safe_dump(part, allow_unicode=True, sort_keys=False), encoding="utf-8")
        print(f"{target}: {len(bucket)} 条航线")


if __name__ == "__main__":
    main()
