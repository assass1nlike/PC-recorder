'use strict';
const $ = (id) => document.getElementById(id);
const NS = 'http://www.w3.org/2000/svg';
const pad = (n) => String(n).padStart(2, '0');
const hm = (m) => pad(Math.floor(m / 60)) + ':' + pad(Math.floor(m % 60));
const dur = (m) => (m >= 60 ? Math.floor(m / 60) + ' 小时 ' : '') + Math.round(m % 60) + ' 分';
const sum = (a) => a.reduce((x, y) => x + y, 0);
function el(tag, attrs, text) {
  const e = document.createElementNS(NS, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (text != null) e.textContent = text;
  return e;
}
function h(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

const CAT = {
  科研: '#3b6cf6', 编程: '#7b5cf0', 学习: '#2fa36b', 阅读: '#18a0b5', 写作: '#c2559e',
  浏览: '#e0a43a', 社交: '#e5704b', 娱乐: '#d94a6a', 其他: '#8a93a6',
  离开: '#c9ced8', 锁屏: '#b3b9c6', 待机: '#9aa1b0',
};
const STATE = { active: ['使用中', '#2fa36b'], away: ['离开', '#c9ced8'], locked: ['锁屏', '#b3b9c6'], suspended: ['待机', '#9aa1b0'], nodata: ['无数据', '#e8eaef'] };
const IDLE = new Set(['away', 'locked', 'suspended']);
const APPSTATE = { visible: ['可见', 'var(--visible)'], onscreen: ['被完全遮挡', 'var(--onscreen)'], offscreen: ['不在屏幕', 'var(--offscreen)'], tray: ['托盘', 'var(--tray)'] };

/* ==== 日期选择与加载 ==== */
const DAYS = window.DAYS || [];
const cur = DAYS.includes(location.hash.slice(1)) ? location.hash.slice(1) : DAYS[DAYS.length - 1];
DAYS.slice().reverse().forEach((d) => { const o = h('option', '', d); o.value = d; o.selected = d === cur; $('day').appendChild(o); });
const go = (d) => { if (d) { location.hash = d; location.reload(); } };
$('day').onchange = (e) => go(e.target.value);
$('prev').onclick = () => go(DAYS[DAYS.indexOf(cur) - 1]);
$('next').onclick = () => go(DAYS[DAYS.indexOf(cur) + 1]);
if (cur) {
  const s = document.createElement('script');
  s.src = 'days/' + cur + '.js';
  s.onload = () => render(window.DAY);
  document.body.appendChild(s);
} else {
  document.querySelector('main').innerHTML = '<p class="empty">还没有生成任何一天的数据，先运行 dashboard/build.py。</p>';
}

function render(D) {
  $('built').textContent = '数据生成于 ' + D.built;
  stats(D);
  timeline(D);
  totals(D);
  lanes(D);
  heat(D);
  fgtime(D);
  wechat(D);
  feed('feed-ai', D.ai, (a) => a.tool + (a.project ? ' · ' + a.project : ''), (a) => a.text);
  feed('feed-dwell', D.dwell, (b) => b.host, (b) => b.title + '（' + dur(b.sec / 60).replace('0 分', b.sec + ' 秒') + '）');
  feed('feed-detail', D.details, (d) => d.app, (d) => d.text);
  feed('feed-wx', D.wxview, () => '点开', (w) => w.name);
  feed('feed-clip', D.clipboard, (c) => c.kind, (c) => c.text);
}

/* ==== 统计卡片 ==== */
function stat(id, num, lbl) {
  $(id).innerHTML = '';
  $(id).append(h('div', 'num', num), h('div', 'lbl', lbl));
}
function stats(D) {
  const active = sum(D.states.filter((s) => s[2] === 'active').map((s) => s[1] - s[0]));
  stat('stat-active', dur(active), '使用中的时长（不含采集器未运行的时段）');
  const proj = byKey(D.acts.filter((a) => !IDLE.has(a.state) && a.proj), (a) => a.proj);
  stat('stat-top', proj[0] ? proj[0][0] : '—', proj[0] ? '用时最多的项目（' + dur(proj[0][1]) + '）' : '没有识别出项目');
  stat('stat-keys', sum(D.keys).toLocaleString(), '按键次数（鼠标点击 ' + sum(D.clicks).toLocaleString() + '）');
  stat('stat-ai', D.ai.length, '向 AI 提问次数');
}

/* ==== 在做什么：时间线 + 列表 + 依据 ==== */
function timeline(D) {
  const box = $('acts');
  if (!D.acts.length) { box.append(h('p', 'empty', '这一天还没有时段标注。')); return; }
  const t0 = Math.floor(Math.min(D.acts[0].s, D.states.length ? D.states[0][0] : 1440) / 60) * 60;
  const t1 = Math.ceil(Math.max(D.acts[D.acts.length - 1].e, D.states.length ? D.states[D.states.length - 1][1] : 0) / 60) * 60;
  const W = 1100, L = 56, TOP = 18, RH = 34, SH = 10, H = TOP + SH + 6 + RH + 6;
  const x = (m) => L + ((m - t0) / Math.max(60, t1 - t0)) * (W - L - 8);
  const svg = el('svg', { viewBox: '0 0 ' + W + ' ' + H, width: '100%' });
  const step = t1 - t0 > 12 * 60 ? 120 : 60;
  for (let m = t0; m <= t1; m += step) {
    svg.appendChild(el('line', { x1: x(m), x2: x(m), y1: TOP - 4, y2: H, stroke: 'var(--line)' }));
    svg.appendChild(el('text', { x: x(m), y: 11, 'text-anchor': 'middle' }, hm(m)));
  }
  svg.appendChild(el('text', { x: L - 8, y: TOP + 9, 'text-anchor': 'end' }, '状态'));
  svg.appendChild(el('text', { x: L - 8, y: TOP + SH + 6 + 21, 'text-anchor': 'end' }, '活动'));
  D.states.forEach((s) => {
    const r = el('rect', { x: x(s[0]), y: TOP, width: Math.max(1, x(s[1]) - x(s[0])), height: SH, fill: STATE[s[2]][1] });
    r.appendChild(el('title', {}, hm(s[0]) + '–' + hm(s[1]) + '  ' + STATE[s[2]][0]));
    svg.appendChild(r);
  });
  const rects = [], rows = [];
  const list = h('div', 'acts-list');
  D.acts.forEach((a, i) => {
    const color = CAT[a.cat] || CAT['其他'];
    const low = a.conf != null && a.conf < 0.6 && !IDLE.has(a.state);
    const r = el('rect', { class: 'seg', x: x(a.s), y: TOP + SH + 6, width: Math.max(1.5, x(a.e) - x(a.s)), height: RH, rx: 3, fill: color, 'fill-opacity': a.state === 'nodata' ? 0.45 : low ? 0.7 : 1 });
    r.appendChild(el('title', {}, hm(a.s) + '–' + hm(a.e) + '  ' + a.cat + (a.proj ? ' · ' + a.proj : '') + '\n' + a.sum));
    r.onclick = () => pick(i);
    svg.appendChild(r);
    rects.push(r);
    if (IDLE.has(a.state)) return;
    const row = h('div', low ? 'low' : '');
    const c = h('span', 'c'); c.style.background = color;
    row.append(h('span', 't', hm(a.s) + '–' + hm(a.e)), c, h('span', '', a.sum), h('span', 'p', a.proj || a.cat));
    row.title = '置信度 ' + a.conf;
    row.onclick = () => pick(i);
    list.appendChild(row);
    rows[i] = row;
  });
  const lg = h('div', 'legend');
  [...new Set(D.acts.map((a) => a.cat))].forEach((c) => { const s = h('span'); const ic = h('i'); ic.style.background = CAT[c] || CAT['其他']; s.append(ic, c); lg.appendChild(s); });
  lg.appendChild(h('span', '', '颜色较淡：置信度低于 0.6 或采集器未运行'));
  const sc = h('div', 'scroll'); sc.appendChild(svg);
  box.append(lg, sc, list);

  function pick(i) {
    rects.forEach((r, j) => r.classList.toggle('on', j === i));
    rows.forEach((r, j) => r && r.classList.toggle('on', j === i));
    if (rows[i]) rows[i].scrollIntoView({ block: 'nearest' });
    showDetail(D.acts[i]);
  }
}
function showDetail(a) {
  const d = $('act-detail');
  d.hidden = false;
  d.innerHTML = '';
  d.append(h('h3', '', hm(a.s) + '–' + hm(a.e) + '  ' + a.sum));
  const row = (k, v) => { if (!v) return; const r = h('div', 'row'); r.append(h('span', 'k', k), h('span', 'v', v)); d.appendChild(r); };
  const ev = a.ev || {};
  row('类别', a.cat + (a.proj ? ' · ' + a.proj : '') + (a.conf != null ? '（置信度 ' + a.conf + '）' : ''));
  row('状态', (STATE[a.state] || [a.state])[0]);
  row('项目目录', ev.project);
  row('可见窗口', (ev.windows || []).map((w) => w[0].replace('.exe', '') + '「' + w[1] + '」' + w[2] + 's').join('；'));
  row('按键', Object.entries(ev.keys || {}).map(([k, v]) => k.replace('.exe', '') + ' ' + v).join('，'));
  row('浏览页面', (ev.pages || []).map((p) => p[0] + '「' + p[1] + '」' + p[2] + 's').join('；'));
  (ev.details || []).forEach((x) => row('应用内', x));
  row('微信点开', (ev.wechat_view || []).join('、'));
  (ev.ai || []).forEach((q) => row('AI 提问', q[0] + ' · ' + (q[1] || '').split(/[\\/]/).pop() + '：' + q[2]));
  (ev.wechat || []).forEach((w) => row('微信发送', w));
  if (ev.clip) row('剪贴板', ev.clip + ' 次');
}

/* ==== 按类别 / 项目用时 ==== */
function byKey(acts, key) {
  const t = {};
  acts.forEach((a) => { const k = key(a); t[k] = (t[k] || 0) + a.e - a.s; });
  return Object.entries(t).sort((a, b) => b[1] - a[1]);
}
function barList(id, rows, colorOf) {
  const box = $(id);
  if (!rows.length) { box.append(h('p', 'empty', '无')); return; }
  const max = rows[0][1];
  rows.forEach(([k, v]) => {
    const d = h('div', 'bar');
    const hd = h('div', 'h'); hd.append(h('span', '', k), h('span', '', dur(v)));
    const b = h('div', 'b'); const i = h('i'); i.style.width = (100 * v / max).toFixed(1) + '%'; i.style.background = colorOf(k); b.appendChild(i);
    d.append(hd, b);
    box.appendChild(d);
  });
}
function totals(D) {
  const busy = D.acts.filter((a) => !IDLE.has(a.state));
  barList('by-cat', byKey(busy, (a) => a.cat), (k) => CAT[k] || CAT['其他']);
  barList('by-proj', byKey(busy, (a) => a.proj || '（未识别）').slice(0, 12), () => 'var(--accent)');
}

/* ==== 应用状态泳道 ==== */
function lanes(D) {
  const names = Object.keys(D.apps);
  const W = 1100, LBL = 120, ROW = 26, TOP = 22, H = TOP + names.length * ROW + 8;
  const x = (m) => LBL + (m / 1440) * (W - LBL - 8);
  const svg = el('svg', { viewBox: '0 0 ' + W + ' ' + H, width: '100%' });
  for (let hh = 0; hh <= 24; hh += 3) {
    svg.appendChild(el('line', { x1: x(hh * 60), x2: x(hh * 60), y1: TOP - 4, y2: H - 8, stroke: 'var(--line)' }));
    svg.appendChild(el('text', { x: x(hh * 60), y: 12, 'text-anchor': hh === 24 ? 'end' : 'middle' }, pad(hh) + ':00'));
  }
  names.forEach((n, i) => {
    const y = TOP + i * ROW;
    svg.appendChild(el('text', { x: LBL - 10, y: y + 15, 'text-anchor': 'end' }, n));
    D.apps[n].forEach((s) => {
      const r = el('rect', { x: x(s[0]), y: y + 3, width: Math.max(1, x(s[1]) - x(s[0])), height: ROW - 8, rx: 2, fill: APPSTATE[s[2]][1] });
      r.appendChild(el('title', {}, n + '  ' + hm(s[0]) + '–' + hm(s[1]) + '  ' + APPSTATE[s[2]][0]));
      svg.appendChild(r);
    });
  });
  const lg = h('div', 'legend');
  Object.values(APPSTATE).forEach(([n, c]) => { const s = h('span'); const ic = h('i'); ic.style.background = c; s.append(ic, n); lg.appendChild(s); });
  const sc = h('div', 'scroll'); sc.appendChild(svg);
  $('lanes').append(lg, sc);
}

/* ==== 键鼠热度 ==== */
function heat(D) {
  const W = 760, LBL = 34, CW = (W - LBL - 6) / 60, CH = 14, TOP = 16, H = TOP + 24 * CH + 4;
  const act = D.keys.map((k, i) => k + D.clicks[i]);
  const max = Math.max.apply(null, act) || 1;
  const svg = el('svg', { viewBox: '0 0 ' + W + ' ' + H, width: '100%' });
  [0, 15, 30, 45].forEach((m) => svg.appendChild(el('text', { x: LBL + m * CW, y: 10 }, ':' + pad(m))));
  for (let hh = 0; hh < 24; hh++) {
    svg.appendChild(el('text', { x: LBL - 6, y: TOP + hh * CH + 11, 'text-anchor': 'end' }, pad(hh)));
    for (let m = 0; m < 60; m++) {
      const i = hh * 60 + m, v = act[i];
      const r = el('rect', { x: LBL + m * CW, y: TOP + hh * CH, width: CW - 1, height: CH - 2, rx: 2, fill: 'var(--accent)', 'fill-opacity': v ? (0.12 + 0.88 * v / max).toFixed(2) : 0.05 });
      r.appendChild(el('title', {}, hm(i) + '  按键 ' + D.keys[i] + '  点击 ' + D.clicks[i] + '  滚轮 ' + D.scroll[i]));
      svg.appendChild(r);
    }
  }
  $('heat').appendChild(svg);
}
function fgtime(D) {
  barList('fgtime', Object.entries(D.fg), () => 'var(--accent)');
}

/* ==== 微信 ==== */
function wechat(D) {
  const W = 520, H = 120, L = 8, B = 20, T = 8, bw = (W - L * 2) / 24;
  const max = Math.max.apply(null, D.wechat) || 1;
  const svg = el('svg', { viewBox: '0 0 ' + W + ' ' + H, width: '100%' });
  D.wechat.forEach((v, hh) => {
    const bh = (H - B - T) * v / max;
    const r = el('rect', { x: L + hh * bw + 2, y: H - B - bh, width: bw - 4, height: Math.max(bh, v ? 1 : 0), rx: 3, fill: 'var(--visible)' });
    r.appendChild(el('title', {}, pad(hh) + ':00  发送 ' + v + ' 条'));
    svg.appendChild(r);
    if (hh % 3 === 0) svg.appendChild(el('text', { x: L + hh * bw + bw / 2, y: H - 5, 'text-anchor': 'middle' }, pad(hh)));
  });
  const cap = h('div', 'legend', '每小时发送条数（共 ' + sum(D.wechat) + ' 条），下面是点开的会话');
  $('wechat').append(cap, svg);
}

/* ==== 事件流 ==== */
function feed(id, items, tag, text) {
  const ul = $(id);
  if (!items.length) { ul.appendChild(h('li', 'empty', '无记录')); return; }
  items.forEach((it) => {
    const li = h('li');
    li.appendChild(h('span', 't', it.t));
    const g = tag(it);
    if (g) li.appendChild(h('span', 'tag', g));
    const x = h('span', 'tx', text(it));
    x.title = text(it);
    li.appendChild(x);
    ul.appendChild(li);
  });
}
