#!/usr/bin/env python3
"""Build Punger land-economy P&L data from collected raw data.

Accounting view:
  - Production/consumption flows are valued at hourly market prices (DEC).
  - Research is valued at replacement cost (death-affinity Runology Tower recipe)
    because it has no pool price (soulbound).
  - Work-order blueprints are valued at their production-input replacement cost.
  - Swaps contribute the actual value received minus actual/market value sent;
    this captures fees/slippage without double-counting inventory purchases.
  - Harvest and work-order taxes are shown as memo items; receipts/output use
    the already-net amounts from vapi.
  - LP shares: no deposit/withdraw events in the period; current mark-to-market
    value and an estimated fee share from indexed pool volume are shown.
  - BiB tokens and Time Crystals are memo items (no pool price).

Outputs under data/: land_pnl.json + land_pnl_*.csv
"""
from __future__ import annotations

import bisect
import csv
import json
import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

TERRAIN_TO_AFFINITY = {
    "Plains": "life", "Hills": "life",
    "Forest": "earth", "Jungle": "earth",
    "Mountain": "fire", "Badlands": "fire",
    "River": "water", "Lake": "water",
    "Swamp": "death", "Bog": "death",
    "Desert": "dragon", "Caldera": "dragon",
    "Tundra": "neutral", "Canyon": "neutral",
}
FOOD = {
    "life": "LATHEMEAL", "earth": "BREAD", "fire": "FROXMASH",
    "water": "STEW", "death": "PIE", "dragon": "DREIDAK", "neutral": "KARNMIX",
}
MAGIC = {
    "life": "VIRTULIUM", "earth": "SEED", "fire": "SPARKSTONE",
    "water": "STORM", "death": "SOUL", "dragon": "HELIO", "neutral": None,
}
MILL_MAGIC = {
    "LATHEMEAL": "VIRTULIUM", "BREAD": "SEED", "FROXMASH": "SPARKSTONE",
    "STEW": "STORM", "PIE": "SOUL", "DREIDAK": "HELIO", "KARNMIX": None,
}
BARS = {
    "IBAR": {"ore": "IRON", "food": 2.5},
    "TBAR": {"ore": "TIN", "food": 5.0},
    "CBAR": {"ore": "COPPER", "food": 10.0},
    "RBAR": {"ore": "RHODIUM", "food": 25.0},
    "VBAR": {"ore": "VANADIUM", "food": 50.0},
}
BP_FOOD = [500, 1000, 2000, 4000, 8000]
BP_RESEARCH = [1000, 2000, 4000, 6500, 10000]
BP_RESEARCH_AURA = [2000, 5000, 10000, 15000, 20000]
BUILDING_PREFIXES = {
    "MILL", "SAWMILL", "BLAST FURNACE", "BLASTFURNACE", "FOUNDRY",
    "AURA LAB", "AURALAB", "RUNOLOGY TOWER", "TOWER", "ARTIFICE ASSEMBLY",
    "ARCANE DISPENSARY",
}


def parse_ts(value: str) -> datetime:
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def iso(epoch_or_dt) -> str:
    if isinstance(epoch_or_dt, (int, float)):
        dt = datetime.fromtimestamp(epoch_or_dt, tz=timezone.utc)
    else:
        dt = epoch_or_dt
    return dt.isoformat().replace("+00:00", "Z")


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


