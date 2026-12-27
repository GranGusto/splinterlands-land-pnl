#!/usr/bin/env python3
"""Snapshot all Splinterlands land liquidity pools.

Read-only: fetches https://vapi.splinterlands.com/land/liquidity/pools and
appends a timestamped snapshot to data/pool_snapshots.jsonl and
data/pool_snapshots.csv.

Usage:
  python3 scripts/pool_snapshot.py
  python3 scripts/pool_snapshot.py --out-dir data
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API_URL = "https://vapi.splinterlands.com/land/liquidity/pools"
USER_AGENT = "Splintie/1.0 (read-only land price snapshot)"

CSV_FIELDS = [
    "timestamp",
    "epoch",
    "token_symbol",
    "is_external_resource",
    "resource_price",
    "dec_price",
    "resource_quantity",
    "dec_quantity",
    "resource_volume_1",
    "resource_volume_30",
    "dec_volume_1",
    "dec_volume_30",
    "total_shares",
    "created_date",
    "last_updated_date",
]


def fetch_pools(timeout: int = 45) -> list[dict]:
    req = urllib.request.Request(API_URL, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if payload.get("status") != "success":
        raise RuntimeError(f"Unexpected API response status: {payload.get('status')!r}")
    pools = payload.get("data")
    if not isinstance(pools, list) or not pools:
        raise RuntimeError("No pools returned by vapi")
    return pools


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out-dir",
        default=str(Path(__file__).resolve().parent.parent / "data"),
        help="Directory for pool_snapshots.jsonl and .csv",
    )
    args = parser.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    jsonl_path = out_dir / "pool_snapshots.jsonl"
    csv_path = out_dir / "pool_snapshots.csv"

    now = datetime.now(timezone.utc).replace(microsecond=0)
    ts = now.isoformat().replace("+00:00", "Z")
    epoch = int(now.timestamp())

    pools = fetch_pools()
    normalized = []
    for p in pools:
        normalized.append(
            {
                "token_symbol": p.get("token_symbol"),
                "is_external_resource": p.get("is_external_resource"),
                "resource_price": p.get("resource_price"),
                "dec_price": p.get("dec_price"),
                "resource_quantity": p.get("resource_quantity"),
                "dec_quantity": p.get("dec_quantity"),
                "resource_volume_1": p.get("resource_volume_1"),
                "resource_volume_30": p.get("resource_volume_30"),
                "dec_volume_1": p.get("dec_volume_1"),
                "dec_volume_30": p.get("dec_volume_30"),
                "total_shares": p.get("total_shares"),
                "created_date": p.get("created_date"),
                "last_updated_date": p.get("last_updated_date"),
            }
        )

    record = {"timestamp": ts, "epoch": epoch, "count": len(normalized), "pools": normalized}
    with jsonl_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    write_header = not csv_path.exists() or csv_path.stat().st_size == 0
    with csv_path.open("a", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS)
        if write_header:
            writer.writeheader()
        for p in normalized:
            row = {"timestamp": ts, "epoch": epoch, **p}
            writer.writerow({k: row.get(k) for k in CSV_FIELDS})

    sample = ", ".join(
        f"{p['token_symbol']}={p['resource_price']}"
        for p in normalized[:4]
        if p.get("token_symbol")
    )
    print(f"Snapshot {ts}: {len(normalized)} pools -> {jsonl_path} + {csv_path}")
    print(f"Sample: {sample}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
