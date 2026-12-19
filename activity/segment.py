'''第一层：按电脑状态和 5 分钟窗口切段，统计各窗口的特征（规则实现，不调用 LLM）。

用法：.venv/Scripts/python -I activity/segment.py 2026-12-01
'''
import json
import math
import sqlite3
import sys
import urllib.parse
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / 'data'
WIN = 60  # 窗口长度，秒
FLICKER = 120  # 短于此长度的 active 时段并入前一段（切出去又立刻切回来这类抖动），秒
BRIEF = 180    # 120–180 秒的时段只有与前一段同应用时才并入，否则单独成段


def load(kind, day):
    '''读取 data/<kind>/<day>.jsonl，跳过坏行。'''
    p = DATA / kind / (day + '.jsonl')
    out = []
    if p.exists():
        for line in p.read_text(encoding='utf-8', errors='replace').splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def to_ts(s):
    '''带时区的 ISO 字符串转 epoch 秒。'''
    return datetime.fromisoformat(s).timestamp()


def _subtract(spans, cuts):
    '''从区间列表 spans 中挖掉 cuts 里的区间。'''
    for c0, c1 in cuts:
        nxt = []
        for x, y in spans:
            if c1 <= x or c0 >= y:
                nxt.append((x, y))
                continue
            if c0 > x:
                nxt.append((x, c0))
            if c1 < y:
                nxt.append((c1, y))
        spans = nxt
    return spans


def _mark_nodata(segs, day):
    '''把状态未知的区间标为 nodata，返回状态段和 nodata 段按时间排好的列表。

    两种来源：apps 每 5 秒一条，相邻记录间隔超过 60 秒说明采集器没在运行；
    状态段根本没覆盖到的区间（当天第一条状态记录之前、最后一条之后）。
    已经是 suspended 的区间不重复标。
    '''
    ts = sorted(to_ts(r['ts']) for r in load('apps', day))
    day0 = datetime.strptime(day, '%Y-%m-%d').timestamp()
    end = max([ts[-1] if ts else day0] + [b for _, b, _ in segs])
    outer = _subtract([(day0, end)], [(x, y) for x, y, _ in segs])  # 没有任何状态段覆盖
    inner = []  # 状态段内部采集断掉的区间
    for a, b in zip(ts, ts[1:]):
        if b - a > 60:
            inner += _subtract([(a, b)], outer)
    susp = [(a, b) for a, b, st in segs if st == 'suspended']
    gaps = _subtract(inner + outer, susp)
    out = []
    for a, b, st in segs:
        if st == 'suspended':
            out.append((a, b, st))
        else:
            out += [(x, y, st) for x, y in _subtract([(a, b)], gaps)]
    out += [(g0, g1, 'nodata') for g0, g1 in gaps]
    out = sorted(s for s in out if s[1] - s[0] >= 1.0)
    merged = []  # 挖洞后常常留下首尾相接的碎片，同状态的合成一段
    for a, b, st in out:
        if merged and merged[-1][2] == st and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b, st])
    return [tuple(s) for s in merged]


def _carry_state(day):
    '''当天第一条记录之前的状态。pc_state 只在变化时写一条，所以跨零点没变状态时当天开头是空的；
    往前找最多 7 天，取最近一条 state 事件的状态。'''
    d = datetime.strptime(day, '%Y-%m-%d')
    for i in range(1, 8):
        prev = (d - timedelta(days=i)).strftime('%Y-%m-%d')
        evs = [r for r in load('pc_state', prev) if r['event'] == 'state']
        if evs:
            return evs[-1]['state']
    return None


