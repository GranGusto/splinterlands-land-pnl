let DATA = __DATA__;
const $ = (id) => document.getElementById(id);
const fmt = (v, digits=2) => {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
  return Number(v).toLocaleString('da-DK', {minimumFractionDigits: digits, maximumFractionDigits: digits});
};
const fmtSigned = (v) => {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '—';
  const n = Number(v);
  return (n > 0 ? '+' : '') + fmt(n, 2);
};
const fmtQty = (v) => {
  if (v === null || v === undefined) return '—';
  return Number(v).toLocaleString('da-DK', {maximumFractionDigits: 4});
};
const fmtTs = (s) => String(s || '').replace('T',' ').replace('Z',' UTC');
const cls = (v) => Number(v) > 0.0001 ? 'pos-txt' : (Number(v) < -0.0001 ? 'neg-txt' : '');
const toEpoch = (s) => Date.parse(s) / 1000;
let PERIOD_START = toEpoch(DATA.period_start);
let PERIOD_END = toEpoch(DATA.period_end);

const STATE = {
  range: 'all',
  events: [],
  taxes: [],
  swaps: [],
  memos: [],
  byCategory: {},
  daily: [],
};

function bounds(range) {
  if (range === '24h') return [PERIOD_END - 24*3600, PERIOD_END];
  if (range === '7d') return [PERIOD_END - 7*24*3600, PERIOD_END];
  if (range === '30d') return [PERIOD_END - 30*24*3600, PERIOD_END];
  return [PERIOD_START, PERIOD_END];
}
function inRange(ts, range) {
  const b = bounds(range);
  return Number(ts) >= b[0] && Number(ts) <= b[1];
}
function rangeLabel(range) {
  return { '24h':'24 timer', '7d':'7 dage', '30d':'1 måned', 'all':'Alt' }[range] || range;
}
function dateFloor(epoch) {
  const d = new Date(epoch * 1000);
  d.setUTCHours(0,0,0,0);
  return d;
}
function dateStr(epoch) {
  return new Date(epoch * 1000).toISOString().slice(0,10);
}

function computeSummary(events, taxes, swaps, memos) {
  const byCat = {};
  events.forEach(e => { byCat[e.category] = (byCat[e.category] || 0) + Number(e.net_dec || 0); });
  const harvest = (byCat.harvest_income || 0) + (byCat.harvest_food || 0);
  const wo = (byCat.work_order_input || 0) + (byCat.work_order_output || 0);
  const operating = (byCat.harvest_income || 0) + (byCat.harvest_food || 0) + (byCat.work_order_input || 0) + (byCat.work_order_output || 0);
  const swapResult = (byCat.swap || 0) + (byCat.transfer || 0);
  const lpFee = byCat.lp_fee || 0;
  const total = operating + swapResult + lpFee;
  const taxesMemo = taxes.reduce((a,t) => a + Number(t.value_dec || 0), 0);
  const decSpentBuys = swaps.filter(r => r.trade_type === 'dec_to_resource').reduce((a,r) => a + Number(r.dec_in || 0), 0);
  const decReceivedSells = swaps.filter(r => r.trade_type === 'resource_to_dec').reduce((a,r) => a + Number(r.dec_out || 0), 0);
  const rrVol = swaps.filter(r => r.trade_type === 'swap' || r.trade_type === 'transfer').reduce((a,r) => a + Number(r.dec_leg || 0), 0);
  const swapCount = swaps.filter(r => r.trade_type !== 'transfer').length;
  const transferCount = swaps.filter(r => r.trade_type === 'transfer').length;
  const bib = memos.filter(m => m.bib).reduce((a,m) => a + Number(m.bib || 0), 0);
  const tc = memos.filter(m => m.time_crystals).reduce((a,m) => a + Number(m.time_crystals || 0), 0);
  return {
    byCategory: byCat,
    harvest_dec: harvest,
    work_order_dec: wo,
    operating_result_dec: operating,
    swap_result_dec: byCat.swap || 0,
    transfer_result_dec: byCat.transfer || 0,
    lp_fee_income_dec: lpFee,
    total_net_dec: total,
    taxes_memo_dec: taxesMemo,
    dec_spent_on_buys_dec: decSpentBuys,
    dec_received_from_sells_dec: decReceivedSells,
    resource_resource_swap_dec: rrVol,
    swap_count: swapCount,
    transfer_count: transferCount,
    bib_used: bib,
    time_crystals_speedup: tc,
  };
}

