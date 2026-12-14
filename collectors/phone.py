'''手机使用采集：通过 adb 无线调试读取 Android UsageStats 的逐条事件，写入 data/phone/YYYY-MM-DD.jsonl。

记录的事件（按事件发生的日期分文件，ts 为事件发生时刻）：
  ACTIVITY_RESUMED / ACTIVITY_PAUSED   某应用界面进入 / 离开前台（pkg、cls）
  SCREEN_INTERACTIVE / SCREEN_NON_INTERACTIVE   亮屏 / 熄屏
  KEYGUARD_SHOWN / KEYGUARD_HIDDEN     锁屏出现 / 解锁
  NOTIFICATION_INTERRUPTION            通知打断（响铃、振动或弹出）
系统在手机上保留约 10 天的逐条事件，所以手机只要 10 天内连上过一次电脑，数据就不会断。

前提：手机已开启无线调试，并与电脑 adb 配对过一次（adb pair）。之后无线调试端口每次重开都会变，
本采集器会先试上次的地址，再试 mDNS，最后对上次 IP 所在网段里出现在 ARP 表的主机扫描 30000-50000 端口。

立即同步一次：python collectors/phone.py（也可以 python collectors/phone.py --force，跳过 ARP 检查强制扫描）。
后台采集器每 15 分钟自动同步一次；两者互斥，不会重复写事件。

位置：每次同步拉取手机上的两路定位记录——GPSLogger 写在共享存储里的 GPX（分钟级，需要手机上装这个应用并开着记录），
以及 collectors/phone_location.sh 用 Termux 写的缓存定位（稀疏）。两者都按天写入 data/location/（src 为 phone），
与电脑自己的定位（src 为 pc）放在一起。

短信与通话：每次同步以 Termux 应用自己的身份执行 termux-sms-list / termux-call-log，读写进
data/sms/ 与 data/calls/。手机上不用常驻任何脚本，也没法常驻：短信和通话记录只有 Termux:API
能读，必须由它发起。前提是 Termux:API 已授予「短信」和「通话记录」权限，且手机装的是
可调试的 Termux（GitHub 的 debug 版 APK），否则 adb run-as 进不去它的身份。

相册、日历、电量与 WiFi：同一轮同步里顺带读。
  data/media/       新增照片，记加入时间、路径和所在目录（相册）
  data/calendar/    日历事件，含标题、起止、全天、地点，按开始时间归日
  data/phone_state/ 每次同步一条快照：电量、充电状态、当前 WiFi 的 SSID 与信号强度
浏览器历史（荣耀浏览器私有目录）、剪贴板（Android 12 起禁止 shell 读取）、通知内容（只有当前
快照且不留历史）用 adb 拿不到，这三类没接。

配置：config.toml [phone] adb = adb.exe 路径；留空则在 PATH 里找，找不到则跳过本采集器。
'''
import json
import msvcrt
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from common import CONFIG, DATA, _clean, _lock, append_jsonl, day_dir, loop_every, read_state, write_state

INTERVAL = 900.0
LOCK_WAIT = 120.0
LOCK = DATA / '_state' / 'phone.lock'
KEEP = {'ACTIVITY_RESUMED', 'ACTIVITY_PAUSED', 'SCREEN_INTERACTIVE', 'SCREEN_NON_INTERACTIVE',
        'KEYGUARD_SHOWN', 'KEYGUARD_HIDDEN', 'NOTIFICATION_INTERRUPTION'}
EV = re.compile(r'^\s+time=(\d+) type=(\w+)(?: package=(\S+))?(?: class=(\S+))?')

ADB = CONFIG.get('phone', {}).get('adb') or shutil.which('adb')
if not ADB or not Path(ADB).exists():
    raise ImportError('未找到 adb（config.toml [phone] adb）')

_dev = ''           # 本次同步使用的设备，见 adb()
CONTROL = {'devices', 'connect', 'disconnect', 'reconnect', 'pair', 'mdns',
           'kill-server', 'start-server', 'version'}


def adb(*args, timeout=60) -> str:
    cmd = [ADB, *args]
    # 同一台手机可能同时以 ip:端口 和 mDNS 服务名两个 transport 出现，不带 -s 的话 adb 会报
    # more than one device；控制类命令（连接、配对、列设备）本来就不针对某台设备，不加。
    if _dev and args[0] not in CONTROL:
        cmd = [ADB, '-s', _dev, *args]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace',
                           timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:  # 手机不在线时 connect 会卡住，属正常情况
        return ''
    return r.stdout + r.stderr


