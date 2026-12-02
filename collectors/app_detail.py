'''前台应用的应用内信息（窗口标题之外），通过 Windows UI Automation 读取界面元素。

- PXCEditor：当前页码；换页时记录页面开头的一段文字。
- claude.exe（Claude 桌面端）：当前会话或对话的标题、Claude/Code 模式。
- Feishu.exe：当前所在模块（消息、云文档、日历等）。
- QQ.exe：能读到会话名时记录。

只看前台窗口、未锁屏且 2 分钟内有键鼠时才读；内容变化时才写一条，类别 app_detail。
Chromium 内核的应用要先收到无障碍查询才会开放网页内容，所以对它们的渲染窗口发 WM_GETOBJECT 唤醒。
'''
import ctypes
import re
import time

import psutil
import uiautomation as auto
import win32gui
import win32process

from common import append_jsonl, loop_every
from pc_state import _idle_seconds, _locked

SAMPLE = 5.0
ACTIVE_WITHIN = 120.0
PAGE_TEXT = 300  # 换页时记录的页面文字上限
_last = {}       # app -> 上次记录的内容
_poked = {}      # hwnd -> 上次唤醒时间


def _fg():
    h = win32gui.GetForegroundWindow()
    try:
        name = psutil.Process(win32process.GetWindowThreadProcessId(h)[1]).name()
    except Exception:  # noqa: BLE001
        return None, None, ''
    return name, h, win32gui.GetWindowText(h)


def _poke(h):
    '''每 10 分钟给 Chromium 渲染窗口发一次 WM_GETOBJECT，让其开放无障碍树。'''
    if time.time() - _poked.get(h, 0) < 600:
        return
    _poked[h] = time.time()
    kids = []
    win32gui.EnumChildWindows(h, lambda c, _: kids.append(c), None)
    for c in kids:
        if win32gui.GetClassName(c) == 'Chrome_RenderWidgetHostHWND':
            ctypes.windll.user32.SendMessageW(c, 0x003D, 0, -25)


def _find(root, depth, pred, limit=3000):
    '''广度优先找第一个满足 pred 的元素。'''
    q, n = [(root, 0)], 0
    while q and n < limit:
        c, d = q.pop(0)
        n += 1
        if d and pred(c):
            return c
        if d < depth:
            try:
                q += [(k, d + 1) for k in c.GetChildren()]
            except Exception:  # noqa: BLE001
                pass
    return None


def _pdf(root, title):
    page = _find(root, 25, lambda c: c.AutomationId == 'cmd.view.pageNumber@')
    if page is None:
        return None
    try:
        p = page.GetValuePattern().Value
    except Exception:  # noqa: BLE001
        return None
    doc = re.sub(r' - PDF-XChange Editor$', '', title)
    return {'doc': doc, 'page': p}


def _pdf_text(root):
    '''页面上的文字在 pagesView 下的一组 EditControl 里。'''
    view = _find(root, 20, lambda c: c.AutomationId == 'pagesView@')
    if view is None:
        return ''
    parts = []

    def walk(c, d):
        if d > 6 or sum(map(len, parts)) > PAGE_TEXT:
            return
        for k in c.GetChildren():
            if k.ControlTypeName == 'EditControl':
                try:
                    v = (k.GetValuePattern().Value or '').strip()
                except Exception:  # noqa: BLE001
                    v = ''
                if len(v) > 3:
                    parts.append(re.sub(r'\s+', ' ', v))
            walk(k, d + 1)
    try:
        walk(view, 0)
    except Exception:  # noqa: BLE001
        pass
    return ' | '.join(parts)[:PAGE_TEXT]


def _state(c):
    try:
        return int(c.GetLegacyIAccessiblePattern().State)
    except Exception:  # noqa: BLE001
        return 0


def _claude(root, title):
    '''当前会话名取自标题栏的“…, rename session”按钮；模式取选中（STATE_CHECKED=0x10）的 Claude/Code 单选框。'''
    btn = _find(root, 30, lambda c: c.ControlTypeName == 'ButtonControl' and (c.Name or '').endswith(', rename session'))
    if btn is None:
        return None
    mode = _find(root, 30, lambda c: c.ControlTypeName == 'RadioButtonControl' and _state(c) & 0x10)
    return {'title': btn.Name[:-len(', rename session')], 'mode': mode.Name.lower() if mode is not None else ''}


def _feishu(root, title):
    tab = _find(root, 16, lambda c: c.ControlTypeName == 'TabItemControl' and _selected(c))
    return {'module': tab.Name} if tab is not None else None


def _selected(c):
    try:
        return bool(c.GetSelectionItemPattern().IsSelected)
    except Exception:  # noqa: BLE001
        return False


def _qq(root, title):
    '''QQ 的聊天区标题；目前 QQ 只开放了框架，读不到时返回 None。'''
    lst = _find(root, 30, lambda c: c.ControlTypeName in ('HeaderControl', 'TitleBarControl') and c.Name and c.Name != 'QQ')
    return {'chat': lst.Name} if lst is not None else None


READERS = {'PXCEditor.exe': _pdf, 'claude.exe': _claude, 'Feishu.exe': _feishu, 'QQ.exe': _qq}
CHROMIUM = {'claude.exe', 'Feishu.exe', 'QQ.exe'}


def sample() -> None:
    if _locked() or _idle_seconds() >= ACTIVE_WITHIN:
        return
    app, h, title = _fg()
    if app not in READERS:
        return
    if app in CHROMIUM:
        _poke(h)
    try:
        root = auto.ControlFromHandle(h)
        info = READERS[app](root, title)
    except Exception:  # noqa: BLE001
        return
    if not info or info == _last.get(app):
        return
    if app == 'PXCEditor.exe':
        info_text = _pdf_text(root)
        _last[app] = dict(info)
        info['text'] = info_text
    else:
        _last[app] = info
    append_jsonl('app_detail', {'app': app, **info})


def run() -> None:
    with auto.UIAutomationInitializerInThread():
        loop_every(SAMPLE, sample, 'app_detail')


if __name__ == '__main__':
    with auto.UIAutomationInitializerInThread():
        sample()