function renderKPIs(sum) {
  const range = rangeLabel(STATE.range);
  const cards = [
    ['Samlet netto', sum.total_net_dec, `${range} · efter gebyrer og LP-fee`],
    ['Driftsresultat', sum.operating_result_dec, `${range} · høst + work orders`],
    ['Swap/transfer', sum.swap_result_dec + sum.transfer_result_dec, `${range} · markedsværdi vs. execution`],
    ['LP fee-estimat', sum.lp_fee_income_dec, `${range} · GRAIN + VOUCHER`],
  ];
  $('kpis').innerHTML = cards.map(([label,val,sub]) => `
    <div class="card kpi">
      <div class="label">${label}</div>
      <div class="value ${cls(val)}">${fmtSigned(val)}</div>
      <div class="subv">DEC · ${sub}</div>
    </div>`).join('');
  $('subtitle').textContent = `${DATA.period_start.slice(0,10)} → ${DATA.period_end.slice(0,10)} · ${DATA.player} · genereret ${fmtTs(DATA.generated_at)} · alle tal i DEC`;
}

function renderMethod() {
  $('methodNotes').innerHTML = [
    'Produktion og forbrug (høst, work orders, foder) værdiansættes til time-median-markedspris i DEC.',
    'Research og blueprints har ingen poolpris og værdiansættes til erstatningskost (input-opskrift); markeret som estimat.',
    'Swaps værdiansættes som modtaget værdi minus afgivet værdi; køb/salg af lager er dermed ikke dobbelttalt.',
    'Harvest og work-order-skatter er vist særskilt; indtægter/output er allerede netto efter skat.',
    'BiB, Time Crystals og DEC-staking er memo-poster; de er ikke prissat som driftsomkostning i DEC.',
  ].map(x => `<li>${x}</li>`).join('');
  $('limitations').innerHTML = (DATA.limitations || []).map(x => `<li>${x}</li>`).join('');
  $('sources').innerHTML = (DATA.sources || []).map(x => `<li>${x}</li>`).join('');
}

function renderCategoryTable(byCategory) {
  const rows = Object.entries(byCategory).sort((a,b) => a[0].localeCompare(b[0]));
  const label = {
    harvest_income:'Høstindtægt (netto)', harvest_food:'Grain-foder ved høst',
    work_order_input:'Work-order inputs', work_order_output:'Work-order outputs',
    swap:'Swap-resultat', transfer:'Transport/transfer-resultat', lp_fee:'LP fee-estimat'
  };
  $('categoryTable').innerHTML = `<thead><tr><th>Kategori</th><th>Netto DEC</th></tr></thead><tbody>` +
    rows.map(([k,v]) => `<tr><td>${label[k] || k}</td><td class="num ${cls(v)}">${fmtSigned(v)}</td></tr>`).join('') +
    `</tbody>`;
}

