'use strict';
const $ = (id) => document.getElementById(id);
const NS = 'http://www.w3.org/2000/svg';
const pad = (n) => String(n).padStart(2, '0');
const hm = (m) => pad(Math.floor(m / 60)) + ':' + pad(Math.floor(m % 60));
const dur = (m) => (m >= 60 ? Math.floor(m / 60) + ' 小时 ' : '') + Math.round(m % 60) + ' 分';
const secs = (s) => (s < 60 ? Math.round(s) + ' 秒' : dur(s / 60));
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
const POWER_ICON = { standby_enter: '😴', standby_exit: '☀️', sleep: '😴', wake: '☀️', shutdown: '⏻', boot: '🟢', lock: '🔒', unlock: '🔓' };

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
  s.src = 'days/' + cur + '.js?v=' + Date.now();
  s.onload = () => render(window.DAY);
  document.body.appendChild(s);
} else {
  document.querySelector('main').innerHTML = '<p class="empty">还没有生成任何一天的数据，先运行 dashboard/build.py。</p>';
}

function render(D) {
  $('built').textContent = '数据生成于 ' + D.built;
  stats(D);
  timeline(D);
  phone(D);
  locationView(D);
  $('msg-card').hidden = !(D.msgs && D.msgs.length);
  feed('feed-msg', D.msgs || [], (x) => x.tag, (x) => x.text);
  $('bill-card').hidden = !(D.bills && D.bills.length);
  feed('feed-bill', D.bills || [], (x) => x.amt, (x) => x.text);
  $('cal-card').hidden = !(D.calendar && D.calendar.length);
  feed('feed-cal', D.calendar || [], (x) => x.t, (x) => x.text);
  screen(D);
  totals(D);
  lanes(D);
  heat(D);
  fgtime(D);
  keyboard(D);
  mouseHeat(D);
  garmin(D);
  wechat(D);
  feed('feed-ai', D.ai, (a) => a.tool + (a.project ? ' · ' + a.project : ''), (a) => a.text);
  feed('feed-dwell', D.dwell, (b) => b.host, (b) => b.title + '（' + dur(b.sec / 60).replace('0 分', b.sec + ' 秒') + '）');
  feed('feed-detail', D.details, (d) => d.app, (d) => d.text);
  feed('feed-wx', D.wxview, () => '点开', (w) => w.name);
  feed('feed-wxmsg', D.wx_msgs || [], (w) => w.conv ? w.conv.slice(0, 12) : '', (w) => w.text);
  feed('feed-clip', D.clipboard, (c) => c.kind, (c) => c.text);
  feed('feed-recent', D.recent_files || [], () => '', (f) => f.name);
  audioFeed(D.audio || []);
}

/* ==== 统计卡片 ==== */
function stat(id, num, lbl) {
  $(id).innerHTML = '';
  $(id).append(h('div', 'num', num), h('div', 'lbl', lbl));
}
function stats(D) {
  const active = sum(D.states.filter((s) => s[2] === 'active').map((s) => s[1] - s[0]));
  stat('stat-active', dur(active), '使用中的时长');
  const proj = byKey(D.acts.filter((a) => !IDLE.has(a.state) && a.proj), (a) => a.proj);
  stat('stat-top', proj[0] ? proj[0][0] : '—', proj[0] ? '用时最多的项目（' + dur(proj[0][1]) + '）' : '没有识别出项目');
  stat('stat-keys', sum(D.keys).toLocaleString(), '按键次数（点击 ' + sum(D.clicks).toLocaleString() + '）');
  stat('stat-ai', D.ai.length, '向 AI 提问次数');
  const g = D.garmin;
  if (g && g.steps != null) {
    const pct = g.steps_goal ? Math.round(100 * g.steps / g.steps_goal) + '%' : '';
    stat('stat-steps', g.steps.toLocaleString(), '步数' + (pct ? '（目标 ' + pct + '）' : '') + (g.dist_m ? '，' + (g.dist_m / 1000).toFixed(1) + ' km' : ''));
    const bb = g.bb_now != null ? g.bb_now + '%' : '—';
    stat('stat-bb', bb, '体电量（最高 ' + (g.bb_high ?? '—') + '%，最低 ' + (g.bb_low ?? '—') + '%）');
  } else {
    $('stat-steps').hidden = true;
    $('stat-bb').hidden = true;
  }
}