def connected() -> str:
    '''返回已连上的设备（ip:端口，或 mDNS 自动连接时的服务名），没有则返回空串。

    adb 的 mDNS 自动发现会把无线调试的手机连成「adb-<序列号>._adb-tls-connect._tcp」这样的名字，
    不带端口号，所以不能只认 ip:端口。
    '''
    for line in adb('devices').splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == 'device':
            return parts[0]
    return ''


def _open(ip, port) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=0.4):
            return True
    except OSError:
        return False


def _arp() -> list:
    out = subprocess.run(['arp', '-a'], capture_output=True, text=True, errors='replace',
                         creationflags=subprocess.CREATE_NO_WINDOW).stdout
    return re.findall(r'(\d+\.\d+\.\d+\.\d+)\s+[0-9a-f-]{17}\s+', out)


def _local_nets() -> list:
    '''本机当前所在网段（形如 10.195.0.），取默认路由那张网卡。'''
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('223.5.5.5', 80))
        ip = s.getsockname()[0]
    except OSError:
        return []
    finally:
        s.close()
    return [ip.rsplit('.', 1)[0] + '.'] if '.' in ip else []


def _candidates(last_ip: str) -> list:
    '''要扫的主机：上次的地址，加上当前和上次网段里 ARP 表上的主机。

    手机开热点时电脑连的是手机，手机自己就是网关（也出现在 ARP 里），所以按当前网段找，
    而不是按上次的网段找：换了网络（电脑改连手机热点）后，上次的网段整个都不存在了。
    '''
    ips = [last_ip] if last_ip else []
    nets = set(_local_nets())
    if '.' in last_ip:
        nets.add(last_ip.rsplit('.', 1)[0] + '.')
    for ip in _arp():
        if ip not in ips and not ip.endswith('.255') and any(ip.startswith(n) for n in nets):
            ips.append(ip)
    return ips[:40]


def reconnect(state: dict, force=False) -> str:
    last = state.get('addr', '')
    last_ip = last.split(':')[0] if last else ''
    if last and 'connected to' in adb('connect', last, timeout=15):
        if connected():
            return connected()
    # mDNS 先试：电脑和手机换了网络时上次的地址整个失效，这时只有 mDNS 还能找回来
    for m in re.finditer(r'_adb-tls-connect\._tcp\.?\s+(\d+\.\d+\.\d+\.\d+:\d+)', adb('mdns', 'services', timeout=15)):
        adb('connect', m.group(1), timeout=15)
        if connected():
            return connected()
    # 局域网里除了上次的地址一个别的设备都没有时，多半是没连热点，整段扫描白扫；
    # 手动同步可以 force 跳过这个判断
    cands = _candidates(last_ip)
    if not force and not any(ip != last_ip for ip in cands):
        return ''
    for ip in cands:
        with ThreadPoolExecutor(max_workers=400) as ex:
            ports = [p for p, ok in zip(range(30000, 50001), ex.map(lambda p: _open(ip, p), range(30000, 50001))) if ok]
        for p in ports:
            out = adb('connect', f'{ip}:{p}', timeout=10)
            if 'connected to' in out and connected():
                return connected()
            adb('disconnect', f'{ip}:{p}', timeout=10)
    return ''


def parse(dump: str, after_ms: int) -> list:
    out, seen = [], set()
    for line in dump.splitlines():
        m = EV.match(line)
        if not m or m.group(2) not in KEEP:
            continue
        t = int(m.group(1))
        key = (t, m.group(2), m.group(3), m.group(4))
        if t <= after_ms or key in seen:
            continue
        seen.add(key)
        r = {'t': t, 'ev': m.group(2)}
        if m.group(3) and m.group(3) != 'android':
            r['pkg'] = m.group(3)
        if m.group(4):
            r['cls'] = m.group(4)
        out.append(r)
    out.sort(key=lambda r: r['t'])
    return out