function renderResources(events) {
  const q = ($('resourceSearch').value || '').toLowerCase();
  const byRes = {};
  events.forEach(e => {
    if (!e.resource) return;
    if (!['harvest_income','harvest_food','work_order_input','work_order_output'].includes(e.category)) return;
    const r = byRes[e.resource] || (byRes[e.resource] = {resource:e.resource, qty_in:0, qty_out:0, value_in_dec:0, value_out_dec:0});
    const qty = Number(e.quantity || 0);
    const val = Math.abs(Number(e.net_dec || 0));
    if (e.category === 'harvest_income' || e.category === 'work_order_output') {
      r.qty_in += qty; r.value_in_dec += val;
    } else {
      r.qty_out += qty; r.value_out_dec += val;
    }
  });
  const rows = Object.values(byRes)
    .map(r => ({...r, qty_net:r.qty_in-r.qty_out, value_net_dec:r.value_in_dec-r.value_out_dec}))
    .filter(r => r.resource.toLowerCase().includes(q))
    .sort((a,b) => a.resource.localeCompare(b.resource));
  $('resourceHint').textContent = `${rows.length} materialer · ${rangeLabel(STATE.range)}`;
  $('resourceTable').innerHTML = `<thead><tr>
    <th>Materiale</th><th>Qty ind</th><th>Qty ud</th><th>Qty netto</th>
    <th>Værdi ind</th><th>Værdi ud</th><th>Netto DEC</th></tr></thead><tbody>` +
    rows.map(r => `<tr>
      <td><b>${r.resource}</b></td>
      <td class="num">${fmtQty(r.qty_in)}</td>
      <td class="num">${fmtQty(r.qty_out)}</td>
      <td class="num">${fmtQty(r.qty_net)}</td>
      <td class="num">${fmt(r.value_in_dec, 2)}</td>
      <td class="num">${fmt(r.value_out_dec, 2)}</td>
      <td class="num ${cls(r.value_net_dec)}">${fmtSigned(r.value_net_dec)}</td>
    </tr>`).join('') + `</tbody>`;
}

function stateBadge(state) {
  const label = {claimed:'Claimed', ready_unclaimed:'Ready/ucl.', active_wip:'Aktiv WIP'}[state] || state;
  const c = state === 'active_wip' ? 'wip' : (state === 'ready_unclaimed' ? 'ready' : '');
  return `<span class="state ${c}">${label}</span>`;
}

function renderWorkOrders(events, taxes) {
  const byWo = {};
  events.forEach(e => {
    if (e.work_order_id === undefined || e.work_order_id === null) return;
    const key = String(e.work_order_id);
    const r = byWo[key] || (byWo[key] = {input:0, output:0});
    if (e.category === 'work_order_input') r.input += Number(e.net_dec || 0);
    if (e.category === 'work_order_output') r.output += Number(e.net_dec || 0);
  });
  const taxByWo = {};
  taxes.forEach(t => {
    if (t.work_order_id === undefined || t.work_order_id === null) return;
    const key = String(t.work_order_id);
    taxByWo[key] = (taxByWo[key] || 0) + Number(t.value_dec || 0);
  });
  const rows = (DATA.work_orders || []).filter(w => byWo[String(w.work_order_id)]);
  $('woTable').innerHTML = `<thead><tr>
    <th>#</th><th>Item</th><th>Bygning</th><th>Status</th><th>Qty</th><th>Modtaget</th>
    <th>Inputværdi</th><th>Outputværdi</th><th>Netto</th><th>Skat memo</th><th>Inputs</th></tr></thead><tbody>` +
    rows.map(w => {
      const v = byWo[String(w.work_order_id)];
      const net = v.output + v.input;
      const inputs = (w.inputs || []).map(i => `${i.resource} ${fmtQty(i.quantity)}`).join(', ');
      return `<tr>
        <td>${w.work_order_id}</td>
        <td><b>${w.item_symbol}</b></td>
        <td>${w.building_type} L${w.building_level}</td>
        <td>${stateBadge(w.state)}</td>
        <td class="num">${fmtQty(w.total_quantity)}</td>
        <td class="num">${w.player_quantity === null ? '—' : fmtQty(w.player_quantity)}</td>
        <td class="num">${fmt(v.input, 2)}</td>
        <td class="num">${fmt(v.output, 2)}</td>
        <td class="num ${cls(net)}">${fmtSigned(net)}</td>
        <td class="num">${fmt(taxByWo[String(w.work_order_id)] || 0, 2)}</td>
        <td style="text-align:left;max-width:280px">${inputs}</td>
      </tr>`;
    }).join('') + `</tbody>`;
}

