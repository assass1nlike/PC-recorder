'''每日报告：给已经结束的日子做时段标注（调用 LLM，config.toml 未配置 [llm] api_key 时跳过）并生成仪表盘数据；当天的仪表盘数据每小时刷新一次（不调 LLM）。

用了手机采集（data/_state/phone.json 存在）时，标注要等手机数据同步到这一天结束之后再做，否则模型看不到
那天的手机使用，会把“电脑开着但在看手机”的时段误判成电脑上的活动。等待期间仪表盘只显示原始数据。
手机上的事件只保留约 10 天，一天结束超过 PHONE_WAIT 后仍未同步到，就不再等，直接标注。

每 10 分钟检查一次，电脑休眠或关机错过的日子会在之后补上。已标注的日期记在 data/_state/daily.json。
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
PHONE_WAIT = timedelta(days=10)
_last_today = 0.0


def _days():
    return sorted(p.stem for p in (DATA / 'apps').glob('*.jsonl'))


def phone_ready(day_end: datetime) -> bool:
    '''没用手机采集，或手机数据已同步过这一天结束时刻，或已等满 PHONE_WAIT。'''
    if not (DATA / '_state' / 'phone.json').exists():
        return True
    synced = read_state('phone').get('synced_at', 0)
    return synced >= day_end.timestamp() or datetime.now() - day_end >= PHONE_WAIT


def sample() -> None:
    global _last_today
    import build
    import summarize
    today = datetime.now().strftime('%Y-%m-%d')
    st = read_state('daily')
    done, built = set(st.get('done', [])), set(st.get('built', []))
    for day in _days():
        if day >= today or day in done:
            continue
        day_end = datetime.strptime(day, '%Y-%m-%d') + timedelta(days=1)
        # 前一天的数据在 0 点后几分钟内还可能有补写，过了 0:30 再做
        if datetime.now() - day_end < timedelta(minutes=30):
            continue
        if not phone_ready(day_end):
            if day not in built:  # 等手机数据期间，先生成不含标注的仪表盘数据
                build.build(day)
                built.add(day)
                write_state('daily', {'done': sorted(done), 'built': sorted(built)})
            continue
        rows, usage = summarize.summarize(day) if summarize.enabled() else ([], {})
        build.build(day)
        done.add(day)
        built.discard(day)
        write_state('daily', {'done': sorted(done), 'built': sorted(built)})
        append_jsonl('system', {'event': 'daily_report', 'day': day, 'segments': len(rows), 'usage': usage})
    if time.time() - _last_today >= REFRESH_TODAY and today in _days():
        build.build(today)
        _last_today = time.time()


def run() -> None:
    loop_every(INTERVAL, sample, 'daily')


if __name__ == '__main__':
    sample()