def write(events: list) -> None:
    by_day = {}
    for r in events:
        dt = datetime.fromtimestamp(r.pop('t') / 1000, timezone.utc).astimezone()
        rec = _clean({'ts': dt.isoformat(timespec='milliseconds'), **r})
        by_day.setdefault(f'{dt:%Y-%m-%d}', []).append(json.dumps(rec, ensure_ascii=False) + '\n')
    with _lock:
        for day, lines in by_day.items():
            with open(day_dir('phone') / f'{day}.jsonl', 'a', encoding='utf-8') as f:
                f.writelines(lines)


@contextmanager
def _exclusive(wait=LOCK_WAIT):
    '''同一时刻只允许一个进程与手机通信：后台采集器和手动同步撞车会各写一遍同样的事件。'''
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(LOCK, os.O_CREAT | os.O_RDWR)
    end = time.time() + wait
    while True:
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            break
        except OSError:
            if time.time() > end:
                os.close(fd)
                raise TimeoutError('后台采集器正在同步手机数据，稍等一会儿再试') from None
            time.sleep(0.5)
    try:
        yield
    finally:
        try:
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        finally:
            os.close(fd)


def sample(force=False) -> dict:
    '''与手机同步一次。返回 addr（空表示没连上）、new（新增事件数）、first/last（事件时间）。'''
    with _exclusive():
        return _sync(force)


def _sync(force=False) -> dict:
    state = read_state('phone')
    info = {'addr': '', 'new': 0, 'first': '', 'last': '', 'loc': 0, 'sms': 0, 'calls': 0,
            'media': 0, 'calendar': 0, 'state': 0, 'contacts': 0, 'synced_at': state.get('synced_at', 0)}
    addr = connected() or reconnect(state, force)
    if not addr:
        return info
    global _dev
    _dev = addr
    if addr != state.get('addr'):
        state['addr'] = addr
        write_state('phone', state)
    info['addr'] = addr
    info['loc'] = n_loc = _pull_location(state)  # 手机端的位置记录，文件不存在时为 0
    if n_loc:  # 位置已经写进 data/location/，偏移立即落盘：后面取 usagestats 失败也不会重复拉同一批
        write_state('phone', state)
    info['sms'] = _pull_sms(state)
    info['calls'] = _pull_calls(state)
    info['media'] = _pull_media(state)
    info['calendar'] = _pull_calendar(state)
    info['contacts'] = _pull_contacts(state)
    info['state'] = _pull_state(state)
    write_state('phone', state)  # 各项偏移先落盘，后面取 usagestats 失败也不会重复拉
    t_sync = time.time()
    adb('shell', 'dumpsys', 'usagestats', 'flush')
    dump = adb('shell', 'dumpsys', '-t', '200', 'usagestats', 'file', '0', 'daily', timeout=300)
    if 'file=' not in dump:  # 没拿到数据（连接中途断开等）
        return info
    last = int(state.get('last_ms', 0))
    events = parse(dump, last)
    if events:
        info['new'] = len(events)
        info['first'], info['last'] = _fmt(events[0]['t']), _fmt(events[-1]['t'])
        state['last_ms'] = events[-1]['t']
        if not last:  # 首次运行：仍然全部写入（约 10 天的历史）
            append_jsonl('system', {'event': 'phone_backfill', 'n': len(events)})
        write(events)  # 会消费掉每条事件的 t
    # 手机数据已完整覆盖到这个时刻；每日标注据此判断某天是否可以开始（见 daily.py）
    state['synced_at'] = t_sync
    write_state('phone', state)
    info['synced_at'] = t_sync
    return info


def _fmt(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000).strftime('%m-%d %H:%M')


LOC_HOME = '/data/data/com.termux/files/home/location.jsonl'   # Termux 定位脚本写的
LOC_PATH = '/sdcard/Download/pc-recorder/location.jsonl'        # 旧版脚本写共享存储
GPS_DIR = '/sdcard/Android/data/com.mendhak.gpslogger/files'    # GPSLogger 写的 GPX
GPS_KEEP = 10          # 只读最近这么多天的 GPX，和手机事件的保留期一致
PT = re.compile(r'<trkpt lat="([-\d.]+)" lon="([-\d.]+)">(.*?)</trkpt>', re.S)
PT_TIME = re.compile(r'<time>([^<]+)</time>')
PT_SRC = re.compile(r'<src>([^<]+)</src>')