function renderSwaps(swaps) {
  $('swapTable').innerHTML = `<thead><tr>
    <th>Tid</th><th>Type</th><th>Fra</th><th>Til</th><th>Qty ind</th><th>Qty ud</th>
    <th>DEC ind</th><th>DEC ud</th><th>Værdi sendt</th><th>Værdi modtaget</th><th>Netto</th></tr></thead><tbody>` +
    swaps.map(r => {
      let from = '—', to = '—', qin = '—', qout = '—', decIn = '', decOut = '';
      if (r.trade_type === 'dec_to_resource') {
        from = 'DEC'; to = r.resource_symbol; qout = r.resource_out; decIn = r.dec_in;
      } else if (r.trade_type === 'resource_to_dec') {
        from = r.resource_symbol; to = 'DEC'; qin = r.resource_in; decOut = r.dec_out;
      } else {
        from = r.from_symbol; to = r.to_symbol;
        qin = r.in_amount; qout = r.out_amount;
        decOut = r.dec_leg ? r.dec_leg : '';
      }
      return `<tr>
        <td>${fmtTs(r.timestamp)}</td>
        <td><span class="pill">${r.trade_type}</span></td>
        <td>${from}</td><td>${to}</td>
        <td class="num">${qin === '—' ? '—' : fmtQty(qin)}</td>
        <td class="num">${qout === '—' ? '—' : fmtQty(qout)}</td>
        <td class="num">${r.dec_in ? fmt(r.dec_in, 2) : ''}</td>
        <td class="num">${decOut ? (r.trade_type === 'resource_to_dec' ? fmt(decOut, 2) : fmt(decOut, 2) + ' (leg)') : (r.dec_out ? fmt(r.dec_out, 2) : '')}</td>
        <td class="num">${fmt(r.value_sent_dec, 2)}</td>
        <td class="num">${fmt(r.value_received_dec, 2)}</td>
        <td class="num ${cls(r.net_dec)}">${fmtSigned(r.net_dec)}</td>
      </tr>`;
    }).join('') + `</tbody>`;
}

function renderLP(events) {
  const b = bounds(STATE.range);
  const d1 = dateStr(b[0]), d2 = dateStr(b[1]);
  const cards = (DATA.lp_positions || []).map(p => {
    const sym = p.pool_symbol;
    const fee = events.filter(e => e.category === 'lp_fee' && e.pool_symbol === sym).reduce((a,e) => a + Number(e.net_dec || 0), 0);
    const dayRows = (DATA.lp_fee_daily || []).filter(d => d.pool_symbol === sym && d.date >= d1 && d.date <= d2);
    const vol = dayRows.reduce((a,d) => a + Number(d.pool_fee_volume_dec || 0), 0);
    return `
    <div class="card lp-card">
      <div class="lp-head">
        <div class="lp-name">${p.token}</div>
        <div class="muted">${p.share_pct.toFixed(4)}% af poolen · ${rangeLabel(STATE.range)}</div>
      </div>
      <div class="lp-stats">
        <div class="lp-stat"><div class="k">LP shares</div><div class="v">${fmtQty(p.shares)}</div></div>
        <div class="lp-stat"><div class="k">Position værdi (nu)</div><div class="v">${fmt(p.position_value_dec, 2)} DEC</div></div>
        <div class="lp-stat"><div class="k">Est. fee-indtægt (periode)</div><div class="v pos-txt">${fmtSigned(fee)} DEC</div></div>
        <div class="lp-stat"><div class="k">Pool fee-vol. (periode)</div><div class="v">${fmt(vol, 0)} DEC</div></div>
        <div class="lp-stat"><div class="k">Ressource-andel</div><div class="v">${fmtQty(p.resource_share)}</div></div>
        <div class="lp-stat"><div class="k">DEC-andel</div><div class="v">${fmt(p.dec_share, 2)}</div></div>
        <div class="lp-stat"><div class="k">Indskud i perioden</div><div class="v">${p.deposits_in_period}</div></div>
        <div class="lp-stat"><div class="k">Udtag i perioden</div><div class="v">${p.withdrawals_in_period}</div></div>
      </div>
      <div class="small" style="margin-top:10px">${p.note || ''}</div>
    </div>`;
  }).join('');
  $('lpCards').innerHTML = cards || '<div class="card card-pad">Ingen LP-positioner fundet.</div>';
  $('lpNotes').innerHTML = [
    'Pungers LP-shares er hentet fra vapi (/land/liquidity/pools/punger/{token}); poolreserver og total_shares fra seneste pool-snapshot.',
    'Der er ikke fundet add_liquidity/remove_liquidity-ops for punger i perioden; andelen antages derfor uændret.',
    'Fee-indtægt er et estimat: 2,5% af indexeret swap-volumen (halvdelen af 5% swap-fee) fordelt efter nuværende LP-andel. Desalinization-rabatter kan ændre den faktiske fee.',
    'Positionens værdi er mark-to-market nu og ændrer sig ikke med periodefilteret. Præcis historisk ændring kræver pool-reservehistorik, som vapi ikke leverer.',
  ].map(x => `<li>${x}</li>`).join('');
}

