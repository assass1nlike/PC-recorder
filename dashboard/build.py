'''把一天的真实数据整理成仪表盘用的 dashboard/days/<日期>.js（window.DAY = {...}），并更新日期列表 days/index.js。

用法：.venv/Scripts/python -I dashboard/build.py [日期 ...]，不给日期时处理 data/apps 下的所有日期。
时间统一换成当天 0 点起的分钟数（可带小数）。生成的文件含隐私内容，已加入 .gitignore。
'''
import json
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'activity'))
import segment as sg  # noqa: E402

OUT = ROOT / 'dashboard' / 'days'
LANES = 12  # 泳道里最多显示的应用数（按可见时长取前几名）
SYSTEM = {'explorer.exe', 'ShellExperienceHost.exe', 'TextInputHost.exe', 'SystemSettings.exe',
          'SearchHost.exe', 'StartMenuExperienceHost.exe', 'LockApp.exe', 'pythonw.exe'}
RANK = {'tray': 0, 'offscreen': 1, 'onscreen': 2, 'visible': 3}


def minute_of(day0, t):
    return round((t - day0) / 60, 2)


def lanes(day, day0):
    '''每个应用的状态段 [开始分, 结束分, 状态]；相邻采样间隔超过 20 秒视为中断。'''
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


def build(day):
    day0 = datetime.strptime(day, '%Y-%m-%d').timestamp()
    keys, clicks, scroll = per_minute(day, day0)
    wx = sg.wechat_sent(day)
    wechat_hourly = [0] * 24
    for t, _, _ in wx:
        wechat_hourly[datetime.fromtimestamp(t).hour] += 1
    dwell = []
    for kind in ('firefox_dwell', 'browser_dwell'):
        for r in sg.load(kind, day):
            dwell.append({'t': r['start'][11:16], 'sec': r['seconds'], 'host': sg.domain(r.get('url', '')) or '?',
                          'title': r.get('title', ''), 'b': r.get('browser', 'firefox')})
    dwell.sort(key=lambda x: x['t'])
    D = {
        'date': day,
        'built': datetime.now().strftime('%Y-%m-%d %H:%M'),
        'states': [[minute_of(day0, a), minute_of(day0, b), s] for a, b, s in sg.state_timeline(day)],
        'acts': activities(day, day0),
        'apps': lanes(day, day0),
        'fg': fg_minutes(day, day0),
        'keys': keys, 'clicks': clicks, 'scroll': scroll,
        'wechat': wechat_hourly,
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
