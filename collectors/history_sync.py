"""定期把本机已有的历史数据增量搬运到 data/ 下。

来源：火狐历史、PowerShell 命令历史、WSL 命令历史、Claude Code 与 Codex 会话、
最近打开的文件。每个来源用 data/_state/ 记录进度，只追加新增部分。
"""
import os
import shutil
import sqlite3
import subprocess
import tempfile
import time
from pathlib import Path

from common import CONFIG, DATA, append_jsonl, append_many, firefox_profile, loop_every, read_state, write_state
from redact import redact_bytes, redact_file

INTERVAL = 600.0  # 10 分钟
HOME = Path.home()
APPDATA = Path(os.environ.get("APPDATA", ""))

FIREFOX_PROFILE = firefox_profile()
WSL_DISTRO = CONFIG.get("wsl", {}).get("distro", "")
PS_HISTORY = APPDATA / "Microsoft/Windows/PowerShell/PSReadLine/ConsoleHost_history.txt"
CLAUDE_PROJECTS = HOME / ".claude/projects"
CODEX_SESSIONS = HOME / ".codex/sessions"
RECENT = APPDATA / "Microsoft/Windows/Recent"


def _copy_db(src: Path) -> Path:
    """浏览器占用数据库时直接读会失败，复制（含 wal）到临时目录再读。"""
    tmp = Path(tempfile.mkdtemp())
    for suffix in ("", "-wal", "-shm"):
        s = Path(str(src) + suffix)
        if s.exists():
            shutil.copy2(s, tmp / (src.name + suffix))
    return tmp / src.name


def sync_firefox() -> None:
    src = (FIREFOX_PROFILE / "places.sqlite") if FIREFOX_PROFILE else None
    if src is None or not src.exists():
        return
    st = read_state("firefox")
    last = st.get("last_visit_id", 0)
    db = _copy_db(src)
    try:
        c = sqlite3.connect(db)
        rows = c.execute(
            "select v.id, v.visit_date, p.url, p.title, v.visit_type "
            "from moz_historyvisits v join moz_places p on p.id=v.place_id "
            "where v.id>? order by v.id", (last,)).fetchall()
        c.close()
    finally:
        shutil.rmtree(db.parent, ignore_errors=True)
    if rows:
        append_many("browser", [
            {"browser": "firefox", "visit_us": r[1], "url": r[2], "title": r[3], "visit_type": r[4]}
            for r in rows
        ])
        last = rows[-1][0]
    write_state("firefox", {"last_visit_id": last})


LOCALAPPDATA = Path(os.environ.get("LOCALAPPDATA", ""))
CHROMIUM = (("chrome", LOCALAPPDATA / "Google/Chrome/User Data"), ("edge", LOCALAPPDATA / "Microsoft/Edge/User Data"))


def sync_chromium() -> None:
    """Chrome 和 Edge 的历史：按 visits.id 增量记录；时间为 1601 年起的微秒，visit_duration 为微秒。"""
    st = read_state("chromium")
    for name, base in CHROMIUM:
        if not base.exists():
            continue
        for prof in sorted(p for p in base.iterdir() if p.is_dir() and (p / "History").exists()):
            key = f"{name}:{prof.name}"
            last = st.get(key, 0)
            db = _copy_db(prof / "History")
            try:
                c = sqlite3.connect(db)
                rows = c.execute(
                    "select v.id, v.visit_time, v.visit_duration, u.url, u.title, v.transition "
                    "from visits v join urls u on u.id=v.url where v.id>? order by v.id", (last,)).fetchall()
                c.close()
            finally:
                shutil.rmtree(db.parent, ignore_errors=True)
            if rows:
                append_many("browser", [
                    {"browser": name, "profile": prof.name, "visit_us": r[1], "epoch": "chromium",
                     "duration_us": r[2], "url": r[3], "title": r[4], "transition": r[5]}
                    for r in rows
                ])
                st[key] = rows[-1][0]
    write_state("chromium", st)