function renderEvents(events) {
  const allCats = Array.from(new Set((DATA.events || []).map(e => e.category))).sort();
  const sel = $('eventCategory');
  const previous = sel.value || 'ALL';
  sel.innerHTML = '<option value="ALL">Alle kategorier</option>';
  allCats.forEach(c => { const o = document.createElement('option'); o.value = c; o.textContent = c; sel.appendChild(o); });
  sel.value = (previous === 'ALL' || allCats.includes(previous)) ? previous : 'ALL';
  const q = ($('eventSearch').value || '').toLowerCase();
  const rows = events.filter(e => {
    if (sel.value !== 'ALL' && e.category !== sel.value) return false;
    const hay = `${e.description} ${e.resource || ''} ${e.from_symbol || ''} ${e.to_symbol || ''}`.toLowerCase();
    return !q || hay.includes(q);
  });
  $('eventHint').textContent = `${rows.length} events · ${rangeLabel(STATE.range)}`;
  $('eventTable').innerHTML = `<thead><tr><th>Tid</th><th>Kategori</th><th>Beskrivelse</th><th>Materiale</th><th>Qty</th><th>Pris</th><th>Netto DEC</th><th>Tx</th></tr></thead><tbody>` +
    rows.map(e => `<tr>
      <td>${fmtTs(e.timestamp)}</td>
      <td>${e.category}</td>
      <td style="text-align:left">${e.description}</td>
      <td>${e.resource || e.from_symbol || ''}${e.to_symbol ? ' → ' + e.to_symbol : ''}</td>
      <td class="num">${e.quantity !== undefined ? fmtQty(e.quantity) : ''}</td>
      <td class="num">${e.price_dec !== undefined ? fmt(e.price_dec, 6) : ''}</td>
      <td class="num ${cls(e.net_dec)}">${fmtSigned(e.net_dec)}</td>
      <td class="small">${(e.tx_id || '').slice(0,10)}</td>
    </tr>`).join('') + `</tbody>`;
}

function buildDaily(events) {
  const b = bounds(STATE.range);
  const startDay = dateFloor(b[0]);
  const endDay = dateFloor(b[1]);
  const map = {};
  for (let d = new Date(startDay); d <= endDay; d.setUTCDate(d.getUTCDate() + 1)) {
    const key = d.toISOString().slice(0,10);
    map[key] = {date:key, harvest_dec:0, work_order_dec:0, swap_transfer_dec:0, lp_fee_dec:0};
  }
  events.forEach(e => {
    const day = dateStr(e.epoch || toEpoch(e.timestamp));
    const r = map[day] || (map[day] = {date:day, harvest_dec:0, work_order_dec:0, swap_transfer_dec:0, lp_fee_dec:0});
    const v = Number(e.net_dec || 0);
    if (e.category === 'harvest_income' || e.category === 'harvest_food') r.harvest_dec += v;
    else if (e.category === 'work_order_input' || e.category === 'work_order_output') r.work_order_dec += v;
    else if (e.category === 'swap' || e.category === 'transfer') r.swap_transfer_dec += v;
    else if (e.category === 'lp_fee') r.lp_fee_dec += v;
  });
  let run = 0;
  return Object.keys(map).sort().map(k => {
    const r = map[k];
    const net = r.harvest_dec + r.work_order_dec + r.swap_transfer_dec + r.lp_fee_dec;
    run += net;
    return {...r, net_dec:net, cumulative_net_dec:run};
  });
}

