'''微信：只提取自己发送的消息（real_sender_id 是自己的微信号）。

复用 wechat-mcp 的解密得到明文副本，再按会话表用 local_id 增量读取。
记录写入 data/chat_wechat/，每条含会话 id、消息时间、类型和正文。
'''
import hashlib
import sqlite3
import sys
import time
from pathlib import Path

from common import CONFIG  # noqa: E402

WECHAT_MCP = CONFIG.get('wechat', {}).get('mcp_dir', '')
if not WECHAT_MCP:
    raise ImportError('未配置 [wechat] mcp_dir，跳过微信采集')
sys.path.insert(0, str(Path(WECHAT_MCP)))

import zstandard  # noqa: E402
from filelock import FileLock  # noqa: E402
from wechat_mcp import config as wcfg  # noqa: E402
from wechat_mcp import decrypt  # noqa: E402

from common import append_many, loop_every, read_state, write_state  # noqa: E402

INTERVAL = 600.0
MAX_TEXT = 5000


def _text(cc, v) -> str:
    if isinstance(v, bytes):
        if cc == 4:
            try:
                v = zstandard.ZstdDecompressor().decompressobj().decompress(v)
            except Exception:  # noqa: BLE001
                return ''
        v = v.decode('utf-8', 'replace')
    return (v or '')[:MAX_TEXT]


def _ro(p: Path) -> sqlite3.Connection:
    return sqlite3.connect(f'file:{p.as_posix()}?mode=ro&immutable=1', uri=True)


def sample() -> None:
    cfg = wcfg.load()
    out_rows = []
    st = read_state('wechat_self')
    with FileLock(str(wcfg.DATA / '.lock')):
        out, wxid, _note, _storage = decrypt.refresh(cfg)
        names = {}  # 表名 -> 会话 id（群为 xxx@chatroom，私聊为对方微信号）
        try:
            con = _ro(out / 'contact.db')
            for (u,) in con.execute('select username from contact'):
                names['Msg_' + hashlib.md5(u.encode()).hexdigest()] = u
            con.close()
        except Exception:  # noqa: BLE001
            pass
        for f in sorted(out.glob('message_[0-9]*.db')):
            con = _ro(f)
            me = con.execute('select rowid from Name2Id where user_name=?', (wxid,)).fetchone()
            if me is None:
                con.close()
                continue
            tables = [r[0] for r in con.execute("select name from sqlite_master where type='table'") if r[0].startswith('Msg_')]
            for t in tables:
                key = f'{f.name}:{t}'
                last = st.get(key, 0)
                q = f'select local_id, create_time, local_type, WCDB_CT_message_content, message_content from "{t}" where real_sender_id=? and local_id>? order by local_id'
                for lid, ts, kind, cc, content in con.execute(q, (me[0], last)):
                    out_rows.append({'conv': names.get(t, t), 'msg_ts': ts, 'type': kind & 0xFFFFFFFF, 'text': _text(cc, content)})
                    last = lid
                st[key] = last
            con.close()
    if out_rows:
        append_many('chat_wechat', out_rows)
    st['synced_at'] = time.time()  # daily 据此判断某天的微信数据是否已齐
    write_state('wechat_self', st)


def run() -> None:
    loop_every(INTERVAL, sample, 'wechat_self')


if __name__ == '__main__':
    sample()
