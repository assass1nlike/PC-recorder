'''Chrome 和 Edge 前台页面停留：记录在看哪个页面、看了多久。

规则同 firefox_dwell：浏览器在前台、未锁屏、2 分钟内有键鼠操作才计时。
网址在页面结束时，用窗口标题到浏览器 History 库里按标题匹配（取最近访问），匹配不到记为 unknown。
写入 category=browser_dwell。
'''
import os
import re
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path

import psutil
import win32gui
import win32process

from common import append_jsonl, loop_every, now_iso
from pc_state import _idle_seconds, _locked

SAMPLE = 3.0
ACTIVE_WITHIN = 120.0
L = Path(os.environ.get('LOCALAPPDATA', ''))
BROWSERS = {
    'chrome.exe': ('chrome', L / 'Google/Chrome/User Data/Default/History'),
    'msedge.exe': ('edge', L / 'Microsoft/Edge/User Data/Default/History'),
}
_cur = None


def _fg():
    try:
        hwnd = win32gui.GetForegroundWindow()
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        n = psutil.Process(pid).name().lower()
        if n in BROWSERS:
            return n, win32gui.GetWindowText(hwnd)
    except Exception:  # noqa: BLE001
        pass
    return None, None


def _clean(t: str) -> str:
    t = re.sub(r' and \d+ more pages?.*$', '', t)
    t = re.sub(r'\s-\s(Google Chrome|Microsoft\W?Edge)$', '', t)
    return t.strip()


def _lookup(exe: str, title: str):
    '''按标题在 History 库里找最近访问的网址；Edge 标题可能多一段 - 配置名，逐段去掉再试。'''
    src = BROWSERS[exe][1]
    if not src.exists() or not title:
        return None
    cands = [title]
    if ' - ' in title:
        cands.append(title.rsplit(' - ', 1)[0])
    tmp = Path(tempfile.mkdtemp())
    try:
        for suf in ('', '-wal', '-shm'):
            s = Path(str(src) + suf)
            if s.exists():
                shutil.copy2(s, tmp / (src.name + suf))
        c = sqlite3.connect(tmp / src.name)
        for t in cands:
            r = c.execute('select url from urls where title=? order by last_visit_time desc limit 1', (t,)).fetchone()
            if r:
                c.close()
                return r[0]
        c.close()
    except Exception:  # noqa: BLE001
        pass
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return None


def _flush() -> None:
    global _cur
    if _cur is None:
        return
    secs = round(_cur['last'] - _cur['start'])
    if secs > 0:
        url = _lookup(_cur['exe'], _cur['title'])
        append_jsonl('browser_dwell', {'browser': BROWSERS[_cur['exe']][0], 'start': _cur['start_iso'],
                                       'seconds': secs, 'url': url or 'unknown', 'title': _cur['title']})
    _cur = None


def sample() -> None:
    global _cur
    now = time.time()
    exe = title = None
    if not _locked() and _idle_seconds() < ACTIVE_WITHIN:
        exe, title = _fg()
    if not exe:
        _flush()
        return
    clean = _clean(title)
    key = (exe, clean)
    if _cur is not None and _cur['key'] == key:
        _cur['last'] = now
        return
    _flush()
    _cur = {'key': key, 'exe': exe, 'title': clean, 'start': now, 'start_iso': now_iso(), 'last': now}


def run() -> None:
    loop_every(SAMPLE, sample, 'chromium_dwell')
    _flush()


if __name__ == '__main__':
    sample()
