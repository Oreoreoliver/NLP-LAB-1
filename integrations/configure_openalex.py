"""Configure or check the OpenAlex credential used by DSH's local MCP server."""
import argparse
from getpass import getpass, GetPassWarning
import os
from pathlib import Path
import sys
import warnings

from dotenv import dotenv_values, set_key
import requests


ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
NAME = "OPENALEX_API_KEY"


def file_key():
    return (dotenv_values(ENV_FILE, interpolate=False, encoding="utf-8-sig").get(NAME) or "").strip()


def load_mcp_key():
    if not os.environ.get(NAME, "").strip() and (key := file_key()):
        os.environ[NAME] = key


def budget(key):
    if not key:
        raise SystemExit("未配置 OpenAlex 密钥。请运行 integrations/configure_openalex.py。")
    # The endpoint echoes part of the credential. Never log the body, exception or URL.
    try:
        response = requests.get("https://api.openalex.org/rate-limit", params={"api_key": key},
                                timeout=15, allow_redirects=False)
        if response.status_code != 200:
            raise SystemExit(f"OpenAlex 额度检查失败，HTTP {response.status_code}。")
        quota = response.json()["rate_limit"]
        remaining = float(quota["daily_remaining_usd"])
        prepaid = float(quota.get("prepaid_balance_usd") or 0)
    except (requests.RequestException, TypeError, KeyError, ValueError):
        raise SystemExit("无法检查 OpenAlex 额度，请检查网络或稍后重试。") from None
    print(f"OpenAlex 身份验证通过，今日剩余额度 ${remaining:.4f}。")
    return remaining > 0 or prepaid > 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="仅核查项目 .env 中的密钥和余额")
    mode.add_argument("--from-env", action="store_true", help="将当前终端的密钥验证后写入本地 .env")
    args = parser.parse_args()
    if args.check:
        key = file_key()
    elif args.from_env:
        key = os.environ.get(NAME, "").strip()
    else:
        if not sys.stdin.isatty():
            raise SystemExit("请在自己的交互终端中运行，禁止通过命令参数或管道传入密钥。")
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            try:
                key = getpass("OpenAlex API Key（隐藏输入，仅保存至本项目 .env）: ").strip()
            except GetPassWarning:
                raise SystemExit("当前终端不支持隐藏输入，已取消。") from None
    if any(c.isspace() for c in key):
        raise SystemExit("密钥不能含空白字符。")
    available = budget(key)
    if not args.check:
        if ENV_FILE.is_symlink():
            raise SystemExit("请使用项目目录内的普通 .env 文件。")
        set_key(ENV_FILE, NAME, key, quote_mode="always")
        if file_key() != key:
            raise SystemExit("未能确认本地配置，检查 .env 是否有重复定义。")
        print("已保存到 Git 忽略的项目 .env。下次启动 MCP 时生效。")
    if not available:
        raise SystemExit("OpenAlex 额度已用完，请等额度恢复后再继续。")


if __name__ == "__main__":
    main()
