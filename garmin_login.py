"""一次性 Garmin Connect 登录，把 token 存到 data/_state/garmin_tokens/。

用法：
    .venv/Scripts/python garmin_login.py

需要在终端中运行（会提示输入邮箱、密码，以及可能的 MFA 验证码）。
完成后采集器（collectors/garmin_sync.py）就能静默使用这份 token 了。
"""
import getpass
import sys
from pathlib import Path

try:
    from garminconnect import Garmin
except ImportError:
    sys.exit("请先安装: .venv/Scripts/pip install garminconnect")

ROOT = Path(__file__).resolve().parent
TOKEN_DIR = ROOT / "data" / "_state" / "garmin_tokens"
TOKEN_DIR.mkdir(parents=True, exist_ok=True)

email = input("Garmin Connect 邮箱: ").strip()
password = getpass.getpass("密码（不显示）: ")

api = Garmin(email=email, password=password, is_cn=True)
try:
    api.login(tokenstore=str(TOKEN_DIR))
except Exception as e:
    # 若启用了 MFA，garminconnect 会抛异常并在控制台提示
    print(f"首次登录异常（若有 MFA，请按提示输入验证码后重试）: {e}")
    sys.exit(1)

print(f"登录成功，token 已存入 {TOKEN_DIR}")
print("之后采集器会自动使用这份 token，无需再次登录。")