/* ==== 在做什么：时间线 + 列表 + 依据 ==== */
function timeline(D) {
  const box = $('acts');
  if (!D.acts.length) { box.append(h('p', 'empty', '这一天还没有时段标注。已结束的日子会在手机数据同步过这一天之后自动标注。')); return; }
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
  // 电源事件标记
  (D.power || []).forEach((p) => {
    const icon = POWER_ICON[p.ev] || '·';
    const tx = el('text', { x: x(p.m), y: TOP + SH / 2 + 4, 'text-anchor': 'middle', 'font-size': 9 }, icon);
    tx.appendChild(el('title', {}, hm(p.m) + '  ' + p.ev));
    svg.appendChild(tx);
  });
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
  row('位置', [ev.wifi && 'WiFi ' + ev.wifi, ev.move >= 100 && ('手机移动约 ' + (ev.move >= 1000 ? (ev.move / 1000).toFixed(1) + ' km' : ev.move + ' m'))].filter(Boolean).join('；'));
  (ev.sport || []).forEach((x) => row('手表运动', x));
  (ev.hr || []).forEach((x) => row('手表心率', x));
  row('可见窗口', (ev.windows || []).map((w) => w[0].replace('.exe', '') + '「' + w[1] + '」' + w[2] + 's').join('；'));
  row('按键', Object.entries(ev.keys || {}).map(([k, v]) => k.replace('.exe', '') + ' ' + v).join('，'));
  row('浏览页面', (ev.pages || []).map((p) => p[0] + '「' + p[1] + '」' + p[2] + 's').join('；'));
  (ev.details || []).forEach((x) => row('应用内', x));
  row('微信点开', (ev.wechat_view || []).join('、'));
  (ev.ai || []).forEach((q) => row('AI 提问', q[0] + ' · ' + (q[1] || '').split(/[\\/]/).pop() + '：' + q[2]));
  (ev.wechat || []).forEach((w) => row('微信发送', w));
  if (ev.clip) row('剪贴板', ev.clip + ' 次');
  row('手机', (ev.phone || []).map((p) => p[0] + ' ' + p[1] + 's').join('，'));
  (ev.static || []).forEach((x) => row('屏幕停留', x[0].replace('.exe', '') + '「' + x[1] + '」' + secs(x[2]) + '，其中有键鼠 ' + secs(x[3])));
  row('屏幕文字', ev.screen);
  const shots = (window.DAY.screen || []).filter((f) => f.img && f.m >= a.s && f.m < a.e);
  if (shots.length) {
    const r = h('div', 'row'); const v = h('span', 'v shots');
    const pick = shots.length > 8 ? shots.filter((_, i) => i % Math.ceil(shots.length / 8) === 0) : shots;
    pick.forEach((f) => v.appendChild(shot(f)));
    r.append(h('span', 'k', '截图（' + shots.length + '）'), v); d.appendChild(r);
  }
}