def state_timeline(day):
    '''返回 [(开始, 结束, 状态)]，状态为 active/away/locked/suspended。

    连续出现的相同状态是采集器重启造成的，不当作变化；
    gap 事件表示进程被挂起 seconds 秒，这段时间标为 suspended。
    当天第一条记录之前的状态沿用前一天最后的状态。
    '''
    evs = sorted(load('pc_state', day), key=lambda r: to_ts(r['ts']))
    day0 = datetime.strptime(day, '%Y-%m-%d').timestamp()
    segs = []  # [开始, 结束, 状态]
    carry = _carry_state(day)
    if carry:
        cur = [day0, None, carry]
    else:
        # 前一天没有数据（采集器第一次装上这类情况）：从当天第一条采集记录算起，采集器启动时是 active
        ap = load('apps', day)
        cur = [min(to_ts(r['ts']) for r in ap), None, 'active'] if ap else None
    last_state = cur[2] if cur else None
    if cur:
        segs.append(cur)
    for r in evs:
        t = to_ts(r['ts'])
        if r['event'] == 'gap':
            g0 = max(day0, t - r['seconds'])  # 跨零点的挂起只算当天的部分
            if cur:
                cur[1] = max(cur[0], g0)
            segs.append([g0, t, 'suspended'])
            cur = [t, None, last_state] if last_state else None
            if cur:
                segs.append(cur)
        elif r['event'] == 'state':
            if cur and cur[2] == r['state']:
                continue
            if cur:
                cur[1] = t
            cur = [t, None, r['state']]
            last_state = r['state']
            segs.append(cur)
    if cur and cur[1] is None:
        ap = load('apps', day)
        end = to_ts(ap[-1]['ts']) if ap else cur[0]
        cur[1] = max(cur[0], end)  # 最后一段延伸到当天最后一条采集数据
    segs = [tuple(s) for s in segs if s[1] is not None and s[1] - s[0] >= 1.0]
    return _mark_nodata(segs, day)


def _show():
    day = sys.argv[1]
    for a, b, s in state_timeline(day):
        print(datetime.fromtimestamp(a).strftime('%H:%M:%S'), datetime.fromtimestamp(b).strftime('%H:%M:%S'), s)


def domain(url):
    '''网址取域名，unknown 或解析失败返回空串。'''
    from urllib.parse import urlparse
    try:
        return urlparse(url).netloc.lower()
    except ValueError:
        return ''