def _ms(v):
    '''时间戳统一成毫秒：数字原样，ISO 字符串解析。'''
    if isinstance(v, (int, float)):
        return int(v if v > 1e11 else v * 1000)  # 秒和毫秒都认
    if isinstance(v, str) and v:
        try:
            return int(datetime.fromisoformat(v.replace('Z', '+00:00')).timestamp() * 1000)
        except ValueError:
            return 0
    return 0


def _objects(text: str):
    '''从文本里逐个取出完整的 JSON 对象，跳过夹在中间的坏行。

    termux-location 默认输出多行缩进的 JSON，所以不能按行解析；这个函数对它和单行 JSON 都适用。
    '''
    dec = json.JSONDecoder()
    i, n = 0, len(text)
    while i < n:
        i = text.find('{', i)
        if i < 0:
            return
        try:
            obj, i = dec.raw_decode(text, i)
        except ValueError:
            i += 1
            continue
        yield obj


def _array(text: str):
    '''把 Termux:API 的输出解析成列表，返回 (是否解析成功, 列表)。

    API 正常时输出一个 JSON 数组，没有记录就是 []；权限没给或 run-as 失败时输出里混着报错，
    找不到数组。用这个把「查到了但没有数据」和「没查成」分开，前者不该记成错误。
    '''
    i = text.find('[')
    while i >= 0:
        try:
            v, _ = json.JSONDecoder().raw_decode(text, i)
            if isinstance(v, list):
                return True, v
        except ValueError:
            pass
        i = text.find('[', i + 1)
    return False, []


def _termux_fix() -> list:
    '''Termux 脚本写入的定位历史，返回 [{t, lat, lon, acc, p}]。

    兼容 termux-location 的原始格式（latitude/longitude/accuracy/timestamp）和精简格式
    （lat/lon/acc/t），多行和单行都认；文件不存在（没装那套脚本）时返回空。
    '''
    out = adb('exec-out', 'run-as', 'com.termux', 'cat', LOC_HOME, timeout=60)
    if '"lat' not in out and 'latitude' not in out:  # 旧版脚本写的是共享存储
        out = adb('exec-out', 'cat', LOC_PATH, timeout=60)
    if '"lat' not in out and 'latitude' not in out:
        return []
    recs = []
    for r in _objects(out):
        if not isinstance(r, dict):
            continue
        lat = r.get('lat', r.get('latitude'))
        lon = r.get('lon', r.get('longitude'))
        if lat is None or lon is None:
            continue
        recs.append({'t': _ms(r.get('t') or r.get('timestamp')), 'lat': lat, 'lon': lon,
                     'acc': r.get('acc', r.get('accuracy')),
                     'p': r.get('p') or r.get('provider') or ''})
    return recs


def _gpslogger_fix() -> list:
    '''GPSLogger 写在共享存储里的 GPX 轨迹，每天一个文件，返回 [{t, lat, lon, acc, p}]。

    用正则取 trkpt 而不是解析 XML：文件是边记录边追加的，可能抓到没写完的半截。
    '''
    listing = adb('shell', 'ls', GPS_DIR, timeout=30)
    days = sorted(set(re.findall(r'(\d{8})\.gpx', listing)))[-GPS_KEEP:]
    recs = []
    for day in days:
        xml = adb('exec-out', 'cat', f'{GPS_DIR}/{day}.gpx', timeout=60)
        for lat, lon, body in PT.findall(xml):
            m = PT_TIME.search(body)
            if not m:
                continue
            s = PT_SRC.search(body)
            recs.append({'t': _ms(m.group(1)), 'lat': lat, 'lon': lon, 'acc': None,
                         'p': s.group(1) if s else ''})
    return recs


