'''本地查看仪表盘：在 127.0.0.1:8765 上提供 dashboard/ 的静态页面，并把 /screens/ 映射到 data/screens/（截图）。

用法：.venv/Scripts/python dashboard/serve.py [端口]，然后打开 http://127.0.0.1:8765/
只监听本机。data/ 下除截图外的内容不对外提供。
'''
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCREENS = HERE.parent / 'data' / 'screens'


class Handler(SimpleHTTPRequestHandler):
    def translate_path(self, path):
        p = path.split('?', 1)[0].split('#', 1)[0]
        if p.startswith('/screens/'):
            f = (SCREENS / p[len('/screens/'):]).resolve()
            return str(f) if SCREENS.resolve() in f.parents else str(SCREENS / '_')
        return super().translate_path(path)

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        super().end_headers()

    def log_message(self, *args):
        pass


if __name__ == '__main__':
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    ThreadingHTTPServer(('127.0.0.1', port), partial(Handler, directory=str(HERE))).serve_forever()
