#!/usr/bin/env python3
"""Index Splinterlands land swap events from Hive blocks.

The internal land market emits Hive custom_json operations with id
``sm_land_operation``; actual resource swaps use ``op == "swap_tokens"``
with ``from_symbol``/``to_symbol`` and DEC routed through the two pool legs.

This script scans Hive blocks via ``block_api.get_block_range`` and appends
normalized events to data/land_swaps.jsonl. Read-only: no transactions.

Usage:
  python3 scripts/index_land_swaps.py --start 2026-12-01T00:00:00Z
  python3 scripts/index_land_swaps.py --incremental
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

RPC_NODES = [
    "https://api.openhive.network",
    "https://api.hive.blog",
    "https://hive.roelandp.nl",
]
USER_AGENT = "Splintie/1.0 (read-only Hive land-swap indexer)"
LOCK = threading.Lock()


def rpc(node: str, method: str, params, timeout: int = 120, retries: int = 5):
    payload = {"jsonrpc": "2.0", "method": method, "params": params, "id": 1}
    last_err = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                node,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if data.get("error"):
                raise RuntimeError(str(data["error"]))
            return data.get("result")
        except Exception as exc:  # noqa: BLE001 - retry network/API failures
            last_err = exc
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"RPC failed on {node} after {retries} attempts: {last_err}")


def get_chain_head():
    props = None
    for node in RPC_NODES:
        try:
            props = rpc(node, "condenser_api.get_dynamic_global_properties", [])
            break
        except Exception:
            continue
    if not props:
        raise RuntimeError("Could not read Hive dynamic global properties")
    head = int(props["head_block_number"])
    lib = int(props.get("last_irreversible_block_num", head - 20))
    ts = datetime.strptime(props["time"], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    return head, lib, ts


def parse_iso(value: str) -> datetime:
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def block_for_time(target: datetime, head_block: int, head_time: datetime) -> int:
    seconds = (head_time - target).total_seconds()
    return head_block - int(math.ceil(seconds / 3.0))


def parse_block(block: dict, block_num: int, min_time: datetime) -> list[dict]:
    ts_raw = block.get("timestamp")
    if not ts_raw:
        return []
    try:
        ts = datetime.strptime(ts_raw, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return []
    if ts < min_time:
        return []

    out: list[dict] = []
    txs = block.get("transactions") or []
    tx_ids = block.get("transaction_ids") or []
    for tx_idx, tx in enumerate(txs):
        tx_id = tx_ids[tx_idx] if tx_idx < len(tx_ids) else None
        for op_idx, op in enumerate(tx.get("operations") or []):
            if not isinstance(op, dict) or op.get("type") != "custom_json_operation":
                continue
            value = op.get("value") or {}
            if value.get("id") != "sm_land_operation":
                continue
            try:
                body = json.loads(value.get("json") or "{}")
            except (TypeError, json.JSONDecodeError):
                continue
            if body.get("op") != "swap_tokens":
                continue

            auths = value.get("required_auths") or []
            posting = value.get("required_posting_auths") or []
            player = (auths + posting)[0] if (auths + posting) else None
            event_id = f"{block_num}:{tx_id or tx_idx}:{op_idx}"

            rec = {
                "event_id": event_id,
                "block": block_num,
                "timestamp": ts.isoformat().replace("+00:00", "Z"),
                "epoch": int(ts.timestamp()),
                "tx_id": tx_id,
                "player": player,
                "app": body.get("app"),
                "op": "swap_tokens",
                "raw": body,
            }

            if body.get("from_symbol") and body.get("to_symbol"):
                try:
                    in_amount = float(body.get("in_amount", 0) or 0)
                    out_dec = float(body.get("out_amount_1", 0) or 0)
                    out_amount = float(body.get("out_amount_2", 0) or 0)
                except (TypeError, ValueError):
                    continue
                if in_amount <= 0 or out_dec <= 0 or out_amount <= 0:
                    continue
                rec.update(
                    {
                        "kind": "trade",
                        "trade_type": "resource_resource",
                        "from_symbol": str(body["from_symbol"]).upper(),
                        "to_symbol": str(body["to_symbol"]).upper(),
                        "from_region": body.get("from_region_uid"),
                        "to_region": body.get("to_region_uid"),
                        "in_amount": in_amount,
                        "out_dec": out_dec,
                        "out_amount": out_amount,
                        # Effective executed prices in DEC per unit.
                        "price_from": out_dec / in_amount,
                        "price_to": out_dec / out_amount,
                        "notify_transport": body.get("notify_transport"),
                    }
                )
            elif body.get("resource_symbol") and body.get("dec_amount") and body.get("shares_out") is not None:
                # Direct DEC -> resource swap. "shares_out" is the generic
                # output-amount field in the operation payload.
                try:
                    dec_in = float(body.get("dec_amount", 0) or 0)
                    resource_out = float(body.get("shares_out", 0) or 0)
                except (TypeError, ValueError):
                    continue
                if dec_in <= 0 or resource_out <= 0:
                    continue
                sym = str(body["resource_symbol"]).upper()
                rec.update(
                    {
                        "kind": "trade",
                        "trade_type": "dec_to_resource",
                        "resource_symbol": sym,
                        "dec_in": dec_in,
                        "resource_out": resource_out,
                        "price": dec_in / resource_out,
                        "region_uid": body.get("region_uid"),
                    }
                )
            elif body.get("resource_symbol") and body.get("resource_amount") and body.get("shares_out") is not None:
                # Direct resource -> DEC swap.
                try:
                    resource_in = float(body.get("resource_amount", 0) or 0)
                    dec_out = float(body.get("shares_out", 0) or 0)
                except (TypeError, ValueError):
                    continue
                if resource_in <= 0 or dec_out <= 0:
                    continue
                sym = str(body["resource_symbol"]).upper()
                rec.update(
                    {
                        "kind": "trade",
                        "trade_type": "resource_to_dec",
                        "resource_symbol": sym,
                        "resource_in": resource_in,
                        "dec_out": dec_out,
                        "price": dec_out / resource_in,
                        "region_uid": body.get("region_uid"),
                    }
                )
            else:
                # Other/unknown swap_tokens variants. Kept for completeness,
                # excluded from trade prices.
                rec.update(
                    {
                        "kind": "other",
                        "resource_symbol": body.get("resource_symbol"),
                        "resource_amount": body.get("resource_amount"),
                        "shares_out": body.get("shares_out"),
                        "region_uid": body.get("region_uid"),
                    }
                )
            out.append(rec)
    return out


def fetch_block_range(start: int, count: int, worker_id: int) -> list[dict]:
    nodes = RPC_NODES[worker_id % len(RPC_NODES):] + RPC_NODES[: worker_id % len(RPC_NODES)]
    last_err = None
    for node in nodes:
        try:
            result = rpc(
                node,
                "block_api.get_block_range",
                {"starting_block_num": start, "count": count},
                timeout=120,
                retries=3,
            )
            blocks = (result or {}).get("blocks") or []
            return blocks
        except Exception as exc:  # noqa: BLE001
            last_err = exc
    raise RuntimeError(f"Block range {start}+{count} failed on all nodes: {last_err}")


def load_seen(path: Path) -> set[str]:
    seen = set()
    if not path.exists():
        return seen
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if rec.get("event_id"):
                seen.add(rec["event_id"])
    return seen


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", default="2026-12-01T00:00:00Z", help="ISO UTC start time")
    parser.add_argument("--end", default=None, help="ISO UTC end time (default: chain LIB)")
    parser.add_argument("--start-block", type=int, default=None)
    parser.add_argument("--end-block", type=int, default=None)
    parser.add_argument("--chunk", type=int, default=1000)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--out", default=str(root / "data" / "land_swaps.jsonl"))
    parser.add_argument("--meta", default=str(root / "data" / "land_swap_index_meta.json"))
    parser.add_argument("--incremental", action="store_true")
    args = parser.parse_args()

    head, lib, head_time = get_chain_head()
    target_start = parse_iso(args.start)
    target_end = parse_iso(args.end) if args.end else None

    meta_path = Path(args.meta)
    meta = {}
    if meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            meta = {}

    if args.start_block is not None:
        start_block = args.start_block
    elif args.incremental and meta.get("last_indexed_block"):
        start_block = int(meta["last_indexed_block"]) + 1
    else:
        start_block = block_for_time(target_start, head, head_time)

    if args.end_block is not None:
        end_block = args.end_block
    elif target_end is not None:
        end_block = min(lib, block_for_time(target_end, head, head_time))
    else:
        end_block = lib

    if start_block > end_block:
        print(f"Nothing to scan: start_block={start_block} > end_block={end_block}")
        return 0

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    seen = load_seen(out_path)

    chunks = []
    for s in range(start_block, end_block + 1, args.chunk):
        chunks.append((s, min(args.chunk, end_block - s + 1)))

    print(
        f"Scanning Hive blocks {start_block}..{end_block} "
        f"({end_block - start_block + 1:,} blocks, {len(chunks)} chunks, {args.workers} workers)"
    )
    print(f"Start target {target_start.isoformat()} -> block {start_block}; head={head}, LIB={lib}")

    written = 0
    matched = 0
    failed = 0
    done_chunks = 0
    t0 = time.time()

    def task(item):
        idx, (s, count) = item
        blocks = fetch_block_range(s, count, idx)
        events = []
        for offset, block in enumerate(blocks):
            bn = s + offset
            if bn > end_block:
                break
            events.extend(parse_block(block, bn, target_start))
        return idx, s, count, events

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(task, item) for item in enumerate(chunks)]
        for fut in concurrent.futures.as_completed(futures):
            try:
                idx, s, count, events = fut.result()
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"ERROR chunk failed: {exc}", file=sys.stderr)
                continue
            done_chunks += 1
            matched += len(events)
            with LOCK:
                with out_path.open("a", encoding="utf-8") as fh:
                    for rec in events:
                        if rec["event_id"] in seen:
                            continue
                        seen.add(rec["event_id"])
                        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                        written += 1
            if done_chunks % 50 == 0 or done_chunks == len(chunks):
                elapsed = time.time() - t0
                rate = done_chunks / elapsed if elapsed else 0
                print(
                    f"  {done_chunks}/{len(chunks)} chunks, {matched} swap events, "
                    f"{written} new, {rate:.1f} chunks/s"
                )

    if failed:
        print(f"FAILED: {failed} chunks; state not advanced", file=sys.stderr)
        return 1

    # Sort/dedupe output for stable downstream reads.
    records = {}
    with out_path.open(encoding="utf-8") as fh:
        for line in fh:
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            records[rec.get("event_id", line)] = rec
    with out_path.open("w", encoding="utf-8") as fh:
        for rec in sorted(records.values(), key=lambda r: (r.get("epoch", 0), r.get("block", 0), r.get("event_id", ""))):
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    meta.update(
        {
            "last_indexed_block": end_block,
            "last_indexed_time": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "target_start": target_start.isoformat().replace("+00:00", "Z"),
            "events_total": len(records),
            "events_trade": sum(1 for r in records.values() if r.get("kind") == "trade"),
            "events_liquidity": sum(1 for r in records.values() if r.get("kind") == "liquidity"),
        }
    )
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(
        f"Done: {len(records)} total events ({meta['events_trade']} trades, "
        f"{meta['events_liquidity']} liquidity) -> {out_path}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
