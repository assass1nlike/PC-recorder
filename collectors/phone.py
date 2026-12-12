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

位置：如果手机上按 collectors/phone_location.sh 的方式在记录位置，每次同步会顺带拉取那段记录，
按天写入 data/location/（src 为 phone），与电脑自己的定位（src 为 pc）放在一起。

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


def adb(*args, timeout=60) -> str:
    try:
        r = subprocess.run([ADB, *args], capture_output=True, text=True, encoding='utf-8', errors='replace',
                           timeout=timeout, creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:  # 手机不在线时 connect 会卡住，属正常情况
        return ''
    return r.stdout + r.stderr


def connected() -> str:
    '''返回已连接的无线设备地址（ip:port），没有则返回空串。'''
    for line in adb('devices').splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == 'device' and ':' in parts[0]:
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


def _candidates(last_ip: str) -> list:
    ips = [last_ip] if last_ip else []
    if last_ip:
        net = last_ip.rsplit('.', 1)[0] + '.'
        for ip in _arp():
            if ip.startswith(net) and ip not in ips and not ip.endswith(('.1', '.255')):
                ips.append(ip)
    return ips


def reconnect(state: dict, force=False) -> str:
    last = state.get('addr', '')
    last_ip = last.split(':')[0] if last else ''
    if last and 'connected to' in adb('connect', last, timeout=15):
        if connected():
            return connected()
    # 手机不在本网段时（没连热点）整段扫描是白扫，直接放弃；手动同步可以 force 跳过这个判断
    if last_ip and not force and last_ip not in _arp():
        return ''
    for m in re.finditer(r'_adb-tls-connect\._tcp\.?\s+(\d+\.\d+\.\d+\.\d+:\d+)', adb('mdns', 'services', timeout=15)):
        adb('connect', m.group(1), timeout=15)
        if connected():
            return connected()
    for ip in _candidates(last_ip):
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
    info = {'addr': '', 'new': 0, 'first': '', 'last': '', 'loc': 0, 'synced_at': state.get('synced_at', 0)}
    addr = connected() or reconnect(state, force)
    if not addr:
        return info
    if addr != state.get('addr'):
        state['addr'] = addr
        write_state('phone', state)
    info['addr'] = addr
    info['loc'] = n_loc = _pull_location(state)  # 手机端的位置记录，文件不存在时为 0
    if n_loc:  # 位置已经写进 data/location/，偏移立即落盘：后面取 usagestats 失败也不会重复拉同一批
        write_state('phone', state)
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


LOC_PATH = '/sdcard/Download/pc-recorder/location.jsonl'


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


def _pull_location(state: dict) -> int:
    '''拉取手机上 Termux 定时写入的位置记录，按天写入 data/location/，返回新增条数。

    兼容 termux-location 的原始格式（latitude/longitude/accuracy/timestamp）和精简格式（lat/lon/acc/t），
    多行和单行都认。文件不存在（还没配手机端）时什么也不做。
    '''
    out = adb('exec-out', 'cat', LOC_PATH, timeout=60)
    if '"lat' not in out and 'latitude' not in out:
        return 0
    last = int(state.get('loc_ms', 0))
    by_day, newest = {}, last
    for r in _objects(out):
        if not isinstance(r, dict):
            continue
        t = _ms(r.get('t') or r.get('timestamp'))
        lat = r.get('lat', r.get('latitude'))
        lon = r.get('lon', r.get('longitude'))
        if not t or t <= last or lat is None or lon is None:
            continue
        acc = r.get('acc', r.get('accuracy'))
        rec = {'src': 'phone', 'lat': round(float(lat), 5), 'lon': round(float(lon), 5),
               'acc': round(float(acc)) if acc is not None else None,
               'provider': r.get('p') or r.get('provider') or ''}
        dt = datetime.fromtimestamp(t / 1000, timezone.utc).astimezone()
        by_day.setdefault(f'{dt:%Y-%m-%d}', []).append(
            json.dumps(_clean({'ts': dt.isoformat(timespec='milliseconds'), **rec}), ensure_ascii=False) + '\n')
        newest = max(newest, t)
    if not by_day:
        return 0
    with _lock:
        for day, lines in by_day.items():
            with open(day_dir('location') / f'{day}.jsonl', 'a', encoding='utf-8') as f:
                f.writelines(lines)
    state['loc_ms'] = newest
    return sum(len(v) for v in by_day.values())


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