def _sync_lines(name: str, path: Path, kind: str, extra: dict | None = None) -> None:
    """按行增量读取文本文件；文件变短（被截断）则从头读。"""
    if not path.exists():
        return
    st = read_state(name)
    pos = st.get("pos", 0)
    size = path.stat().st_size
    if size < pos:
        pos = 0
    if size == pos:
        return
    with open(path, "rb") as f:
        f.seek(pos)
        data = f.read()
    # 只处理完整行
    end = data.rfind(b"\n")
    if end < 0:
        return
    for line in data[: end + 1].decode("utf-8", errors="replace").splitlines():
        if line.strip():
            append_jsonl(kind, {"source": name, "line": line, **(extra or {})})
    write_state(name, {"pos": pos + end + 1})


def sync_powershell() -> None:
    _sync_lines("powershell", PS_HISTORY, "shell")


def sync_wsl() -> None:
    """WSL 的 bash_history 只在 shell 退出时写入，这里整体对比后追加新增行。发行版取自配置，"-" 表示不读。"""
    if WSL_DISTRO == "-":
        return
    cmd = ["wsl"] + (["-d", WSL_DISTRO] if WSL_DISTRO else []) + ["-e", "bash", "-c", "cat ~/.bash_history 2>/dev/null"]
    try:
        out = subprocess.run(
            cmd,
            capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW)
    except Exception:  # noqa: BLE001
        return
    lines = out.stdout.decode("utf-8", errors="replace").splitlines()
    st = read_state("wsl")
    n = st.get("n", 0)
    if len(lines) < n:
        n = 0
    for line in lines[n:]:
        if line.strip():
            append_jsonl("shell", {"source": "wsl", "line": line})
    write_state("wsl", {"n": len(lines)})


def sync_ai_sessions() -> None:
    """Claude Code / Codex 的 jsonl 会话文件：按文件增量复制新增行到 data/ai_sessions/。"""
    out_dir = DATA / "ai_sessions"
    out_dir.mkdir(parents=True, exist_ok=True)
    st = read_state("ai_sessions")
    for tool, root in (("claude", CLAUDE_PROJECTS), ("codex", CODEX_SESSIONS)):
        if not root.exists():
            continue
        for f in root.rglob("*.jsonl"):
            key = f"{tool}:{f.relative_to(root)}"
            size = f.stat().st_size
            pos = st.get(key, 0)
            if size < pos:
                pos = 0
            if size == pos:
                continue
            with open(f, "rb") as fh:
                fh.seek(pos)
                chunk = fh.read()
            end = chunk.rfind(b"\n")
            if end < 0:
                continue
            safe = key.replace(":", "__").replace("/", "__").replace("\\", "__")
            with open(out_dir / safe, "ab") as o:
                o.write(redact_bytes(chunk[: end + 1])[0])
            st[key] = pos + end + 1
    write_state("ai_sessions", st)


def sync_recent() -> None:
    """最近打开的文件：按快捷方式修改时间记录新出现或更新的项。"""
    if not RECENT.exists():
        return
    st = read_state("recent")
    for f in RECENT.glob("*.lnk"):
        m = f.stat().st_mtime
        if m > st.get(f.name, 0):
            append_jsonl("recent_files", {"name": f.name, "mtime": m})
            st[f.name] = m
    write_state("recent", st)


def sync_agy() -> None:
    """Antigravity 会话库（明文 SQLite，非追加写）：大小或修改时间变化时整体复制，含 -wal/-shm。"""
    root = HOME / ".gemini/antigravity"
    out_dir = DATA / "agy_sessions"
    out_dir.mkdir(parents=True, exist_ok=True)
    st = read_state("agy")
    files = list((root / "conversations").glob("*.db*")) + list(root.glob("conversation_summaries.db*"))
    for f in files:
        s = f.stat()
        sig = [s.st_size, int(s.st_mtime)]
        if st.get(f.name) == sig:
            continue
        shutil.copy2(f, out_dir / f.name)
        redact_file(out_dir / f.name)
        st[f.name] = sig
    write_state("agy", st)


SYNCS = (sync_firefox, sync_chromium, sync_powershell, sync_wsl, sync_ai_sessions, sync_agy, sync_recent)


def sample() -> None:
    ok = True
    for fn in SYNCS:
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            ok = False
            append_jsonl("errors", {"collector": fn.__name__, "error": repr(e)})
    if ok:  # 全部成功才算这一轮同步完成；daily 据此判断某天的历史数据是否已齐
        write_state("history_sync", {"synced_at": time.time()})


def run() -> None:
    loop_every(INTERVAL, sample, "history_sync")


if __name__ == "__main__":
    sample()