/* ==== 电脑与手机：同一时间轴上对比 ==== */
const PHONE_PAL = ['#3b6cf6', '#2fa36b', '#e5704b', '#c2559e', '#e0a43a', '#18a0b5', '#7b5cf0', '#d94a6a'];
function phone(D) {
  const P = D.phone;
  if (!P) { $('phone-card').hidden = true; $('phone-apps-card').hidden = true; return; }
  const top = P.mins.slice(0, PHONE_PAL.length).map((m) => m[0]);
  const color = (n) => (n === '桌面' ? '#5b6170' : top.includes(n) ? PHONE_PAL[top.indexOf(n)] : '#8a93a6');
  const W = 1100, L = 56, TOP = 20, RH = 18, GAP = 8, H = TOP + 3 * (RH + GAP);
  const x = (m) => L + (m / 1440) * (W - L - 8);
  const svg = el('svg', { viewBox: '0 0 ' + W + ' ' + H, width: '100%' });
  for (let hh = 0; hh <= 24; hh += 2) {
    svg.appendChild(el('line', { x1: x(hh * 60), x2: x(hh * 60), y1: TOP - 4, y2: H, stroke: 'var(--line)' }));
    svg.appendChild(el('text', { x: x(hh * 60), y: 12, 'text-anchor': hh === 24 ? 'end' : 'middle' }, pad(hh) + ':00'));
  }
  const row = (i, label) => { svg.appendChild(el('text', { x: L - 8, y: TOP + i * (RH + GAP) + 13, 'text-anchor': 'end' }, label)); return TOP + i * (RH + GAP); };
  const bar = (y, s, e, fill, tip) => { const r = el('rect', { x: x(s), y, width: Math.max(1, x(e) - x(s)), height: RH, rx: 2, fill }); r.appendChild(el('title', {}, hm(s) + '–' + hm(e) + '  ' + tip)); svg.appendChild(r); };
  let y = row(0, '电脑');
  D.states.filter((s) => s[2] === 'active').forEach((s) => bar(y, s[0], s[1], STATE.active[1], '电脑使用中'));
  y = row(1, '手机亮屏');
  P.screen.forEach((s) => bar(y, s[0], s[1], '#9aa1b0', '亮屏'));
  y = row(2, '手机应用');
  P.segs.forEach((s) => bar(y, s[0], s[1], color(s[2]), s[2]));
  const box = $('phone');
  box.append(h('div', 'legend', '手机亮屏 ' + dur(P.screen_min) + '，解锁 ' + P.unlocks + ' 次，通知打断 ' + P.notif +
    ' 次；电脑处于“使用中”时同时在用手机应用 ' + dur(P.both_min) + '。'));
  const lg = h('div', 'legend');
  top.concat(['桌面']).forEach((n) => { const s = h('span'); const ic = h('i'); ic.style.background = color(n); s.append(ic, n); lg.appendChild(s); });
  const sc = h('div', 'scroll'); sc.appendChild(svg);
  box.append(lg, sc);
  barList('phone-apps', P.mins.slice(0, 10), color);
}

/* ==== 位置：当天的散点与地点 ==== */
const SRC_COLOR = ['#3b6cf6', '#2fa36b'];  // 0 电脑，1 手机
const SRC_NAME = ['电脑', '手机'];

