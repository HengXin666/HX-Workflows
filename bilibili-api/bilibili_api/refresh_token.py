"""Daily token keep-alive: refresh, and fail the job when the stored token no longer logs in"""

import sys

import httpx

from bilibili_api._core import where
from bilibili_api.bili_token import BiliTokenManager


def _days(seconds: int | None) -> str:
    return "未知" if seconds is None else f"{seconds / 86400:.1f} 天"


def main() -> int:
    """Network errors count like refusals: the job fails only when the stored token no longer logs in, and says where"""
    try:
        return _keep_alive()
    except httpx.HTTPError as e:
        print(f"❌ 连不上 B 站, 无法确认 token 是否仍能登录: {where(e)}", flush=True)
        return 1


def _keep_alive() -> int:
    mgr = BiliTokenManager(auto_refresh_days=0)
    try:
        t = mgr.get_token()
    except (RuntimeError, httpx.HTTPError) as e:
        if not mgr.is_logged_in():
            print(f"❌ 读取 Token 失败: {where(e)}")
            return 1
        print(f"⚠️ 自动刷新失败, 现有 token 仍能登录, 保留: {where(e)}")
        return 0

    print(f"👤 {t['uname']} (UID: {t['mid']})")
    print(f"⏳ 刷新前剩余: {_days(mgr.remaining_seconds())}")

    try:
        mgr.refresh()
    except (RuntimeError, httpx.HTTPError) as e:
        # the refresh POST is not retried: B 站 may already have rotated the token when the answer times out
        if mgr.is_logged_in():
            print(f"⚠️ 刷新失败, 现有 token 仍能登录, 保留, 明天再刷: {where(e)}")
            return 0
        print(f"❌ 刷新失败且现有 token 已无法登录, 需要重新扫码 (uv run python upload_token.py): {where(e)}")
        return 1

    print(f"✅ 刷新成功, 剩余: {_days(mgr.remaining_seconds())}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
