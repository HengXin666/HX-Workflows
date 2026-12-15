from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bilibili_api.watch.candidates import build_candidates
from bilibili_api.watch.config import load_config
from bilibili_api.watch.issue import merge_body, parse_lines
from bilibili_api.watch.matching import BgmProgress, Catalog
from bilibili_api.watch.models import Ledger, Verdict, WatchSample
from tests.watch.test_watch import RECORD, WATCHING, FakeBgm, episodes, row

SN9, SN9_EP0 = 203861, 661409

SN9_RECORD = {
    "anime_data": {"id": SN9, "name": "超自然9人组", "name_cn": "超自然9人组", "episodes": episodes(SN9_EP0, 12, 1440)},
    "user_status": {},
}


def sn9(number: int, progress: int, badge: str = "番剧"):
    return row(
        "超自然9人组",
        "",
        progress,
        1450,
        bvid="",
        cid=12_000_000 + number,
        author="",
        business="pgc",
        epid=96_476 + number,
        show_title=f"第{number}话",
        badge=badge,
    )


# the official season row each daily run caught right after autoplay moved on to the next episode
AUTOPLAY = [sn9(2, 0), sn9(3, 5), sn9(8, 0), sn9(11, 116), sn9(12, 39)]


def report(rows, live=None):
    ledger = Ledger()
    for r in rows:
        ledger.add(WatchSample.from_history(r))
    bgm = FakeBgm(live or {})
    catalog = Catalog([*RECORD, SN9_RECORD], bgm)
    return build_candidates(ledger.samples.values(), catalog, load_config(), set(), BgmProgress(bgm, "heng_xin", set()))


class OfficialSeasonTests(unittest.TestCase):
    def test_episodes_before_the_one_reached_are_listed_checked(self) -> None:
        found = {c.sort: c for c in report(AUTOPLAY).candidates}
        self.assertEqual(sorted(found), list(range(1, 12)))
        self.assertTrue(all(c.verdict is Verdict.CHECKED for c in found.values()))

    def test_reached_episode_still_needs_its_own_progress(self) -> None:
        found = {c.sort for c in report([*AUTOPLAY[:-1], sn9(12, 1400)]).candidates}
        self.assertEqual(found, set(range(1, 13)))

    def test_episodes_bgm_already_counts_are_not_inferred(self) -> None:
        found = {c.sort for c in report(AUTOPLAY, live={SN9: {"type": WATCHING, "ep_status": 5}}).candidates}
        self.assertEqual(found, set(range(6, 12)))

    def test_official_rows_without_an_anime_badge_infer_nothing(self) -> None:
        self.assertEqual(report([sn9(12, 39, badge="")]).candidates, [])

    def test_inferred_line_says_where_it_came_from(self) -> None:
        body, count = merge_body(None, report(AUTOPLAY).candidates)
        lines = {key[1] - SN9_EP0: line for key, line in parse_lines(body).items()}
        self.assertEqual(count, 11)
        self.assertTrue(lines[5].checked)
        self.assertIn("超自然9人组 第5话 · B 站官方已看到第12话 · 官方", lines[5].text)