function drawDaily(rows) {
  const canvas = $('dailyChart');
  const rect = canvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.max(300, Math.floor(rect.width * dpr));
  canvas.height = Math.max(240, Math.floor(rect.height * dpr));
  const ctx = canvas.getContext('2d');
  ctx.setTransform(dpr,0,0,dpr,0,0);
  const W = rect.width, H = rect.height;
  const pad = {l:64,r:64,t:16,b:34};
  const plotW = W-pad.l-pad.r, plotH = H-pad.t-pad.b;
  ctx.clearRect(0,0,W,H);
  if (!rows.length) return;
  const vals = rows.flatMap(r => [r.net_dec, r.cumulative_net_dec]);
  let min = Math.min(0, ...vals), max = Math.max(0, ...vals);
  if (min === max) { min -= 1; max += 1; }
  const padV = (max-min)*0.08; min -= padV; max += padV;
  const y = v => pad.t + (max-v)/(max-min)*plotH;
  const barW = plotW / rows.length;
  ctx.strokeStyle = '#e7e0d2'; ctx.fillStyle = '#6d7584'; ctx.font = '11px system-ui'; ctx.textAlign='right';
  for (let i=0;i<=4;i++){
    const v = max - (max-min)*i/4;
    const yy = y(v);
    ctx.beginPath(); ctx.moveTo(pad.l,yy); ctx.lineTo(W-pad.r,yy); ctx.stroke();
    ctx.fillText(fmt(v,0), pad.l-7, yy+4);
  }
  ctx.strokeStyle = '#bdb4a2'; ctx.beginPath(); ctx.moveTo(pad.l,y(0)); ctx.lineTo(W-pad.r,y(0)); ctx.stroke();
  rows.forEach((r,i)=>{
    const x = pad.l + i*barW + barW*0.18;
    const w = Math.max(1, barW*0.64);
    const y0 = y(0), y1 = y(r.net_dec);
    ctx.fillStyle = r.net_dec >= 0 ? 'rgba(24,121,78,.72)' : 'rgba(178,58,72,.72)';
    ctx.fillRect(x, Math.min(y0,y1), w, Math.max(1,Math.abs(y1-y0)));
  });
  ctx.beginPath();
  rows.forEach((r,i)=>{ const x = pad.l + i*barW + barW/2; const yy = y(r.cumulative_net_dec); i ? ctx.lineTo(x,yy) : ctx.moveTo(x,yy); });
  ctx.strokeStyle = '#b7791f'; ctx.lineWidth = 2; ctx.stroke();
  ctx.fillStyle = '#6d7584'; ctx.textAlign='center'; ctx.font='11px system-ui';
  const step = Math.max(1, Math.ceil(rows.length/7));
  rows.forEach((r,i)=>{ if (i%step===0 || i===rows.length-1) { const x=pad.l+i*barW+barW/2; ctx.fillText(r.date.slice(5),x,H-10); } });
  canvas._chart = {rows, pad, plotW, plotH, barW, W, H, y, min, max};
}

