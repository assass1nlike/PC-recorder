"""定时把 data/ 上传到 HF dataset（config.toml 的 [upload] repo，留空则不上传）。

- 每次上传前检查仓库是否私有，不是私有则拒绝上传（数据含键盘输入、剪贴板等敏感内容）。
- 先直连；直连失败且配置了 [upload] proxy 时走代理重试。
- 增量：用 (size, mtime) 判断文件是否变化，只上传变化的文件。
- 不上传 data/_state/（本地增量进度）。
"""
import os
import time
from pathlib import Path

from huggingface_hub import HfApi, CommitOperationAdd

from common import CONFIG, DATA, append_jsonl, read_state, stop_event, write_state
from redact import redact_file

REPO = CONFIG.get("upload", {}).get("repo", "")
PROXY = CONFIG.get("upload", {}).get("proxy", "")
INTERVAL = 1800.0  # 30 分钟
BATCH = 200  # 每次提交的文件数上限
PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy")


def _set_proxy(on: bool) -> None:
    for k in PROXY_VARS:
        if on:
            os.environ[k] = PROXY
        else:
            os.environ.pop(k, None)
    # huggingface_hub 缓存了 HTTP 客户端，切换代理后必须重置，新环境变量才会生效
    try:
        from huggingface_hub.utils import close_session
        close_session()
    except Exception:  # noqa: BLE001
        pass


def _pending(state: dict) -> list[tuple[Path, str, list]]:
    out = []
    for f in DATA.rglob("*"):
        if not f.is_file() or "_state" in f.relative_to(DATA).parts:
            continue
        rel = f.relative_to(DATA).as_posix()
        st = f.stat()
        sig = [st.st_size, int(st.st_mtime)]
        if state.get(rel) != sig:
            out.append((f, rel, sig))
    return out


BATCH_BYTES = 300 * 1024 * 1024  # 每次提交的体积上限，批次小则中断后损失小


def _chunks(pending):
    chunk, size = [], 0
    for item in pending:
        s = item[0].stat().st_size
        if chunk and (size + s > BATCH_BYTES or len(chunk) >= BATCH):
            yield chunk
            chunk, size = [], 0
        chunk.append(item)
        size += s
    if chunk:
        yield chunk


def _upload_once() -> int:
    api = HfApi()
    if not api.dataset_info(REPO).private:
        raise RuntimeError(f"{REPO} 不是私有仓库，拒绝上传")
    state = read_state("uploader")
    pending = _pending(state)
    for chunk in _chunks(pending):
        for f, _, _ in chunk:
            redact_file(f)  # 上传前脱敏，字节长度不变
        api.create_commit(
            repo_id=REPO,
            repo_type="dataset",
            operations=[CommitOperationAdd(path_in_repo=rel, path_or_fileobj=str(f)) for f, rel, _ in chunk],
            commit_message=f"data sync: {len(chunk)} files",
        )
        for f, rel, _ in chunk:
            st = f.stat()
            state[rel] = [st.st_size, int(st.st_mtime)]
        write_state("uploader", state)
    return len(pending)


def sample() -> None:
    try:
        _set_proxy(False)
        n = _upload_once()
    except RuntimeError:
        raise  # 私有性检查失败，不重试
    except Exception as e_direct:  # noqa: BLE001
        if not PROXY:
            raise
        try:
            _set_proxy(True)
            n = _upload_once()
        except RuntimeError:
            raise
        except Exception as e_proxy:  # noqa: BLE001
            raise RuntimeError(f"直连失败: {e_direct!r}; 代理失败: {e_proxy!r}") from e_proxy
        finally:
            _set_proxy(False)
    if n:
        append_jsonl("uploads", {"files": n})


CHECK = 30.0  # 调度器每 30 秒醒一次，用墙钟判断是否到点
RETRY = 300.0  # 上传失败后 5 分钟重试
RESUME_GAP = 120.0  # 两次醒来间隔超过此值，说明电脑休眠过
RESUME_DELAY = 20.0  # 休眠恢复后等网络恢复再上传


def run() -> None:
    """启动后立即上传一次，之后每 INTERVAL 秒一次；休眠恢复后尽快上传；失败则重试。未配置仓库时不运行。"""
    if not REPO:
        return
    next_try = 0.0
    last_tick = time.time()
    while not stop_event.is_set():
        now = time.time()
        if now - last_tick > RESUME_GAP:
            next_try = now + RESUME_DELAY
            append_jsonl("uploads", {"event": "resume_detected", "gap_seconds": round(now - last_tick)})
        last_tick = now
        if now >= next_try:
            try:
                sample()
                next_try = time.time() + INTERVAL
            except Exception as e:  # noqa: BLE001
                append_jsonl("errors", {"collector": "uploader", "error": repr(e)})
                next_try = time.time() + RETRY
            last_tick = time.time()  # 上传耗时不算休眠
        stop_event.wait(CHECK)


if __name__ == "__main__":
    sample()