function locationView(D) {
  const L = D.location;
  if (!L || !L.pts.length) { $('loc-card').hidden = true; return; }
  const box = $('loc');
  const pts = L.pts;
  const nPc = pts.filter((p) => p.src === 0).length;
  const nPh = pts.length - nPc;
  const lat0 = sum(pts.map((p) => p.lat)) / pts.length;
  const W = 1100, H = 340, PAD = 40;
  const svg = el('svg', { viewBox: '0 0 ' + W + ' ' + H, width: '100%' });
  const M = L.map;
  const onMap = !!(M && M.tiles && M.tiles.length);
  let px, py, pxPerM;
  if (onMap) {
    // 有底图：直接用 Web Mercator 的瓦片像素坐标，一个像素对一屏像素，中间不缩放，瓦片不会糊
    const T = 256 * Math.pow(2, M.z);
    const tx = (lon) => (lon + 180) / 360 * T;
    const ty = (lat) => {
      const s = Math.sin(lat * Math.PI / 180);
      return (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * T;
    };
    const xs = pts.map((p) => tx(p.lon)), ys = pts.map((p) => ty(p.lat));
    const cx = (Math.min.apply(null, xs) + Math.max.apply(null, xs)) / 2;
    const cy = (Math.min.apply(null, ys) + Math.max.apply(null, ys)) / 2;
    px = (lon) => tx(lon) - cx + W / 2;
    py = (lat) => ty(lat) - cy + H / 2;
    pxPerM = 156543.03392 * Math.cos(lat0 * Math.PI / 180) / Math.pow(2, M.z);
    M.tiles.forEach((xy) => {
      svg.appendChild(el('image', { x: xy[0] * 256 - cx + W / 2, y: xy[1] * 256 - cy + H / 2,
        width: 256, height: 256, href: '/tiles/' + M.z + '/' + xy[0] + '/' + xy[1] + '.png',
        preserveAspectRatio: 'none' }));
    });
  } else {
    // 没有底图时退回等距圆柱投影：经度乘上中心纬度的余弦，保证两轴单位一致
    const kx = Math.cos(lat0 * Math.PI / 180);
    const xs = pts.map((p) => p.lon * kx), ys = pts.map((p) => -p.lat);
    const cx = (Math.min.apply(null, xs) + Math.max.apply(null, xs)) / 2;
    const cy = (Math.min.apply(null, ys) + Math.max.apply(null, ys)) / 2;
    // 投影单位是纬度度数，1 度约 111.3 公里；范围太小时给个下限，免得一个点被放大到整屏
    const minSpan = 600 / 111320;
    const sx = Math.max(Math.max.apply(null, xs) - Math.min.apply(null, xs), minSpan);
    const sy = Math.max(Math.max.apply(null, ys) - Math.min.apply(null, ys), minSpan);
    const scale = Math.min((W - 2 * PAD) / sx, (H - 2 * PAD) / sy);
    px = (lon) => W / 2 + (lon * kx - cx) * scale;
    py = (lat) => H / 2 + (-lat - cy) * scale;
    pxPerM = scale / 111320;
  }
  // 底图是浅色的，叠加在它上面的线和字要换成深色，并加白描边才看得清
  const inkC = onMap ? '#111' : 'var(--ink)';
  const subC = onMap ? '#333' : 'var(--sub)';
  const halo = onMap ? { stroke: '#fff', 'stroke-width': 3, 'stroke-opacity': 0.85, 'paint-order': 'stroke' } : {};
  // 按时间连起来的轨迹
  let d = '';
  pts.forEach((p, i) => { d += (i ? 'L' : 'M') + px(p.lon).toFixed(1) + ' ' + py(p.lat).toFixed(1); });
  svg.appendChild(el('path', { d, fill: 'none', stroke: 'var(--accent)',
                               'stroke-opacity': onMap ? 0.4 : 0.18, 'stroke-width': 1.5 }));
  // 采样点
  pts.forEach((p) => {
    const c = el('circle', { cx: px(p.lon), cy: py(p.lat), r: 2.6, fill: SRC_COLOR[p.src], 'fill-opacity': 0.8 });
    c.appendChild(el('title', {}, hm(p.m) + '  ' + SRC_NAME[p.src] + (p.ssid ? ' · ' + p.ssid : '') +
      '\n' + p.lat.toFixed(5) + ', ' + p.lon.toFixed(5) + (p.acc ? '  精度 ' + p.acc + ' 米' : '')));
    svg.appendChild(c);
  });
  // 地点名：优先用当时连着的 WiFi 名，否则按停留时长排的序号
  const nameOf = (p, i) => p.ssid || '地点 ' + (i + 1);
  // 停留 5 分钟以上的地点，用空心圆圈和名字标出
  L.places.forEach((p, i) => {
    if (p.min < 5) return;
    const x = px(p.lon), y = py(p.lat);
    const c = el('circle', { cx: x, cy: y, r: 8, fill: 'none', stroke: inkC,
                             'stroke-width': 1.4, 'stroke-opacity': onMap ? 0.9 : 0.5 });
    c.appendChild(el('title', {}, nameOf(p, i) + '  ' + hm(p.s) + '–' + hm(p.e) + '  ' + dur(p.min)));
    svg.appendChild(c);
    const right = x < W - 150;  // 靠右边就把名字放到圆环左侧
    svg.appendChild(el('text', Object.assign({ x: x + (right ? 12 : -12), y: y + 4,
                                               'text-anchor': right ? 'start' : 'end', fill: inkC }, halo),
      nameOf(p, i)));
  });
  // 比例尺：取一个能放进 150 像素的整数距离
  let bar = 50;
  [50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000].forEach((t) => { if (t * pxPerM <= 150) bar = t; });
  const bw = bar * pxPerM;
  svg.appendChild(el('line', { x1: 16, x2: 16 + bw, y1: H - 20, y2: H - 20, stroke: subC, 'stroke-width': 1.5 }));
  svg.appendChild(el('text', Object.assign({ x: 16 + bw / 2, y: H - 8, 'text-anchor': 'middle', fill: subC }, halo),
    bar >= 1000 ? (bar / 1000) + ' 公里' : bar + ' 米'));
  if (onMap) {  // OSM 的瓦片使用条款要求标注来源
    svg.appendChild(el('text', Object.assign({ x: W - 8, y: H - 8, 'text-anchor': 'end',
                                               'font-size': 11, fill: subC }, halo), '© OpenStreetMap'));
  }
  box.appendChild(h('div', 'legend', '共 ' + pts.length + ' 个位置样本（电脑 ' + nPc + '，手机 ' + nPh + '），' +
    '聚成 ' + L.places.length + ' 处地点。电脑靠 WiFi 反查、手机靠基站和 WiFi，精度一般在几百米，轨迹只反映大致范围。'));
  const sc = h('div', 'scroll'); sc.appendChild(svg);
  box.appendChild(sc);
  const ul = h('ul', 'feed');
  L.places.slice(0, 10).forEach((p, i) => {
    const li = h('li');
    li.appendChild(h('span', 't', hm(p.s) + '–' + hm(p.e)));
    li.appendChild(h('span', 'tag', dur(p.min)));
    const a = h('a', 'tx', nameOf(p, i));
    a.href = 'https://www.openstreetmap.org/?mlat=' + p.lat + '&mlon=' + p.lon + '#map=17/' + p.lat + '/' + p.lon;
    a.target = '_blank';
    a.title = p.lat + ', ' + p.lon + '，' + p.n + ' 个样本，点击在地图中打开';
    li.appendChild(a);
    ul.appendChild(li);
  });
  if (!L.places.length) box.appendChild(h('p', 'empty', '没有聚出地点'));
  else box.appendChild(ul);
}

/* ==== 屏幕内容：每张截图一行 ==== */
function shot(f) {
  const a = h('a'); a.href = 'screens/' + f.img; a.target = '_blank';
  const im = h('img'); im.src = a.href; im.loading = 'lazy'; im.title = hm(f.m) + '  ' + f.title;
  a.appendChild(im); return a;
}
function screen(D) {
  const F = D.screen || [];
  if (!F.length) { $('screen-card').hidden = true; return; }
  const box = $('screen');
  const kept = F.filter((f) => f.img).length;
  box.append(h('div', 'legend', '共 ' + F.length + ' 屏（只在内容变化时记录），本地仍保留截图的 ' + kept + ' 张，点时间可看截图。停留：这一屏保持不变的时长 / 其中有键鼠操作的时长。'));
  const ul = h('ul', 'feed tall');
  F.forEach((f) => {
    const li = h('li');
    const t = f.img ? h('a', 't', hm(f.m)) : h('span', 't', hm(f.m));
    if (f.img) { t.href = 'screens/' + f.img; t.target = '_blank'; }
    const stay = f.dur != null ? '停留 ' + secs(f.dur) + ' / ' + secs(f.input || 0) : '';
    const tx = h('span', 'tx', (f.ex ? '（已排除，不截图）' : '') + '「' + f.title + '」' + (f.text ? ' ' + f.text : ''));
    tx.title = tx.textContent;
    li.append(t, h('span', 'tag', f.app));
    if (stay) li.appendChild(h('span', 'tag', stay));
    li.appendChild(tx);
    ul.appendChild(li);
  });
  box.appendChild(ul);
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

/* ==== 键鼠活跃度热图（每分钟） ==== */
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

/* ==== 键盘按键分布（物理布局热图） ==== */
function keyboard(D) {
  const box = $('kbd');
  const cells = D.key_cells || [];
  if (!cells.length) { box.append(h('p', 'empty', '无按键记录')); return; }
  const U = 44, PAD = 5, ROWS = 5;
  const W = 16 * U + PAD, H = ROWS * (U + PAD) + PAD + 20;
  const svg = el('svg', { viewBox: '0 0 ' + W + ' ' + H, width: '100%', style: 'max-width:760px' });
  const max = Math.max.apply(null, cells.map((c) => c[4]));
  const KEYNAME = { backspace: '⌫', tab: 'Tab', caps: 'Caps', enter: '↵', shift: 'Shift', ctrl: 'Ctrl', win: 'Win', alt: 'Alt', space: 'Space', fn: 'Fn' };
  cells.forEach(([key, ri, ci, w, n]) => {
    const x0 = PAD + ci * U, y0 = PAD + ri * (U + PAD);
    const r = el('rect', { x: x0, y: y0, width: w * U - PAD, height: U, rx: 6,
                            fill: 'var(--accent)', 'fill-opacity': (0.12 + 0.88 * n / max).toFixed(3) });
    r.appendChild(el('title', {}, (KEYNAME[key] || key) + '  ' + n + ' 次'));
    svg.appendChild(r);
    const label = KEYNAME[key] || key;
    const fs = label.length > 4 ? 8 : 10;
    svg.appendChild(el('text', { x: x0 + (w * U - PAD) / 2, y: y0 + U / 2 + 4, 'text-anchor': 'middle', 'font-size': fs, fill: n > 0.35 * max ? '#fff' : 'var(--sub)' }, label));
    if (n > 99) {
      svg.appendChild(el('text', { x: x0 + (w * U - PAD) - 5, y: y0 + 11, 'text-anchor': 'end', 'font-size': 8, fill: 'var(--sub)' }, n));
    }
  });
  const cap = h('div', 'legend', '全天按键 ' + (D.key_total || 0).toLocaleString() + ' 次，按物理位置显示频次（深色为高频）');
  box.append(cap, svg);
  // 高频组合键
  const ul = $('feed-combos');
  (D.key_combos || []).forEach(([k, n]) => {
    const li = h('li');
    li.append(h('span', 'tx', k), h('span', 'tag', n + ' 次'));
    ul.appendChild(li);
  });
  if (!(D.key_combos || []).length) ul.appendChild(h('li', 'empty', '无'));
}

/* ==== 鼠标活动分布热图 ==== */
function mouseHeat(D) {
  const box = $('mouse-heat');
  const cells = D.mouse_cells || [];
  if (!cells.length) { box.append(h('p', 'empty', '无鼠标记录')); return; }
  const [x0, y0, x1, y1, step] = D.mouse_range;
  const W = 1100, H = 360, PAD = 8;
  const spanX = Math.max(1, x1 - x0), spanY = Math.max(1, y1 - y0);
  const gw = Math.max(1, Math.round(spanX / step) + 1);
  const gh = Math.max(1, Math.round(spanY / step) + 1);
  const max = Math.max.apply(null, cells.map((c) => c[2]));
  const totalMoves = cells.reduce((a, c) => a + c[2], 0);

  // 先在网格分辨率上把每个格子的次数写成像素亮度，再放大并模糊，得到连续分布而不是方块。
  const hex = (getComputedStyle(document.documentElement).getPropertyValue('--accent') || '#3b6cf6').trim();
  const rgb = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) || 0);
  const small = document.createElement('canvas');
  small.width = gw; small.height = gh;
  const sctx = small.getContext('2d');
  const img = sctx.createImageData(gw, gh);
  cells.forEach(([x, y, n]) => {
    const gx = Math.round((x - x0) / step), gy = Math.round((y - y0) / step);
    if (gx < 0 || gy < 0 || gx >= gw || gy >= gh) return;
    const i = (gy * gw + gx) * 4;
    img.data[i] = rgb[0]; img.data[i + 1] = rgb[1]; img.data[i + 2] = rgb[2];
    img.data[i + 3] = Math.round(255 * Math.pow(n / max, 0.55));
  });
  sctx.putImageData(img, 0, 0);

  const dpr = window.devicePixelRatio || 1;
  const cv = document.createElement('canvas');
  cv.width = W * dpr; cv.height = H * dpr;
  cv.style.width = '100%'; cv.style.height = 'auto'; cv.style.display = 'block';
  const ctx = cv.getContext('2d');
  ctx.scale(dpr, dpr);
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = 'high';
  ctx.filter = 'blur(' + (step * (W / spanX) * 0.9).toFixed(1) + 'px)';
  ctx.drawImage(small, 0, 0, gw, gh, PAD, PAD, W - 2 * PAD, H - 2 * PAD);
  ctx.filter = 'none';

  const total = '全天鼠标位置（移动+点击+滚轮，' + totalMoves.toLocaleString() + ' 条，' +
    Math.round(spanX) + '×' + Math.round(spanY) + ' 屏幕范围内，按 ' + step + 'px 网格聚合，平滑显示）';
  const cap = h('div', 'legend', total);
  const index = new Map(cells.map(([x, y, n]) => [x + ',' + y, n]));
  cv.addEventListener('mousemove', (e) => {
    const r = cv.getBoundingClientRect();
    const px = (e.clientX - r.left) / r.width * W, py = (e.clientY - r.top) / r.height * H;
    const sx = x0 + (px - PAD) / (W - 2 * PAD) * spanX;
    const sy = y0 + (py - PAD) / (H - 2 * PAD) * spanY;
    const kx = Math.floor(sx / step) * step, ky = Math.floor(sy / step) * step;
    cap.textContent = '屏幕 (' + kx + ', ' + ky + ') 附近 ' + (index.get(kx + ',' + ky) || 0) + ' 条';
  });
  cv.addEventListener('mouseleave', () => { cap.textContent = total; });
  box.append(cap, cv);
}

