'''位置卡片的底图：按天算出需要的 OSM 瓦片，缺的拉一次存到 data/tiles/，之后离线用。

只在本机缓存给仪表盘看。瓦片文件在 data/ 下，不进 git。
'''
import math
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / 'data' / 'tiles'
TILE = 256
MAX_TILES = 40          # 一天的图最多下多少张，超了就降一级缩放
MIN_SPAN_M = 800.0      # 缩放到最近时，画面宽度至少覆盖这么多米，免得放大地到街道太细
MAX_Z = 17
MIN_INTERVAL = 0.15    # 两次请求之间的最短间隔，别对公共瓦片服务器连发
_last = 0.0
# 用 FOSSGIS 的德国镜像：官方 tile.openstreetmap.org 对我们的 UA 直接返回 403 占位图，
# 这个镜像的瓦片带中文地名，个人低频使用没被挡
URL = 'https://tile.openstreetmap.de/{z}/{x}/{y}.png'
# 瓦片服务都要求 UA 里能识别出应用、能联系到人
UA = 'assassin-exp/1.0 (personal offline dashboard; +https://github.com/assass1nlike/PC-recorder)'


def merc_y(lat: float) -> float:
    '''Web Mercator 的纵向坐标，单位是「瓦片数」，范围 0~1。'''
    s = math.sin(math.radians(lat))
    return 0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)


def tile_of(lat: float, lon: float, z: int):
    n = 1 << z
    return (lon + 180.0) / 360.0 * n, merc_y(lat) * n


def zoom(lats, lons, width: int, height: int) -> int:
    '''选一个能把当天所有点放进 width×height 画布的最大缩放级别。'''
    lat0 = sum(lats) / len(lats)
    mpp1 = 156543.03392 * math.cos(math.radians(lat0))   # z=0 时每像素多少米
    z = MAX_Z
    while z > 1 and width * mpp1 / (1 << z) < MIN_SPAN_M:
        z -= 1
    while z > 1:
        xs = [tile_of(lat, lon, z)[0] for lat, lon in zip(lats, lons)]
        ys = [tile_of(lat, lon, z)[1] for lat, lon in zip(lats, lons)]
        w = (max(xs) - min(xs)) * TILE
        h = (max(ys) - min(ys)) * TILE
        if w <= width and h <= height:
            break
        z -= 1
    return z


def _fetch(z: int, x: int, y: int) -> bool:
    global _last
    f = CACHE / str(z) / str(x) / f'{y}.png'
    if f.exists() and f.stat().st_size > 0:
        return True
    f.parent.mkdir(parents=True, exist_ok=True)
    wait = MIN_INTERVAL - (time.time() - _last)
    if wait > 0:
        time.sleep(wait)
    _last = time.time()
    req = urllib.request.Request(URL.format(z=z, x=x, y=y), headers={'User-Agent': UA})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            blob = r.read()
    except (urllib.error.URLError, OSError, TimeoutError):
        return False
    if not blob:
        return False
    tmp = f.with_suffix('.tmp')
    tmp.write_bytes(blob)
    tmp.replace(f)
    return True


def ensure(lats, lons, width: int, height: int):
    '''返回 (缩放级别, 本地已有的瓦片列表)。列表每项是 [x, y]，坐标在那一级缩放上。

    取瓦片时按画布尺寸铺满（页面把点的外接矩形放在画布中央），否则图上只有中间一小块有底图。
    联网失败时只是缺瓦片，返回空列表，页面回退到无底图。
    '''
    z = zoom(lats, lons, width, height)
    while z > 1:
        xs = [tile_of(lat, lon, z)[0] * TILE for lat, lon in zip(lats, lons)]
        ys = [tile_of(lat, lon, z)[1] * TILE for lat, lon in zip(lats, lons)]
        cx = (min(xs) + max(xs)) / 2
        cy = (min(ys) + max(ys)) / 2
        x0, x1 = int((cx - width / 2) // TILE), int((cx + width / 2) // TILE)
        y0, y1 = int((cy - height / 2) // TILE), int((cy + height / 2) // TILE)
        if (x1 - x0 + 1) * (y1 - y0 + 1) <= MAX_TILES:
            break
        z -= 1
    have = []
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            if _fetch(z, x, y):
                have.append([x, y])
    return z, have
