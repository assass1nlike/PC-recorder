"""键盘输入与鼠标操作。

键盘：每次按下记录一条（键名 + 当前按住的修饰键），可由键序列还原输入的文本。
鼠标：点击、滚轮逐条记录；移动按 MOVE_THROTTLE 秒节流，只记录位置。
每条记录带前台窗口的进程名，便于和 apps 记录对齐。
"""
import time

import psutil
import win32gui
import win32process
from pynput import keyboard, mouse

from common import append_jsonl, stop_event

MOVE_THROTTLE = 1.0

_mods: set[str] = set()
_last_move = 0.0
_MOD_NAMES = {
    "ctrl": "ctrl", "ctrl_l": "ctrl", "ctrl_r": "ctrl",
    "alt": "alt", "alt_l": "alt", "alt_r": "alt", "alt_gr": "alt",
    "shift": "shift", "shift_l": "shift", "shift_r": "shift",
    "cmd": "win", "cmd_l": "win", "cmd_r": "win",
}


def _fg_app() -> str:
    try:
        hwnd = win32gui.GetForegroundWindow()
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        return psutil.Process(pid).name()
    except Exception:  # noqa: BLE001
        return ""


def _key_name(key) -> str:
    if isinstance(key, keyboard.KeyCode):
        # 按住 ctrl 时 char 会变成控制字符（如 \x03），此时用虚拟键码还原字母/数字
        if key.char is not None and key.char.isprintable():
            return key.char
        vk = key.vk
        if vk is not None and (0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A):
            return chr(vk).lower()
        return f"vk{vk}"
    return key.name


def on_press(key):
    name = _key_name(key)
    mod = _MOD_NAMES.get(name)
    if mod:
        _mods.add(mod)
        return
    append_jsonl("keys", {"key": name, "mods": sorted(_mods), "app": _fg_app()})


def on_release(key):
    mod = _MOD_NAMES.get(_key_name(key))
    if mod:
        _mods.discard(mod)


def on_click(x, y, button, pressed):
    if pressed:
        append_jsonl("mouse", {"type": "click", "button": button.name, "x": x, "y": y, "app": _fg_app()})


def on_scroll(x, y, dx, dy):
    append_jsonl("mouse", {"type": "scroll", "dx": dx, "dy": dy, "x": x, "y": y, "app": _fg_app()})


def on_move(x, y):
    global _last_move
    t = time.time()
    if t - _last_move >= MOVE_THROTTLE:
        _last_move = t
        append_jsonl("mouse", {"type": "move", "x": x, "y": y})


def run() -> None:
    kl = keyboard.Listener(on_press=on_press, on_release=on_release)
    ml = mouse.Listener(on_click=on_click, on_scroll=on_scroll, on_move=on_move)
    kl.start()
    ml.start()
    stop_event.wait()
    kl.stop()
    ml.stop()


if __name__ == "__main__":
    import threading

    threading.Thread(target=run, daemon=True).start()
    time.sleep(15)
