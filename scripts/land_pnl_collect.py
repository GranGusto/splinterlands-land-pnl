#!/usr/bin/env python3
"""Collect raw Punger land-economy data for the P&L dashboard.

Read-only sources:
  - vapi.splinterlands.com land deeds, rewardactions, work orders, liquidity pools
  - Hive condenser_api account history for punger (sm_land_operation etc.)

Writes data/land_pnl_raw.json.
"""
from __future__ import annotations

import json
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
VAPI = "https://vapi.splinterlands.com"
HIVE_NODES = ["https://api.hive.blog", "https://api.openhive.network", "https://hive.roelandp.nl"]
CUTOFF = "2026-12-01T00:00:00"
PLAYER = "punger"
UA = "Splintie/1.0 (read-only land P&L collector)"


def get_json(url: str, timeout: int = 45, retries: int = 4):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1.0 * (i + 1))
    raise RuntimeError(f"GET failed {url}: {last}")


def rpc(node: str, method: str, params):
    payload = {"jsonrpc": "2.0", "method": method, "params": params, "id": 1}
    req = urllib.request.Request(
        node,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": UA},
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if data.get("error"):
        raise RuntimeError(str(data["error"]))
    return data.get("result")


def fetch_reward_actions(deed_uid: str) -> list[dict]:
    out = []
    offset = 0
    while True:
        url = f"{VAPI}/land/resources/rewardactions/{deed_uid}?limit=100&offset={offset}"
        payload = get_json(url)
        rows = payload.get("data") or []
        if not rows:
            break
        out.extend(rows)
        # Newest first. Stop once the page is older than the cutoff.
        oldest = rows[-1].get("created_date") or ""
        if oldest < CUTOFF or len(rows) < 100:
            break
        offset += 100
        if offset > 2000:
            break
        time.sleep(0.05)
    return out


def fetch_work_orders() -> tuple[list[dict], list[dict], dict]:
    hist = []
    offset = 0
    total = None
    while True:
        payload = get_json(f"{VAPI}/land/buildings/wo/history?player={PLAYER}&limit=100&offset={offset}")
        data = payload.get("data") or {}
        total = data.get("total_count")
        rows = data.get("orders") or []
        hist.extend(rows)
        if not rows or len(rows) < 100 or (total is not None and len(hist) >= total):
            break
        offset += 100
    live_payload = get_json(f"{VAPI}/land/buildings/wo/live?player={PLAYER}&limit=100&offset=0")
    live = (live_payload.get("data") or {}).get("orders") or []
    return hist, live, {"history_total": total}


def fetch_account_ops(limit: int = 1000) -> list[dict]:
    ops = []
    start = -1
    while True:
        result = None
        last = None
        for node in HIVE_NODES:
            try:
                result = rpc(node, "condenser_api.get_account_history", [PLAYER, start, limit])
                break
            except Exception as exc:  # noqa: BLE001
                last = exc
        if result is None:
            raise RuntimeError(f"account_history failed: {last}")
        if not result:
            break
        # result is ascending by sequence in the returned window.
        for seq, item in result:
            ts = item.get("timestamp") or ""
            if ts < CUTOFF:
                continue
            op = item.get("op") or []
            rec = {
                "seq": seq,
                "timestamp": ts + "Z" if not ts.endswith("Z") else ts,
                "block": item.get("block"),
                "trx_id": item.get("trx_id"),
                "op": op[0] if op else None,
            }
            if op and op[0] == "custom_json":
                body = op[1] or {}
                rec["id"] = body.get("id")
                rec["required_auths"] = body.get("required_auths") or []
                rec["required_posting_auths"] = body.get("required_posting_auths") or []
                try:
                    rec["json"] = json.loads(body.get("json") or "{}")
                except json.JSONDecodeError:
                    rec["json_raw"] = body.get("json")
            expense_ops = ("sm_land_operation", "sm_place_work_order", "sm_claim_work_orders",
                           "sm_set_building_props", "sm_speed_up_work_order")
            if rec.get("id") in expense_ops:
                ops.append(rec)
        oldest_ts = result[0][1].get("timestamp") or ""
        oldest_seq = result[0][0]
        if oldest_ts < CUTOFF or oldest_seq <= 1:
            break
        start = oldest_seq - 1
        if len(ops) >= 10000:
            break
        time.sleep(0.1)
    return ops


def main() -> int:
    DATA.mkdir(parents=True, exist_ok=True)
    deeds_payload = get_json(f"{VAPI}/land/deeds?status=collection&player={PLAYER}&limit=1000")
    deeds_data = deeds_payload.get("data") or {}
    deeds = deeds_data.get("deeds") or []

    reward_actions = []
    for deed in deeds:
        uid = deed.get("deed_uid")
        if not uid:
            continue
        rows = fetch_reward_actions(uid)
        for r in rows:
            if (r.get("created_date") or "") >= CUTOFF:
                r["deed_uid"] = uid
                reward_actions.append(r)
        time.sleep(0.05)

    wo_history, wo_live, wo_meta = fetch_work_orders()
    account_ops = fetch_account_ops()

    pools_payload = get_json(f"{VAPI}/land/liquidity/pools")
    pools = pools_payload.get("data") or []
    lp_positions = []
    for pool in pools:
        sym = pool.get("token_symbol")
        if not sym:
            continue
        try:
            pos = get_json(f"{VAPI}/land/liquidity/pools/{PLAYER}/{sym}")
            for row in (pos.get("data") or {}).get("single", []) or []:
                if row.get("balance") not in (None, 0, 0.0) or row.get("token") in ("DEC-GRAIN",):
                    lp_positions.append({**row, "pool_symbol": sym})
        except Exception:
            pass
        time.sleep(0.03)

    region_payload = get_json(f"{VAPI}/land/liquidity/region/{PLAYER}")
    region_balances = region_payload.get("data") or []
    stake_payload = get_json(f"{VAPI}/land/stake/dec/overall?player={PLAYER}")
    dec_staked_total = stake_payload.get("data")

    out = {
        "collected_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "player": PLAYER,
        "cutoff": CUTOFF + "Z",
        "deeds": deeds,
        "reward_actions": reward_actions,
        "work_orders_history": wo_history,
        "work_orders_live": wo_live,
        "work_order_meta": wo_meta,
        "account_ops": account_ops,
        "pools": pools,
        "lp_positions": lp_positions,
        "region_balances": region_balances,
        "dec_staked_total": dec_staked_total,
    }
    out_path = DATA / "land_pnl_raw.json"
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        f"Collected: {len(deeds)} deeds, {len(reward_actions)} reward actions, "
        f"{len(wo_history)} settled WOs, {len(wo_live)} live WOs, "
        f"{len(account_ops)} land ops, {len(lp_positions)} LP rows -> {out_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
