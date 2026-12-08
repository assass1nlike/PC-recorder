'''手机使用采集：通过 adb 无线调试读取 Android UsageStats 的逐条事件，写入 data/phone/YYYY-MM-DD.jsonl。

记录的事件（按事件发生的日期分文件，ts 为事件发生时刻）：
  ACTIVITY_RESUMED / ACTIVITY_PAUSED   某应用界面进入 / 离开前台（pkg、cls）
  SCREEN_INTERACTIVE / SCREEN_NON_INTERACTIVE   亮屏 / 熄屏
  KEYGUARD_SHOWN / KEYGUARD_HIDDEN     锁屏出现 / 解锁
  NOTIFICATION_INTERRUPTION            通知打断（响铃、振动或弹出）
系统在手机上保留约 10 天的逐条事件，所以手机只要 10 天内连上过一次电脑，数据就不会断。

前提：手机已开启无线调试，并与电脑 adb 配对过一次（adb pair）。之后无线调试端口每次重开都会变，
本采集器会先试上次的地址，再试 mDNS，最后对上次 IP 所在网段里出现在 ARP 表的主机扫描 30000-50000 端口。
配置：config.toml [phone] adb = adb.exe 路径；留空则在 PATH 里找，找不到则跳过本采集器。
'''
import json
import time
import re
import shutil
import socket
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from common import CONFIG, _clean, _lock, append_jsonl, day_dir, loop_every, read_state, write_state

INTERVAL = 900.0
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


def _candidates(last_ip: str) -> list:
    ips = [last_ip] if last_ip else []
    if last_ip:
        net = last_ip.rsplit('.', 1)[0] + '.'
        arp = subprocess.run(['arp', '-a'], capture_output=True, text=True, errors='replace',
                             creationflags=subprocess.CREATE_NO_WINDOW).stdout
        for ip in re.findall(r'(\d+\.\d+\.\d+\.\d+)\s+[0-9a-f-]{17}\s+', arp):
            if ip.startswith(net) and ip not in ips and not ip.endswith(('.1', '.255')):
                ips.append(ip)
    return ips


def reconnect(state: dict) -> str:
    last = state.get('addr', '')
    if last and 'connected to' in adb('connect', last, timeout=15):
        if connected():
            return connected()
    for m in re.finditer(r'_adb-tls-connect\._tcp\.?\s+(\d+\.\d+\.\d+\.\d+:\d+)', adb('mdns', 'services', timeout=15)):
        adb('connect', m.group(1), timeout=15)
        if connected():
            return connected()
    for ip in _candidates(last.split(':')[0] if last else ''):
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


def sample() -> None:
    state = read_state('phone')
    addr = connected() or reconnect(state)
    if not addr:
        return
    if addr != state.get('addr'):
        state['addr'] = addr
        write_state('phone', state)
    t_sync = time.time()
    adb('shell', 'dumpsys', 'usagestats', 'flush')
    dump = adb('shell', 'dumpsys', '-t', '200', 'usagestats', 'file', '0', 'daily', timeout=300)
    if 'file=' not in dump:  # 没拿到数据（连接中途断开等）
        return
    last = int(state.get('last_ms', 0))
    events = parse(dump, last)
    if events:
        if not last:  # 首次运行：仍然全部写入（约 10 天的历史）
            append_jsonl('system', {'event': 'phone_backfill', 'n': len(events)})
        write(events)
        state['last_ms'] = events[-1]['t']
    # 手机数据已完整覆盖到这个时刻；每日标注据此判断某天是否可以开始（见 daily.py）
    state['synced_at'] = t_sync
    write_state('phone', state)


def run() -> None:
    loop_every(INTERVAL, sample, 'phone')


if __name__ == '__main__':
    sample()
    print(read_state('phone'))
