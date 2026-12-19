'''第二层：把第一层切出的时段压缩成摘要，交给 LLM 标注项目、类别和一句话描述。

用法：.venv/Scripts/python -I activity/summarize.py 2026-12-02
模型接口读自根目录 config.toml 的 [llm]（不进 git，不上传）。
离开 / 锁屏 / 待机 时段直接标注，不调用模型。输出 data/activities/<日期>.jsonl。
'''
import json
import re
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import segment  # noqa: E402

ROOT = segment.ROOT
CHUNK = 30  # 每次请求的时段数
FIXED = {'away': '离开', 'locked': '锁屏', 'suspended': '待机'}
CATEGORIES = ['科研', '编程', '学习', '阅读', '写作', '浏览', '社交', '娱乐', '其他']

PROMPT = '''下面是我一天中电脑使用的若干时段，按时间顺序排列。请推断每个时段我在做什么。

背景：
- “AI 提问”带有项目目录（cwd），这是判断项目最可靠的依据。ChatGPT.exe 是 Codex 桌面端，claude.exe 是 Claude 桌面端（含 Claude Code），Antigravity.exe 是 Antigravity 编辑器。
- “位置”里的 WiFi 是电脑当时连接的网络名，时段内换过用 → 连接；手机移动约 N m/km 是手机相对时段起点的最大位移，不到 100 m 不列出（静止时的定位噪声）。同一 WiFi 名通常对应同一个地方，位移大说明在移动。
- “手表心率”“手表运动”来自 Garmin 手表，只列出心率连续超过 150 且持续至少 5 分钟的时段（会附着在其时间范围前后各 10 分钟的时段上）以及当天的运动记录；其它时间没有手表数据。
- “可见窗口”是屏幕上可见的应用及窗口标题和秒数，多个窗口可能同时可见，秒数会重叠，仅作参考。
- “手机前台应用”是同一时段手机上在前台的应用及秒数。如果它占了时段的大部分、而电脑上按键很少，说明我其实在看手机，按手机上的内容判断类别和描述。
- “屏幕文字”是截屏 OCR 识别出的前台窗口里新出现的文字，有错字，用来判断具体在看或写什么内容。
- “屏幕停留”是某一屏内容保持不变的秒数及其中有键鼠操作的秒数：长时间不变且几乎无键鼠，通常是在阅读；不变但一直有键鼠，是在原处小幅编辑。
- 状态为 nodata 的时段采集器没在运行，只有 AI 提问和微信可用，信息不足时置信度要低。
- 结合前后时段判断，同一件事跨多个时段时描述要一致。
{garmin}
对每个时段输出一个 JSON 对象：
- id：时段编号
- project：所属项目或课程的名称，用于按项目统计用时，所以要稳定、粒度粗：写课程名或项目名本身（如某门课的课程名、某个代码仓库名），不要带章节、习题号或子任务（这些写进 summary）。同一项目在不同时段必须用完全相同的名称。娱乐、闲聊等不属于任何项目时为空串。{known}
- category：从 {cats} 中选一个
- summary：一句话中文描述具体在做什么，不超过 30 字，不要复述应用名
- confidence：0 到 1

只输出一个 JSON 数组，不要其它内容。

时段：
{segs}'''


def cfg():
    import tomllib
    p = ROOT / 'config.toml'
    c = tomllib.loads(p.read_text(encoding='utf-8')).get('llm', {}) if p.exists() else {}
    return {'base_url': c.get('base_url') or 'https://api.anthropic.com', 'api_key': c.get('api_key', ''),
            'model': c.get('model') or 'claude-haiku-5-5'}


def enabled():
    return bool(cfg()['api_key'])


def call(prompt):
    c = cfg()
    body = json.dumps({'model': c['model'], 'max_tokens': 8000,
                       'messages': [{'role': 'user', 'content': prompt}]}).encode()
    req = urllib.request.Request(c['base_url'].rstrip('/') + '/v1/messages', data=body, headers={
        'Authorization': 'Bearer ' + c['api_key'], 'x-api-key': c['api_key'], 'anthropic-version': '2023-06-01',
        'content-type': 'application/json'})
    with urllib.request.urlopen(req, timeout=300) as r:
        o = json.loads(r.read().decode('utf-8'))
    text = ''.join(x.get('text', '') for x in o['content'] if x.get('type') == 'text')
    return text, o.get('usage', {})


def hm(t):
    return datetime.fromtimestamp(t).strftime('%H:%M')


def _place(s):
    '''时段的位置一行：电脑 WiFi 名，加上较大的手机位移。'''
    parts = []
    if s.get('wifi'):
        parts.append('WiFi ' + s['wifi'])
    m = s.get('move') or 0
    if m >= 100:
        parts.append('手机移动约 ' + (f'{m / 1000:.1f} km' if m >= 1000 else f'{m} m'))
    return '；'.join(parts)


