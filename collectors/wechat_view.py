'''微信：记录点开了哪个会话（窗口标题固定为 Weixin，看不出在看谁）。

会话库 session.db 里每个会话有 last_clear_unread_timestamp，即最近一次点开该会话、清空未读的时刻。
每分钟解密一次会话库到临时目录，这个时刻变化时记一条，类别 wechat_view。
只记会话 id、名称和点开时间，不记对方的消息内容。
'''
import sqlite3
import sys
import tempfile
from pathlib import Path

from common import CONFIG  # noqa: E402

WECHAT_MCP = CONFIG.get('wechat', {}).get('mcp_dir', '')
if not WECHAT_MCP:
    raise ImportError('未配置 [wechat] mcp_dir，跳过微信采集')
sys.path.insert(0, str(Path(WECHAT_MCP)))

from wechat_mcp import config as wcfg  # noqa: E402
from wechat_mcp import decrypt  # noqa: E402

from common import append_jsonl, loop_every, read_state, write_state  # noqa: E402

INTERVAL = 60.0
_TMP = Path(tempfile.gettempdir()) / 'pc-recorder-wechat'


def _ro(p: Path) -> sqlite3.Connection:
    return sqlite3.connect(f'file:{p.as_posix()}?mode=ro&immutable=1', uri=True)


def _names(wxid: str) -> dict:
    '''会话 id -> 备注或昵称，取自 wechat-mcp 已解密的联系人库。'''
    p = wcfg.DATA / wxid / 'contact.db'
    if not p.exists():
        return {}
    con = _ro(p)
    out = {u: (r or n or '') for u, r, n in con.execute('select username, remark, nick_name from contact')}
    con.close()
    return out


def sample() -> None:
    wxid, storage, key = decrypt.account(wcfg.load())
    src = storage / 'session' / 'session.db'
    sig = [src.stat().st_mtime, src.stat().st_size]
    wal = src.with_name(src.name + '-wal')
    if wal.exists():
        sig += [wal.stat().st_mtime, wal.stat().st_size]
    st = read_state('wechat_view')
    if st.get('sig') == sig:
        return
    _TMP.mkdir(exist_ok=True)
    dst = _TMP / 'session.db'
    decrypt._decrypt(src, dst, key)
    con = _ro(dst)
    rows = con.execute('select username, last_clear_unread_timestamp from SessionTable '
                       'where last_clear_unread_timestamp > 0').fetchall()
    con.close()
    seen = st.get('seen')
    names = None
    cur = {}
    for u, t in rows:
        cur[u] = t
        if seen is None or t <= seen.get(u, 0) or u.startswith('@placeholder'):
            continue
        if names is None:
            names = _names(wxid)
        append_jsonl('wechat_view', {'conv': u, 'name': names.get(u, ''), 'opened_at': t})
    write_state('wechat_view', {'sig': sig, 'seen': cur})


def run() -> None:
    loop_every(INTERVAL, sample, 'wechat_view')


if __name__ == '__main__':
    sample()
