"""各采集器共用的工具：配置、按天分文件的 JSONL 写入、时间戳、停止信号。"""
import configparser
import json
import os
import threading
import time
import tomllib
from datetime import datetime, timezone
from pathlib import Path

from redact import redact_text

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def load_config() -> dict:
    """读取根目录的 config.toml（不进 git）；没有则全部用默认值。字段说明见 config.example.toml。"""
    p = ROOT / "config.toml"
    return tomllib.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


CONFIG = load_config()


def firefox_profile() -> Path | None:
    """火狐 profile 目录：优先用配置里的，否则按 profiles.ini 找默认 profile。"""
    base = Path(os.environ.get("APPDATA", "")) / "Mozilla/Firefox"
    name = CONFIG.get("firefox", {}).get("profile", "")
    if name:
        return base / "Profiles" / name
    ini = base / "profiles.ini"
    if not ini.exists():
        return None
    cp = configparser.ConfigParser()
    cp.read(ini, encoding="utf-8")
    rel = None
    for sec in cp.sections():  # 新版火狐把当前安装使用的 profile 记在 [Install...] 段
        if sec.startswith("Install") and cp[sec].get("Default"):
            rel = cp[sec]["Default"]
            break
    if rel is None:
        for sec in cp.sections():
            if cp[sec].get("Default") == "1" and cp[sec].get("Path"):
                rel = cp[sec]["Path"]
                break
    return (base / rel) if rel else None

_lock = threading.Lock()
stop_event = threading.Event()


def _clean(o):
    """递归清洗字符串中的孤立代理字符（文件名等可能带有），避免 utf-8 编码失败。"""
    if isinstance(o, str):
        return redact_text(o)
    if isinstance(o, dict):
        return {_clean(k): _clean(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_clean(v) for v in o]
    return o


def now_iso() -> str:
    """带本地时区的 ISO 时间戳，精确到毫秒。"""
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds")


def day_dir(kind: str) -> Path:
    """data/<kind>/，不存在则创建。"""
    d = DATA / kind
    d.mkdir(parents=True, exist_ok=True)
    return d


def append_jsonl(kind: str, record: dict) -> None:
    """追加一条记录到 data/<kind>/YYYY-MM-DD.jsonl，自动补 ts 字段。"""
    record = _clean({"ts": now_iso(), **record})
    path = day_dir(kind) / f"{datetime.now():%Y-%m-%d}.jsonl"
    line = json.dumps(record, ensure_ascii=False)
    with _lock:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")


def append_many(kind: str, records: list) -> None:
    """批量追加，只开关一次文件；用于一次性回填大量历史记录。"""
    ts = now_iso()
    path = day_dir(kind) / f"{datetime.now():%Y-%m-%d}.jsonl"
    lines = "".join(json.dumps(_clean({"ts": ts, **r}), ensure_ascii=False) + "\n" for r in records)
    with _lock:
        with open(path, "a", encoding="utf-8") as f:
            f.write(lines)


def loop_every(interval: float, fn, name: str = "") -> None:
    """每 interval 秒调用一次 fn，直到 stop_event 被置位；单次异常不终止循环。"""
    while not stop_event.is_set():
        t0 = time.time()
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            append_jsonl("errors", {"collector": name, "error": repr(e)})
        stop_event.wait(max(0.0, interval - (time.time() - t0)))


def read_state(name: str) -> dict:
    """读取采集器的增量状态（如上次读到的文件位置）。"""
    p = DATA / "_state" / f"{name}.json"
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}
    return {}


def write_state(name: str, state: dict) -> None:
    d = DATA / "_state"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{name}.json").write_text(json.dumps(_clean(state), ensure_ascii=False), encoding="utf-8")
