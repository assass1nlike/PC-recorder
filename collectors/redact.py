"""密钥脱敏：把常见格式的 token / API key 替换成定长的 `前3位 + ***`。

按字节处理且长度不变，所以对 jsonl 和 SQLite 文件都安全。
用法：python collectors/redact.py [目录]，扫描并就地脱敏（默认 data/，跳过 _state）。
"""
import re
import sys
from pathlib import Path

_PATTERNS = [
    rb"hf_[A-Za-z0-9]{30,}",
    rb"sk-[A-Za-z0-9_-]{20,}",
    rb"gh[pousr]_[A-Za-z0-9]{30,}",
    rb"github_pat_[A-Za-z0-9_]{40,}",
    rb"AKIA[0-9A-Z]{16}",
    rb"AIza[0-9A-Za-z_-]{35}",
    rb"xox[abprs]-[A-Za-z0-9-]{10,}",
    rb"eyJ[A-Za-z0-9_-]{10,}[.][A-Za-z0-9_-]{10,}[.][A-Za-z0-9_-]{10,}",
    rb"Bearer [A-Za-z0-9._~+/-]{20,}",
]
_RE = re.compile(b"|".join(b"(?:" + p + b")" for p in _PATTERNS))


def _mask(m):
    s = m.group(0)
    return s[:3] + b"*" * (len(s) - 3)


def redact_bytes(data: bytes):
    """返回 (脱敏后的字节, 替换次数)。"""
    return _RE.subn(_mask, data)


def redact_text(s: str) -> str:
    return redact_bytes(s.encode("utf-8", errors="replace"))[0].decode("utf-8", errors="replace")


def redact_file(path: Path) -> int:
    """就地脱敏，只有发生替换时才重写文件；返回替换次数。"""
    new, n = redact_bytes(path.read_bytes())
    if n:
        path.write_bytes(new)
    return n


def sweep(root: Path) -> dict:
    out = {}
    for f in root.rglob("*"):
        if not f.is_file() or "_state" in f.relative_to(root).parts:
            continue
        if f.suffix.lower() in (".jpg", ".png"):
            continue
        try:
            n = redact_file(f)
        except OSError:
            continue
        if n:
            out[f.relative_to(root).as_posix()] = n
    return out


if __name__ == "__main__":
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "data"
    res = sweep(root)
    print(len(res), "files redacted,", sum(res.values()), "replacements")
    for k, v in sorted(res.items(), key=lambda x: -x[1])[:15]:
        print(v, k)
