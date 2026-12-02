"""电脑状态：使用中 / 离开 / 锁屏，以及开关机与休眠唤醒事件。

状态每 SAMPLE 秒判断一次，只在变化时记一条（category: pc_state）。
采样间隔异常变长（> GAP_FACTOR 倍）时记一条 gap，用来区分电脑睡眠与采集器停过。
开关机、休眠唤醒从 Windows System 日志增量读取（category: power_events）。
"""
import ctypes
import re
import subprocess
import time
from ctypes import wintypes

from common import append_jsonl, loop_every, read_state, write_state

SAMPLE = 10.0
IDLE_AFTER = 300.0  # 超过 5 分钟无键鼠视为离开
GAP_FACTOR = 3
POWER_EVERY = 60.0


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


def _idle_seconds() -> float:
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(info)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info))
    return (ctypes.windll.kernel32.GetTickCount() - info.dwTime) / 1000.0


def _locked() -> bool:
    """锁屏时输入桌面不是 Default，OpenInputDesktop 会失败。"""
    h = ctypes.windll.user32.OpenInputDesktop(0, False, 0x0100)
    if not h:
        return True
    ctypes.windll.user32.CloseDesktop(h)
    return False


_last_state = None
_last_t = 0.0


def sample() -> None:
    global _last_state, _last_t
    now = time.time()
    if _last_t and now - _last_t > SAMPLE * GAP_FACTOR:
        append_jsonl("pc_state", {"event": "gap", "seconds": round(now - _last_t)})
    _last_t = now
    if _locked():
        state = "locked"
    elif _idle_seconds() >= IDLE_AFTER:
        state = "away"
    else:
        state = "active"
    if state != _last_state:
        append_jsonl("pc_state", {"event": "state", "state": state})
        _last_state = state


_last_power = 0.0


def power_events() -> None:
    """增量读取开关机(12/13)、休眠(42)、唤醒(107)、现代待机进入(506)与退出(507)事件。"""
    global _last_power
    if time.time() - _last_power < POWER_EVERY:
        return
    _last_power = time.time()
    st = read_state("power_events")
    last = st.get("last_record_id", 0)
    q = (
        '*[System[(Provider[@Name="Microsoft-Windows-Kernel-Power"] and (EventID=42 or EventID=107 or EventID=506 or EventID=507))'
        ' or (Provider[@Name="Microsoft-Windows-Kernel-General"] and (EventID=12 or EventID=13))]]'
    )
    out = subprocess.run(
        ["wevtutil", "qe", "System", "/q:" + q, "/c:200", "/rd:true", "/f:xml"],
        capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
    ).stdout.decode("utf-8", errors="replace")
    rows = []
    for ev in re.findall(r"<Event .*?</Event>", out, re.S):
        rid = int(re.search(r"<EventRecordID>(\d+)</EventRecordID>", ev).group(1))
        if rid <= last:
            continue
        eid = int(re.search(r"<EventID[^>]*>(\d+)</EventID>", ev).group(1))
        t = re.search(r"SystemTime=['\"]([^'\"]+)['\"]", ev).group(1)
        rows.append((rid, eid, t))
    for rid, eid, t in sorted(rows):
        name = {12: "boot", 13: "shutdown", 42: "sleep", 107: "resume", 506: "standby_enter", 507: "standby_exit"}.get(eid, str(eid))
        append_jsonl("power_events", {"event": name, "event_time": t})
        last = max(last, rid)
    write_state("power_events", {"last_record_id": last})


def tick() -> None:
    sample()
    try:
        power_events()
    except Exception as e:  # noqa: BLE001
        append_jsonl("errors", {"collector": "power_events", "error": repr(e)})


def run() -> None:
    loop_every(SAMPLE, tick, "pc_state")


if __name__ == "__main__":
    tick()