def window_features(day):
    '''返回 {窗口起点 epoch: 特征 dict}，窗口长度 WIN 秒。

    特征：fg（前台应用 -> 停留秒数，取自截屏记录）、keys（前台应用 -> 按键数）、
    mouse（事件数）、pages（(域名, 标题) -> 停留秒数）、clip（剪贴板条数）。
    页面停留跨窗口时按重叠秒数分摊。
    '''
    feats = defaultdict(lambda: {'fg': Counter(), 'keys': Counter(), 'mouse': 0, 'pages': Counter(), 'clip': 0,
                                 'visible': Counter()})

    def win(t):
        return int(t // WIN) * WIN

    for f in screen_frames(day):  # 截屏时记录的前台窗口，是唯一真实的“当前前台”信号
        feats[win(f['t'])]['fg'][f['app']] += f.get('dur') or 30

    for r in load('keys', day):
        feats[win(to_ts(r['ts']))]['keys'][r.get('app', '')] += 1
    for r in load('mouse', day):
        feats[win(to_ts(r['ts']))]['mouse'] += 1
    for r in load('clipboard', day):
        feats[win(to_ts(r['ts']))]['clip'] += 1
    for r in load('apps', day):
        w = win(to_ts(r['ts']))
        for a in r.get('apps', []):
            if a.get('state') == 'visible':
                feats[w]['visible'][(a.get('app', ''), a.get('title', ''))] += 5
    for kind in ('firefox_dwell', 'browser_dwell'):
        for r in load(kind, day):
            a = to_ts(r['start'])
            b = a + r['seconds']
            key = (domain(r.get('url', '')), r.get('title', ''))
            w = win(a)
            while w < b:
                ov = min(b, w + WIN) - max(a, w)
                if ov > 0:
                    feats[w]['pages'][key] += round(ov)
                w += WIN
    return feats


def utc_ts(s):
    '''以 Z 结尾的 UTC ISO 字符串转 epoch 秒。'''
    return datetime.fromisoformat(s.replace('Z', '+00:00')).timestamp()


def _varint(b, i):
    n, sh = 0, 0
    while i < len(b):
        c = b[i]
        i += 1
        n |= (c & 127) << sh
        if c < 128:
            return n, i
        sh += 7
    raise ValueError('truncated varint')


def _pb(b):
    '''最小 protobuf 解码：返回 [(字段号, 值)]，varint 给 int，长度分隔给 bytes。'''
    out, i = [], 0
    while i < len(b):
        key, i = _varint(b, i)
        fld, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _varint(b, i)
        elif wt == 2:
            n, i = _varint(b, i)
            v, i = b[i:i + n], i + n
        elif wt == 1:
            v, i = b[i:i + 8], i + 8
        elif wt == 5:
            v, i = b[i:i + 4], i + 4
        else:
            raise ValueError(f'wire type {wt}')
        out.append((fld, v))
    return out


def _first(fields, fld):
    for k, v in fields:
        if k == fld:
            return v
    return None


def _agy_text(payload):
    '''从 Antigravity 的 step_payload 取用户消息文本：字段 19 内字段 2 是纯文本，否则字段 3 内字段 1/2。'''
    if not payload:
        return ''
    try:
        msg = _first(_pb(payload), 19)
        if not msg:
            return ''
        f = _pb(msg)
        t = _first(f, 2)
        if isinstance(t, bytes) and t.strip():
            return t.decode('utf-8', 'replace')
        sub = _first(f, 3)
        if sub:
            g = _pb(sub)
            for k in (1, 2):
                v = _first(g, k)
                if isinstance(v, bytes) and v.strip():
                    return v.decode('utf-8', 'replace')
    except (ValueError, IndexError):
        pass
    return ''


def _file_url(s):
    '''file:///d%3A/xx 转成 Windows 路径 d:\\xx。'''
    p = urllib.parse.unquote(urllib.parse.urlparse(s).path)
    if p.startswith('/') and len(p) > 2 and p[2] == ':':
        p = p[1:]
    return p.replace('/', '\\')


def agy_prompts(day):
    '''Antigravity 的用户提问：[(epoch, 'antigravity', 工作区目录, 文本)]。

    data/agy_sessions 是 history_sync 复制来的会话 sqlite，一个 db 一段会话。
    steps 里 step_type=14 是用户消息：时间在 metadata 字段 1（内层字段 1 为秒），
    文本在 step_payload 字段 19，工作区在 trajectory_metadata_blob 字段 7（file:// URI）。
    '''
    lo = datetime.strptime(day, '%Y-%m-%d').timestamp()
    hi = lo + 86400
    out = []
    d = DATA / 'agy_sessions'
    for p in sorted(d.glob('*.db')) if d.exists() else []:
        try:
            con = sqlite3.connect(f'file:{p.as_posix()}?mode=ro', uri=True)
        except sqlite3.Error:
            continue
        try:
            tabs = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'steps' not in tabs:
                continue
            cwd = ''
            if 'trajectory_metadata_blob' in tabs:
                for (data,) in con.execute('SELECT data FROM trajectory_metadata_blob'):
                    try:
                        v = _first(_pb(data), 7)
                    except (ValueError, IndexError):
                        continue
                    if isinstance(v, bytes) and v:
                        cwd = _file_url(v.decode('utf-8', 'replace'))
                        break
            for meta, payload in con.execute('SELECT metadata, step_payload FROM steps WHERE step_type = 14'):
                try:
                    ts = _first(_pb(_first(_pb(meta), 1) or b''), 1)
                except (ValueError, IndexError):
                    continue
                if not isinstance(ts, int) or not (lo <= ts < hi):
                    continue
                text = _agy_text(payload)
                if text.strip():
                    out.append((ts, 'antigravity', cwd, text))
        except sqlite3.Error:
            continue
        finally:
            con.close()
    return out


def ai_prompts(day):
    '''返回当天用户向 Claude Code / Codex / Antigravity 的提问：[(epoch, 工具, 项目目录, 文本)]。

    Claude：顶层 user 记录，origin.kind 为 human 且 content 为字符串；cwd 取该记录自带的。
    Codex：response_item 中 role 为 user 的 message；cwd 取文件里 session_meta。
    Antigravity：见 agy_prompts。
    '''
    import glob
    lo = datetime.strptime(day, '%Y-%m-%d').timestamp()
    hi = lo + 86400
    out = []
    for f in glob.glob(str(DATA / 'ai_sessions' / 'claude__*.jsonl')):
        if '__subagents' in f:
            continue
        for line in open(f, encoding='utf-8', errors='replace'):
            if '"human"' not in line:
                continue
            try:
                o = json.loads(line)
            except ValueError:
                continue
            if o.get('type') != 'user' or (o.get('origin') or {}).get('kind') != 'human':
                continue
            c = (o.get('message') or {}).get('content')
            if not isinstance(c, str) or 'timestamp' not in o:
                continue
            t = utc_ts(o['timestamp'])
            if lo <= t < hi:
                out.append((t, 'claude', o.get('cwd', ''), c))
    for f in glob.glob(str(DATA / 'ai_sessions' / 'codex__*.jsonl')):
        cwd = ''
        for line in open(f, encoding='utf-8', errors='replace'):
            try:
                o = json.loads(line)
            except ValueError:
                continue
            p = o.get('payload') or {}
            if o.get('type') == 'session_meta':
                cwd = p.get('cwd', '')
            elif o.get('type') == 'response_item' and p.get('type') == 'message' and p.get('role') == 'user':
                t = utc_ts(o['timestamp'])
                if not (lo <= t < hi):
                    continue
                texts = [x.get('text', '') for x in p.get('content', []) if x.get('type') == 'input_text']
                text = '\n'.join(x for x in texts if not x.lstrip().startswith('# Files mentioned'))
                out.append((t, 'codex', cwd, text))
    out += agy_prompts(day)
    return sorted(set(out))


def wechat_sent(day):
    '''返回当天微信发送：[(epoch, 会话 id, 文本)]，时间用 msg_ts（ts 在回填时不是真实发送时间）。'''
    lo = datetime.strptime(day, '%Y-%m-%d').timestamp()
    hi = lo + 86400
    out = []
    d = DATA / 'chat_wechat'
    for p in sorted(d.glob('*.jsonl')) if d.exists() else []:
        for line in p.read_text(encoding='utf-8', errors='replace').splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get('type') == 1 and lo <= r.get('msg_ts', 0) < hi:
                out.append((r['msg_ts'], r.get('conv', ''), r.get('text', '')))
    return sorted(set(out))


def _show_ai():
    day = sys.argv[1]
    for t, tool, cwd, text in ai_prompts(day)[-8:]:
        print(datetime.fromtimestamp(t).strftime('%H:%M'), tool, cwd, repr(text[:60]))
    w = wechat_sent(day)
    print('wechat sent:', len(w), [datetime.fromtimestamp(x[0]).strftime('%H:%M') for x in w[:3]], '...')


def _show_feats():
    day = sys.argv[1]
    f = window_features(day)
    for w in sorted(f)[-12:]:
        x = f[w]
        print(datetime.fromtimestamp(w).strftime('%H:%M'), dict(x['keys'].most_common(2)), x['mouse'], x['pages'].most_common(1), x['clip'], x['visible'].most_common(2))



def _strip_image_tags(text):
    '''去掉 Codex 提问里的 <image ...> 占位标签，只留用户写的文字。'''
    import re
    return re.sub(r'<image[^>]*>|</image>', '', text).strip()


def _dist_m(a, b):
    '''两点 (lat, lon) 的球面距离，米。'''
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    x = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(x))


