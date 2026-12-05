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


def _qq_popup_chats():
    '''枚举 QQ 进程所有顶层窗口，返回标题不是 "QQ" 的独立聊天/资料窗口名列表。'''
    import ctypes.wintypes as wt
    user32 = ctypes.windll.user32
    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    qq_pids = {p.pid for p in psutil.process_iter(['pid', 'name'])
               if (p.info.get('name') or '').lower().startswith('qq')}
    skip = {'QQ', 'QQKit', 'QQEX', '资料卡', ''}
    chats = []

    def cb(hwnd, _):
        pid = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in qq_pids:
            return True
        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls_buf, 256)
        if cls_buf.value != 'Chrome_WidgetWin_1':
            return True
        t_buf = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, t_buf, 512)
        t = t_buf.value.strip()
        if t and t not in skip:
            chats.append(t)
        return True

    user32.EnumWindows(EnumWindowsProc(cb), 0)
    return chats


def _qq_recent_media(max_lines=200):
    '''从 qqkit 当日日志里提取最近查看的图片/文件路径（取最新一条）。日志目录从 config.toml [qq] log_dir 读取。'''
    import pathlib, re as _re, datetime
    from common import CONFIG
    log_dir = CONFIG.get('qq', {}).get('log_dir', '')
    if not log_dir:
        return None
    logdir = pathlib.Path(log_dir)
    if not logdir.exists():
        return None
    today = datetime.date.today().strftime('%Y-%m-%d')
    log = logdir / f'qq-kit_{today}.log'
    if not log.exists():
        return None
    try:
        lines = log.read_text(encoding='utf-8', errors='ignore').splitlines()
    except OSError:
        return None
    pat = _re.compile(r'\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\.\d+\]\[INFO\]\[ViewerModule\] open .* path=(.+)$')
    last = None
    for line in lines[-max_lines:]:
        m = pat.search(line)
        if m:
            last = m
    if last is None:
        return None
    try:
        ts = datetime.datetime.strptime(last.group(1), '%Y-%m-%d %H:%M:%S')
    except ValueError:
        return None
    if (datetime.datetime.now() - ts).total_seconds() > 600:
        return None
    return {'ts': last.group(1), 'path': last.group(2)}


def _qq(root, title):
    '''QQ 信息：独立聊天弹出窗标题 + 最近查看的媒体文件。QQ NT 无障碍树不开放，主窗口读不到内容。'''
    result = {}
    chats = _qq_popup_chats()
    if chats:
        result['chats'] = chats
    media = _qq_recent_media()
    if media:
        result['last_media'] = media
    return result if result else None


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