function bindDailyTooltip() {
  const canvas = $('dailyChart'), tip = $('dailyTip');
  canvas.addEventListener('mousemove', ev => {
    const c = canvas._chart; if (!c) return;
    const rect = canvas.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    if (mx < c.pad.l || mx > c.W - c.pad.r) { tip.style.display='none'; return; }
    const idx = Math.min(c.rows.length-1, Math.max(0, Math.floor((mx-c.pad.l)/c.barW)));
    const r = c.rows[idx];
    tip.style.display='block';
    tip.innerHTML = `<b>${r.date}</b><br>Netto: <b>${fmtSigned(r.net_dec)} DEC</b><br>Kumuleret: <b>${fmtSigned(r.cumulative_net_dec)} DEC</b><br>Høst: ${fmtSigned(r.harvest_dec)}<br>WO: ${fmtSigned(r.work_order_dec)}<br>Swap/transfer: ${fmtSigned(r.swap_transfer_dec)}<br>LP fee: ${fmtSigned(r.lp_fee_dec)}`;
    tip.style.left = Math.min(c.W-210, Math.max(8, mx+12)) + 'px';
    tip.style.top = Math.max(8, ev.clientY - rect.top - 90) + 'px';
  });
  canvas.addEventListener('mouseleave', ()=>{ tip.style.display='none'; });
}

function applyRange() {
  const b = bounds(STATE.range);
  STATE.events = (DATA.events || []).filter(e => inRange(e.epoch || toEpoch(e.timestamp), STATE.range));
  STATE.taxes = (DATA.taxes || []).filter(t => inRange(toEpoch(t.timestamp), STATE.range));
  STATE.swaps = (DATA.swaps || []).filter(s => inRange(toEpoch(s.timestamp), STATE.range));
  STATE.memos = (DATA.construction_memos || []).filter(m => inRange(toEpoch(m.timestamp), STATE.range));
  const sum = computeSummary(STATE.events, STATE.taxes, STATE.swaps, STATE.memos);
  STATE.byCategory = sum.byCategory;
  STATE.daily = buildDaily(STATE.events);
  renderKPIs(sum);
  renderCategoryTable(STATE.byCategory);
  renderResources(STATE.events);
  renderWorkOrders(STATE.events, STATE.taxes);
  renderSwaps(STATE.swaps);
  renderLP(STATE.events);
  renderEvents(STATE.events);
  $('periodLabel').textContent = `${rangeLabel(STATE.range)} · ${fmtTs(new Date(b[0]*1000).toISOString())} → ${fmtTs(new Date(b[1]*1000).toISOString())}`;
  document.querySelectorAll('.range-btn').forEach(btn => btn.classList.toggle('active', btn.dataset.range === STATE.range));
  if ($('panel-overview').classList.contains('active')) requestAnimationFrame(() => drawDaily(STATE.daily));
  else requestAnimationFrame(() => drawDaily(STATE.daily));
}

function bindTabs() {
  document.querySelectorAll('.tab').forEach(btn => {
    btn.addEventListener('click', () => {
      document.querySelectorAll('.tab').forEach(b=>b.classList.toggle('active', b===btn));
      document.querySelectorAll('.panel').forEach(p=>p.classList.toggle('active', p.id === 'panel-'+btn.dataset.tab));
      if (btn.dataset.tab === 'overview') requestAnimationFrame(() => drawDaily(STATE.daily));
    });
  });
}

function bindSearch() {
  $('resourceSearch').addEventListener('input', () => renderResources(STATE.events));
  $('eventSearch').addEventListener('input', () => renderEvents(STATE.events));
  $('eventCategory').addEventListener('change', () => renderEvents(STATE.events));
  window.addEventListener('resize', () => { if ($('panel-overview').classList.contains('active')) drawDaily(STATE.daily); });
}

function bindRange() {
  document.querySelectorAll('.range-btn').forEach(btn => {
    btn.addEventListener('click', () => {
      STATE.range = btn.dataset.range;
      applyRange();
    });
  });
}

const PNL_GH_TOKEN_KEY = 'pnl_gh_token_v1';
const PNL_DISPATCH_URL = 'https://api.github.com/repos/GranGusto/splinterlands-land-pnl/actions/workflows/refresh.yml/dispatches';
const sleep = (ms) => new Promise(resolve => setTimeout(resolve, ms));

function applyPnlPayload(payload) {
  if (!payload || !Array.isArray(payload.events) || !payload.period_start || !payload.period_end) {
    throw new Error('Ugyldigt P&L-datasæt');
  }
  DATA = payload;
  PERIOD_START = toEpoch(DATA.period_start);
  PERIOD_END = toEpoch(DATA.period_end);
  renderMethod();
  applyRange();
}