def describe(i, s):
    '''把一个时段压缩成几行文本。'''
    lines = [f'[{i}] {hm(s["start"])}-{hm(s["end"])} 状态={s["state"]} 主应用={s.get("app") or "-"}']
    loc = _place(s)
    if loc:
        lines.append('  位置: ' + loc)
    if s.get('windows'):
        lines.append('  可见窗口: ' + '; '.join(f'{a} 「{t}」{sec}s' for a, t, sec in s['windows']))
    if s.get('keys'):
        lines.append('  按键数: ' + ', '.join(f'{a}={n}' for a, n in s['keys'].items()))
    if s.get('pages'):
        lines.append('  浏览页面: ' + '; '.join(f'{d}「{t}」{sec}s' for d, t, sec in s['pages']))
    for x in s.get('details', []):
        lines.append('  应用内: ' + x)
    if s.get('wechat_view'):
        lines.append('  微信点开的会话: ' + '、'.join(s['wechat_view']))
    for tool, cwd, x in s.get('ai', [])[:8]:
        lines.append(f'  AI 提问({tool}, cwd={cwd}): ' + x.replace('\n', ' ')[:160])
    for x in s.get('wechat', [])[:8]:
        lines.append('  微信发送: ' + x.replace('\n', ' ')[:80])
    if s.get('clip'):
        lines.append(f'  剪贴板变化 {s["clip"]} 次')
    if s.get('screen'):
        lines.append('  屏幕文字: ' + s['screen'])
    for app, title, dur, inp in s.get('static', [])[:5]:
        lines.append(f'  屏幕停留: {app}「{title}」{dur}s，其中有键鼠 {inp}s')
    if s.get('phone'):
        lines.append('  手机前台应用: ' + ', '.join(f'{n} {sec}s' for n, sec in s['phone']))
    for x in s.get('hr', [])[:4]:
        lines.append('  手表心率: ' + x)
    for x in s.get('sport', [])[:4]:
        lines.append('  手表运动: ' + x)
    return '\n'.join(lines)


def garmin_note(day):
    '''给模型的当天手表记录：只列持续高心率和运动记录，没有则为空串。'''
    hr, acts = segment.garmin_day(day)
    lines = ['- ' + segment.hr_text(e) for e in segment.hr_events(hr)]
    lines += ['- ' + segment.sport_text(a) for a in acts]
    return '\n'.join(lines)


def parse(text):
    m = re.search(r'\[.*\]', text, re.S)
    return json.loads(m.group(0)) if m else []


def summarize(day):
    segs = segment.build_segments(day)
    todo = [i for i, s in enumerate(segs) if s['state'] not in FIXED]
    labels, usage = {}, {'input_tokens': 0, 'output_tokens': 0}
    note = garmin_note(day)
    garmin = f'\n当天手表记录（Garmin）：\n{note}\n' if note else ''
    for k in range(0, len(todo), CHUNK):
        ids = todo[k:k + CHUNK]
        names = sorted({r.get('project') for r in labels.values() if r.get('project')})
        known = ('\n  前面时段已用过的项目名：' + '、'.join(names) + '。属于这些项目时沿用原名。') if names else ''
        prompt = PROMPT.format(cats='、'.join(CATEGORIES), known=known, garmin=garmin,
                               segs='\n'.join(describe(i, segs[i]) for i in ids))
        text, u = call(prompt)
        for key in usage:
            usage[key] += u.get(key, 0)
        for r in parse(text):
            labels[int(r['id'])] = r
    out_dir = ROOT / 'data' / 'activities'
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for i, s in enumerate(segs):
        if s['state'] in FIXED:
            ph = s.get('phone') or []
            busy = sum(sec for _, sec in ph) > 0.3 * (s['end'] - s['start'])
            summ = FIXED[s['state']] + ('，在用手机：' + '、'.join(n for n, _ in ph[:3]) if busy else '')
            extra = s.get('sport', []) + s.get('hr', [])
            if extra:
                summ += '，' + '；'.join(extra)
            lab = {'project': '', 'category': FIXED[s['state']], 'summary': summ, 'confidence': 1.0}
        else:
            lab = {k: labels.get(i, {}).get(k) for k in ('project', 'category', 'summary', 'confidence')}
        rows.append({'start': datetime.fromtimestamp(s['start']).isoformat(timespec='seconds'),
                     'end': datetime.fromtimestamp(s['end']).isoformat(timespec='seconds'),
                     'state': s['state'], **lab, 'model': cfg()['model'] if s['state'] not in FIXED else None,
                     'evidence': {k: s.get(k) for k in ('app', 'project', 'wifi', 'move', 'hr', 'sport', 'windows', 'keys', 'pages', 'details', 'wechat_view', 'ai', 'wechat', 'clip', 'phone', 'screen', 'static')}})
    with open(out_dir / (day + '.jsonl'), 'w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    return rows, usage


def main():
    day = sys.argv[1]
    rows, usage = summarize(day)
    for r in rows:
        print(r['start'][11:16], r['end'][11:16], r['state'], r['category'], r['project'] or '-',
              r['summary'], r['confidence'])
    print('usage:', usage)


if __name__ == '__main__':
    main()