def _pull_location(state: dict) -> int:
    '''取手机上的定位，按天写入 data/location/（src 为 phone），返回新增条数。

    GPSLogger 的 GPX 是分钟级的，Termux 脚本那份是稀疏的缓存定位，两路各记一个游标：
    时间交错时共用一个游标会把对方更早的点挡掉。
    '''
    by_day, newest = {}, {}
    for key, recs in (('gps_ms', _gpslogger_fix()), ('loc_ms', _termux_fix())):
        cur = int(state.get(key, 0))
        newest[key] = cur
        for r in recs:
            t = r['t']
            if not t or t <= cur:
                continue
            rec = {'src': 'phone', 'lat': round(float(r['lat']), 5), 'lon': round(float(r['lon']), 5),
                   'acc': round(float(r['acc'])) if r.get('acc') is not None else None,
                   'provider': r['p']}
            dt = datetime.fromtimestamp(t / 1000, timezone.utc).astimezone()
            by_day.setdefault(f'{dt:%Y-%m-%d}', []).append(
                _clean({'ts': dt.isoformat(timespec='milliseconds'), **rec}))
            newest[key] = max(newest[key], t)
    if not by_day:
        return 0
    # 两路来源读的是同一个系统定位缓存，同一个定位会被两边各拿到一次，按 (时刻, 经纬度) 去重。
    # 已落盘的也要比一遍，否则上一次同步拿到过的点会在下一次从另一路再进来。
    n = 0
    with _lock:
        for day, recs in by_day.items():
            path = day_dir('location') / f'{day}.jsonl'
            seen = set()
            if path.exists():
                for ln in path.read_text(encoding='utf-8').splitlines():
                    try:
                        o = json.loads(ln)
                    except ValueError:
                        continue
                    if o.get('src') == 'phone':
                        seen.add((str(o.get('ts'))[:19], o.get('lat'), o.get('lon')))
            with path.open('a', encoding='utf-8') as f:
                for r in recs:
                    # 同一位置按秒比：两路来源各自算出的时刻会差几十毫秒
                    k = (str(r['ts'])[:19], r['lat'], r['lon'])
                    if k in seen:
                        continue
                    seen.add(k)
                    f.write(json.dumps(r, ensure_ascii=False) + '\n')
                    n += 1
    state.update(newest)
    return n


SMS_BIN = '/data/data/com.termux/files/usr/bin/termux-sms-list'
CALL_BIN = '/data/data/com.termux/files/usr/bin/termux-call-log'
SMS_DIR = {'inbox': 'in', 'sent': 'out'}
CALL_DIR = {'incoming': 'in', 'outgoing': 'out', 'missed': 'missed', 'rejected': 'rejected',
            'blocked': 'blocked', 'voicemail': 'voicemail'}


def _termux(cmd: str, *args, timeout=180) -> str:
    '''以 Termux 应用自己的身份执行它的命令。

    termux-sms-list 要靠 Termux:API 读系统数据库，只有 com.termux 这个应用能发起（它和 Termux:API
    共用 uid，靠广播加同一个私有目录里的 socket 通信）。GitHub 的 debug 版 APK 允许调试，所以
    adb run-as 可以换成它的身份直接执行，手机上不用常驻轮询脚本。

    失败时 adb 会把 run-as 的报错和 API 返回的 error 混在输出里，调用方按「没解析出记录」判断。
    '''
    return adb('exec-out', 'run-as', 'com.termux', cmd, *args, timeout=timeout)


def _note(kind: str, state: dict, msg: str) -> None:
    '''记下 Termux 端的失败；同一个错误只记一次，免得每 15 分钟往 errors 里刷一遍。'''
    msg = ' '.join(str(msg).split())[:300]
    if state.get(kind + '_err') != msg:
        state[kind + '_err'] = msg
        append_jsonl('errors', {'collector': 'phone', 'kind': kind, 'error': msg})


def _write_day(kind: str, items: list) -> int:
    '''items 是 (毫秒时间戳, 记录) 的列表，按本地日期分文件追加，返回写入条数。'''
    by_day = {}
    for t, rec in items:
        dt = datetime.fromtimestamp(t / 1000, timezone.utc).astimezone()
        by_day.setdefault(f'{dt:%Y-%m-%d}', []).append(
            json.dumps(_clean({'ts': dt.isoformat(timespec='milliseconds'), **rec}), ensure_ascii=False) + '\n')
    if not by_day:
        return 0
    with _lock:
        for day, lines in by_day.items():
            with open(day_dir(kind) / f'{day}.jsonl', 'a', encoding='utf-8') as f:
                f.writelines(lines)
    return sum(len(v) for v in by_day.values())


