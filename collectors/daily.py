'''每日报告：给已经结束的日子做时段标注（调用 LLM，config.toml 未配置 [llm] api_key 时跳过）并生成仪表盘数据；当天的仪表盘数据每小时刷新一次（不调 LLM）。

每 10 分钟检查一次，电脑休眠或关机错过的日子会在之后补上。已完成的日期记在 data/_state/daily.json。
标注失败（如网络或中转站问题）时下次再试，不影响其它采集器。
'''
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

from common import DATA, ROOT, append_jsonl, loop_every, read_state, write_state

sys.path.insert(0, str(ROOT / 'activity'))
sys.path.insert(0, str(ROOT / 'dashboard'))

INTERVAL = 600.0
REFRESH_TODAY = 3600.0
_last_today = 0.0


def _days():
    return sorted(p.stem for p in (DATA / 'apps').glob('*.jsonl'))


def sample() -> None:
    global _last_today
    import build
    import summarize
    today = datetime.now().strftime('%Y-%m-%d')
    st = read_state('daily')
    done = set(st.get('done', []))
    for day in _days():
        if day >= today or day in done:
            continue
        # 前一天的数据在 0 点后几分钟内还可能有补写，过了 0:30 再做
        if datetime.now() - datetime.strptime(day, '%Y-%m-%d') < timedelta(days=1, minutes=30):
            continue
        rows, usage = summarize.summarize(day) if summarize.enabled() else ([], {})
        build.build(day)
        done.add(day)
        write_state('daily', {'done': sorted(done)})
        append_jsonl('system', {'event': 'daily_report', 'day': day, 'segments': len(rows), 'usage': usage})
    if time.time() - _last_today >= REFRESH_TODAY and today in _days():
        build.build(today)
        _last_today = time.time()


def run() -> None:
    loop_every(INTERVAL, sample, 'daily')


if __name__ == '__main__':
    sample()
