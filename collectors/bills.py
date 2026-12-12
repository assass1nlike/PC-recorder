'''导入支付宝和微信支付的账单，写进 data/bills/YYYY-MM-DD.jsonl。

用法：
  1. 导出账单
     支付宝：App「我的 - 账单 - 右上角 - 开具交易流水证明」，选时间范围，导出 csv（GBK 编码）。
     微信：「我 - 服务 - 钱包 - 账单 - 常见问题 - 下载账单 - 用于个人对账」，邮件里拿 csv。
  2. 把 csv 放进项目根目录的 imports/
  3. .venv/Scripts/python collectors/bills.py
  4. 处理过的文件会移到 imports/done/，重复运行不会重复导入（按订单号去重）。

两种账单的列名不同（支付宝有「交易分类」，微信是「交易类型」），所以按表头关键字找列，
不依赖固定列序。导出文件开头都有若干行说明，表头行按「交易时间」和「收/支」两列定位。
'''
import csv
import io
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from common import day_dir, read_state, write_state

ROOT = Path(__file__).resolve().parent.parent
INBOX = ROOT / 'imports'
DONE = INBOX / 'done'


def _text(p: Path) -> str:
    b = p.read_bytes()
    for enc in ('utf-8-sig', 'utf-8', 'gbk', 'gb18030'):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            continue
    return b.decode('utf-8', 'replace')


def _rows(text: str):
    return [[c.strip().strip('"').strip() for c in r] for r in csv.reader(io.StringIO(text))]


def _header(rows):
    for i, r in enumerate(rows):
        if any('交易时间' in c for c in r) and any('收/支' in c for c in r):
            return i, r
    return -1, []


def _col(hd, *keys):
    return next((j for j, c in enumerate(hd) if any(k in c for k in keys)), -1)


def _write(items) -> int:
    by_day = {}
    for t, rec in items:
        dt = datetime.fromtimestamp(t / 1000, timezone.utc).astimezone()
        by_day.setdefault(f'{dt:%Y-%m-%d}', []).append(
            json.dumps({'ts': dt.isoformat(timespec='seconds'), **rec}, ensure_ascii=False) + '\n')
    for day, lines in by_day.items():
        with open(day_dir('bills') / f'{day}.jsonl', 'a', encoding='utf-8') as f:
            f.writelines(lines)
    return sum(len(v) for v in by_day.values())


def import_file(p: Path, state: dict):
    '''返回 (导入条数, 出错原因)。'''
    rows = _rows(_text(p))
    i, hd = _header(rows)
    if i < 0:
        return 0, '没找到表头（缺「交易时间」或「收/支」列）'
    ct, ca, cd = _col(hd, '交易时间'), _col(hd, '金额'), _col(hd, '收/支')
    if min(ct, ca, cd) < 0:
        return 0, '缺关键列：交易时间 / 金额 / 收/支'
    cp, ci = _col(hd, '交易对方'), _col(hd, '商品')
    cm, cs = _col(hd, '支付方式', '收/付款方式'), _col(hd, '状态')
    co = _col(hd, '订单号', '交易单号')
    src = 'alipay' if any('交易分类' in c for c in hd) else 'wechat'
    seen = set(state.get('bills_seen') or [])
    items, bad = [], 0
    for r in rows[i + 1:]:
        if len(r) <= max(ct, ca, cd):
            continue
        try:
            t = datetime.strptime(r[ct][:19], '%Y-%m-%d %H:%M:%S').timestamp()
        except ValueError:
            bad += 1
            continue
        amt = re.sub(r'[^\d.-]', '', r[ca])
        if not amt:
            bad += 1
            continue
        d = r[cd]
        order = r[co] if 0 <= co < len(r) else ''
        h = order or f'{t}|{amt}|{d}|{r[cp] if 0 <= cp < len(r) else ""}'
        if h in seen:
            continue
        seen.add(h)
        items.append((int(t * 1000), {
            'src': src, 'amount': float(amt),
            'dir': 'in' if '收入' in d else ('out' if '支出' in d else ''),
            'party': (r[cp] if 0 <= cp < len(r) else '')[:60],
            'item': (r[ci] if 0 <= ci < len(r) else '')[:100],
            'method': (r[cm] if 0 <= cm < len(r) else '')[:40],
            'status': (r[cs] if 0 <= cs < len(r) else '')[:40],
            'order': order[:60]}))
    n = _write(items)
    state['bills_seen'] = sorted(seen)[-20000:]
    return n, (f'{bad} 行时间或金额解析失败' if bad else '')


def main() -> None:
    files = sorted(INBOX.glob('*.csv')) if INBOX.exists() else []
    if not files:
        print(f'把支付宝或微信导出的账单 csv 放进 {INBOX}，然后重新运行。')
        return
    state = read_state('bills')
    total = 0
    for p in files:
        n, err = import_file(p, state)
        total += n
        print(f'{p.name}: 导入 {n} 条' + (f'，{err}' if err else ''))
        if n or not err:
            DONE.mkdir(parents=True, exist_ok=True)
            p.replace(DONE / p.name)
        write_state('bills', state)
    print(f'共导入 {total} 条，钱数按分位保留原样；文件已移到 {DONE}')


if __name__ == '__main__':
    main()