def main() -> int:
    raw = json.loads((DATA / "land_pnl_raw.json").read_text(encoding="utf-8"))
    series = json.loads((DATA / "price_series.json").read_text(encoding="utf-8"))
    all_swaps = load_jsonl(DATA / "land_swaps.jsonl")

    period_start = datetime(2026, 12, 1, tzinfo=timezone.utc)
    period_end = parse_ts(raw.get("collected_at") or iso(datetime.now(timezone.utc)))

    deeds = raw.get("deeds") or []
    deed_by_uid = {d.get("deed_uid"): d for d in deeds if d.get("deed_uid")}
    deed_by_plot = {str(d.get("plot_id")): d for d in deeds if d.get("plot_id") is not None}
    # Some work orders reference plot_id but the deed payload may have a different
    # plot id spelling; also index by integer deed plot number where possible.
    for d in deeds:
        if d.get("plot_id") is not None:
            deed_by_plot[str(int(d["plot_id"]))] = d

    tokens = series.get("tokens") or {}
    latest_snapshot = {}
    for p in raw.get("pools") or []:
        if p.get("token_symbol"):
            latest_snapshot[str(p["token_symbol"]).upper()] = p

    times: dict[str, list[int]] = {}
    prices: dict[str, list[float]] = {}
    for sym, tok in tokens.items():
        pts = tok.get("points") or []
        times[sym.upper()] = [int(p["t"]) for p in pts]
        prices[sym.upper()] = [float(p["p"]) for p in pts]

    def base_price(sym: str, ts: float) -> float:
        sym = str(sym or "").upper()
        if not sym:
            return 0.0
        arr = times.get(sym) or []
        vals = prices.get(sym) or []
        if arr:
            idx = bisect.bisect_right(arr, int(ts)) - 1
            if idx < 0:
                idx = 0
            return vals[idx] if vals[idx] > 0 else 0.0
        p = latest_snapshot.get(sym) or {}
        try:
            return float(p.get("resource_price") or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def research_cost(ts: float) -> float:
        # Death-affinity Runology Tower replacement cost per Research.
        return (
            0.1 * base_price("ESSENCE", ts)
            + 0.3 * base_price("TRIFOIL", ts)
            + 2.0 * base_price("PIE", ts)
            + 1.0 * base_price("SOUL", ts)
        )

    def value_price(sym: str, ts: float) -> float:
        sym = str(sym or "").upper()
        if sym == "RESEARCH":
            return research_cost(ts)
        return base_price(sym, ts)

    def deed_affinity(plot_id) -> tuple[str, str, str | None]:
        d = deed_by_plot.get(str(plot_id)) if plot_id is not None else None
        terrain = (d or {}).get("deed_type") or "Tundra"
        aff = TERRAIN_TO_AFFINITY.get(terrain, "neutral")
        return aff, FOOD[aff], MAGIC.get(aff)

    def blueprint_unit_cost(item_symbol: str, plot_id, ts: float) -> float:
        symbol = str(item_symbol or "").upper()
        if "." not in symbol:
            return 0.0
        head, _, level_s = symbol.partition(".L")
        try:
            level = max(1, min(5, int(level_s)))
        except ValueError:
            return 0.0
        _aff, food, _magic = deed_affinity(plot_id)
        idx = level - 1
        research_qty = BP_RESEARCH_AURA[idx] if head.startswith("AURA") else BP_RESEARCH[idx]
        return BP_FOOD[idx] * value_price(food, ts) + research_qty * research_cost(ts)

    def output_unit_value(item_symbol: str, plot_id, ts: float) -> float:
        symbol = str(item_symbol or "").upper()
        if symbol == "RESEARCH":
            return research_cost(ts)
        if "." in symbol and symbol.split(".")[0] in BUILDING_PREFIXES:
            return blueprint_unit_cost(symbol, plot_id, ts)
        return value_price(symbol, ts)

    def recipe_inputs(item_symbol: str, plot_id) -> dict[str, float]:
        sym = str(item_symbol or "").upper()
        _aff, food, magic = deed_affinity(plot_id)
        if sym in MILL_MAGIC:
            out = {"GRAIN": 7.0, "WOOD": 0.5, "ESSENCE": 0.35 if sym == "KARNMIX" else 0.05}
            m = MILL_MAGIC[sym]
            if m:
                out[m] = 3.0
            return out
        if sym == "PLANK":
            return {"WOOD": 30.0, food: 5.0}
        if sym in BARS:
            b = BARS[sym]
            return {b["ore"]: 10.0, food: b["food"], "WOOD": 1.0}
        if sym == "RESEARCH":
            out = {food: 2.0, "ESSENCE": 0.1, "TRIFOIL": 0.3}
            if magic:
                out[magic] = 1.0
            return out
        if sym == "AURA":
            out = {food: 1.0, "ESSENCE": 0.04, "TRIFOIL": 0.15}
            for m in ("VIRTULIUM", "SEED", "SPARKSTONE", "STORM", "SOUL", "HELIO"):
                out[m] = 0.1
            return out
        if "." in sym and sym.split(".")[0] in BUILDING_PREFIXES:
            head, _, level_s = sym.partition(".L")
            try:
                level = max(1, min(5, int(level_s)))
            except ValueError:
                return {}
            idx = level - 1
            research_qty = BP_RESEARCH_AURA[idx] if head.startswith("AURA") else BP_RESEARCH[idx]
            return {food: float(BP_FOOD[idx]), "RESEARCH": float(research_qty)}
        return {}

    pnl_events: list[dict] = []
    production_flows: list[dict] = []
    taxes: list[dict] = []
    construction_memos: list[dict] = []
    work_orders_detail: list[dict] = []
    swap_details: list[dict] = []

    def add_pnl(ts: float, category: str, net_dec: float, description: str, **extra):
        rec = {
            "timestamp": iso(ts),
            "epoch": int(ts),
            "category": category,
            "net_dec": round(float(net_dec), 6),
            "description": description,
        }
        rec.update(extra)
        pnl_events.append(rec)

    def add_flow(ts: float, category: str, resource: str, direction: str, qty: float, price: float, value: float, **extra):
        rec = {
            "timestamp": iso(ts),
            "epoch": int(ts),
            "category": category,
            "resource": resource,
            "direction": direction,
            "quantity": round(float(qty), 6),
            "price_dec": round(float(price), 10),
            "value_dec": round(float(value), 6),
        }
        rec.update(extra)
        production_flows.append(rec)

    # ------------------------------------------------------------------
    # 1. Harvest / worksite reward actions
    # ------------------------------------------------------------------
    harvest_income_dec = 0.0
    harvest_food_dec = 0.0
    harvest_tax_dec = 0.0
    for r in raw.get("reward_actions") or []:
        sym = str(r.get("resource_symbol") or "").upper()
        if not sym or sym in {"MILL", "SAWMILL", "FOUNDRY", "TOWER", "BLAST FURNACE"}:
            continue
        created = parse_ts(r.get("created_date") or raw["cutoff"])
        if created < period_start or created > period_end:
            continue
        dur = float(r.get("duration") or 0.0)
        start = created - timedelta(hours=dur) if dur > 0 else created
        if dur > 0:
            overlap = max(0.0, (created - max(start, period_start)).total_seconds())
            frac = min(1.0, overlap / (dur * 3600.0))
        else:
            frac = 1.0
        if frac <= 0:
            continue
        claim = float(r.get("claim_amount") or 0.0) * frac
        received = float(r.get("amount_received") or 0.0) * frac
        tax_qty = float(r.get("amount_taxed") or 0.0) * frac
        grain_req = float(r.get("grain_required") or 0.0) * frac
        eaten = float(r.get("claim_amount_eaten") or 0.0) * frac
        if claim <= 0 and received <= 0:
            continue
        t = created.timestamp()
        price = value_price(sym, t)
        value = received * price
        add_pnl(t, "harvest_income", value, f"Høst {sym} ({r.get('deed_uid')})",
                resource=sym, tx_id=r.get("trx_id"), deed_uid=r.get("deed_uid"),
                region_uid=r.get("region_uid"), quantity=round(received, 6), price_dec=round(price, 10))
        add_flow(t, "harvest_income", sym, "in", received, price, value,
                 tx_id=r.get("trx_id"), deed_uid=r.get("deed_uid"),
                 description=r.get("trx_description"))
        harvest_income_dec += value
        tax_val = tax_qty * price
        harvest_tax_dec += tax_val
        if tax_qty > 0:
            taxes.append({
                "timestamp": iso(t), "type": "harvest", "resource": sym,
                "quantity": round(tax_qty, 6), "value_dec": round(tax_val, 6),
                "deed_uid": r.get("deed_uid"), "tx_id": r.get("trx_id"),
            })
        grain_from_inventory = max(0.0, grain_req - eaten)
        if grain_from_inventory > 0:
            gp = value_price("GRAIN", t)
            gv = grain_from_inventory * gp
            add_pnl(t, "harvest_food", -gv, f"Grain-foder ved harvest ({r.get('deed_uid')})",
                    resource="GRAIN", tx_id=r.get("trx_id"), deed_uid=r.get("deed_uid"),
                    quantity=round(grain_from_inventory, 6), price_dec=round(gp, 10))
            add_flow(t, "harvest_food", "GRAIN", "out", grain_from_inventory, gp, gv,
                     tx_id=r.get("trx_id"), deed_uid=r.get("deed_uid"),
                     description=r.get("trx_description"))
            harvest_food_dec += gv

    # ------------------------------------------------------------------
    # 2. Work orders (settled history + live completed/active)
    # ------------------------------------------------------------------
    orders: dict[int, dict] = {}
    for w in raw.get("work_orders_history") or []:
        wid = w.get("work_order_id")
        if wid is not None:
            orders[int(wid)] = {**w, "_source": "history"}
    for w in raw.get("work_orders_live") or []:
        wid = w.get("work_order_id")
        if wid is not None and int(wid) not in orders:
            orders[int(wid)] = {**w, "_source": "live"}

    wo_inputs_dec = 0.0
    wo_outputs_dec = 0.0
    wo_tax_dec = 0.0
    for wid, w in sorted(orders.items()):
        created = parse_ts(w.get("work_order_created_date") or w.get("start_date") or raw["cutoff"])
        if created < period_start or created > period_end:
            continue
        item_symbol = str(w.get("item_symbol") or "").upper()
        qty = float(w.get("total_quantity") or 0.0)
        plot_id = w.get("plot_id")
        inputs = recipe_inputs(item_symbol, plot_id)
        input_rows = []
        for res, per_unit in inputs.items():
            qty_in = qty * per_unit
            p = value_price(res, created.timestamp())
            val = qty_in * p
            if qty_in <= 0:
                continue
            wo_inputs_dec += val
            input_rows.append({"resource": res, "quantity": round(qty_in, 6), "price_dec": round(p, 10), "value_dec": round(val, 6)})
            add_pnl(created.timestamp(), "work_order_input", -val,
                    f"Work order #{wid} {item_symbol}: {res}",
                    resource=res, work_order_id=wid, item_symbol=item_symbol,
                    quantity=round(qty_in, 6), price_dec=round(p, 10))
            add_flow(created.timestamp(), "work_order_input", res, "out", qty_in, p, val,
                     work_order_id=wid, item_symbol=item_symbol, description=f"WO #{wid} {item_symbol}")

        # Output: history is settled/claimed. Live status 1 is completed but
        # unclaimed; status 2 is still active (WIP, no output yet).
        out_qty = 0.0
        out_ts = None
        out_state = None
        if w.get("_source") == "history":
            out_qty = float(w.get("player_quantity") or 0.0)
            out_ts = parse_ts(w.get("work_order_claim_date") or w.get("work_order_end_date") or w.get("end_date") or iso(period_end))
            out_state = "claimed"
        elif int(w.get("status") or 0) == 1:
            out_qty = float(w.get("player_quantity") or 0.0)
            out_ts = parse_ts(w.get("end_date") or w.get("work_order_end_date") or iso(period_end))
            out_state = "ready_unclaimed"
        else:
            out_state = "active_wip"
            out_ts = parse_ts(w.get("start_date") or iso(created))

        output_value = 0.0
        if out_qty > 0 and out_ts is not None:
            unit_val = output_unit_value(item_symbol, plot_id, out_ts.timestamp())
            output_value = out_qty * unit_val
            wo_outputs_dec += output_value
            add_pnl(out_ts.timestamp(), "work_order_output", output_value,
                    f"Work order #{wid} output {item_symbol} ({out_state})",
                    resource=item_symbol, work_order_id=wid, item_symbol=item_symbol,
                    quantity=round(out_qty, 6), price_dec=round(unit_val, 10), state=out_state)
            add_flow(out_ts.timestamp(), "work_order_output", item_symbol, "in", out_qty, unit_val, output_value,
                     work_order_id=wid, item_symbol=item_symbol, description=f"WO #{wid} {item_symbol}")

        tax_qty = 0.0
        tax_val = 0.0
        if w.get("_source") == "history" or int(w.get("status") or 0) == 1:
            total_qty = float(w.get("total_quantity") or 0.0)
            player_qty = float(w.get("player_quantity") or 0.0)
            tax_qty = max(0.0, total_qty - player_qty)
            if tax_qty > 0 and out_ts is not None:
                unit_val = output_unit_value(item_symbol, plot_id, out_ts.timestamp())
                tax_val = tax_qty * unit_val
                wo_tax_dec += tax_val
                taxes.append({
                    "timestamp": iso(out_ts), "type": "work_order", "resource": item_symbol,
                    "quantity": round(tax_qty, 6), "value_dec": round(tax_val, 6),
                    "work_order_id": wid, "item_symbol": item_symbol,
                })

        work_orders_detail.append({
            "work_order_id": wid,
            "item_symbol": item_symbol,
            "building_type": w.get("building_type"),
            "building_level": w.get("building_level"),
            "plot_id": plot_id,
            "total_quantity": qty,
            "player_quantity": float(w.get("player_quantity") or 0.0) if (w.get("_source") == "history" or int(w.get("status") or 0) == 1) else None,
            "state": out_state,
            "created": iso(created),
            "output_timestamp": iso(out_ts) if out_ts else None,
            "inputs": input_rows,
            "input_value_dec": round(sum(r["value_dec"] for r in input_rows), 6),
            "output_value_dec": round(output_value, 6),
            "tax_value_dec": round(tax_val, 6),
            "time_crystals_used": w.get("time_crystals_used") or 0,
        })

    # ------------------------------------------------------------------
    # 3. On-chain operations: construction/memos + Punger swaps
    # ------------------------------------------------------------------
    bib_used = 0
    time_crystals_speedup = 0
    construction_ops = []
    for op in raw.get("account_ops") or []:
        if op.get("id") != "sm_land_operation":
            continue
        j = op.get("json") or {}
        bop = j.get("op")
        ts = parse_ts(op.get("timestamp")).timestamp()
        if bop == "building_construction":
            bib = int(j.get("bib") or 0)
            bib_used += bib
            rec = {
                "timestamp": iso(ts), "op": bop, "bldg_type": j.get("bldg_type"),
                "target_level": j.get("target_level"), "deed_uids": j.get("deed_uids"),
                "bib": bib, "specialization": j.get("specialization"), "tx_id": op.get("trx_id"),
            }
            construction_ops.append(rec)
            construction_memos.append({
                "timestamp": iso(ts), "category": "construction_memo", "net_dec": 0.0,
                "description": f"Byggeri {j.get('bldg_type')} L{j.get('target_level')} med {bib} BiB",
                "bib": bib, "op": bop, "tx_id": op.get("trx_id"),
            })
        elif bop in ("worksite_wood_construction", "cancel_construction"):
            construction_ops.append({
                "timestamp": iso(ts), "op": bop, "deed_uids": j.get("deed_uids"),
                "project_id": j.get("project_id"), "tx_id": op.get("trx_id"),
            })
        elif bop == "swap_tokens":
            pass
        elif op.get("id") == "sm_speed_up_work_order":
            pass
    for op in raw.get("account_ops") or []:
        if op.get("id") == "sm_speed_up_work_order":
            tc = int((op.get("json") or {}).get("time_crystals") or 0)
            time_crystals_speedup += tc
            if tc:
                construction_memos.append({
                    "timestamp": op.get("timestamp"), "category": "speedup_memo", "net_dec": 0.0,
                    "description": f"Speed-up work order: {tc} Time Crystals",
                    "time_crystals": tc, "tx_id": op.get("trx_id"),
                })

    punger_swaps = [r for r in all_swaps if r.get("player") == "punger" and period_start.timestamp() <= r.get("epoch", 0) <= period_end.timestamp()]
    swap_result_dec = 0.0
    dec_spent_buys = 0.0
    dec_received_sells = 0.0
    resource_resource_dec_volume = 0.0
    swap_count = 0
    transfer_count = 0
    for r in punger_swaps:
        ts = int(r.get("epoch") or 0)
        tt = r.get("trade_type")
        if tt == "resource_resource":
            fs = str(r.get("from_symbol") or "").upper()
            tsym = str(r.get("to_symbol") or "").upper()
            in_amt = float(r.get("in_amount") or 0.0)
            out_amt = float(r.get("out_amount") or 0.0)
            out_dec_leg = float(r.get("out_dec") or 0.0)
            out_val = in_amt * value_price(fs, ts)
            in_val = out_amt * value_price(tsym, ts)
            net = in_val - out_val
            is_transfer = fs == tsym
            cat = "transfer" if is_transfer else "swap"
            if is_transfer:
                transfer_count += 1
            else:
                swap_count += 1
            resource_resource_dec_volume += out_dec_leg
            swap_result_dec += net
            # For the resource flow table, swaps are excluded (conversion),
            # but they are kept in the detailed swap table.
            add_pnl(ts, cat, net,
                    f"{'Transport' if is_transfer else 'Swap'} {fs} → {tsym}",
                    from_symbol=fs, to_symbol=tsym, in_amount=in_amt, out_amount=out_amt,
                    out_dec_leg=out_dec_leg, value_out_dec=round(out_val, 6), value_in_dec=round(in_val, 6),
                    tx_id=r.get("event_id"))
            swap_details.append({
                "timestamp": iso(ts), "trade_type": "transfer" if is_transfer else "swap",
                "from_symbol": fs, "to_symbol": tsym, "in_amount": round(in_amt, 6), "out_amount": round(out_amt, 6),
                "dec_leg": round(out_dec_leg, 6), "value_sent_dec": round(out_val, 6),
                "value_received_dec": round(in_val, 6), "net_dec": round(net, 6),
                "from_region": r.get("from_region"), "to_region": r.get("to_region"),
            })
        elif tt == "dec_to_resource":
            sym = str(r.get("resource_symbol") or "").upper()
            dec_in = float(r.get("dec_in") or 0.0)
            res_out = float(r.get("resource_out") or 0.0)
            in_val = res_out * value_price(sym, ts)
            net = in_val - dec_in
            dec_spent_buys += dec_in
            swap_count += 1
            swap_result_dec += net
            add_pnl(ts, "swap", net, f"Køb {sym} for DEC",
                    resource=sym, dec_in=round(dec_in, 6), resource_out=round(res_out, 6),
                    value_received_dec=round(in_val, 6), tx_id=r.get("event_id"))
            swap_details.append({
                "timestamp": iso(ts), "trade_type": "dec_to_resource", "resource_symbol": sym,
                "dec_in": round(dec_in, 6), "resource_out": round(res_out, 6),
                "value_sent_dec": round(dec_in, 6), "value_received_dec": round(in_val, 6),
                "net_dec": round(net, 6),
            })
        elif tt == "resource_to_dec":
            sym = str(r.get("resource_symbol") or "").upper()
            res_in = float(r.get("resource_in") or 0.0)
            dec_out = float(r.get("dec_out") or 0.0)
            out_val = res_in * value_price(sym, ts)
            net = dec_out - out_val
            dec_received_sells += dec_out
            swap_count += 1
            swap_result_dec += net
            add_pnl(ts, "swap", net, f"Salg {sym} for DEC",
                    resource=sym, resource_in=round(res_in, 6), dec_out=round(dec_out, 6),
                    value_sent_dec=round(out_val, 6), tx_id=r.get("event_id"))
            swap_details.append({
                "timestamp": iso(ts), "trade_type": "resource_to_dec", "resource_symbol": sym,
                "resource_in": round(res_in, 6), "dec_out": round(dec_out, 6),
                "value_sent_dec": round(out_val, 6), "value_received_dec": round(dec_out, 6),
                "net_dec": round(net, 6),
            })

    # ------------------------------------------------------------------
    # 4. LP positions + estimated fee income
    # ------------------------------------------------------------------
    pool_by_symbol = {str(p.get("token_symbol") or "").upper(): p for p in raw.get("pools") or []}

    # Indexed pool volume / fee estimates from all on-chain trades.
    pool_lp_fees: dict[str, float] = defaultdict(float)
    pool_lp_fees_by_day: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    pool_fee_volume_by_day: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))

    def add_pool_fee(sym: str, fee: float, volume: float, day: str):
        pool_lp_fees[sym] += fee
        pool_lp_fees_by_day[sym][day] += fee
        pool_fee_volume_by_day[sym][day] += volume

    for r in all_swaps:
        if r.get("kind") != "trade":
            continue
        ts = int(r.get("epoch") or 0)
        if ts < period_start.timestamp() or ts > period_end.timestamp():
            continue
        day = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
        tt = r.get("trade_type")
        try:
            if tt == "resource_resource":
                fs = str(r.get("from_symbol") or "").upper()
                tsym = str(r.get("to_symbol") or "").upper()
                out_dec = float(r.get("out_dec") or 0.0)
                # out_dec is after the 5% sell leg; gross value approx /0.95.
                gross = out_dec / 0.95
                lp_fee = gross * 0.025  # half of 5% fee goes to LPs
                if fs == tsym:
                    add_pool_fee(fs, lp_fee, gross, day)
                else:
                    add_pool_fee(fs, lp_fee / 2.0, gross / 2.0, day)
                    add_pool_fee(tsym, lp_fee / 2.0, gross / 2.0, day)
            elif tt == "dec_to_resource":
                sym = str(r.get("resource_symbol") or "").upper()
                dec_in = float(r.get("dec_in") or 0.0)
                add_pool_fee(sym, dec_in * 0.025, dec_in, day)
            elif tt == "resource_to_dec":
                sym = str(r.get("resource_symbol") or "").upper()
                dec_out = float(r.get("dec_out") or 0.0)
                gross = dec_out / 0.95
                add_pool_fee(sym, gross * 0.025, gross, day)
        except (TypeError, ValueError):
            continue

    # When did Punger first add liquidity to each pool? (time-weight fee income)
    lp_entry_ts: dict[str, float] = {}
    for o in raw.get("account_ops") or []:
        jj = o.get("json") or {}
        if jj.get("op") == "add_liquidity":
            sy = str(jj.get("resource_symbol") or "").upper()
            if not sy:
                continue
            try:
                ts_ = parse_ts(o.get("timestamp")).timestamp()
            except Exception:
                continue
            if sy not in lp_entry_ts or ts_ < lp_entry_ts[sy]:
                lp_entry_ts[sy] = ts_

    lp_positions = []
    lp_fee_income_dec = 0.0
    lp_fee_daily_rows = []
    for pos in raw.get("lp_positions") or []:
        if str(pos.get("token") or "").startswith("VESTING"):
            continue  # vesting mirror row of the same DEC-<pool> shares
        sym = str(pos.get("pool_symbol") or "").upper()
        shares = float(pos.get("balance") or 0.0)
        pool = pool_by_symbol.get(sym)
        if not pool or shares <= 0:
            continue
        total_shares = float(pool.get("total_shares") or 0.0)
        share_frac = shares / total_shares if total_shares > 0 else 0.0
        res_qty = float(pool.get("resource_quantity") or 0.0)
        dec_qty = float(pool.get("dec_quantity") or 0.0)
        res_price = float(pool.get("resource_price") or 0.0)
        pool_value = dec_qty + res_qty * res_price
        position_value = share_frac * pool_value
        active_from = max(period_start.timestamp(), lp_entry_ts.get(sym, period_start.timestamp()))
        fee_income = 0.0
        for day in sorted(pool_lp_fees_by_day.get(sym, {})):
            day_start_ts = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=timezone.utc).timestamp()
            active_sec = max(0.0, min(day_start_ts + 86400.0, period_end.timestamp()) - max(day_start_ts, active_from))
            day_frac = active_sec / 86400.0
            day_fee = pool_lp_fees_by_day[sym][day] * share_frac * day_frac
            fee_income += day_fee
            day_vol = pool_fee_volume_by_day[sym].get(day, 0.0) * day_frac
            day_end = datetime.strptime(day, "%Y-%m-%d").replace(
                hour=23, minute=59, second=59, tzinfo=timezone.utc
            )
            event_ts = min(day_end, period_end)
            lp_fee_daily_rows.append({
                "date": day,
                "pool_symbol": sym,
                "fee_dec": round(day_fee, 6),
                "pool_fee_volume_dec": round(day_vol, 6),
            })
            if day_fee > 0:
                add_pnl(event_ts.timestamp(), "lp_fee", day_fee,
                        f"Estimeret LP-fee {sym} ({day})",
                        resource=sym, pool_symbol=sym, day=day,
                        share_pct=round(share_frac * 100.0, 6))
        lp_fee_income_dec += fee_income
        lp_positions.append({
            "token": pos.get("token") or f"DEC-{sym}",
            "pool_symbol": sym,
            "shares": round(shares, 6),
            "total_shares": round(total_shares, 6),
            "share_pct": round(share_frac * 100.0, 6),
            "resource_share": round(share_frac * res_qty, 6),
            "dec_share": round(share_frac * dec_qty, 6),
            "reserve_value_dec": round(pool_value, 2),
            "position_value_dec": round(position_value, 2),
            "estimated_fee_income_dec": round(fee_income, 2),
            "pool_lp_fee_volume_dec": round(pool_lp_fees.get(sym, 0.0), 2),
            "deposits_in_period": 0,
            "withdrawals_in_period": 0,
            "active_from": iso(active_from),
            "note": "Fee-indtægt er tidsvægtet fra første add_liquidity-op (share antages konstant derefter).",
        })

    # ------------------------------------------------------------------
    # 5. Current inventory value (memo / balance sheet)
    # ------------------------------------------------------------------
    inventory: dict[str, float] = defaultdict(float)
    for region in raw.get("region_balances") or []:
        for b in region.get("resource_balances") or []:
            sym = str(b.get("symbol") or "").upper()
            if sym:
                inventory[sym] += float(b.get("amount") or 0.0)
    inventory_rows = []
    for sym, qty in sorted(inventory.items()):
        price = value_price(sym, period_end.timestamp())
        inventory_rows.append({
            "resource": sym,
            "quantity": round(qty, 6),
            "price_dec": round(price, 10),
            "value_dec": round(qty * price, 2),
        })

    # ------------------------------------------------------------------
    # 6. Aggregations
    # ------------------------------------------------------------------
    by_category = defaultdict(float)
    for e in pnl_events:
        by_category[e["category"]] += e["net_dec"]

    by_resource: dict[str, dict] = {}
    for f in production_flows:
        sym = f["resource"]
        row = by_resource.setdefault(sym, {
            "resource": sym,
            "qty_in": 0.0, "qty_out": 0.0,
            "value_in_dec": 0.0, "value_out_dec": 0.0,
        })
        if f["direction"] == "in":
            row["qty_in"] += f["quantity"]
            row["value_in_dec"] += f["value_dec"]
        else:
            row["qty_out"] += f["quantity"]
            row["value_out_dec"] += f["value_dec"]
    by_resource_rows = []
    for sym, row in sorted(by_resource.items()):
        row["qty_net"] = round(row["qty_in"] - row["qty_out"], 6)
        row["value_net_dec"] = round(row["value_in_dec"] - row["value_out_dec"], 6)
        row["qty_in"] = round(row["qty_in"], 6)
        row["qty_out"] = round(row["qty_out"], 6)
        row["value_in_dec"] = round(row["value_in_dec"], 2)
        row["value_out_dec"] = round(row["value_out_dec"], 2)
        by_resource_rows.append(row)

    operating_categories = {"harvest_income", "harvest_food", "work_order_input", "work_order_output"}
    operating_result = sum(by_category.get(c, 0.0) for c in operating_categories)
    total_net = operating_result + by_category.get("swap", 0.0) + by_category.get("transfer", 0.0) + by_category.get("lp_fee", 0.0)

    # Daily series (UTC date) of P&L components.
    daily = defaultdict(lambda: {"date": None, "harvest": 0.0, "work_order": 0.0, "swap_transfer": 0.0, "lp_fee": 0.0})
    for e in pnl_events:
        day = parse_ts(e["timestamp"]).strftime("%Y-%m-%d")
        d = daily[day]
        d["date"] = day
        if e["category"] in ("harvest_income", "harvest_food"):
            d["harvest"] += e["net_dec"]
        elif e["category"] in ("work_order_input", "work_order_output"):
            d["work_order"] += e["net_dec"]
        elif e["category"] in ("swap", "transfer"):
            d["swap_transfer"] += e["net_dec"]
        elif e["category"] == "lp_fee":
            d["lp_fee"] += e["net_dec"]
    daily_rows = []
    running = 0.0
    for day in sorted(daily):
        d = daily[day]
        net = d["harvest"] + d["work_order"] + d["swap_transfer"] + d["lp_fee"]
        running += net
        daily_rows.append({
            "date": day,
            "harvest_dec": round(d["harvest"], 2),
            "work_order_dec": round(d["work_order"], 2),
            "swap_transfer_dec": round(d["swap_transfer"], 2),
            "lp_fee_dec": round(d["lp_fee"], 2),
            "net_dec": round(net, 2),
            "cumulative_net_dec": round(running, 2),
        })

    active_wip_cost = sum(
        w["input_value_dec"] for w in work_orders_detail if w.get("state") == "active_wip"
    )
    ready_unclaimed_value = sum(
        w["output_value_dec"] for w in work_orders_detail if w.get("state") == "ready_unclaimed"
    )

    payload = {
        "player": raw.get("player") or "punger",
        "period_start": iso(period_start),
        "period_end": iso(period_end),
        "generated_at": iso(datetime.now(timezone.utc).replace(microsecond=0)),
        "sources": [
            "Hive custom_json sm_land_operation (Punger operations)",
            "Hive custom_json sm_place_work_order / sm_claim_work_orders / sm_set_building_props / sm_speed_up_work_order",
            "vapi.splinterlands.com /land/resources/rewardactions/{deed_uid}",
            "vapi.splinterlands.com /land/buildings/wo/history and /wo/live",
            "vapi.splinterlands.com /land/liquidity/pools, /pools/{player}/{token}, /region/{player}",
            "Indexed Hive swaps from data/land_swaps.jsonl",
        ],
        "summary": {
            "harvest_income_dec": round(by_category.get("harvest_income", 0.0), 2),
            "harvest_food_dec": round(by_category.get("harvest_food", 0.0), 2),
            "work_order_inputs_dec": round(by_category.get("work_order_input", 0.0), 2),
            "work_order_outputs_dec": round(by_category.get("work_order_output", 0.0), 2),
            "active_wip_cost_dec": round(active_wip_cost, 2),
            "ready_unclaimed_outputs_dec": round(ready_unclaimed_value, 2),
            "operating_result_dec": round(operating_result, 2),
            "swap_result_dec": round(by_category.get("swap", 0.0), 2),
            "transfer_result_dec": round(by_category.get("transfer", 0.0), 2),
            "lp_fee_income_dec": round(by_category.get("lp_fee", 0.0), 2),
            "total_net_dec": round(total_net, 2),
            "taxes_memo_dec": round(harvest_tax_dec + wo_tax_dec, 2),
            "harvest_tax_dec": round(harvest_tax_dec, 2),
            "work_order_tax_dec": round(wo_tax_dec, 2),
            "dec_spent_on_buys_dec": round(dec_spent_buys, 2),
            "dec_received_from_sells_dec": round(dec_received_sells, 2),
            "resource_resource_swap_dec": round(resource_resource_dec_volume, 2),
            "swap_count": swap_count,
            "transfer_count": transfer_count,
            "bib_used": bib_used,
            "time_crystals_speedup": time_crystals_speedup,
            "dec_staked_total": raw.get("dec_staked_total"),
            "lp_position_value_dec": round(sum(p["position_value_dec"] for p in lp_positions), 2),
            "inventory_value_dec": round(sum(r["value_dec"] for r in inventory_rows), 2),
        },
        "by_category": {k: round(v, 2) for k, v in sorted(by_category.items())},
        "by_resource": by_resource_rows,
        "daily": daily_rows,
        "work_orders": work_orders_detail,
        "swaps": swap_details,
        "lp_positions": lp_positions,
        "lp_fee_daily": lp_fee_daily_rows,
        "inventory": inventory_rows,
        "taxes": taxes,
        "construction_ops": construction_ops,
        "construction_memos": construction_memos,
        "events": sorted(pnl_events, key=lambda e: (e["epoch"], e["category"], e["description"])),
        "limitations": [
            "P&L er en markedsværdi-flow-opgørelse fra 1. dec 2026 til indsamlingstidspunktet; den er ikke en revisionsattesteret equity-opgørelse.",
            "Harvest-poster med duration, der starter før 1. dec, er prorata-beskåret efter overlap med perioden.",
            "Research og blueprints er soulbound og har ingen poolpris; de er værdiansat til erstatningskost (inputs) og markeret som estimat.",
            "BiB-tokens og Time Crystals er medtaget som memo-forbrug, men ikke prissat i DEC (ingen poolpris).",
            "LP-positionen er mark-to-market nu; præcis historisk værdi/impermanent loss kræver pool-reservehistorik, som vapi ikke leverer. Fee-indtægt er estimeret ud fra indexeret volumen og nuværende LP-andel.",
            "Swaps er værdiansat mod time-median-markedsprisen; derfor kan 'swap_result' indeholde både fee/slippage og støj fra tynde pools.",
            "DEC-staking (50.000 pr. bygning) er kapital bundet på plots, ikke en driftsomkostning; beløbet vises kun som memo.",
        ],
    }

    (DATA / "land_pnl.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    def write_csv(name: str, rows: list[dict], fields: list[str]):
        path = DATA / name
        with path.open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)

    write_csv("land_pnl_by_resource.csv", by_resource_rows,
              ["resource", "qty_in", "qty_out", "qty_net", "value_in_dec", "value_out_dec", "value_net_dec"])
    write_csv("land_pnl_daily.csv", daily_rows,
              ["date", "harvest_dec", "work_order_dec", "swap_transfer_dec", "lp_fee_dec", "net_dec", "cumulative_net_dec"])
    write_csv("land_pnl_swaps.csv", swap_details,
              ["timestamp", "trade_type", "from_symbol", "to_symbol", "resource_symbol", "in_amount", "out_amount",
               "dec_in", "dec_out", "dec_leg", "value_sent_dec", "value_received_dec", "net_dec"])
    write_csv("land_pnl_work_orders.csv", work_orders_detail,
              ["work_order_id", "item_symbol", "building_type", "building_level", "plot_id", "total_quantity", "player_quantity",
               "state", "created", "output_timestamp", "input_value_dec", "output_value_dec", "tax_value_dec", "time_crystals_used"])
    write_csv("land_pnl_events.csv", sorted(pnl_events, key=lambda e: (e["epoch"], e["category"])),
              ["timestamp", "epoch", "category", "net_dec", "description", "resource", "from_symbol", "to_symbol",
               "quantity", "price_dec", "work_order_id", "tx_id"])

    print(json.dumps(payload["summary"], indent=2, ensure_ascii=False))
    print(f"Wrote {DATA/'land_pnl.json'} and CSV series")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