def location_points(day):
    '''当天的位置采样，按时间排序：[{'t', 'src', 'ssid', 'lat', 'lon'}]。'''
    out = []
    for r in load('location', day):
        t = to_ts(r['ts'])
        out.append({'t': t, 'src': r.get('src', ''), 'ssid': r.get('ssid'), 'lat': r.get('lat'), 'lon': r.get('lon')})
    return sorted(out, key=lambda x: x['t'])


def _seg_location(pts, a, b, pc_prev):
    '''时段的位置特征：wifi 为电脑连接的 WiFi 名（时段内换过则用 → 连接；时段内没有采样时取此前 15 分钟内最近一条），
    move 为手机 GPS 相对时段首点的最大位移（米，不足两点记 0）。'''
    names = [p['ssid'] for p in pts if p['src'] == 'pc' and a <= p['t'] < b]
    if not names:
        prev = [p for p in pc_prev if a - 900 <= p['t'] < a]
        names = [prev[-1]['ssid']] if prev else []
    wifi = '→'.join(dict.fromkeys(n for n in names if n))
    ph = [p for p in pts if p['src'] == 'phone' and a <= p['t'] < b and p['lat'] is not None and p['lon'] is not None]
    move = round(max(_dist_m((ph[0]['lat'], ph[0]['lon']), (p['lat'], p['lon'])) for p in ph[1:])) if len(ph) >= 2 else 0
    return wifi, move


