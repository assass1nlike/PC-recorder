'''音频播放采集：每 10 秒检测哪些应用正在出声，记录正在播放的曲目信息。

通过 Windows Core Audio WASAPI 检测活跃音频会话（peak > 0），
结合进程窗口标题读取网易云/QQMusic 等播放器的当前曲名。
只在有实际音频输出时才记录，播放停止不记录。

依赖：pycaw（pip install pycaw）
'''
import time

import psutil

from common import DATA, append_jsonl, loop_every, stop_event

try:
    from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
    _pycaw_ok = True
except ImportError:
    _pycaw_ok = False

INTERVAL = 10.0
PEAK_THRESHOLD = 0.001  # peak 低于此值视为无声

# 已知播放器：进程名 → 窗口标题解析方式
# 窗口标题通常是 "曲名 - 歌手" 或 "歌手 - 曲名" 或 "曲名"
PLAYERS = {
    'cloudmusic.exe',   # 网易云音乐
    'qqmusic.exe',      # QQ 音乐
    'spotify.exe',
    'foobar2000.exe',
    'musicbee.exe',
    'aimp.exe',
    'mpv.exe',
    'potplayermini64.exe',
    'potplayermini.exe',
    'vlc.exe',
    'wmplayer.exe',
    'groove.exe',
}

_last = {}  # pid -> last emitted title+peak, 用于去重


def _window_title(pid: int) -> str:
    try:
        p = psutil.Process(pid)
        return p.name().lower(), getattr(p, 'status', lambda: '')()
    except Exception:
        return '', ''


def _proc_titles() -> dict:
    '''返回 {pid: (name, main_window_title)}，只含已知播放器进程。'''
    result = {}
    for proc in psutil.process_iter(['pid', 'name']):
        try:
            if proc.info['name'].lower() in PLAYERS:
                result[proc.info['pid']] = proc.info['name'].lower()
        except Exception:
            pass
    if not result:
        return {}
    # 用 pywin32 读窗口标题
    try:
        import win32gui
        import win32process

        def cb(hwnd, out):
            try:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                if pid in result and win32gui.IsWindowVisible(hwnd):
                    title = win32gui.GetWindowText(hwnd)
                    if title:
                        out[pid] = (result[pid], title)
            except Exception:
                pass

        out = {}
        win32gui.EnumWindows(cb, out)
        return out
    except ImportError:
        return {}


def sample() -> None:
    if not _pycaw_ok:
        return
    try:
        sessions = AudioUtilities.GetAllSessions()
    except Exception:
        return

    titles = _proc_titles()
    playing = {}  # pid -> peak

    for s in sessions:
        if not s.Process:
            continue
        try:
            meter = s._ctl.QueryInterface(IAudioMeterInformation)
            peak = meter.GetPeakValue()
        except Exception:
            continue
        if peak > PEAK_THRESHOLD:
            pid = s.Process.pid
            playing[pid] = max(playing.get(pid, 0.0), peak)

    for pid, peak in playing.items():
        name_title = titles.get(pid)
        app = name_title[0] if name_title else ''
        title = name_title[1] if name_title else ''
        # 去重：同 pid 同 title 10 秒内只记一次
        key = (pid, title)
        if _last.get(pid) == key:
            continue
        _last[pid] = key
        append_jsonl('audio', {
            'app': app or '',
            'pid': pid,
            'title': title,
            'peak': round(peak, 4),
        })


def run() -> None:
    if not _pycaw_ok:
        return
    loop_every(INTERVAL, sample, 'audio')


if __name__ == '__main__':
    sample()
    # 输出今天已记录的内容
    import json
    from datetime import datetime
    from pathlib import Path
    day = datetime.now().strftime('%Y-%m-%d')
    p = DATA / 'audio' / (day + '.jsonl')
    if p.exists():
        for line in p.read_text(encoding='utf-8').splitlines()[-10:]:
            r = json.loads(line)
            print(r['ts'][11:16], r.get('app', ''), r.get('title', ''), r.get('peak', ''))
