#!/usr/bin/env python3
"""Build the interactive Punger land P&L dashboard.

Reads data/land_pnl.json and writes data/land_pnl_dashboard.html.
Self-contained: no external JS/CSS; data is embedded inline.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

HTML = r"""<!doctype html>
<html lang="da">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Punger — Land P&amp;L</title>
<style>
:root{
  --bg:#f5f2e9; --card:#fffdf7; --ink:#1c2430; --muted:#6d7584; --line:#d9d0be;
  --accent:#0b6b5e; --accent2:#b7791f; --good:#18794e; --bad:#b23a48; --soft:#efe8d8;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font-family:Inter,ui-sans-serif,system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
header{padding:22px 26px 18px;border-bottom:1px solid var(--line);background:linear-gradient(135deg,#fffdf7,#ede5d4)}
h1{margin:0 0 6px;font-size:23px;letter-spacing:-.02em}
.sub{color:var(--muted);font-size:13px;line-height:1.5}
.wrap{max-width:1500px;margin:0 auto;padding:18px 24px 48px}
.cards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:14px 0}
@media(max-width:980px){.cards{grid-template-columns:repeat(2,1fr)}}
@media(max-width:560px){.cards{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;box-shadow:0 1px 2px rgba(0,0,0,.04)}
.kpi{padding:14px 16px}
.kpi .label{font-size:12px;color:var(--muted);margin-bottom:6px}
.kpi .value{font-size:24px;font-weight:750;font-variant-numeric:tabular-nums;letter-spacing:-.02em}
.kpi .subv{font-size:11px;color:var(--muted);margin-top:4px}
.pos{color:var(--good)} .neg{color:var(--bad)}
.tabs{display:flex;gap:8px;flex-wrap:wrap;margin:14px 0 12px}
.tab{font:inherit;font-size:13px;padding:8px 12px;border-radius:9px;border:1px solid var(--line);background:var(--card);cursor:pointer}
.tab.active{background:var(--accent);color:#fff;border-color:var(--accent)}
.filterbar{display:flex;gap:8px;flex-wrap:wrap;align-items:center;padding:10px 14px;margin:0 0 12px;border:1px solid var(--line);border-radius:12px;background:var(--card)}
.filterbar .flabel{font-size:12px;color:var(--muted);margin-right:4px}
.range-btn{font:inherit;font-size:12px;padding:7px 10px;border-radius:8px;border:1px solid var(--line);background:#fbf8ef;color:var(--ink);cursor:pointer}
.range-btn.active{background:var(--accent);color:#fff;border-color:var(--accent)}
.period-label{font-size:12px;color:var(--muted);margin-left:auto}
.refresh-btn{font:inherit;font-size:12px;font-weight:700;padding:8px 11px;border-radius:8px;border:1px solid var(--accent);background:var(--card);color:var(--accent);cursor:pointer}
.refresh-btn:hover{background:var(--accent);color:#fff}
.refresh-btn:disabled{opacity:.65;cursor:wait}
.refresh-btn.loading::before{content:"";display:inline-block;width:11px;height:11px;margin-right:6px;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;vertical-align:-1px;animation:spin .75s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
.refresh-status{font-size:12px;color:var(--muted)}
.refresh-status.error{color:var(--bad)}
.refresh-status.ok{color:var(--good)}
.panel{display:none}.panel.active{display:block}
.card-pad{padding:16px}
h2{font-size:16px;margin:0 0 10px}
h3{font-size:13px;margin:16px 0 8px;color:var(--muted);text-transform:uppercase;letter-spacing:.05em}
.grid2{display:grid;grid-template-columns:minmax(0,1.4fr) minmax(0,1fr);gap:14px}
@media(max-width:1000px){.grid2{grid-template-columns:1fr}}
canvas{width:100%;height:360px;display:block}
.tooltip{position:absolute;pointer-events:none;display:none;z-index:5;background:rgba(28,36,48,.95);color:#fff;padding:8px 10px;border-radius:8px;font-size:12px;line-height:1.45;min-width:180px}
.chart-wrap{position:relative;padding:14px 14px 8px}
table{width:100%;border-collapse:collapse;font-size:12px}
th,td{padding:8px 9px;border-bottom:1px solid #ece5d7;text-align:right;vertical-align:top}
th{background:#f0e9db;color:#4d5664;font-size:11px;text-transform:uppercase;letter-spacing:.04em;position:sticky;top:0}
td:first-child,th:first-child{text-align:left}
tr:hover td{background:#fbf8ef}
.num{font-variant-numeric:tabular-nums}
.pos-txt{color:var(--good);font-weight:650}.neg-txt{color:var(--bad);font-weight:650}
.table-wrap{max-height:520px;overflow:auto;border:1px solid var(--line);border-radius:10px;background:var(--card)}
.controls{display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin:0 0 10px}
input,select{font:inherit;font-size:13px;padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink)}
input[type=search]{min-width:240px}
.muted{color:var(--muted)}
.small{font-size:11px;color:var(--muted);line-height:1.5}
.pill{display:inline-block;padding:3px 7px;border-radius:999px;background:var(--soft);font-size:11px;color:#4d5664}
.lp-card{padding:16px;margin-bottom:12px}
.lp-head{display:flex;justify-content:space-between;gap:10px;align-items:baseline;margin-bottom:8px}
.lp-name{font-size:16px;font-weight:750}
.lp-stats{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}
@media(max-width:800px){.lp-stats{grid-template-columns:repeat(2,1fr)}}
.lp-stat{background:#fbf8ef;border:1px solid #ece5d7;border-radius:9px;padding:9px 10px}
.lp-stat .k{font-size:10px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.lp-stat .v{font-size:16px;font-weight:700;margin-top:3px;font-variant-numeric:tabular-nums}
ul.notes{margin:8px 0 0;padding-left:20px;line-height:1.65;font-size:13px}
ul.notes li{margin-bottom:5px}
.summary-mini{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:10px}
@media(max-width:700px){.summary-mini{grid-template-columns:repeat(2,1fr)}}
.mini{background:#fbf8ef;border:1px solid #ece5d7;border-radius:9px;padding:8px 10px}
.mini .k{font-size:10px;color:var(--muted)}
.mini .v{font-size:14px;font-weight:650;font-variant-numeric:tabular-nums;margin-top:3px}
.state{font-size:11px;padding:2px 6px;border-radius:999px;background:#e8f3ec;color:#18794e}
.state.wip{background:#fff3d8;color:#8a5a09}
.state.ready{background:#e7edf9;color:#274c91}
footer{margin-top:18px;color:var(--muted);font-size:12px;line-height:1.55}
</style>
</head>
<body>
<header>
  <h1>Punger — Splinterlands Land P&amp;L</h1>
  <div class="sub" id="subtitle"></div>
</header>
<div class="wrap">
  <div class="filterbar">
    <span class="flabel">Periode:</span>
    <button class="range-btn" data-range="24h">24 timer</button>
    <button class="range-btn" data-range="7d">7 dage</button>
    <button class="range-btn" data-range="30d">1 måned</button>
    <button class="range-btn active" data-range="all">Alt</button>
    <span class="period-label" id="periodLabel"></span>
    <button id="refreshPnl" class="refresh-btn" type="button">↻ Refresh data</button>
    <span id="refreshPnlStatus" class="refresh-status" aria-live="polite"></span>
  </div>
  <div class="cards" id="kpis"></div>
  <div class="tabs" id="tabs">
    <button class="tab active" data-tab="overview">Overblik</button>
    <button class="tab" data-tab="resources">Ressourcer</button>
    <button class="tab" data-tab="workorders">Work orders</button>
    <button class="tab" data-tab="swaps">Swaps &amp; transfers</button>
    <button class="tab" data-tab="lp">Liquidity pools</button>
    <button class="tab" data-tab="events">Transaktioner</button>
    <button class="tab" data-tab="notes">Forbehold</button>
  </div>

  <section class="panel active" id="panel-overview">
    <div class="grid2">
      <div class="card chart-wrap">
        <h2>Daglig P&amp;L og akkumuleret netto (DEC)</h2>
        <canvas id="dailyChart"></canvas>
        <div class="tooltip" id="dailyTip"></div>
      </div>
      <div class="card card-pad">
        <h2>P&amp;L pr. transaktionstype</h2>
        <div class="table-wrap" style="max-height:360px"><table id="categoryTable"></table></div>
      </div>
    </div>
    <div class="card card-pad" style="margin-top:14px">
      <h2>Sådan er P&amp;L'en opgjort</h2>
      <ul class="notes" id="methodNotes"></ul>
    </div>
  </section>

  <section class="panel" id="panel-resources">
    <div class="card card-pad">
      <div class="controls">
        <input id="resourceSearch" type="search" placeholder="Søg materiale…">
        <span class="small" id="resourceHint"></span>
      </div>
      <div class="table-wrap"><table id="resourceTable"></table></div>
    </div>
  </section>

  <section class="panel" id="panel-workorders">
    <div class="card card-pad">
      <h2>Work orders</h2>
      <div class="table-wrap"><table id="woTable"></table></div>
    </div>
  </section>

  <section class="panel" id="panel-swaps">
    <div class="card card-pad">
      <h2>Swaps, salg og regionale transfers</h2>
      <div class="table-wrap"><table id="swapTable"></table></div>
    </div>
  </section>

  <section class="panel" id="panel-lp">
    <div id="lpCards"></div>
    <div class="card card-pad">
      <h2>LP-metode</h2>
      <ul class="notes" id="lpNotes"></ul>
    </div>
  </section>

  <section class="panel" id="panel-events">
    <div class="card card-pad">
      <div class="controls">
        <select id="eventCategory"><option value="ALL">Alle kategorier</option></select>
        <input id="eventSearch" type="search" placeholder="Søg beskrivelse/materiale…">
        <span class="small" id="eventHint"></span>
      </div>
      <div class="table-wrap" style="max-height:640px"><table id="eventTable"></table></div>
    </div>
  </section>

  <section class="panel" id="panel-notes">
    <div class="card card-pad">
      <h2>Forbehold og begrænsninger</h2>
      <ul class="notes" id="limitations"></ul>
      <h3>Datakilder</h3>
      <ul class="notes" id="sources"></ul>
    </div>
  </section>

  <footer>
    Markedsværdi-flow-opgørelse fra on-chain-data. Ingen transaktioner er udført; alt er read-only.
  </footer>
</div>
<script>__JS__</script>
</body>
</html>
"""


def main() -> int:
    src = DATA / "land_pnl.json"
    payload = json.loads(src.read_text(encoding="utf-8"))
    data_js = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    js_path = ROOT / "scripts" / "land_pnl_dashboard.js"
    js = js_path.read_text(encoding="utf-8").replace("__DATA__", data_js)
    html = HTML.replace("__JS__", js)
    out = DATA / "land_pnl_dashboard.html"
    out.write_text(html, encoding="utf-8")
    print(f"P&L dashboard: {out} ({out.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
