"""Fetch watch history pages from bilibili and persist the ledger in __HX-Data__"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import httpx

from .._core import BiliSigner
from ..bili_token import DATA_REPO
from .models import Ledger, WatchSample

HISTORY_URL = "https://api.bilibili.com/x/web-interface/history/cursor"
LEDGER_BRANCH = "bilibili-history"
LEDGER_KEY = "ledger.json"
OVERLAP_SECONDS = 3600
MAX_PAGES = 80


def fetch_history(client: httpx.Client, access_key: str, since: int) -> Iterator[dict[str, Any]]:
    """Newest first, stopping once a page reaches rows older than since"""
    signer = BiliSigner()
    cursor: dict[str, Any] = {}
    for _ in range(MAX_PAGES):
        params = {"access_key": access_key, "ps": "30", **cursor}
        data = client.get(HISTORY_URL, params=signer.sign(params)).json()
        if data.get("code") != 0:
            raise RuntimeError(f"读取 B 站历史失败: {data.get('code')} {data.get('message')}")
        rows = data["data"].get("list") or []
        yield from rows
        if not rows or rows[-1].get("view_at", 0) < since:
            return
        c = data["data"]["cursor"]
        cursor = {"max": c["max"], "view_at": c["view_at"], "business": c["business"]}
    print(f"⚠️ 历史读到 {MAX_PAGES} 页上限, 更早的记录这次没读")


def collect(ledger: Ledger, rows: Iterator[dict[str, Any]], keep: Callable[[WatchSample], bool]) -> int:
    """Add rows that keep() accepts; returns how many history rows were read"""
    count = 0
    for row in rows:
        count += 1
        ledger.high_water = max(ledger.high_water, int(row.get("view_at") or 0))
        sample = WatchSample.from_history(row)
        if sample and keep(sample):
            ledger.add(sample)
    return count


def _cleanup(db) -> None:
    try:
        db.cleanup()
    except PermissionError:
        pass  # Windows keeps .git files locked; the data is already read or pushed


class LedgerStore:
    def __init__(self, repo: str = DATA_REPO, branch: str = LEDGER_BRANCH) -> None:
        self._repo = repo
        self._branch = branch

    def load(self) -> Ledger:
        from hx_git_db import make_database

        db = make_database(self._repo, self._branch, only=True)
        try:
            with db.open(LEDGER_KEY) as f:
                return Ledger.from_json(f.read_json() or {})
        finally:
            _cleanup(db)

    def save(self, ledger: Ledger) -> None:
        from hx_git_db import make_database

        db = make_database(self._repo, self._branch, only=True)
        try:
            with db.open(LEDGER_KEY) as f:
                f.write_json(ledger.to_json())
            db.push("chore: 更新 B 站观看进度")
        finally:
            _cleanup(db)
