"""剪贴板历史：序列号变化时记录一条。

文本记全文；文件列表记路径；图片只记尺寸与哈希（不存像素）。
"""
import ctypes
import hashlib

import psutil
import win32clipboard as wc
import win32con
import win32gui
import win32process

from common import append_jsonl, loop_every

INTERVAL = 0.5
_last_seq = 0


def _fg_app() -> str:
    try:
        _, pid = win32process.GetWindowThreadProcessId(win32gui.GetForegroundWindow())
        return psutil.Process(pid).name()
    except Exception:  # noqa: BLE001
        return ""


def _read() -> dict | None:
    for _ in range(5):  # 剪贴板可能被其它进程占用，重试
        try:
            wc.OpenClipboard()
            break
        except Exception:  # noqa: BLE001
            import time
            time.sleep(0.05)
    else:
        return None
    try:
        if wc.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            return {"kind": "text", "text": wc.GetClipboardData(win32con.CF_UNICODETEXT)}
        if wc.IsClipboardFormatAvailable(win32con.CF_HDROP):
            return {"kind": "files", "files": list(wc.GetClipboardData(win32con.CF_HDROP))}
        if wc.IsClipboardFormatAvailable(win32con.CF_DIB):
            data = wc.GetClipboardData(win32con.CF_DIB)
            return {"kind": "image", "bytes": len(data), "sha1": hashlib.sha1(data).hexdigest()}
        return {"kind": "other"}
    finally:
        wc.CloseClipboard()


def sample() -> None:
    global _last_seq
    seq = ctypes.windll.user32.GetClipboardSequenceNumber()
    if seq == _last_seq:
        return
    _last_seq = seq
    item = _read()
    if item is not None:
        append_jsonl("clipboard", {**item, "app": _fg_app()})


def run() -> None:
    loop_every(INTERVAL, sample, "clipboard")


if __name__ == "__main__":
    import threading
    import time

    threading.Thread(target=run, daemon=True).start()
    time.sleep(10)