/* ==== Garmin 健康数据 ==== */
function garmin(D) {
  const g = D.garmin;
  if (!g) { $('garmin-card').hidden = true; return; }
  const box = $('garmin');
  const rows = [];
  const add = (k, v) => { if (v != null && v !== '') rows.push([k, v]); };
  if (g.sleep_sec) {
    const hh = Math.floor(g.sleep_sec / 3600), mm = Math.round(g.sleep_sec % 3600 / 60);
    add('睡眠', hh + ' 小时 ' + mm + ' 分' + (g.sleep_deep != null ? '（深睡 ' + Math.round(g.sleep_deep / 60) + ' 分，浅睡 ' + Math.round(g.sleep_light / 60) + ' 分，REM ' + Math.round((g.sleep_rem || 0) / 60) + ' 分）' : ''));
  }
  add('静息心率', g.hr_rest ? g.hr_rest + ' bpm（最低 ' + g.hr_min + '，最高 ' + g.hr_max + '）' : null);
  add('HRV', g.hrv_last_night != null ? '昨夜 ' + g.hrv_last_night + ' ms（周均 ' + (g.hrv_weekly_avg ?? '—') + '）' : null);
  add('压力', g.stress_avg != null ? '平均 ' + g.stress_avg + '（最高 ' + g.stress_max + '）' : null);
  add('活动', g.kcal_active != null ? g.kcal_active + ' kcal 活动消耗，共 ' + g.kcal_total + ' kcal；' + g.intensity_min + ' 强度分钟（目标 ' + (g.intensity_goal || '—') + '）' : null);
  add('血氧', g.spo2 != null ? g.spo2 + '%' : null);
  add('呼吸', g.resp_avg != null ? '平均 ' + g.resp_avg + ' 次/分' : null);
  add('爬楼', g.floors ? g.floors + ' 层' : null);
  const grid = h('div', 'g-grid');
  rows.forEach(([k, v]) => {
    const d = h('div', 'g-item');
    d.append(h('div', 'g-k', k), h('div', 'g-v', v));
    grid.appendChild(d);
  });
  box.appendChild(grid);
  // 体电量曲线
  if (g.bb_curve && g.bb_curve.length > 1) {
    const W = 1100, H = 120, L = 40, T = 10, B = 20;
    const xs = (i) => L + (i / (g.bb_curve.length - 1)) * (W - L - 10);
    const ys = (v) => T + (1 - v / 100) * (H - T - B);
    const svg = el('svg', { viewBox: '0 0 ' + W + ' ' + H, width: '100%' });
    for (let v = 0; v <= 100; v += 25) {
      svg.appendChild(el('line', { x1: L, x2: W - 10, y1: ys(v), y2: ys(v), stroke: 'var(--line)' }));
      svg.appendChild(el('text', { x: L - 6, y: ys(v) + 4, 'text-anchor': 'end', 'font-size': 10 }, v));
    }
    let path = '';
    g.bb_curve.forEach(([ts, v], i) => { path += (i ? 'L' : 'M') + xs(i).toFixed(1) + ' ' + ys(v).toFixed(1) + ' '; });
    const area = path + 'L' + xs(g.bb_curve.length - 1).toFixed(1) + ' ' + ys(0).toFixed(1) + 'L' + L + ' ' + ys(0).toFixed(1) + 'Z';
    svg.appendChild(el('path', { d: area, fill: 'var(--accent)', 'fill-opacity': 0.12 }));
    svg.appendChild(el('path', { d: path, fill: 'none', stroke: 'var(--accent)', 'stroke-width': 1.8 }));
    g.bb_curve.forEach(([ts, v], i) => {
      if (i % Math.ceil(g.bb_curve.length / 8) === 0) {
        svg.appendChild(el('text', { x: xs(i), y: H - 4, 'text-anchor': 'middle', 'font-size': 10 }, ts.slice(11, 16)));
      }
    });
    const cap = h('div', 'legend', '体电量曲线');
    box.append(cap, svg);
  }
  // 压力曲线
  if (g.stress_curve && g.stress_curve.length > 1) {
    const W = 1100, H = 100, L = 40, T = 10, B = 18;
    const xs = (i) => L + (i / (g.stress_curve.length - 1)) * (W - L - 10);
    const ys = (v) => T + (1 - v / 100) * (H - T - B);
    const svg = el('svg', { viewBox: '0 0 ' + W + ' ' + H, width: '100%' });
    for (let v = 0; v <= 100; v += 25) {
      svg.appendChild(el('line', { x1: L, x2: W - 10, y1: ys(v), y2: ys(v), stroke: 'var(--line)' }));
      svg.appendChild(el('text', { x: L - 6, y: ys(v) + 4, 'text-anchor': 'end', 'font-size': 10 }, v));
    }
    let path = '';
    g.stress_curve.forEach(([, v], i) => { path += (i ? 'L' : 'M') + xs(i).toFixed(1) + ' ' + ys(Math.min(v, 100)).toFixed(1) + ' '; });
    svg.appendChild(el('path', { d: path, fill: 'none', stroke: 'var(--onscreen)', 'stroke-width': 1.5 }));
    const cap = h('div', 'legend', '压力曲线');
    box.append(cap, svg);
  }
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
function audioFeed(tracks) {
  const card = $('audio-card');
  if (!tracks || !tracks.length) { if (card) card.hidden = true; return; }
  if (card) card.hidden = false;
  feed('feed-audio', tracks,
    (a) => a.app,
    (a) => a.title + (a.min != null ? '（' + a.min + ' 分）' : ''));
}

function feed(id, items, tag, text) {
  const ul = $(id);
  if (!items || !items.length) { ul.appendChild(h('li', 'empty', '无记录')); return; }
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
