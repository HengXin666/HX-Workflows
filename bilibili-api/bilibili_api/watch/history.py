"""Fetch watch history pages from bilibili and persist the ledger in __HX-Data__"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import replace
from typing import Any

import httpx

from .._core import BiliSigner, send_with_retry
from ..bili_token import DATA_REPO
from .models import LEDGER_VERSION, Ledger, WatchSample

HISTORY_URL = "https://api.bilibili.com/x/web-interface/history/cursor"
LEDGER_BRANCH = "bilibili-history"
LEDGER_KEY = "ledger.json"
OVERLAP_SECONDS = 3600
BACKFILL_SECONDS = 7 * 86400
MAX_PAGES = 80


def history_since(ledger: Ledger) -> int:
    """A ledger from before idle_before existed reads a week back once, so recent official rows get it too"""
    return ledger.high_water - (OVERLAP_SECONDS if ledger.version >= LEDGER_VERSION else BACKFILL_SECONDS)


def fetch_history(client: httpx.Client, access_key: str, since: int) -> Iterator[dict[str, Any]]:
    """Newest first, stopping once a page reaches rows older than since; each page is retried on timeouts, 429 and 5xx"""
    signer = BiliSigner()
    cursor: dict[str, Any] = {}
    for _ in range(MAX_PAGES):
        params = {"access_key": access_key, "ps": "30", **cursor}
        resp = send_with_retry(client, "GET", HISTORY_URL, params=signer.sign(params))
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") != 0:
            raise RuntimeError(f"读取 B 站历史失败: {data.get('code')} {data.get('message')}")
        rows = data["data"].get("list") or []
        yield from rows
        if not rows or rows[-1].get("view_at", 0) < since:
            return
        c = data["data"]["cursor"]
        cursor = {"max": c["max"], "view_at": c["view_at"], "business": c["business"]}
    print(f"⚠️ 历史读到 {MAX_PAGES} 页上限, 更早的记录这次没读")


def _idle_before(sample: WatchSample, others: list[int]) -> int:
    start = sample.view_at - sample.progress
    return start - max((t for t in others if t < start), default=start)


def collect(ledger: Ledger, rows: Iterable[dict[str, Any]], keep: Callable[[WatchSample], bool]) -> int:
    """Add rows that keep() accepts, with the quiet time before each taken from every row read; returns how many rows were read"""
    rows = list(rows)
    times = [int(row.get("view_at") or 0) for row in rows]
    ledger.high_water = max([ledger.high_water, *times])
    for i, row in enumerate(rows):
        sample = WatchSample.from_history(row)
        if sample and keep(sample):
            ledger.add(replace(sample, idle_before=_idle_before(sample, times[:i] + times[i + 1 :])))
    return len(rows)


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
