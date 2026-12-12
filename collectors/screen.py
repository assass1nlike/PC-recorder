'''屏幕内容采集：定时截屏，文字优先从窗口的无障碍树读，读不到才用 Windows 自带 OCR 识别，写入 data/screen/YYYY-MM-DD.jsonl，截图存 data/screens/。

所谓“读不到”：应用没开放无障碍接口、界面是自绘的（微信、多数游戏）、文字在图片或视频里。这时退回
截图识别。截图本身每帧都存，不因文字来源而变。

每 CHECK 秒检查一次（超过 IDLE_SLOW 秒无键鼠时放宽到 SLOW 秒），锁屏时不截。每次先把屏幕缩成小灰度图，
与上一张“已记录”的截图比较；变化的像素不到 CHANGE_FRAC，且前台窗口没变，就跳过。比较对象是上一张已记录的，
所以缓慢的累积变化（如一直在打字）最终也会被记录。

每条记录：
  app / title / rect   前台应用、窗口标题、窗口位置（屏幕物理像素）
  img                  截图相对 data/ 的路径（1600 宽 WebP）
  src                  文字的来源，uia 或 ocr
  lines                识别出的全部文字行 [文字, x, y, w, h]，坐标为屏幕物理像素
  new                  相对最近 DEDUP 秒内各截图新出现的行在 lines 中的下标
  prev                 上一屏内容停留的秒数 dur 及其中有键鼠操作的秒数 input（上一屏在此之前一直未变）
前台是隐私窗口或 config.toml [screen] exclude 中的应用时不截图、不识别，只记 app/title 和 excluded。
锁屏或停止时写一条 {"event": "pause"}，同样带 prev，用于结束上一屏的停留时长。

截图按小时分目录（data/screens/日期/小时/），每小时打包上传（见 uploader.py），上传满 KEEP_DAYS 天后从本地删除；
未配置上传仓库时按截图时间算。
依赖：mss、pillow、winrt-Windows.Media.Ocr 等（见 requirements.txt），需要系统装有中文 OCR 语言包。
'''
import asyncio
import re
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import mss
import psutil
import win32api
import win32gui
import win32process
from PIL import Image, ImageChops

from common import CONFIG, DATA, append_jsonl, read_state, stop_event
from pc_state import _idle_seconds, _locked

try:
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter
except ImportError as e:
    raise ImportError('winrt OCR 未安装（pip install winrt-Windows.Media.Ocr 等）') from e

CHECK = 30.0
SLOW = 120.0
IDLE_SLOW = 120.0
CHANGE_FRAC = 0.003   # 缩略图中变化像素的比例阈值
PIX_DIFF = 12         # 灰度差超过此值算像素变化
THUMB = (96, 60)
OCR_WIDTH = 2048
IMG_WIDTH = 1600
IMG_QUALITY = 50
DEDUP = 600.0
KEEP_DAYS = 7
UIA_MIN_CHARS = 40   # 无障碍树里的文字少于这么多，说明这个窗口没开放，改用截图识别
PRIVATE = re.compile(r'Private Browsing|InPrivate|Incognito|隐私浏览|无痕')
EXCLUDE = {a.lower() for a in CONFIG.get('screen', {}).get('exclude', [])}
REPO = CONFIG.get('upload', {}).get('repo', '')
CJK_SPACE = re.compile(r'(?<=[　-鿿＀-￯]) (?=[　-鿿＀-￯])')

_engine = OcrEngine.try_create_from_language(Language('zh-Hans-CN'))
if _engine is None:
    raise ImportError('系统没有中文 OCR 语言包')

from uia_text import text_lines  # noqa: E402  必须放在 OCR 引擎之后：uiautomation 先初始化 COM 的话，进程退出时会崩


def _fg():
    h = win32gui.GetForegroundWindow()
    try:
        app = psutil.Process(win32process.GetWindowThreadProcessId(h)[1]).name()
    except Exception:  # noqa: BLE001
        app = ''
    return h, app, win32gui.GetWindowText(h)


async def _ocr_async(img: Image.Image):
    rgba = img.convert('RGBA')
    w = DataWriter()
    w.write_bytes(rgba.tobytes())
    bmp = SoftwareBitmap.create_copy_from_buffer(w.detach_buffer(), BitmapPixelFormat.RGBA8,
                                                 rgba.width, rgba.height, BitmapAlphaMode.STRAIGHT)
    return await _engine.recognize_async(bmp)


def ocr(img: Image.Image, scale: float) -> list:
    '''返回 [[文字, x, y, w, h]]，坐标换算回原始屏幕像素。'''
    res = asyncio.run(_ocr_async(img))
    out = []
    for line in res.lines:
        text = CJK_SPACE.sub('', line.text).strip()
        if not text:
            continue
        rs = [wd.bounding_rect for wd in line.words]
        x0, y0 = min(r.x for r in rs), min(r.y for r in rs)
        x1, y1 = max(r.x + r.width for r in rs), max(r.y + r.height for r in rs)
        out.append([text] + [round(v * scale) for v in (x0, y0, x1 - x0, y1 - y0)])
    return out