# ==== Garmin ====
HR_HIGH = 150      # 高心率阈值
HR_MIN_SEC = 300   # 连续高于阈值至少这么久才算一次高心率事件
HR_PAD = 600       # 高心率事件前后各带这么多秒的上下文


def _hm(t):
    return datetime.fromtimestamp(t).strftime('%H:%M')


def garmin_day(day):
    '''当天 Garmin 手表的心率采样 [(epoch, bpm)] 和运动记录 [{name, type, start, end, km, avg, max, kcal}]。'''
    hr, acts = [], []
    for r in load('garmin', day):
        k, d = r.get('kind'), r.get('data')
        if k == 'heart_rate' and isinstance(d, dict):
            for v in d.get('heartRateValues') or []:
                if isinstance(v, list) and len(v) >= 2 and v[1] is not None:
                    hr.append((v[0] / 1000, v[1]))
        elif k == 'activities' and isinstance(d, list):
            for o in d:
                st = o.get('startTimeLocal')
                if not st:
                    continue
                try:
                    start = datetime.strptime(st[:19], '%Y-%m-%d %H:%M:%S').timestamp()
                except ValueError:
                    continue
                dur = o.get('duration') or 0  # Garmin 接口给的是秒
                acts.append({'name': o.get('activityName') or '', 'type': (o.get('activityType') or {}).get('typeKey', ''),
                             'start': start, 'end': start + max(dur, 1), 'km': round((o.get('distance') or 0) / 1000, 2),
                             'avg': o.get('averageHR'), 'max': o.get('maxHR'), 'kcal': round(o.get('calories') or 0)})
    return sorted(hr), sorted(acts, key=lambda x: x['start'])


def hr_events(hr):
    '''心率连续高于 HR_HIGH 且持续 HR_MIN_SEC 以上的事件：{start, end, avg, max, lo, hi}，lo/hi 为前后各带 HR_PAD 的上下文。'''
    runs, cur = [], []
    for t, v in hr:
        if v > HR_HIGH:
            if cur and t - cur[-1][0] > 300:
                runs.append(cur)
                cur = []
            cur.append((t, v))
        elif cur:
            runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    out = []
    for r in runs:
        if r[-1][0] - r[0][0] >= HR_MIN_SEC:
            out.append({'start': r[0][0], 'end': r[-1][0], 'max': max(v for _, v in r),
                        'avg': round(sum(v for _, v in r) / len(r)), 'lo': r[0][0] - HR_PAD, 'hi': r[-1][0] + HR_PAD})
    return out


def hr_text(e):
    return f"心率持续>150 {_hm(e['start'])}–{_hm(e['end'])}（均 {e['avg']}，最高 {e['max']}）"


def sport_text(a):
    parts = [f"{a['name'] or a['type']} {_hm(a['start'])}–{_hm(a['end'])}"]
    dur = a['end'] - a['start']
    parts.append(f'{round(dur / 60)} 分钟' if dur >= 60 else f'{round(dur)} 秒')
    if a['km'] > 0:
        parts.append(f"{a['km']} km")
    if a['avg'] is not None:
        parts.append(f"均心率 {round(a['avg'])}")
    if a['max'] is not None:
        parts.append(f"最高 {round(a['max'])}")
    if a['kcal']:
        parts.append(f"{a['kcal']} kcal")
    return '，'.join(parts)


def _details(rows):
    '''把 app_detail 记录压缩成几行：PDF 按文档给页码范围和一段页面文字，Claude 给会话名，飞书给模块。'''
    out, pdf = [], {}
    for r in rows:
        if r['app'] == 'PXCEditor.exe':
            d = pdf.setdefault(r['doc'], {'pages': [], 'text': ''})
            d['pages'].append(r['page'])
            if r.get('text') and not d['text']:
                d['text'] = r['text'][:150]
        elif r['app'] == 'claude.exe':
            out.append(f"Claude {r.get('mode', '')} 会话「{r.get('title', '')}」")
        elif r['app'] == 'Feishu.exe':
            out.append(f"飞书 {r.get('module', '')}")
        elif r['app'] == 'QQ.exe':
            out.append(f"QQ 会话「{r.get('chat', '')}」")
    for doc, d in pdf.items():
        ps = d['pages']
        rng = ps[0] if len(set(ps)) == 1 else f'{ps[0]}→{ps[-1]}（翻页 {len(ps)} 次）'
        out.append(f'PDF「{doc}」第 {rng} 页：{d["text"]}')
    return list(dict.fromkeys(out))[:10]


