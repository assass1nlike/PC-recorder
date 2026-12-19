"""增量同步 Garmin Connect 健康数据到 data/garmin/YYYY-MM-DD.jsonl。

每天一条记录，kind 字段区分数据类型：
  stats       — 当日汇总（步数、卡路里、心率、压力、睡眠得分、体电量等）
  sleep       — 睡眠阶段详情
  hrv         — 夜间 HRV
  body_battery — 体电量曲线
  stress      — 压力曲线
  spo2        — 血氧
  respiration — 呼吸频率
  heart_rate  — 全天心率（约每 2 分钟一个点）
  activities  — 当天的运动记录

依赖：pip install garminconnect
认证：先用项目根目录的 garmin_login.py 完成一次性登录，tokens 存入
      config.toml [garmin] token_dir 指定的目录（默认 data/_state/garmin_tokens）。
      未完成登录时，本采集器会被跳过并记到 data/errors/。
"""
import json
from datetime import date, timedelta
from pathlib import Path

from common import CONFIG, DATA, append_many, loop_every, read_state, write_state

INTERVAL = 3600.0  # 1 小时拉一次

_GARMIN_CFG = CONFIG.get("garmin", {})
_TOKEN_DIR = Path(_GARMIN_CFG.get("token_dir", "")) if _GARMIN_CFG.get("token_dir") else (
    DATA / "_state" / "garmin_tokens"
)
_IS_CN = bool(_GARMIN_CFG.get("is_cn", True))

try:
    from garminconnect import Garmin
except ImportError as e:
    raise ImportError("garminconnect 未安装: pip install garminconnect") from e

if not _TOKEN_DIR.exists():
    raise ImportError(
        f"Garmin token 目录不存在（{_TOKEN_DIR}），请先运行 garmin_login.py 完成登录"
    )


def _api() -> Garmin:
    """加载已存储的 token 返回已登录的 Garmin 客户端。"""
    api = Garmin(is_cn=_IS_CN)
    api.login(tokenstore=str(_TOKEN_DIR))
    return api


def _safe(fn):
    """调用 fn()，失败返回 None 而非抛出。"""
    try:
        return fn()
    except Exception:  # noqa: BLE001
        return None


def _fetch_day(api: Garmin, d: date) -> list[dict]:
    """拉取某天所有健康数据，返回 kind-record 列表。"""
    ds = d.isoformat()
    records = []

    # 当日汇总
    stats = _safe(lambda: api.get_stats(ds))
    if stats:
        records.append({"kind": "stats", "date": ds, "data": stats})

    # 睡眠
    sleep = _safe(lambda: api.get_sleep_data(ds))
    if sleep:
        records.append({"kind": "sleep", "date": ds, "data": sleep})

    # HRV
    hrv = _safe(lambda: api.get_hrv_data(ds))
    if hrv:
        records.append({"kind": "hrv", "date": ds, "data": hrv})

    # 体电量曲线（get_body_battery 接受 [startDate, endDate]）
    bb = _safe(lambda: api.get_body_battery(ds, ds))
    if bb:
        records.append({"kind": "body_battery", "date": ds, "data": bb})

    # 压力曲线
    stress = _safe(lambda: api.get_stress_data(ds))
    if stress:
        records.append({"kind": "stress", "date": ds, "data": stress})

    # 血氧
    spo2 = _safe(lambda: api.get_spo2_data(ds, ds))
    if spo2:
        records.append({"kind": "spo2", "date": ds, "data": spo2})

    # 呼吸频率
    resp = _safe(lambda: api.get_respiration_data(ds, ds))
    if resp:
        records.append({"kind": "respiration", "date": ds, "data": resp})

    # 全天心率
    hr = _safe(lambda: api.get_heart_rates(ds))
    if hr:
        records.append({"kind": "heart_rate", "date": ds, "data": hr})

    # 当天的运动记录
    acts = _safe(lambda: api.get_activities_by_date(ds, ds))
    if acts:
        records.append({"kind": "activities", "date": ds, "data": acts})

    return records


def _write_day(d: date, records: list[dict]) -> None:
    """把某天的所有记录写入 data/garmin/YYYY-MM-DD.jsonl（覆盖已有内容）。"""
    if not records:
        return
    out_dir = DATA / "garmin"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{d.isoformat()}.jsonl"
    with path.open("w", encoding="utf-8") as f:
        for rec in records:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


LOOKBACK = 7  # 最近这么多天每次重拉，见 sync_garmin


def sync_garmin() -> None:
    st = read_state("garmin")
    # last_date: 上次已成功写入的最新日期（含）
    last_str = st.get("last_date", "")
    last = date.fromisoformat(last_str) if last_str else None

    today = date.today()
    # 只按天定稿到昨天——今天的数据还在增长
    yesterday = today - timedelta(days=1)

    # 确定要同步的日期范围
    if last is None:
        # 首次：往回拉 30 天，不要一次拉太多
        start = yesterday - timedelta(days=29)
    else:
        start = last + timedelta(days=1)

    # 手表隔几天才把数据传到 Garmin 是常事，那几天当时拉到的是空记录。最近 LOOKBACK 天每次重拉，
    # 文件是覆盖写，重复拉没有副作用；某天临时拉失败也不会留下永久空洞。
    start = min(start, today - timedelta(days=LOOKBACK))

    api = _api()
    d = start
    while d <= today:
        _write_day(d, _fetch_day(api, d))
        d += timedelta(days=1)
    write_state("garmin", {"last_date": yesterday.isoformat()})


def run() -> None:
    loop_every(INTERVAL, sync_garmin, name="garmin_sync")