def _pull_sms(state: dict) -> int:
    '''拉取短信，按天写入 data/sms/。短信自带递增的 _id，只取比上次大的，自然就不会重复。'''
    out = _termux(SMS_BIN, '-d', '-l', '300')
    ok, rows = _array(out)
    if not ok:
        _note('sms', state, out)
        return 0
    rows = [r for r in rows if isinstance(r, dict) and r.get('_id') is not None]
    last = int(state.get('sms_id', 0))
    items, newest = [], last
    for r in sorted(rows, key=lambda r: int(r['_id'])):
        i = int(r['_id'])
        if i <= last:
            continue
        newest = i
        t = _ms(r.get('date'))
        if not t:
            continue
        items.append((t, {'dir': SMS_DIR.get(r.get('type') or '', r.get('type') or ''),
                          'number': str(r.get('number') or '')[:40],
                          'body': r.get('body') or '',
                          'read': bool(r.get('read')),
                          'id': i}))
    n = _write_day('sms', items)
    state['sms_id'] = newest
    state.pop('sms_err', None)
    return n


def _secs(v) -> int:
    '''通话时长统一成秒。termux-call-log 给的是 mm:ss 或 hh:mm:ss 的字符串，也兼容纯数字。'''
    if isinstance(v, (int, float)):
        return int(v)
    parts = [p for p in str(v or '').split(':') if p.strip()]
    if not parts:
        return 0
    try:
        n = 0
        for p in parts:
            n = n * 60 + int(p)
        return n
    except ValueError:
        return 0


def _pull_calls(state: dict) -> int:
    '''拉取通话记录，按天写入 data/calls/。

    termux-call-log 不给记录 id，只能用「时间+方向+号码+时长」当指纹去重，保留最近 500 条。
    '''
    out = _termux(CALL_BIN, '-l', '300')
    ok, rows = _array(out)
    if not ok:
        _note('calls', state, out)
        return 0
    rows = [r for r in rows if isinstance(r, dict) and r.get('date') is not None]
    seen = list(state.get('calls_seen') or [])
    marks = set(seen)
    items = []
    for r in rows:
        t = _ms(r.get('date'))
        if not t:
            continue
        typ = str(r.get('type') or '').lower()
        rec = {'dir': CALL_DIR.get(typ, typ),
               'name': str(r.get('name') or '')[:40],
               'number': str(r.get('phone_number') or '')[:40],
               'sec': _secs(r.get('duration')),
               'sim': str(r.get('sim_id') or '')}
        h = f"{t}|{rec['dir']}|{rec['number']}|{rec['sec']}"
        if h in marks:
            continue
        marks.add(h)
        seen.append(h)
        items.append((t, rec))
    n = _write_day('calls', items)
    state['calls_seen'] = seen[-500:]
    state.pop('calls_err', None)
    return n


MEDIA_URI = 'content://media/external/images/media'
CAL_URI = 'content://com.android.calendar/events'


def _pull_media(state: dict) -> int:
    '''相册里新增的照片：记加入时间、路径和所在目录。

    MediaStore 的 latitude/longitude 字段系统没填（全是 NULL），读 EXIF 要把原图拉下来，代价太大，
    所以位置仍然只靠定位那条链路；这里记的是「什么时候拍了/存了什么图」这个行为。
    '''
    last = int(state.get('media_id', 0))
    # 用 exec-out 而不是 shell：shell 会把参数里 `--where` 的 > 当成重定向，让查询直接报错
    out = adb('exec-out', 'content', 'query', '--uri', MEDIA_URI, '--projection', '_id:date_added:_data',
              '--where', f'_id > {last}', timeout=180)
    items, newest = [], last
    for line in out.splitlines():
        m = re.match(r'Row: \d+ _id=(\d+), date_added=(\d+), _data=(.*)$', line)
        if not m:
            continue
        i, sec, path = int(m.group(1)), int(m.group(2)), m.group(3)
        if i <= last:
            continue
        newest = max(newest, i)
        parts = path.rsplit('/', 2)
        items.append((_ms(sec), {'id': i, 'path': path[:300], 'album': parts[-2] if len(parts) > 1 else ''}))
    n = _write_day('media', items)
    state['media_id'] = newest
    return n


