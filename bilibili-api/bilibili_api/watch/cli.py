"""bilibili-watch-sync: history -> ledger -> bgm episodes -> confirmation issue in HXLoLi-ANiMe"""

from __future__ import annotations

import argparse
import sys

import httpx

from .._core import make_client
from ..bili_token import BiliTokenManager
from ..github import GitHub
from .candidates import build_candidates
from .config import load_config
from .history import OVERLAP_SECONDS, LedgerStore, collect, fetch_history
from .matching import BgmClient, BgmProgress, Catalog
from .meta import VideoNames
from .publish import dismissed_keys, publish, read_archive, seen_unmatched
from .titles import parse_episode

RECORD_URL = "https://raw.githubusercontent.com/HengXin666/HXLoLi-ANiMe/main/data/ANiMeRecord.json"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把 B 站观看历史同步成 HXLoLi-ANiMe 的确认 issue")
    parser.add_argument("--dry-run", action="store_true", help="只打印 issue 正文, 不写 issue 也不保存进度")
    parser.add_argument("--record-url", default=RECORD_URL)
    args = parser.parse_args(argv)

    config = load_config()
    token = BiliTokenManager(auto_refresh_days=0).get_token()
    store = LedgerStore()
    ledger = store.load()
    record = httpx.get(args.record_url, timeout=120, follow_redirects=True).raise_for_status().json()
    gh = GitHub.from_env("ANIME_GITHUB_TOKEN")
    archive = read_archive(gh)
    decided = set(archive.keys | dismissed_keys(gh))
    bgm = BgmClient()
    progress = BgmProgress(bgm, config.bgm_username, set(archive.confirmed))
    catalog = Catalog(record, bgm, config.aliases)
    with make_client() as client:
        rows = fetch_history(client, token["access_token"], ledger.high_water - OVERLAP_SECONDS)
        read = collect(ledger, rows, lambda s: parse_episode(s, config) is not None)
        print(f"读取历史 {read} 条, 进度表 {len(ledger.samples)} 条")
        names = VideoNames(client, ledger.video_names)
        report = build_candidates(ledger.samples.values(), catalog, config, decided, progress, names)
    if not args.dry_run:
        store.save(ledger)
    print(f"候选 {len(report.candidates)} 集, 已计入 {len(report.settled)} 集, 未匹配 {len(report.unmatched)} 个")
    seen = seen_unmatched(gh)
    shown = [
        u
        for u in report.unmatched
        if u.seconds >= config.thresholds.unmatched_min_seconds and (u.video, u.page) not in seen
    ]
    result = publish(gh, report.candidates, args.dry_run, frozenset(decided) | report.settled, unmatched=shown)
    print(f"确认 issue: {result.action} {result.title}" + (f" #{result.number}" if result.number else ""))
    if args.dry_run:
        for u in report.unmatched:
            print(f"未匹配: {u.name} 第{u.number}话 ({u.title})")
        print("\n" + result.body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
