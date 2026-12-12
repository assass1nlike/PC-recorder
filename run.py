"""统一入口：启动全部采集器与上传器，各占一个线程。

用法：.venv/Scripts/python run.py [--no-upload] [--only 名称,名称]
"""
import argparse
import os
import sys
import threading
from pathlib import Path

# pythonw 没有控制台，stdout/stderr 为 None，tqdm 等库写进度条会抛 AttributeError
for _n in ('stdout', 'stderr'):
    if getattr(sys, _n) is None:
        setattr(sys, _n, open(os.devnull, 'w'))

sys.path.insert(0, str(Path(__file__).resolve().parent / "collectors"))

from common import append_jsonl, stop_event  # noqa: E402

import importlib  # noqa: E402

# 名称 -> 模块名。可选模块（微信需要配置 wechat-mcp）导入失败时跳过，并记一条 errors。
MODULES = {
    "apps": "windows_state",
    "input": "input_events",
    "pcstate": "pc_state",
    "clipboard": "clipboard",
    "firefox": "firefox_dwell",
    "chromium": "chromium_dwell",
    "history": "history_sync",
    "wechat": "wechat_self",
    "wechatview": "wechat_view",
    "appdetail": "app_detail",
    "garmin": "garmin_sync",
    "audio": "audio",
    "phone": "phone",
    "location": "location",
    "screen": "screen",
    "daily": "daily",
    "upload": "uploader",
}
COLLECTORS = {}
for _name, _mod in MODULES.items():
    try:
        COLLECTORS[_name] = importlib.import_module(_mod)
    except ImportError as e:
        append_jsonl("errors", {"collector": _name, "error": "skipped: " + str(e)})


def _guard(name, mod):
    try:
        mod.run()
    except Exception as e:  # noqa: BLE001
        append_jsonl("errors", {"collector": name, "error": repr(e), "fatal": True})


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-upload", action="store_true")
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    names = [n for n in args.only.split(",") if n in COLLECTORS] or list(COLLECTORS)
    if args.no_upload and "upload" in names:
        names.remove("upload")

    append_jsonl("system", {"event": "start", "collectors": names})
    threads = [threading.Thread(target=_guard, args=(n, COLLECTORS[n]), name=n, daemon=True) for n in names]
    for t in threads:
        t.start()
    try:
        while not stop_event.wait(1.0):
            pass
    except KeyboardInterrupt:
        stop_event.set()
    append_jsonl("system", {"event": "stop"})


if __name__ == "__main__":
    main()
