#!/usr/bin/env python3
"""Build historical land-resource price series from indexed swap events.

Reads data/land_swaps.jsonl (kind == "trade") and data/pool_snapshots.jsonl,
derives effective DEC prices from each two-leg swap, aggregates to hourly
medians, and writes JSON + CSV series for all traded pools plus the latest
snapshot values for every pool in the liquidity endpoint.

Usage:
  python3 scripts/build_price_series.py
"""
from __future__ import annotations

import csv
import json
import math
import statistics
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def to_dt(epoch: int) -> datetime:
    return datetime.fromtimestamp(epoch, tz=timezone.utc)


def iso(epoch: int) -> str:
    return to_dt(epoch).isoformat().replace("+00:00", "Z")


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    if not path.exists():
        return rows
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return rows


def median(vals: list[float]) -> float:
    return float(statistics.median(vals)) if vals else 0.0


def main() -> int:
    swaps = load_jsonl(DATA / "land_swaps.jsonl")
    snapshots = load_jsonl(DATA / "pool_snapshots.jsonl")
    trades = [r for r in swaps if r.get("kind") == "trade"]

    # symbol -> list of (epoch, price, source)
    raw: dict[str, list[tuple[int, float, str]]] = defaultdict(list)
    trade_counts: dict[str, int] = defaultdict(int)
    pairs: dict[str, int] = defaultdict(int)

    for r in trades:
        try:
            epoch = int(r["epoch"])
            trade_type = r.get("trade_type")
            if trade_type == "resource_resource":
                fs = str(r["from_symbol"]).upper()
                ts = str(r["to_symbol"]).upper()
                p_from = float(r["price_from"])
                p_to = float(r["price_to"])
                if not (p_from > 0 and p_to > 0):
                    continue
                if fs == ts:
                    # Cross-region transfer: one leg is after the sell, the
                    # other after the buy. Geometric mean approximates mid.
                    raw[fs].append((epoch, math.sqrt(p_from * p_to), "trade_same_symbol"))
                    trade_counts[fs] += 1
                    pairs[fs] += 1
                else:
                    raw[fs].append((epoch, p_from, "trade_sell_leg"))
                    raw[ts].append((epoch, p_to, "trade_buy_leg"))
                    trade_counts[fs] += 1
                    trade_counts[ts] += 1
                    pairs[f"{fs}>{ts}"] += 1
            elif trade_type in ("dec_to_resource", "resource_to_dec"):
                sym = str(r["resource_symbol"]).upper()
                price = float(r["price"])
                if sym and price > 0:
                    raw[sym].append((epoch, price, trade_type))
                    trade_counts[sym] += 1
                    pairs[trade_type] += 1
        except (KeyError, TypeError, ValueError):
            continue

    # Latest snapshot is the authoritative current value for every pool.
    latest_snapshot = None
    snapshot_epoch = None
    if snapshots:
        latest_snapshot = snapshots[-1]
        snapshot_epoch = int(latest_snapshot.get("epoch", 0))
        for p in latest_snapshot.get("pools", []):
            sym = str(p.get("token_symbol") or "").upper()
            try:
                price = float(p.get("resource_price"))
            except (TypeError, ValueError):
                continue
            if sym and price > 0:
                raw[sym].append((snapshot_epoch, price, "snapshot"))

    all_symbols = sorted(raw.keys())

    # Hourly aggregation per symbol.
    hourly: dict[str, list[dict]] = {}
    for sym in all_symbols:
        buckets: dict[int, list[tuple[int, float, str]]] = defaultdict(list)
        for epoch, price, source in raw[sym]:
            buckets[epoch // 3600 * 3600].append((epoch, price, source))
        points = []
        for bucket in sorted(buckets):
            vals = buckets[bucket]
            prices = [p for _, p, _ in vals]
            last_epoch, last_price, _ = max(vals, key=lambda x: x[0])
            points.append(
                {
                    "t": bucket,
                    "ts": iso(bucket),
                    "p": round(median(prices), 10),
                    "n": len(prices),
                    "lo": round(min(prices), 10),
                    "hi": round(max(prices), 10),
                    "last": round(last_price, 10),
                }
            )
        hourly[sym] = points

    # Daily aggregation (median of all observations that day).
    daily_rows = []
    for sym in all_symbols:
        buckets: dict[str, list[float]] = defaultdict(list)
        for epoch, price, _ in raw[sym]:
            day = to_dt(epoch).strftime("%Y-%m-%d")
            buckets[day].append(price)
        for day in sorted(buckets):
            vals = buckets[day]
            daily_rows.append(
                {
                    "date": day,
                    "token_symbol": sym,
                    "price_median": round(median(vals), 10),
                    "price_low": round(min(vals), 10),
                    "price_high": round(max(vals), 10),
                    "observations": len(vals),
                }
            )

    # JSON payload for the dashboard.
    tokens = {}
    coverage_rows = []
    for sym in all_symbols:
        points = hourly[sym]
        snap_price = None
        snap_ts = None
        if latest_snapshot:
            for p in latest_snapshot.get("pools", []):
                if str(p.get("token_symbol") or "").upper() == sym:
                    snap_price = p.get("resource_price")
                    snap_ts = latest_snapshot.get("timestamp")
                    break
        trade_obs = [x for x in raw[sym] if x[2] != "snapshot"]
        first_trade = iso(min(x[0] for x in trade_obs)) if trade_obs else None
        last_trade = iso(max(x[0] for x in trade_obs)) if trade_obs else None
        latest_point = points[-1]["p"] if points else None
        tokens[sym] = {
            "symbol": sym,
            "latest_price": round(float(snap_price), 10) if snap_price is not None else latest_point,
            "latest_timestamp": snap_ts or (points[-1]["ts"] if points else None),
            "first_trade": first_trade,
            "last_trade": last_trade,
            "trade_count": trade_counts.get(sym, 0),
            "observations": len(trade_obs),
            "hour_points": len(points),
            "points": points,
        }
        coverage_rows.append(
            {
                "token_symbol": sym,
                "latest_price": tokens[sym]["latest_price"],
                "first_trade": first_trade or "",
                "last_trade": last_trade or "",
                "trade_events": trade_counts.get(sym, 0),
                "price_observations": len(trade_obs),
                "hourly_points": len(points),
                "has_swap_history": bool(trade_obs),
            }
        )

    generated = datetime.now(timezone.utc).replace(microsecond=0)
    payload = {
        "generated_at": generated.isoformat().replace("+00:00", "Z"),
        "window_start": "2026-12-01T00:00:00Z",
        "window_end": generated.isoformat().replace("+00:00", "Z"),
        "swap_count": len(trades),
        "liquidity_event_count": sum(1 for r in swaps if r.get("kind") == "liquidity"),
        "pool_count": len(latest_snapshot.get("pools", [])) if latest_snapshot else 0,
        "sources": [
            "Hive custom_json sm_land_operation (op=swap_tokens)",
            "https://vapi.splinterlands.com/land/liquidity/pools",
        ],
        "notes": [
            "Hourly points are medians of executed two-leg swap prices in DEC per unit.",
            "Same-symbol cross-region swaps use geometric mean of the two DEC legs.",
            "Snapshot points are appended from the latest liquidity-pool fetch.",
            "Line charts connect observations across hours; a gap does not mean price 0.",
        ],
        "tokens": tokens,
    }

    json_path = DATA / "price_series.json"
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    hourly_csv = DATA / "price_series_hourly.csv"
    with hourly_csv.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=["timestamp", "epoch", "token_symbol", "price_median", "price_low", "price_high", "observations"],
        )
        writer.writeheader()
        for sym in all_symbols:
            for pt in hourly[sym]:
                writer.writerow(
                    {
                        "timestamp": pt["ts"],
                        "epoch": pt["t"],
                        "token_symbol": sym,
                        "price_median": pt["p"],
                        "price_low": pt["lo"],
                        "price_high": pt["hi"],
                        "observations": pt["n"],
                    }
                )

    daily_csv = DATA / "price_series_daily.csv"
    with daily_csv.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=["date", "token_symbol", "price_median", "price_low", "price_high", "observations"],
        )
        writer.writeheader()
        writer.writerows(daily_rows)

    coverage_csv = DATA / "price_coverage.csv"
    with coverage_csv.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(
            fh,
            fieldnames=[
                "token_symbol",
                "latest_price",
                "first_trade",
                "last_trade",
                "trade_events",
                "price_observations",
                "hourly_points",
                "has_swap_history",
            ],
        )
        writer.writeheader()
        writer.writerows(coverage_rows)

    with_history = sum(1 for r in coverage_rows if r["has_swap_history"])
    print(
        f"Built price series: {len(all_symbols)} tokens, {with_history} with swap history; "
        f"{len(trades)} trades -> {json_path}, {hourly_csv}, {daily_csv}, {coverage_csv}"
    )
    missing = [r["token_symbol"] for r in coverage_rows if not r["has_swap_history"]]
    print("No swap history:", ", ".join(missing) if missing else "none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
