"""bilibili-watch-sync: history -> ledger -> bgm episodes -> confirmation issue in HXLoLi-ANiMe"""

from __future__ import annotations

import argparse
import sys
import time
import traceback

import httpx

from .._core import make_client, send_with_retry, where
from ..bili_token import BiliTokenManager
from ..github import GitHub
from .candidates import build_candidates, episode_like
from .config import load_config
from .history import LedgerStore, collect, fetch_history, history_since
from .matching import BgmClient, BgmProgress, Catalog
from .meta import VideoNames
from .publish import dismissed_keys, publish, read_archive, seen_unmatched
from .titles import parse_episode

# every 2 hours, so 6 runs in a row is about 12 hours of bgm being down
BGM_DOWN_ALERT_RUNS = 6
RECORD_URL = "https://raw.githubusercontent.com/HengXin666/HXLoLi-ANiMe/main/data/ANiMeRecord.json"


class Steps:
    """Prints each step as it starts with the seconds since the run began, so a failure or a stall shows where it is"""

    def __init__(self) -> None:
        self.current = "启动"
        self._start = time.monotonic()

    def __call__(self, name: str) -> None:
        self.current = name
        print(f"▶ [{time.monotonic() - self._start:.0f}s] {name}", flush=True)


def _fetch_record(url: str) -> list:
    with httpx.Client(timeout=120, follow_redirects=True) as client:
        return send_with_retry(client, "GET", url).raise_for_status().json()


def _sync(args: argparse.Namespace, step: Steps) -> int:
    config = load_config()
    step("读取 B 站 token (__HX-Data__)")
    token = BiliTokenManager(auto_refresh_days=0).get_token()
    step("读取进度表 (__HX-Data__ bilibili-history)")
    store = LedgerStore()
    ledger = store.load()
    step("下载 ANiMeRecord.json")
    record = _fetch_record(args.record_url)
    step("读取 HXLoLi-ANiMe 留档和已关闭的确认 issue")
    gh = GitHub.from_env("ANIME_GITHUB_TOKEN")
    archive = read_archive(gh)
    decided = set(archive.keys | dismissed_keys(gh))
    bgm = BgmClient()
    progress = BgmProgress(bgm, config.bgm_username, set(archive.confirmed))
    catalog = Catalog(record, bgm, config.aliases)
    with make_client() as client:
        step("拉取 B 站观看历史")
        rows = fetch_history(client, token["access_token"], history_since(ledger))
        read = collect(ledger, rows, lambda s: parse_episode(s, config) is not None)
        print(f"读取历史 {read} 条, 进度表 {len(ledger.samples)} 条", flush=True)
        step("匹配 bgm 条目, 读取 bgm 收藏进度")
        names = VideoNames(client, ledger.video_names, token["access_token"])
        report = build_candidates(ledger.samples.values(), catalog, config, decided, progress, names)
    ledger.bgm_down_runs = ledger.bgm_down_runs + 1 if bgm.down else 0
    if not args.dry_run:
        step("保存进度表")
        store.save(ledger)
    print(f"候选 {len(report.candidates)} 集, 已计入 {len(report.settled)} 集, 未匹配 {len(report.unmatched)} 个", flush=True)
    if report.skipped:
        reason = f"bgm 连续第 {ledger.bgm_down_runs} 次不可用: {bgm.down}" if bgm.down else "bgm 个别查询失败"
        # a GitHub annotation, so a slow bgm shows on the run page without failing it or alerting
        print(f"::warning title=bgm 查询跳过::{report.skipped} 条记录本次没匹配 ({reason}), 留在进度表下次重试", flush=True)
    step("更新 HXLoLi-ANiMe 确认 issue")
    seen = seen_unmatched(gh)
    shown = [u for u in report.unmatched if episode_like(u, config) and (u.video, u.page) not in seen]
    result = publish(gh, report.candidates, args.dry_run, frozenset(decided) | report.settled, unmatched=shown)
    print(f"确认 issue: {result.action} {result.title}" + (f" #{result.number}" if result.number else ""), flush=True)
    if args.dry_run:
        for u in report.unmatched:
            print(f"未匹配: {u.name} 第{u.number}话 ({u.title})")
        print("\n" + result.body)
    return _bgm_verdict(bgm.down, ledger.bgm_down_runs)


def _bgm_verdict(down: str | None, runs: int) -> int:
    """bgm down for a run or a few passes as the warning above (skipped rows are retried next run); down for
    BGM_DOWN_ALERT_RUNS runs in a row fails the run, since by then it is an outage the owner should hear about"""
    if down and runs >= BGM_DOWN_ALERT_RUNS:
        print(f"❌ 卡在「匹配 bgm 条目, 读取 bgm 收藏进度」: bgm 已连续 {runs} 次运行不可用 ({down})", flush=True)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把 B 站观看历史同步成 HXLoLi-ANiMe 的确认 issue")
    parser.add_argument("--dry-run", action="store_true", help="只打印 issue 正文, 不写 issue 也不保存进度")
    parser.add_argument("--record-url", default=RECORD_URL)
    args = parser.parse_args(argv)
    step = Steps()
    try:
        return _sync(args, step)
    except Exception as e:  # noqa: BLE001 - any failure is reported with its step, then the job fails
        traceback.print_exc()
        sys.stderr.flush()
        # last line of the log: the alert takes it as the error and its signature
        print(f"❌ 卡在「{step.current}」: {where(e)}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
