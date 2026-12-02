"""火狐页面停留时长：记录在看哪个页面、看了多久。

每 SAMPLE 秒检查一次。只有火狐在前台、未锁屏、且 ACTIVE_WITHIN 秒内有键鼠操作时才计时。
用前台窗口标题在火狐会话文件（recovery.jsonlz4）里匹配当前标签页，取得网址。
页面变化或不再满足计时条件时，写一条 category=firefox_dwell 的记录。
无痕窗口不在会话文件里，匹配不到时记为 unknown。
"""
import json
import os
import time
from pathlib import Path

import lz4.block
import psutil
import win32gui
import win32process

from common import append_jsonl, firefox_profile, loop_every, now_iso
from pc_state import _idle_seconds, _locked

SAMPLE = 3.0
ACTIVE_WITHIN = 120.0
_PROFILE = firefox_profile()
SESSION = (_PROFILE / "sessionstore-backups/recovery.jsonlz4") if _PROFILE else Path("")
SUFFIX = " — Mozilla Firefox"

_cur = None  # {'url','title','start','start_iso','last'}


def _fg_firefox_title():
    try:
        hwnd = win32gui.GetForegroundWindow()
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if psutil.Process(pid).name().lower() != "firefox.exe":
            return None
        return win32gui.GetWindowText(hwnd)
    except Exception:  # noqa: BLE001
        return None


def _match_url(window_title: str):
    """在会话文件里按标题匹配标签页，返回 (url, title)；匹配不到返回 (None, 标题)。"""
    title = window_title
    for suf in (SUFFIX, " - Mozilla Firefox", " — Firefox"):
        if title.endswith(suf):
            title = title[: -len(suf)]
            break
    try:
        j = json.loads(lz4.block.decompress(SESSION.read_bytes()[8:]))
    except Exception:  # noqa: BLE001
        return None, title
    best = None
    for w in j.get("windows", []):
        tabs = w.get("tabs", [])
        for idx, t in enumerate(tabs):
            ents = t.get("entries") or []
            if not ents:
                continue
            e = ents[min(t.get("index", len(ents)) , len(ents)) - 1]
            if e.get("title") == title or (not e.get("title") and e.get("url") == title):
                sel = (idx + 1) == w.get("selected")
                cand = (sel, t.get("lastAccessed", 0), e.get("url"))
                if best is None or cand[:2] > best[:2]:
                    best = cand
    return (best[2] if best else None), title


def _flush(now: float) -> None:
    global _cur
    if _cur is None:
        return
    secs = round(_cur["last"] - _cur["start"])
    if secs > 0:
        append_jsonl("firefox_dwell", {"start": _cur["start_iso"], "seconds": secs,
                                       "url": _cur["url"], "title": _cur["title"]})
    _cur = None


def sample() -> None:
    global _cur
    now = time.time()
    title = None
    if not _locked() and _idle_seconds() < ACTIVE_WITHIN:
        title = _fg_firefox_title()
    if not title:
        _flush(now)
        return
    url, clean = _match_url(title)
    key = url or "unknown:" + clean
    if _cur is not None and _cur["key"] == key:
        _cur["last"] = now
        return
    _flush(now)
    _cur = {"key": key, "url": url or "unknown", "title": clean,
            "start": now, "start_iso": now_iso(), "last": now}


def run() -> None:
    loop_every(SAMPLE, sample, "firefox_dwell")
    _flush(time.time())


if __name__ == "__main__":
    sample()
