'''位置采集：Windows 定位服务给出的经纬度，加上当前 WiFi 的 SSID / BSSID，写入 data/location/YYYY-MM-DD.jsonl。

每 5 分钟一条。Windows 定位没有 GPS，靠 WiFi 和 IP 推算，精度通常在几百米，够区分宿舍、教学楼、校外。
SSID / BSSID 用来判断连的是哪个网络，比坐标更稳；连有线或没网时为空，只剩坐标。
取不到坐标时（定位服务关掉、离线且没有缓存）仍然记一条只有 SSID 的记录。

手机的位置由 phone 采集器从手机上的记录文件拉取，同样写入 data/location/，用 src 区分来源。
'''
import asyncio
import re
import subprocess

from common import append_jsonl, loop_every

INTERVAL = 300.0
TIMEOUT = 20.0


def _wifi():
    '''当前连接的 WiFi：(SSID, BSSID)；没连 WiFi 时为空串。netsh 输出是 GBK。'''
    try:
        r = subprocess.run(['netsh', 'wlan', 'show', 'interfaces'], capture_output=True, timeout=20,
                           creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return '', ''
    try:
        out = r.stdout.decode('utf-8')  # 无控制台运行时 netsh 输出 UTF-8
    except UnicodeDecodeError:
        out = r.stdout.decode('gbk', 'replace')  # 控制台代码页是中文时输出 GBK
    ssid = re.search(r'^\s*SSID\s*:\s*(.+?)\s*$', out, re.M)
    bssid = re.search(r'^\s*(?:AP )?BSSID\s*:\s*([0-9a-fA-F:]{17})\s*$', out, re.M)
    return (ssid.group(1) if ssid else ''), (bssid.group(1).lower() if bssid else '')


async def _fix():
    '''Windows 定位的一次定位：(纬度, 经度, 精度米)；取不到返回 None。'''
    from winrt.windows.devices.geolocation import Geolocator
    g = Geolocator()
    g.desired_accuracy_in_meters = 100
    p = await asyncio.wait_for(g.get_geoposition_async(), TIMEOUT)
    c = p.coordinate
    return round(c.point.position.latitude, 5), round(c.point.position.longitude, 5), round(c.accuracy)


def sample() -> None:
    ssid, bssid = _wifi()
    try:
        lat, lon, acc = asyncio.run(_fix())
    except Exception:  # noqa: BLE001  定位服务没开、离线和缓存都没有时取不到，不算错误
        lat = lon = acc = None
    if lat is None and not ssid:
        return  # 什么都没有，不写空记录
    rec = {'src': 'pc', 'ssid': ssid or None, 'bssid': bssid or None}
    if lat is not None:
        rec.update(lat=lat, lon=lon, acc=acc)
    append_jsonl('location', rec)


def run() -> None:
    loop_every(INTERVAL, sample, 'location')


if __name__ == '__main__':
    sample()
