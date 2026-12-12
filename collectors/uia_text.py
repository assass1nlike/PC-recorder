'''从前台窗口的 UI Automation 无障碍树里读可见文字，供 screen.py 优先使用。

只要应用开放了无障碍接口，这里拿到的文字就是控件自报的原值，比截图识别准确得多，也不受分辨率、
深色主题和字体影响。读不到时才由调用方退回 OCR：应用关掉无障碍、自绘界面（微信、多数游戏）、
图片和视频里的文字都属于这类。

返回的每行与 OCR 同形：[文字, x, y, w, h]。坐标按调用方给的缩放比例换算成屏幕物理像素
（本进程未声明 DPI 感知，UIA 返回的是逻辑像素）。
'''
import ctypes
import re
import time
import unicodedata

import uiautomation as auto
import win32gui

MAX_NODES = 4000     # 浏览器页面常有几千个节点，超过就停
BUDGET = 2.5         # 秒
MAX_CHARS = 8000
MAX_LINES = 400
MAX_DEPTH = 40

# 会带文字的无障碍控件类型；容器类（Pane、Group、Window）的名字通常是子元素的重复，不要
TEXT_TYPES = {
    'TextControl', 'ButtonControl', 'EditControl', 'DocumentControl', 'HyperlinkControl',
    'ImageControl', 'ListItemControl', 'TreeItemControl', 'DataItemControl', 'MenuItemControl',
    'TabItemControl', 'HeaderItemControl', 'CheckBoxControl', 'RadioButtonControl',
    'ComboBoxControl', 'SplitButtonControl', 'SpinnerControl',
}
JUNK_CAT = {'Co', 'Cf', 'Cc'}   # 图标字体的私用区、零宽与格式字符、控制字符
SPACE = re.compile(r'\s+')

_poked = {}


def poke(hwnd):
    '''Chromium/Electron 应用默认不建无障碍树，给它发一次 WM_GETOBJECT 唤醒，10 分钟内不重复。'''
    now = time.time()
    if now - _poked.get(hwnd, 0) < 600:
        return
    _poked[hwnd] = now
    kids = []
    try:
        win32gui.EnumChildWindows(hwnd, lambda c, _: kids.append(c), None)
    except Exception:  # noqa: BLE001
        return
    for c in kids:
        try:
            if win32gui.GetClassName(c) == 'Chrome_RenderWidgetHostHWND':
                ctypes.windll.user32.SendMessageW(c, 0x003D, 0, -25)
        except Exception:  # noqa: BLE001
            pass


def _wide(ch):
    return unicodedata.east_asian_width(ch) in 'WF'


def _clean(t):
    return SPACE.sub(' ', ''.join(' ' if unicodedata.category(c) in JUNK_CAT else c for c in t)).strip()


def _join(a, b):
    return a + b if a and b and _wide(a[-1]) and _wide(b[0]) else f'{a} {b}'


def _frags(hwnd):
    '''深度优先遍历，返回 [(left, top, right, bottom, text)]，坐标是逻辑像素。'''
    try:
        root = auto.ControlFromHandle(hwnd)
    except Exception:  # noqa: BLE001
        return []
    if root is None:
        return []
    try:
        wr = root.BoundingRectangle
        x0, y0, x1, y1 = wr.left, wr.top, wr.right, wr.bottom
    except Exception:  # noqa: BLE001
        return []
    out = []
    stack = [(root, 0, '')]
    nodes = 0
    t0 = time.time()
    while stack:
        if nodes >= MAX_NODES or (nodes & 63) == 0 and time.time() - t0 > BUDGET:
            break
        c, d, parent = stack.pop()
        nodes += 1
        try:
            name = _clean(c.Name or '')
            ct = c.ControlTypeName
        except Exception:  # noqa: BLE001
            continue
        if name and name != parent and ct in TEXT_TYPES:
            try:
                r = c.BoundingRectangle
                if r.right <= r.left or r.bottom <= r.top:
                    raise ValueError
                if r.left >= x1 or r.right <= x0 or r.top >= y1 or r.bottom <= y0:
                    raise ValueError
                out.append((r.left, r.top, r.right, r.bottom, name))
                parent = name
            except Exception:  # noqa: BLE001
                pass
        if d < MAX_DEPTH:
            try:
                stack += [(k, d + 1, parent) for k in c.GetChildren()]
            except Exception:  # noqa: BLE001
                pass
    # 铺满整个窗口的容器，名字是整块区域的总称，会把别的行挤成一行，只留它里面的具体文字
    area = max(1, (x1 - x0) * (y1 - y0))
    small = [f for f in out if (f[2] - f[0]) * (f[3] - f[1]) <= 0.6 * area]
    return small if small else out


def _rows(frags):
    '''把同一视觉行上的碎片并成一行：纵向重叠过半、且高度相近才归并，行内按横向位置拼接。

    跨度很大的容器（整个页面、整块区域）高度和普通文字行差一个量级，不能让它把整页并成一行。
    '''
    rows = []           # [top, bottom, [(left, right, text)]]
    for left, top, right, bottom, text in sorted(frags, key=lambda f: f[1]):
        h = bottom - top
        for row in reversed(rows):
            rh = row[1] - row[0]
            if rh < h * 0.5 or rh > h * 2:
                continue
            if min(row[1], bottom) - max(row[0], top) > 0.5 * min(h, rh):
                # 父子元素常在同一位置报同一段文字，只留一份
                if not any(p[2] == text and abs(p[0] - left) < 8 for p in row[2]):
                    row[2].append((left, right, text))
                break
        else:
            rows.append([top, bottom, [(left, right, text)]])
    return sorted(rows, key=lambda r: r[0])


def text_lines(hwnd, scale=1.0):
    '''返回前台窗口的可见文字 [[文字, x, y, w, h]]，坐标乘 scale 换成屏幕物理像素。'''
    poke(hwnd)
    lines, total = [], 0
    for top, bottom, parts in _rows(_frags(hwnd)):
        parts.sort(key=lambda p: p[0])
        text = parts[0][2]
        for p in parts[1:]:
            text = _join(text, p[2])
        if not text:
            continue
        total += len(text)
        if total > MAX_CHARS:
            break
        left, right = parts[0][0], max(p[1] for p in parts)
        lines.append([text] + [round(v * scale) for v in (left, top, right - left, bottom - top)])
        if len(lines) >= MAX_LINES:
            break
    return lines
