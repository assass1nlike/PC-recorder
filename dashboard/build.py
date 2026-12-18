'''把一天的真实数据整理成仪表盘用的 dashboard/days/<日期>.js（window.DAY = {...}），并更新日期列表 days/index.js。

用法：.venv/Scripts/python -I dashboard/build.py [日期 ...]，不给日期时处理 data/apps 下的所有日期。
时间统一换成当天 0 点起的分钟数（可带小数）。生成的文件含隐私内容，已加入 .gitignore。
'''
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'activity'))
sys.path.insert(0, str(ROOT / 'dashboard'))
import segment as sg  # noqa: E402
import tiles as tl  # noqa: E402

OUT = ROOT / 'dashboard' / 'days'
LANES = 12
SYSTEM = {'explorer.exe', 'ShellExperienceHost.exe', 'TextInputHost.exe', 'SystemSettings.exe',
          'SearchHost.exe', 'StartMenuExperienceHost.exe', 'LockApp.exe', 'pythonw.exe'}
RANK = {'tray': 0, 'offscreen': 1, 'onscreen': 2, 'visible': 3}


def minute_of(day0, t):
    return round((t - day0) / 60, 2)


def lanes(day, day0):
    segs = defaultdict(list)
    vis = Counter()
    for r in sg.load('apps', day):
        t = sg.to_ts(r['ts'])
        for a in r.get('apps', []):
            app, st = a.get('app', ''), a.get('state', '')
            if st not in RANK:
                continue
            if st == 'visible':
                vis[app] += 5
            s = segs[app]
            if s and s[-1][2] == st and t - s[-1][1] <= 20:
                s[-1][1] = t
            else:
                s.append([t, t + 5, st])
    keep = [a for a, _ in vis.most_common() if a not in SYSTEM][:LANES]
    return {a.replace('.exe', ''): [[minute_of(day0, x), minute_of(day0, max(y, x + 5)), st] for x, y, st in segs[a]]
            for a in keep}