class Screen:
    def __init__(self):
        self.thumb = None        # 上一张已记录截图的缩略图
        self.key = None          # 上一张已记录截图时的 (前台窗口, 标题)
        self.since = None        # 上一屏开始的时间
        self.input_s = 0.0       # 上一屏期间有键鼠操作的秒数
        self.last_check = 0.0
        self.recent = deque()    # (ts, set(文字))
        self.paused = True

    def _prev(self, now):
        if not self.since:
            return None
        dur = now - self.since
        return {'dur': round(dur), 'input': round(min(self.input_s, dur))}

    def pause(self, reason):
        if not self.paused:
            append_jsonl('screen', {'event': 'pause', 'reason': reason, 'prev': self._prev(time.time())})
        self.paused, self.thumb, self.key, self.since = True, None, None, None

    def check(self):
        now = time.time()
        if _locked():
            self.pause('locked')
            return
        idle = _idle_seconds()
        if idle >= IDLE_SLOW and now - self.last_check < SLOW:
            return
        step = now - self.last_check if self.last_check else CHECK
        self.last_check = now
        if self.since and idle < step:  # 这个检查间隔内有过键鼠操作，整段计入（不早于这一屏开始）
            self.input_s += min(step, now - self.since)
        h, app, title = _fg()
        key = (h, title)
        if app.lower() in EXCLUDE or PRIVATE.search(title):
            if key != self.key:
                append_jsonl('screen', {'app': app, 'title': '' if PRIVATE.search(title) else title,
                                        'excluded': True, 'prev': self._prev(now)})
                self.key, self.thumb, self.since, self.input_s, self.paused = key, None, now, 0.0, False
            return
        with mss.MSS() as s:
            g = s.grab(s.monitors[0])
        img = Image.frombytes('RGB', g.size, g.rgb)
        thumb = img.convert('L').resize(THUMB, Image.BILINEAR)
        if self.thumb is not None and key == self.key:
            diff = ImageChops.difference(thumb, self.thumb).point(lambda v: 255 if v > PIX_DIFF else 0)
            if diff.histogram()[255] < CHANGE_FRAC * THUMB[0] * THUMB[1]:
                return
        self.record(now, img, thumb, key, h, app, title)

    def record(self, now, img, thumb, key, h, app, title):
        stamp = datetime.fromtimestamp(now)
        rel = f'screens/{stamp:%Y-%m-%d}/{stamp:%H}/{stamp:%H%M%S}.webp'
        path = DATA / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        img.resize((IMG_WIDTH, round(img.height * IMG_WIDTH / img.width)), Image.LANCZOS).save(
            path, 'WEBP', quality=IMG_QUALITY)
        scale = img.width / max(1, win32api.GetSystemMetrics(0))  # 本进程未声明 DPI 感知，窗口坐标是逻辑像素
        lines = text_lines(h, scale)
        src = 'uia'
        if sum(len(ln[0]) for ln in lines) < UIA_MIN_CHARS:  # 界面没开放无障碍，或文字在图片里
            small = img.resize((OCR_WIDTH, round(img.height * OCR_WIDTH / img.width)), Image.LANCZOS)
            lines = ocr(small, scale)
            src = 'ocr'
        while self.recent and now - self.recent[0][0] > DEDUP:
            self.recent.popleft()
        seen = set().union(*(s for _, s in self.recent)) if self.recent else set()
        new = [i for i, ln in enumerate(lines) if ln[0] not in seen]
        self.recent.append((now, {ln[0] for ln in lines}))
        try:
            rect = [round(v * scale) for v in win32gui.GetWindowRect(h)]
        except Exception:  # noqa: BLE001
            rect = None
        append_jsonl('screen', {'app': app, 'title': title, 'rect': rect, 'img': rel, 'src': src,
                                'lines': lines, 'new': new, 'prev': self._prev(now)})
        self.thumb, self.key, self.since, self.input_s, self.paused = thumb, key, now, 0.0, False


def cleanup() -> None:
    '''删除上传满 KEEP_DAYS 天的小时目录（上传后又有新截图的不删，等下次上传），以及空的日期目录。'''
    base = DATA / 'screens'
    if not base.exists():
        return
    up = read_state('uploader')
    cut = time.time() - KEEP_DAYS * 86400
    for d in base.glob('????-??-??/??'):
        files = list(d.glob('*.webp'))
        if REPO:
            v = up.get(f'screens/{d.parent.name}/{d.name}.tar')
            done = v and len(v) > 2 and v[2] < cut and v[0] == len(files)
        else:
            done = files and max(f.stat().st_mtime for f in files) < cut
        if done:
            for f in files:
                f.unlink(missing_ok=True)
            if not any(d.iterdir()):
                d.rmdir()
    for d in base.iterdir():
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()


def run() -> None:
    sc = Screen()
    last_clean = 0.0
    while not stop_event.is_set():
        t0 = time.time()
        try:
            sc.check()
            if t0 - last_clean > 3600:
                cleanup()
                last_clean = t0
        except Exception as e:  # noqa: BLE001
            append_jsonl('errors', {'collector': 'screen', 'error': repr(e)})
        stop_event.wait(max(1.0, CHECK - (time.time() - t0)))
    sc.pause('stop')


if __name__ == '__main__':
    sc = Screen()
    t = time.time()
    sc.check()
    print('first check', round(time.time() - t, 2), 's')
    sc.last_check = 0
    sc.check()
    import json
    rows = (DATA / 'screen' / f'{datetime.now():%Y-%m-%d}.jsonl').read_text(encoding='utf-8').splitlines()
    r = json.loads(rows[-1])
    print(len(rows), r['app'], r['title'][:60], r['rect'], r['img'], len(r['lines']), 'lines', len(r['new']), 'new')
    print([ln[0] for ln in r['lines'][:15]])