# ==== 手机 ====
PHONE_NAMES = {
    'com.tencent.mobileqq': 'QQ', 'com.tencent.mm': '微信', 'com.hihonor.android.launcher': '桌面',
    'com.zhihu.android': '知乎', 'com.xingin.xhs': '小红书', 'tv.danmaku.bili': 'B站', 'com.sankuai.meituan': '美团',
    'com.netease.cloudmusic': '网易云音乐', 'com.taobao.taobao': '淘宝', 'com.eg.android.AlipayGphone': '支付宝',
    'com.gotokeep.keep': 'Keep', 'com.hihonor.wallet': '钱包', 'com.android.settings': '设置', 'com.hihonor.photos': '相册',
    'com.hihonor.mms': '短信', 'com.hihonor.deskclock': '时钟', 'com.tmall.wireless': '天猫', 'com.honor.browser': '浏览器',
    'com.hihonor.camera': '相机', 'com.garmin.android.apps.connectmobile': 'Garmin', 'com.taobao.idlefish': '闲鱼',
    'com.dianping.v1': '大众点评', 'com.jingdong.app.mall': '京东', 'com.tencent.wemeet.app': '腾讯会议',
    'com.ss.android.lark': '飞书', 'com.ss.android.ugc.aweme': '抖音', 'com.baidu.BaiduMap': '百度地图',
    'com.autonavi.minimap': '高德地图', 'com.android.incallui': '通话', 'com.hihonor.search': '搜索',
    'com.hihonor.appmarket': '应用市场', 'com.tencent.androidqqmail': 'QQ邮箱', 'com.zhipuai.qingyan': '智谱清言',
    'com.larus.nova': '豆包', 'com.aliyun.tongyi': '通义', 'com.mt.mtxx.mtxx': '美图秀秀',
    'com.zjzy.calendartime': '时光序', 'com.android.providers.media.module': '文件选择',
    'cn.cyberIdentity.certification': '网络身份认证', 'com.hihonor.parentcontrol': '健康使用手机',
}
PHONE_SKIP = {'com.android.systemui', 'com.android.permissioncontroller', 'com.hihonor.android.internal.app'}


def _extra_names():
    '''config.toml [phone.names] 里自定义的 包名 = "显示名"。'''
    import tomllib
    p = ROOT / 'config.toml'
    return tomllib.loads(p.read_text(encoding='utf-8')).get('phone', {}).get('names', {}) if p.exists() else {}


PHONE_NAMES.update(_extra_names())


def phone_name(pkg):
    return PHONE_NAMES.get(pkg) or pkg.split('.')[-1]


LAUNCHER = 'com.hihonor.android.launcher'


def phone_usage(day):
    '''由 data/phone 的逐条事件还原手机前台应用时段 [(开始, 结束, 包名)]、亮屏时段，以及解锁、通知次数。'''
    evs = sorted(((to_ts(r['ts']), r['ev'], r.get('pkg')) for r in load('phone', day)), key=lambda e: e[0])
    if not evs:
        return None
    segs, screen, notif, unlocks = [], [], 0, 0
    cur, on = None, None

    def close(t):
        nonlocal cur
        if cur and t > cur[0]:
            if segs and segs[-1][2] == cur[1] and cur[0] - segs[-1][1] < 3:
                segs[-1][1] = t
            else:
                segs.append([cur[0], t, cur[1]])
        cur = None

    for t, ev, pkg in evs:
        if ev == 'ACTIVITY_RESUMED' and pkg and pkg not in PHONE_SKIP:
            if not cur or cur[1] != pkg:
                close(t)
                cur = [t, pkg]
        elif ev == 'ACTIVITY_PAUSED' and cur and pkg == cur[1]:
            close(t)
        elif ev == 'SCREEN_INTERACTIVE':
            on = t
        elif ev == 'SCREEN_NON_INTERACTIVE':
            close(t)
            if on is not None:
                screen.append([on, t])
            on = None
        elif ev == 'KEYGUARD_HIDDEN':
            unlocks += 1
        elif ev == 'NOTIFICATION_INTERRUPTION':
            notif += 1
    close(evs[-1][0])
    return {'segs': segs, 'screen': screen, 'unlocks': unlocks, 'notif': notif}