def per_minute(day, day0):
    keys, clicks, scroll = [0] * 1440, [0] * 1440, [0] * 1440
    for r in sg.load('keys', day):
        m = int((sg.to_ts(r['ts']) - day0) // 60)
        if 0 <= m < 1440:
            keys[m] += 1
    for r in sg.load('mouse', day):
        m = int((sg.to_ts(r['ts']) - day0) // 60)
        if 0 <= m < 1440:
            if r.get('type') == 'click':
                clicks[m] += 1
            elif r.get('type') == 'scroll':
                scroll[m] += 1
    return keys, clicks, scroll


def fg_minutes(day, day0):
    '''每分钟的主应用：按键最多的，没有按键时取可见时长最长的；累计成用时。'''
    feats = sg.window_features(day)
    tot = Counter()
    for w, f in feats.items():
        ks = [a for a, _ in f['keys'].most_common() if a not in SYSTEM]
        vs = [k[0] for k, _ in f['visible'].most_common() if k[0] not in SYSTEM]
        if f['keys'] or f['mouse']:
            app = ks[0] if ks else (vs[0] if vs else '')
            if app:
                tot[app.replace('.exe', '')] += 1
    return dict(tot.most_common(15))


def activities(day, day0):
    p = ROOT / 'data' / 'activities' / (day + '.jsonl')
    out = []
    if p.exists():
        for line in p.read_text(encoding='utf-8').splitlines():
            r = json.loads(line)
            s = datetime.fromisoformat(r['start']).timestamp()
            e = datetime.fromisoformat(r['end']).timestamp()
            out.append({'s': minute_of(day0, s), 'e': minute_of(day0, e), 'state': r['state'],
                        'cat': r.get('category') or '其他', 'proj': r.get('project') or '',
                        'sum': r.get('summary') or '', 'conf': r.get('confidence'), 'ev': r.get('evidence') or {}})
    return out


def hhmm(t):
    return datetime.fromtimestamp(t).strftime('%H:%M')


# ==== 键盘分布 ====
# 61 键布局（行×列），用于在页面上画一个按键频次热力的物理布局图
KEY_ROWS = [
    ['`', '1', '2', '3', '4', '5', '6', '7', '8', '9', '0', '-', '=', 'backspace'],
    ['tab', 'q', 'w', 'e', 'r', 't', 'y', 'u', 'i', 'o', 'p', '[', ']', '\\'],
    ['caps', 'a', 's', 'd', 'f', 'g', 'h', 'j', 'k', 'l', ';', "'", 'enter'],
    ['shift', 'z', 'x', 'c', 'v', 'b', 'n', 'm', ',', '.', '/', 'shift'],
    ['ctrl', 'win', 'alt', 'space', 'alt', 'fn', 'ctrl'],
]
WIDE = {'backspace': 2, 'tab': 1.5, '\\': 1.5, 'caps': 1.8, 'enter': 2.2, 'shift': 2.5, 'ctrl': 1.3,
        'win': 1.3, 'alt': 1.3, 'fn': 1.3, 'space': 6}


def key_layout_counts(day):
    '''按物理按键统计频次（带修饰键的记到主键上），并按键的行列位置输出布局网格。'''
    cnt = Counter()
    for r in sg.load('keys', day):
        k = (r.get('key') or '').lower()
        if k:
            cnt[k] += 1
    total = sum(cnt.values())
    pos = {}
    for ri, row in enumerate(KEY_ROWS):
        c = 0
        for k in row:
            pos[k] = [ri, c, WIDE.get(k, 1)]
            c += WIDE.get(k, 1)
    cells = []
    for k, (ri, c, w) in pos.items():
        n = cnt.get(k, 0)
        if n:
            cells.append([k, ri, c, w, n])
    # 修饰键（ctrl+c 等）里最常出现的组合，展示在旁边
    combos = Counter()
    for r in sg.load('keys', day):
        mods = r.get('mods') or []
        k = (r.get('key') or '').lower()
        if mods and k and k not in ('ctrl', 'shift', 'alt', 'win'):
            combos['+' .join(sorted(m.lower() for m in mods)) + '+' + k] += 1
    return total, cells, [list(x) for x in combos.most_common(12)]


# ==== 鼠标热图 ====
def mouse_heat(day, step=32):
    '''把屏幕坐标聚合到 step×step 的格子，返回 [x, y, n] 列表和实际屏幕范围。'''
    grid = Counter()
    xs, ys = [], []
    for r in sg.load('mouse', day):
        if 'x' not in r:
            continue
        x, y = r['x'], r['y']
        xs.append(x)
        ys.append(y)
        grid[(x // step * step, y // step * step)] += 1
    if not xs:
        return [], 0, 0, 1920, 1080, 0
    cells = [[x, y, n] for (x, y), n in grid.items()]
    return cells, min(xs), min(ys), max(xs), max(ys), step


# ==== 电源事件 ====
def power_events(day, day0):
    lo, hi = day0, day0 + 86400
    out = []
    for r in sg.load('power_events', day):
        # event_time 是 UTC ISO，需转本地时间戳
        try:
            et = r.get('event_time', '')
            if et:
                # Python 3.11+ fromisoformat 支持带 Z；旧版手动处理
                if et.endswith('Z'):
                    et = et[:-1] + '+00:00'
                t = datetime.fromisoformat(et).timestamp()
            else:
                t = sg.to_ts(r['ts'])
        except Exception:
            t = sg.to_ts(r['ts'])
        if lo - 3600 <= t < hi + 3600:
            out.append({'m': minute_of(day0, t), 'ev': r.get('event', r.get('type', ''))})
    return out


# ==== 最近打开的文件 ====
def recent_files(day):
    seen = set()
    out = []
    for r in sg.load('recent_files', day):
        name = r.get('name') or r.get('path') or ''
        if name and name not in seen:
            seen.add(name)
            out.append({'t': (r.get('ts') or '')[:16][11:16], 'name': name[:200]})
    return out[-100:]


# ==== 短信与通话 ====
SMS_TAG = {'in': '收短信', 'out': '发短信'}
CALL_TAG = {'in': '来电', 'out': '去电', 'missed': '未接', 'rejected': '拒接', 'blocked': '拦截',
            'voicemail': '语音信箱'}


def messages(day, day0):
    '''当天的短信和通话记录，按时间合成一条流。通话的正文写对方和时长，短信写号码和内容。'''
    out = []
    for r in sg.load('sms', day):
        try:
            m = minute_of(day0, sg.to_ts(r['ts']))
        except (KeyError, ValueError):
            continue
        if not 0 <= m <= 1440:
            continue
        out.append({'m': m, 'tag': SMS_TAG.get(r.get('dir'), '短信'),
                    'text': ((r.get('number') or '')[:20] + '  ' + (r.get('body') or '').replace('\n', ' ')).strip()[:300]})
    for r in sg.load('calls', day):
        try:
            m = minute_of(day0, sg.to_ts(r['ts']))
        except (KeyError, ValueError):
            continue
        if not 0 <= m <= 1440:
            continue
        sec = int(r.get('sec') or 0)
        num, name = r.get('number') or '', r.get('name') or ''
        # 通讯录没存的名字 API 会写 UNKNOWN_CALLER，这种就只显示号码
        who = num if not name or name == 'UNKNOWN_CALLER' else (f'{name} {num}' if num and num != name else name)
        out.append({'m': m, 'tag': CALL_TAG.get(r.get('dir'), '通话'),
                    'text': (who[:60] + (f'  {sec // 60} 分 {sec % 60} 秒' if sec else '')).strip()})
    out.sort(key=lambda x: x['m'])
    for x in out:
        x['t'] = hhmm(day0 + x.pop('m') * 60)
    return out[-300:] or None


BILL_SRC = {'alipay': '支付宝', 'wechat': '微信'}


def bills(day, day0):
    '''当天的账单流水：金额带正负号，正文写对方和商品。'''
    out = []
    for r in sg.load('bills', day):
        try:
            m = minute_of(day0, sg.to_ts(r['ts']))
        except (KeyError, ValueError):
            continue
        if not 0 <= m <= 1440:
            continue
        d, amt = r.get('dir') or '', float(r.get('amount') or 0)
        sign = '+' if d == 'in' else ('-' if d == 'out' else '')
        out.append({'m': m, 't': hhmm(day0 + m * 60), 'src': BILL_SRC.get(r.get('src'), ''),
                    'amt': sign + f'{amt:.2f}',
                    'text': ((r.get('party') or '') + '  ' + (r.get('item') or '')).strip()[:120],
                    'dir': d})
    out.sort(key=lambda x: x['m'])
    for x in out:
        x.pop('m')
    return out or None


def calendar(day, day0):
    '''当天的日历事件。全天事件只写「全天」，其余写开始时间。'''
    out = []
    for r in sg.load('calendar', day):
        try:
            t = sg.to_ts(r['ts'])
        except (KeyError, ValueError):
            continue
        m = minute_of(day0, t)
        if not -1440 <= m <= 2880:
            continue
        place = r.get('place') or ''
        if place == 'NULL':  # 日历里的空值会原样写成这四个字母
            place = ''
        out.append({'m': m, 't': '全天' if r.get('all_day') else hhmm(t),
                    'text': ((r.get('title') or '') + ('  @' + place if place else '')).strip()[:140]})
    out.sort(key=lambda x: x['m'])
    for x in out:
        x.pop('m')
    return out or None


# ==== 音频播放 ====
def audio_tracks(day):
    '''按曲目去重（连续同名只留首条），用相邻曲目切换时间差估算每首听了多久。'''
    out = []
    for r in sg.load('audio', day):
        title = (r.get('title') or '').strip()
        if not title:
            continue
        if out and out[-1]['title'] == title and out[-1]['app'] == (r.get('app') or ''):
            continue
        out.append({'t': r['ts'][11:16], 'app': (r.get('app') or '').replace('.exe', ''), 'title': title[:200]})
    # 相邻差值算时长（分钟），最后一首不知道
    for i, a in enumerate(out):
        a['min'] = None
        if i + 1 < len(out):
            def mmm(s):
                return int(s[:2]) * 60 + int(s[3:5])
            d = mmm(out[i + 1]['t']) - mmm(a['t'])
            if 0 < d < 240:  # 超过 4 小时的间隔视为中间停了
                a['min'] = d
    return out


# ==== 手机使用 ====
def phone(day, day0, pc_states):
    '''手机前台应用时段、亮屏时段，以及电脑处于“使用中”时同时在用手机的分钟数。'''
    P = sg.phone_usage(day)
    if not P:
        return None
    segs, screen = P['segs'], P['screen']
    mins = Counter()
    for s, e, p in segs:
        if p != sg.LAUNCHER:
            mins[sg.phone_name(p)] += (e - s) / 60
    pc = [(day0 + a * 60, day0 + b * 60) for a, b, st in pc_states if st == 'active']
    both = sum(max(0.0, min(e, b) - max(s, a)) for s, e, p in segs if p != sg.LAUNCHER for a, b in pc)
    return {
        'segs': [[minute_of(day0, s), minute_of(day0, e), sg.phone_name(p)] for s, e, p in segs if e - s >= 1],
        'screen': [[minute_of(day0, s), minute_of(day0, e)] for s, e in screen],
        'mins': [[k, round(v, 1)] for k, v in mins.most_common(15) if v >= 0.5],
        'screen_min': round(sum(e - s for s, e in screen) / 60, 1),
        'unlocks': P['unlocks'], 'notif': P['notif'], 'both_min': round(both / 60, 1),
    }


# ==== 屏幕内容 ====
def screen(day, day0):
    '''每张截图：时间（分钟）、应用、标题、停留秒数、其中有键鼠的秒数、前台窗口里新出现的文字、截图路径（已删除则为空）。'''
    out = []
    for f in sg.screen_frames(day):
        img = f.get('img') or ''
        out.append({'m': minute_of(day0, f['t']), 'app': f['app'].replace('.exe', ''), 'title': f['title'][:120],
                    'dur': f['dur'], 'input': f['input'], 'ex': bool(f.get('excluded')),
                    'text': sg.screen_text([f]) if not f.get('excluded') else '',
                    'img': img[len('screens/'):] if img and (ROOT / 'data' / img).exists() else ''})
    return out


# ==== 位置 ====
EARTH_R = 6371000.0


def _dist(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R * math.asin(math.sqrt(h))


def _places(pts, gap=15.0):
    '''按距离把当天的点聚成地点，并估算每处停留了多久。

    判定同一地点的容差取两点定位精度的较小值，限制在 150 到 500 米：电脑靠 WiFi 反查，
    实测精度在 400 米左右，容差再小同一个房间也会被拆成好几处。WiFi 名相同就是同一处，
    优先于距离判断（同一个网络反查出来的坐标本身就可能差几百米）。
    停留时长按“每个点持续到下一个点”累加，间隔超过 gap 分钟按 gap 算（中间可能没有采样）。
    '''
    cs, idx = [], []
    for p in pts:
        best, bestd = -1, None
        for i, c in enumerate(cs):
            tol = min(max(150.0, min(p['acc'] or 0, c['acc'] or 0)), 500.0)
            d = _dist(p['lat'], p['lon'], c['slat'] / c['n'], c['slon'] / c['n'])
            if (p['ssid'] and p['ssid'] == c['ssid']) or d <= tol:
                if bestd is None or d < bestd:
                    best, bestd = i, d
        if best < 0:
            cs.append({'slat': p['lat'], 'slon': p['lon'], 'n': 1, 'acc': p['acc'], 'ssid': p['ssid'],
                       's': p['m'], 'e': p['m'], 'sec': 0.0})
            idx.append(len(cs) - 1)
        else:
            c = cs[best]
            c['slat'] += p['lat']
            c['slon'] += p['lon']
            c['n'] += 1
            c['e'] = p['m']
            if not c['ssid'] and p['ssid']:
                c['ssid'] = p['ssid']
            idx.append(best)
    # 质心漂移会让同一处被拆成两簇，时间范围互相包含；最后把中心相距在容差内的并掉
    changed = True
    while changed:
        changed = False
        for i in range(len(cs)):
            for j in range(i + 1, len(cs)):
                a, b = cs[i], cs[j]
                tol = min(max(150.0, min(a['acc'] or 0, b['acc'] or 0)), 500.0)
                same = a['ssid'] and a['ssid'] == b['ssid']
                if same or _dist(a['slat'] / a['n'], a['slon'] / a['n'],
                                 b['slat'] / b['n'], b['slon'] / b['n']) <= tol:
                    a['slat'] += b['slat']
                    a['slon'] += b['slon']
                    a['n'] += b['n']
                    a['s'], a['e'] = min(a['s'], b['s']), max(a['e'], b['e'])
                    a['sec'] += b['sec']
                    a['ssid'] = a['ssid'] or b['ssid']
                    cs.pop(j)
                    # idx 记的是簇在 cs 里的下标，删掉 j 后要把指向 j 的改到 i，比 j 大的整体前移
                    idx = [i if k == j else (k - 1 if k > j else k) for k in idx]
                    changed = True
                    break
            if changed:
                break
    for k, p in enumerate(pts):
        nxt = pts[k + 1]['m'] if k + 1 < len(pts) else p['m'] + gap
        cs[idx[k]]['sec'] += max(0.0, min(nxt - p['m'], gap)) * 60
    out = [{'lat': round(c['slat'] / c['n'], 5), 'lon': round(c['slon'] / c['n'], 5), 'n': c['n'],
            'min': round(c['sec'] / 60, 1), 'ssid': c['ssid'], 's': round(c['s'], 1), 'e': round(c['e'], 1)}
           for c in cs]
    out.sort(key=lambda x: -x['min'])
    return out


def location(day, day0):
    '''当天的位置散点和聚类出的地点。电脑和手机各一条采集链路，src 为 0 表示电脑。'''
    pts = []
    for r in sg.load('location', day):
        lat, lon = r.get('lat'), r.get('lon')
        if lat is None or lon is None:
            continue
        m = minute_of(day0, sg.to_ts(r['ts']))
        if not 0 <= m <= 1440:
            continue
        pts.append({'m': m, 'lat': lat, 'lon': lon, 'acc': r.get('acc') or 0,
                    'src': 1 if r.get('src') == 'phone' else 0, 'ssid': (r.get('ssid') or '')[:24]})
    if not pts:
        return None
    pts.sort(key=lambda p: p['m'])
    z, have = tl.ensure([p['lat'] for p in pts], [p['lon'] for p in pts], 1100 - 80, 340 - 80)
    return {'pts': pts, 'places': _places(pts),
            'map': {'z': z, 'tiles': have} if have else None}


# ==== Garmin 健康数据 ====
def garmin(day):
    p = ROOT / 'data' / 'garmin' / (day + '.jsonl')
    if not p.exists():
        return None
    kinds = {}
    for line in p.read_text(encoding='utf-8').splitlines():
        try:
            r = json.loads(line)
        except ValueError:
            continue
        kinds[r.get('kind', '')] = r.get('data', {})
    if not kinds:
        return None
    out = {}
    s = kinds.get('stats') or {}
    if s:
        out['steps'] = s.get('totalSteps')
        out['steps_goal'] = s.get('dailyStepGoal')
        out['kcal_active'] = s.get('activeKilocalories')
        out['kcal_total'] = s.get('totalKilocalories')
        out['hr_rest'] = s.get('restingHeartRate')
        out['hr_min'] = s.get('minHeartRate')
        out['hr_max'] = s.get('maxHeartRate')
        out['stress_avg'] = s.get('averageStressLevel')
        out['stress_max'] = s.get('maxStressLevel')
        out['bb_low'] = s.get('bodyBatteryLowestValue')
        out['bb_high'] = s.get('bodyBatteryHighestValue')
        out['bb_now'] = s.get('bodyBatteryMostRecentValue')
        out['dist_m'] = s.get('totalDistanceMeters')
        out['floors'] = round(s.get('floorsAscended') or 0, 1)
        out['intensity_min'] = (s.get('moderateIntensityMinutes') or 0) + (s.get('vigorousIntensityMinutes') or 0) * 2
        out['intensity_goal'] = s.get('intensityMinutesGoal')
        out['spo2'] = s.get('averageSpo2') or s.get('latestSpo2')
        out['resp_avg'] = s.get('avgWakingRespirationValue')
    sl = kinds.get('sleep')
    if sl:
        dto = sl.get('dailySleepDTO') or {}
        out['sleep_sec'] = dto.get('sleepTimeSeconds')
        out['sleep_deep'] = dto.get('deepSleepSeconds')
        out['sleep_light'] = dto.get('lightSleepSeconds')
        out['sleep_rem'] = dto.get('remSleepSeconds')
        out['sleep_awake'] = dto.get('awakeSleepSeconds')
    hrv = kinds.get('hrv')
    if hrv and isinstance(hrv, dict):
        summ = hrv.get('hrvSummary') or {}
        out['hrv_weekly_avg'] = summ.get('weeklyAvg')
        out['hrv_last_night'] = summ.get('lastNight')
        out['hrv_5min_high'] = summ.get('lastNightFiveMinutesHigh')
    bb_data = kinds.get('body_battery')
    if bb_data and isinstance(bb_data, list):
        out['bb_curve'] = [[r.get('startTimestampLocal', '')[:16], r.get('bodyBatteryLevel')]
                           for r in bb_data if r.get('bodyBatteryLevel') is not None][:288]
    stress_data = kinds.get('stress')
    if stress_data and isinstance(stress_data, list):
        out['stress_curve'] = [[r.get('startTimestampLocal', '')[:16], r.get('stressLevel')]
                                for r in stress_data if r.get('stressLevel') is not None][:288]
    return out


def build(day):
    day0 = datetime.strptime(day, '%Y-%m-%d').timestamp()
    keys_pm, clicks_pm, scroll_pm = per_minute(day, day0)
    wx = sg.wechat_sent(day)
    wechat_hourly = [0] * 24
    wx_msgs = []
    for t, conv, text in wx:
        wechat_hourly[datetime.fromtimestamp(t).hour] += 1
        wx_msgs.append({'t': hhmm(t), 'conv': conv, 'text': text[:200]})
    dwell = []
    for kind in ('firefox_dwell', 'browser_dwell'):
        for r in sg.load(kind, day):
            dwell.append({'t': r['start'][11:16], 'sec': r['seconds'], 'host': sg.domain(r.get('url', '')) or '?',
                          'title': r.get('title', ''), 'b': r.get('browser', 'firefox')})
    dwell.sort(key=lambda x: x['t'])
    total_keys, key_cells, top_combos = key_layout_counts(day)
    mouse_cells, mx0, my0, mx1, my1, mstep = mouse_heat(day)
    states = [[minute_of(day0, a), minute_of(day0, b), s] for a, b, s in sg.state_timeline(day)]
    D = {
        'date': day,
        'built': datetime.now().strftime('%Y-%m-%d %H:%M'),
        'states': states,
        'phone': phone(day, day0, states),
        'acts': activities(day, day0),
        'apps': lanes(day, day0),
        'fg': fg_minutes(day, day0),
        'keys': keys_pm, 'clicks': clicks_pm, 'scroll': scroll_pm,
        'wechat': wechat_hourly,
        'wx_msgs': wx_msgs,
        'ai': [{'t': hhmm(t), 'tool': tool, 'project': Path(cwd).name if cwd else '', 'text': x[:300]}
               for t, tool, cwd, x in (p for p in sg.ai_prompts(day) if sg._strip_image_tags(p[3]))],
        'dwell': dwell,
        'details': [{'t': r['ts'][11:16], 'app': r['app'].replace('.exe', ''),
                     'text': ' · '.join(str(v) for k, v in r.items() if k not in ('ts', 'app', 'text'))}
                    for r in sg.load('app_detail', day)],
        'wxview': [{'t': hhmm(r['opened_at']), 'name': r.get('name') or r['conv']} for r in sg.load('wechat_view', day)],
        'clipboard': [{'t': r['ts'][11:16], 'kind': r.get('kind', ''),
                       'text': (r.get('text') or ', '.join(r.get('files', [])) or f"{r.get('bytes', '')} 字节")[:200]}
                      for r in sg.load('clipboard', day)],
        'key_total': total_keys,
        'key_cells': key_cells,
        'key_combos': top_combos,
        'mouse_cells': mouse_cells,
        'mouse_range': [mx0, my0, mx1, my1, mstep],
        'power': power_events(day, day0),
        'recent_files': recent_files(day),
        'garmin': garmin(day),
        'audio': audio_tracks(day),
        'screen': screen(day, day0),
        'location': location(day, day0),
        'msgs': messages(day, day0),
        'bills': bills(day, day0),
        'calendar': calendar(day, day0),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / (day + '.js')).write_text('window.DAY = ' + json.dumps(D, ensure_ascii=False, separators=(',', ':')) + ';\n',
                                     encoding='utf-8')
    days = sorted(p.stem for p in OUT.glob('????-??-??.js'))
    (OUT / 'index.js').write_text('window.DAYS = ' + json.dumps(days) + ';\n', encoding='utf-8')
    return OUT / (day + '.js')


def main():
    days = sys.argv[1:] or sorted(p.stem for p in (ROOT / 'data' / 'apps').glob('*.jsonl'))
    for d in days:
        p = build(d)
        print(d, p.stat().st_size // 1024, 'KB')


if __name__ == '__main__':
    main()
