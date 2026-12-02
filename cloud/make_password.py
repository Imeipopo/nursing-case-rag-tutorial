"""設定雲端版的登入帳號密碼（第 10 章）。密碼只存「雜湊」，Cloudflare 上看不到原本的密碼。

用法（在 cloud/ 資料夾裡）：
    python make_password.py 帳號
然後照畫面輸入兩次密碼。
"""

import base64
import getpass
import hashlib
import os
import subprocess
import sys

ITERATIONS = 100_000   # Cloudflare Workers 的 PBKDF2 最多只接受 10 萬次


def make_hash(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2${ITERATIONS}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def put_secret(name: str, value: str) -> None:
    subprocess.run(["npx", "wrangler", "secret", "put", name], input=value, text=True, check=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("用法：python make_password.py 帳號")
    password = getpass.getpass("密碼（至少 12 個字）：")
    if len(password) < 12:
        sys.exit("密碼太短，至少 12 個字")
    if getpass.getpass("再輸入一次：") != password:
        sys.exit("兩次密碼不一樣")
    put_secret("LOGIN_USER", sys.argv[1])
    put_secret("LOGIN_PASS_HASH", make_hash(password))
    print("帳號密碼已設定好")
