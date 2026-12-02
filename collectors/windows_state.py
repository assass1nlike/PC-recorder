"""运行的应用：每隔几秒枚举所有进程，判定其处于以下四种状态之一。

tray      进程在运行，但没有任何可见的顶层窗口（最小化到托盘或后台）
offscreen 有窗口，但最小化到任务栏 / 在其它虚拟桌面 / 在所有显示器之外
onscreen  有窗口且在屏幕上，但被上层窗口完全遮挡
visible   有窗口且在屏幕上，且至少有一部分没被上层窗口遮挡

说明：Win32 没有直接给出“是否被遮挡”的接口，遮挡用 Z 序上方不透明窗口的
矩形并集近似（用网格采样）；半透明 / 鼠标穿透的悬浮窗会被当成遮挡，属已知误差。
"""
import ctypes
from ctypes import wintypes

import psutil
import win32api
import win32con
import win32gui
import win32process

from common import append_jsonl, loop_every

INTERVAL = 5.0
GRID = 24  # 每个窗口在水平和竖直方向各取 GRID 个采样点估算遮挡
MIN_VISIBLE_FRAC = 0.01  # 可见采样点占比低于此值视为完全被遮挡

dwmapi = ctypes.windll.dwmapi
DWMWA_CLOAKED = 14
DWMWA_EXTENDED_FRAME_BOUNDS = 9

SKIP_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


def _cloaked(hwnd) -> bool:
    v = wintypes.DWORD(0)
    dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(v), ctypes.sizeof(v))
    return v.value != 0


def _rect(hwnd):
    r = wintypes.RECT()
    hr = dwmapi.DwmGetWindowAttribute(
        hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r), ctypes.sizeof(r)
    )
    if hr != 0:
        return win32gui.GetWindowRect(hwnd)
    return (r.left, r.top, r.right, r.bottom)


def _monitors():
    return [m[2] for m in win32api.EnumDisplayMonitors()]  # (l, t, r, b)


def _intersects(a, b) -> bool:
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def _is_opaque(hwnd) -> bool:
    """带 WS_EX_TRANSPARENT（鼠标穿透）的窗口不当作遮挡物。"""
    ex = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
    return not (ex & win32con.WS_EX_TRANSPARENT)


def _visible_fraction(rect, covers, mons) -> float:
    """rect 中位于显示器内、且不在任何 covers 矩形里的采样点占比。"""
    l, t, r, b = rect
    w, h = max(r - l, 1), max(b - t, 1)
    total = vis = 0
    for i in range(GRID):
        x = l + (i + 0.5) * w / GRID
        for j in range(GRID):
            y = t + (j + 0.5) * h / GRID
            if not any(m[0] <= x < m[2] and m[1] <= y < m[3] for m in mons):
                continue
            total += 1
            if not any(c[0] <= x < c[2] and c[1] <= y < c[3] for c in covers):
                vis += 1
    return vis / total if total else 0.0


RANK = {"tray": 0, "offscreen": 1, "onscreen": 2, "visible": 3}


def sample() -> None:
    mons = _monitors()
    wins = []  # 按 Z 序从上到下

    def cb(hwnd, _):
        if win32gui.GetClassName(hwnd) in SKIP_CLASSES:
            return True
        if not win32gui.IsWindowVisible(hwnd):
            return True
        if win32gui.GetWindowTextLength(hwnd) == 0:
            return True
        ex = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
        if ex & win32con.WS_EX_TOOLWINDOW:
            return True
        wins.append(hwnd)
        return True

    win32gui.EnumWindows(cb, None)

    per_pid: dict[int, dict] = {}
    covers: list = []
    for hwnd in wins:
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            title = win32gui.GetWindowText(hwnd)
            if win32gui.IsIconic(hwnd) or _cloaked(hwnd):
                state = "offscreen"
            else:
                rect = _rect(hwnd)
                if not any(_intersects(rect, m) for m in mons):
                    state = "offscreen"
                else:
                    frac = _visible_fraction(rect, covers, mons)
                    state = "visible" if frac >= MIN_VISIBLE_FRAC else "onscreen"
                    if _is_opaque(hwnd):
                        covers.append(rect)
        except Exception:  # noqa: BLE001
            continue
        cur = per_pid.get(pid)
        if cur is None or RANK[state] > RANK[cur["state"]]:
            per_pid[pid] = {"state": state, "title": title}

    apps = []
    for p in psutil.process_iter(["pid", "name"]):
        pid = p.info["pid"]
        info = per_pid.get(pid)
        if info is None:
            # 无可见顶层窗口：只记录有用户会话的 GUI 类进程会太多，这里只记录
            # 曾出现过窗口的进程名（由 tray_candidates 判定），避免记录所有系统服务
            if p.info["name"] and p.info["name"].lower() in _tray_names():
                apps.append({"pid": pid, "app": p.info["name"], "state": "tray", "title": ""})
            continue
        apps.append({"pid": pid, "app": p.info["name"], **info})
        _remember(p.info["name"])
    by_app: dict[str, dict] = {}
    for a in apps:
        cur = by_app.setdefault(a["app"], {**a, "procs": 0})
        cur["procs"] += 1
        if RANK[a["state"]] > RANK[cur["state"]]:
            cur.update(state=a["state"], title=a["title"], pid=a["pid"])
    append_jsonl("apps", {"apps": list(by_app.values())})


_seen_with_window: set[str] = set()


def _remember(name):
    if name:
        _seen_with_window.add(name.lower())


def _tray_names() -> set[str]:
    """曾经出现过可见窗口的进程名；这些进程在没有窗口时才视为 tray。"""
    return _seen_with_window


def run() -> None:
    loop_every(INTERVAL, sample, "windows_state")


if __name__ == "__main__":
    import threading
    import time

    threading.Thread(target=run, daemon=True).start()
    time.sleep(12)