def _pull_calendar(state: dict) -> int:
    '''日历事件：标题、起止时间、是否全天、地点。按开始时间归到那天。'''
    out = adb('shell', 'content', 'query', '--uri', CAL_URI,
              '--projection', '_id:title:dtstart:dtend:allDay:eventLocation', timeout=120)
    seen, marks, items = list(state.get('cal_seen') or []), set(state.get('cal_seen') or []), []
    for line in out.splitlines():
        if not line.startswith('Row:'):
            continue
        try:
            f = dict(kv.split('=', 1) for kv in re.split(r', (?=\w+=)', line.split(' ', 2)[2]) if '=' in kv)
            i, s = int(f['_id']), int(f['dtstart'])
        except (IndexError, KeyError, ValueError):
            continue
        h = f'{i}|{s}'
        if h in marks:
            continue
        marks.add(h)
        seen.append(h)
        items.append((s, {'id': i, 'title': f.get('title', '')[:120], 'end': int(f.get('dtend') or 0),
                          'all_day': f.get('allDay') == '1', 'place': f.get('eventLocation', '')[:80]}))
    n = _write_day('calendar', items)
    state['cal_seen'] = seen[-3000:]
    return n


CONTACT_BIN = '/data/data/com.termux/files/usr/bin/termux-contact-list'


def _pull_contacts(state: dict) -> int:
    '''通讯录的变化：新增和删掉的联系人都记一条，没变就不写。

    全量拉取很小（几十到几百条），和上次的名单比 -> 出增删。存的是姓名和号码，
    用来把通话记录里那些 UNKNOWN_CALLER 对回真实的人。
    '''
    out = _termux(CONTACT_BIN, timeout=120)
    ok, rows = _array(out)
    if not ok:
        _note('contacts', state, out)
        return 0
    now = {f"{r.get('name') or ''}|{r.get('number') or ''}" for r in rows if isinstance(r, dict)}
    old = set(state.get('contacts') or [])
    items = []
    t = int(time.time()) * 1000
    for h in sorted(now - old):
        name, _, num = h.partition('|')
        items.append((t, {'name': name, 'number': num}))
    for h in sorted(old - now):
        name, _, num = h.partition('|')
        items.append((t, {'name': name, 'number': num, 'deleted': True}))
    n = _write_day('contacts', items)
    state['contacts'] = sorted(now)
    state.pop('contacts_err', None)
    return n


def _pull_state(state: dict) -> int:
    '''每次同步记一条快照：电量、是否在充电、连的 WiFi 和信号强度。

    完整的 WiFi 连接历史在 dumpsys wifi 里，但那份输出有 2.5 MB，每 15 分钟拉一次太重，
    这里只取 cmd wifi status 的当前状态。
    '''
    b = adb('shell', 'dumpsys', 'battery', timeout=30)
    w = adb('shell', 'cmd', 'wifi', 'status', timeout=30)
    lev = re.search(r'level: (\d+)', b)
    st = re.search(r'status: (\d+)', b)
    ssid = re.search(r'Wifi is connected to "([^"]*)"', w)
    rssi = re.search(r'RSSI: (-?\d+)', w)
    rec = {'battery': int(lev.group(1)) if lev else None,
           'status': int(st.group(1)) if st else None,
           'ssid': ssid.group(1)[:40] if ssid else '',
           'rssi': int(rssi.group(1)) if rssi else None}
    if rec['battery'] is None and not rec['ssid']:
        return 0
    return _write_day('phone_state', [(int(time.time()) * 1000, rec)])


def run() -> None:
    loop_every(INTERVAL, sample, 'phone')


if __name__ == '__main__':
    force = '--force' in sys.argv
    t0 = time.time()
    try:
        r = sample(force)
    except TimeoutError as e:
        print(e)
        sys.exit(2)
    if not r['addr']:
        print('没找到手机。确认手机已连上了电脑开的热点，并且「无线调试」是开着的。')
        sys.exit(1)
    print(f"已连接 {r['addr']}（{time.time() - t0:.0f} 秒）")
    if r['new']:
        print(f"新增 {r['new']} 条事件：{r['first']} ~ {r['last']}")
    else:
        print('没有新事件，已经是最新的了。')
    if r['loc']:
        print(f"新增 {r['loc']} 条位置记录。")
    if r['sms']:
        print(f"新增 {r['sms']} 条短信。")
    if r['calls']:
        print(f"新增 {r['calls']} 条通话记录。")
    if r['media']:
        print(f"新增 {r['media']} 张照片记录。")
    if r['calendar']:
        print(f"新增 {r['calendar']} 个日历事件。")
    if r['contacts']:
        print(f"通讯录变化 {r['contacts']} 条。")
    if r['state']:
        print("记录了一次电量与 WiFi 状态。")
