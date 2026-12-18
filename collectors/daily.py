'''每日报告：给已经结束的日子做时段标注（调用 LLM，config.toml 未配置 [llm] api_key 时跳过）并生成仪表盘数据；当天的仪表盘数据每小时刷新一次（不调 LLM）。

标注要等这一天的数据齐全再做，判据分四类（见 data_ready）：
- 电脑端实时采集（apps、keys、mouse、clipboard、screen、pc_state、power_events、firefox_dwell、browser_dwell、
  app_detail、audio、wechat_view、location 的 pc 部分）：当天实时写入，过了次日 0:30 视为齐全。
- 电脑端每 10 分钟搬运（history_sync、wechat_self）：日终后跑过一轮同步，state 里的 synced_at 不早于次日 0 点。
- 手机（phonesync 手动）：phone.json 的 synced_at 不早于次日 0 点，即当天结束后同步过一次；
  手机上的事件只保留约 10 天，一天结束超过 PHONE_WAIT 后仍未同步到，就不再等。
- Garmin（每小时）：garmin.json 的 last_date 不早于当天，即当天结束后同步过一次。

某天齐全后就在那一轮标注它（比如两天前才同步到手机数据，就在那一次轮询补标两天前）。等待期间仪表盘只显示原始数据。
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


def _synced(name: str, day_end: datetime, absent_ok: bool) -> bool:
    '''增量搬运类采集器是否在日终之后同步过。state 不存在时：核心采集器（history_sync）视为还没同步，可选采集器（wechat_self）视为没启用。'''
    st = read_state(name)
    if not st:
        return absent_ok
    return st.get('synced_at', 0) >= day_end.timestamp()


def garmin_ready(day: str) -> bool:
    '''Garmin 是否已同步过这一天。没有 garmin.json 说明没启用，不等。'''
    st = read_state('garmin')
    if not st:
        return True
    return str(st.get('last_date', '')) >= day


def data_ready(day: str, day_end: datetime) -> bool:
    '''这一天的数据是否齐全：手机同步到日终、Garmin 同步过当天、历史搬运在日终后跑过一轮。'''
    return (phone_ready(day_end) and garmin_ready(day)
            and _synced('history_sync', day_end, absent_ok=False)
            and _synced('wechat_self', day_end, absent_ok=True))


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
        if not data_ready(day, day_end):
            if day not in built:  # 等数据齐全期间，先生成不含标注的仪表盘数据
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