async function fetchPublishedPnl() {
  const resp = await fetch(`land_pnl.json?t=${Date.now()}`, {cache: 'no-store'});
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  const payload = await resp.json();
  if (!payload || !Array.isArray(payload.events) || !payload.period_start || !payload.period_end) {
    throw new Error('Ugyldigt P&L-datasæt');
  }
  return payload;
}

async function refreshLandPnl() {
  const btn = $('refreshPnl');
  const status = $('refreshPnlStatus');
  if (btn.disabled) return;
  btn.disabled = true;
  btn.classList.add('loading');
  status.className = 'refresh-status';
  status.textContent = 'Forbereder refresh…';
  try {
    let token = '';
    try { token = (localStorage.getItem(PNL_GH_TOKEN_KEY) || '').trim(); } catch (err) { token = ''; }
    if (!token) {
      const entered = window.prompt(
        'Indtast fine-grained GitHub-token med Actions: Read and write på GranGusto/splinterlands-land-pnl. Token gemmes kun i denne browser:'
      );
      token = entered ? entered.trim().replace(/^Bearer\s+/i, '') : '';
      if (token) {
        try { localStorage.setItem(PNL_GH_TOKEN_KEY, token); } catch (err) { /* ignore */ }
      }
    }

    if (!token) {
      status.textContent = 'Intet token – henter seneste publicerede data…';
      const payload = await fetchPublishedPnl();
      applyPnlPayload(payload);
      status.className = 'refresh-status ok';
      status.textContent = 'Rebuild ikke trigget (intet token) – hentede seneste publicerede data.';
      return;
    }

    status.textContent = 'Trigger GitHub rebuild…';
    const dispatch = await fetch(PNL_DISPATCH_URL, {
      method: 'POST',
      headers: {
        'Accept': 'application/vnd.github+json',
        'Authorization': `Bearer ${token}`,
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ref: 'main'}),
    });
    if (dispatch.status === 401 || dispatch.status === 403) {
      try { localStorage.removeItem(PNL_GH_TOKEN_KEY); } catch (err) { /* ignore */ }
      throw new Error(`GitHub afviste token (HTTP ${dispatch.status}) – token ryddet. Opret et nyt fine-grained token med Actions: Read and write.`);
    }
    if (dispatch.status !== 204) {
      throw new Error(`GitHub dispatch fejlede (HTTP ${dispatch.status})`);
    }

    const baseline = Date.parse(DATA.generated_at || '') || 0;
    status.textContent = 'Rebuild startet – venter på nye data…';
    for (let attempt = 1; attempt <= 36; attempt++) {
      await sleep(5000);
      status.textContent = `Rebuild startet – venter på nye data… (${attempt * 5}s)`;
      try {
        const candidate = await fetchPublishedPnl();
        const candidateTs = Date.parse(candidate.generated_at || '') || 0;
        if (candidateTs > baseline) {
          applyPnlPayload(candidate);
          status.className = 'refresh-status ok';
          status.textContent = `Rebuild færdig · opdateret ${new Date().toLocaleTimeString('da-DK')} · ${DATA.events.length.toLocaleString('da-DK')} events`;
          return;
        }
      } catch (pollErr) {
        // Keep polling; Pages may still be publishing the new JSON.
      }
    }
    throw new Error('Rebuild tog over 3 min – nye data blev ikke fundet endnu. Prøv igen om lidt.');
  } catch (err) {
    status.className = 'refresh-status error';
    status.textContent = `Kunne ikke hente P&L-data: ${err && err.message ? err.message : 'ukendt fejl'}`;
  } finally {
    btn.disabled = false;
    btn.classList.remove('loading');
  }
}

renderMethod();
bindTabs();
bindSearch();
bindRange();
$('refreshPnl').addEventListener('click', refreshLandPnl);
bindDailyTooltip();
applyRange();