# ==== 屏幕内容 ====
SCREEN_CHARS = 400  # 每个时段交给模型的屏幕文字上限


def screen_frames(day):
    '''data/screen 的截图记录，补上每屏的停留秒数 dur 和其中有键鼠操作的秒数 input（取自下一条记录的 prev）。'''
    rows = sorted(load('screen', day), key=lambda r: r['ts'])
    out = []
    for i, r in enumerate(rows):
        if r.get('event'):
            continue
        nxt = rows[i + 1].get('prev') if i + 1 < len(rows) else None
        out.append({**r, 't': to_ts(r['ts']), 'dur': (nxt or {}).get('dur'), 'input': (nxt or {}).get('input')})
    return out


def _in_rect(ln, rect):
    if not rect:
        return True
    x, y, w, h = ln[1:5]
    cx, cy = x + w / 2, y + h / 2
    return rect[0] <= cx <= rect[2] and rect[1] <= cy <= rect[3]


def screen_text(frames):
    '''时段内前台窗口里新出现的文字，按出现顺序拼接并截断。'''
    seen, parts, n = set(), [], 0
    for f in frames:
        for i in f.get('new', []):
            ln = f['lines'][i]
            s = ln[0]
            if len(s) < 2 or s in seen or not _in_rect(ln, f.get('rect')):
                continue
            seen.add(s)
            parts.append(s)
            n += len(s)
            if n >= SCREEN_CHARS:
                return ' / '.join(parts)[:SCREEN_CHARS] + '…'
    return ' / '.join(parts)


def build_segments(day):
    '''把一天切成时段：[{start, end, state, app, project, pages, ai, wechat, ...}]。

    非 active 的状态各自成段；active 区间内按 WIN 窗口取主应用，主应用相同的相邻窗口合并，
    短于 FLICKER 的 active 时段并入前一个 active 时段（更长的短时段保留，见 BRIEF）。
    '''
    tl = state_timeline(day)
    feats = window_features(day)
    prompts = [(t, tool, cwd, _strip_image_tags(x)) for t, tool, cwd, x in ai_prompts(day)]
    prompts = [p for p in prompts if p[3]]
    wx = wechat_sent(day)
    details = [(to_ts(r['ts']), r) for r in load('app_detail', day)]
    views = [(r['opened_at'], r.get('name') or r['conv']) for r in load('wechat_view', day)]
    phone_segs = [x for x in (phone_usage(day) or {}).get('segs', []) if x[2] != LAUNCHER]
    frames = screen_frames(day)
    locs = location_points(day)
    pc_locs = [p for p in locs if p['src'] == 'pc']
    ghr, gacts = garmin_day(day)
    hrev = hr_events(ghr)

    SYSTEM = {'explorer.exe', 'ShellExperienceHost.exe', 'TextInputHost.exe', 'SystemSettings.exe',
              'SearchHost.exe', 'StartMenuExperienceHost.exe', 'LockApp.exe'}

    def main_app(f):
        for k in ('fg', 'keys'):  # 截屏记录的前台最可靠；没有截屏（早于截屏采集器）时退回按键数
            xs = [(a, n) for a, n in f[k].most_common() if a not in SYSTEM]
            if xs:
                return xs[0][0]
        vs = [(k[0], n) for k, n in f['visible'].most_common() if k[0] not in SYSTEM]
        return vs[0][0] if vs else ''

    TOOL_OF = {'ChatGPT.exe': 'codex', 'Codex.exe': 'codex', 'claude.exe': 'claude', 'WindowsTerminal.exe': 'claude',
               'Antigravity.exe': 'antigravity'}

    def proj_at(w, tool):
        '''窗口所属项目：前台应用对应工具的提问中，窗口内第一条的目录；没有则延续此前最近一条（4 小时内）。'''
        ps = [p for p in prompts if p[1] == tool]
        inside = [p for p in ps if w <= p[0] < w + WIN]
        if inside:
            return inside[0][2]
        before = [p for p in ps if w - 3600 <= p[0] < w]
        return before[-1][2] if before else ''

    segs = []
    for a, b, state in tl:
        if state != 'active':
            segs.append({'start': a, 'end': b, 'state': state})
            continue
        w = int(a // WIN) * WIN
        cur = None
        while w < b:
            s, e = max(a, w), min(b, w + WIN)
            app = main_app(feats[w]) if w in feats else ''
            ai_apps = {'ChatGPT.exe', 'claude.exe', 'Codex.exe', 'WindowsTerminal.exe', 'Antigravity.exe'}
            proj = proj_at(w, TOOL_OF[app]) if app in ai_apps else ''
            if cur and cur['app'] == app and cur['proj'] == proj:
                cur['end'] = e
            else:
                cur = {'start': s, 'end': e, 'state': 'active', 'app': app, 'proj': proj}
                segs.append(cur)
            w += WIN
    merged = []
    for s in segs:
        prev = merged[-1] if merged else None
        d = s['end'] - s['start']
        if (s['state'] == 'active' and prev and prev['state'] == 'active'
                and (d < FLICKER or (d < BRIEF and prev['app'] == s['app']))):
            prev['end'] = s['end']  # 太短的一段并入前一段：同应用的是边界抖动，不同的确实是短暂离开
        else:
            merged.append(s)
    for s in merged:
        a, b = s['start'], s['end']
        s['ai'] = [(tool, cwd, x[:200]) for t, tool, cwd, x in prompts if a <= t < b]
        cw = Counter(cwd for _, cwd, _ in s['ai'] if cwd)
        s['project'] = s.get('proj') or (cw.most_common(1)[0][0] if cw else '')
        s['wechat'] = [x[:200] for t, _, x in wx if a <= t < b]
        pages, vis, keys = Counter(), Counter(), Counter()
        clip = 0
        for w in range(int(a // WIN) * WIN, int(b), WIN):
            if w in feats:
                pages.update(feats[w]['pages'])
                vis.update(feats[w]['visible'])
                keys.update(feats[w]['keys'])
                clip += feats[w]['clip']
        s['pages'] = [[dom, title, sec] for (dom, title), sec in pages.most_common(5)]
        s['windows'] = [[app, title[:120], sec] for (app, title), sec in vis.most_common(6)]
        s['keys'] = dict(keys.most_common(5))
        s['clip'] = clip
        s['details'] = _details([r for t, r in details if a <= t < b])
        s['wechat_view'] = list(dict.fromkeys(n for t, n in views if a <= t < b))[:10]
        ph = Counter()
        for x, y, p in phone_segs:
            o = min(y, b) - max(x, a)
            if o > 0:
                ph[phone_name(p)] += o
        s['phone'] = [[n, round(sec)] for n, sec in ph.most_common(5) if sec >= 10]
        fr = [f for f in frames if a <= f['t'] < b and not f.get('excluded')]
        s['screen'] = screen_text(fr)
        s['static'] = [[f['app'], f['title'][:60], f['dur'], f['input']] for f in fr if (f['dur'] or 0) >= 120]
        s['wifi'], s['move'] = _seg_location(locs, a, b, pc_locs)
        s['hr'] = [hr_text(e) for e in hrev if a < e['hi'] and b > e['lo']]
        s['sport'] = [sport_text(x) for x in gacts if a < x['end'] and b > x['start']]
    return merged


def write_segments(day):
    out = ROOT / 'data' / 'activities_rule'
    out.mkdir(parents=True, exist_ok=True)
    segs = build_segments(day)
    with open(out / (day + '.jsonl'), 'w', encoding='utf-8') as f:
        for s in segs:
            s = dict(s, start=datetime.fromtimestamp(s['start']).isoformat(timespec='seconds'),
                     end=datetime.fromtimestamp(s['end']).isoformat(timespec='seconds'))
            f.write(json.dumps(s, ensure_ascii=False) + '\n')
    return segs


def _show_segs():
    for s in write_segments(sys.argv[1]):
        print(datetime.fromtimestamp(s['start']).strftime('%H:%M'), datetime.fromtimestamp(s['end']).strftime('%H:%M'),
              s['state'], s.get('app', ''), s.get('project', '')[-30:], len(s.get('ai', [])), len(s.get('wechat', [])))


def main():
    day = sys.argv[1]
    kinds = ('pc_state', 'keys', 'mouse', 'firefox_dwell', 'browser_dwell', 'clipboard')
    print(day, {k: len(load(k, day)) for k in kinds})


if __name__ == '__main__':
    main()
