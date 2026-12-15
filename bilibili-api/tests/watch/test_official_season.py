from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bilibili_api.watch.candidates import build_candidates
from bilibili_api.watch.config import load_config
from bilibili_api.watch.history import collect, history_since
from bilibili_api.watch.issue import merge_body, parse_lines
from bilibili_api.watch.matching import BgmProgress, Catalog
from bilibili_api.watch.models import Ledger, Verdict, WatchSample
from bilibili_api.watch.titles import parse_episode
from tests.watch.test_watch import RECORD, WATCHING, FakeBgm, episodes, row

SN9, SN9_EP0 = 203861, 661409

SN9_RECORD = {
    "anime_data": {"id": SN9, "name": "超自然9人组", "name_cn": "超自然9人组", "episodes": episodes(SN9_EP0, 12, 1440)},
    "user_status": {},
}


def sn9(number: int, progress: int, badge: str = "番剧", view_at: int = 1_797_000_000):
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
        view_at=view_at,
    )


# the official season row each daily run caught right after autoplay moved on to the next episode
AUTOPLAY = [sn9(2, 0), sn9(3, 5), sn9(8, 0), sn9(11, 116), sn9(12, 39)]


def report(rows, live=None, history=()):
    ledger = Ledger()
    for r in rows:
        ledger.add(WatchSample.from_history(r))
    collect(ledger, iter(history), lambda s: parse_episode(s, load_config()) is not None)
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


# Real rows from 2026-12-16: single-episode loop leaves a finished episode at a few seconds of its next pass.
# Earlier daily runs saw the season at ep 2, 3, 8, 11; the history now shows ep 12 at 0:39, last played 12-15 18:38:36
EARLIER_RUNS = [
    sn9(2, 0, view_at=1_797_137_422),
    sn9(3, 5, view_at=1_797_161_300),
    sn9(8, 0, view_at=1_797_227_934),
    sn9(11, 116, view_at=1_797_310_288),
]
FINALE_AT = 1_797_331_116


def clip(view_at: int, progress: int = -1, duration: int = 226):
    return row(
        "OpenAI再发4篇论文！攻克百万美元Beal猜想",
        "",
        progress,
        duration,
        bvid=f"BV{view_at}",
        cid=view_at,
        view_at=view_at,
    )


# newest first, as the history API returns it: a clip after the finale, the finale, then the last thing before it (12:27:31)
FINALE_HISTORY = [clip(1_797_331_345), sn9(12, 39, view_at=FINALE_AT), clip(1_797_308_851, 61, 109)]


class LoopedFinaleTests(unittest.TestCase):
    def finale(self, rows, history):
        return next((c for c in report(rows, history=history).candidates if c.sort == 12), None)

    def test_last_episode_played_through_and_looped_is_checked(self) -> None:
        found = self.finale(EARLIER_RUNS, FINALE_HISTORY)
        self.assertIsNotNone(found)
        self.assertIs(found.verdict, Verdict.CHECKED)
        body, _ = merge_body(None, [found])
        self.assertIn("超自然9人组 第12话 · 播完后单集循环, B 站停在 00:39 · 官方", body)

    def test_too_little_quiet_time_for_a_whole_episode_is_not_a_loop(self) -> None:
        busy = [clip(FINALE_AT + 229), sn9(12, 39, view_at=FINALE_AT), clip(FINALE_AT - 39 - 1321, 61, 109)]
        self.assertIsNone(self.finale(EARLIER_RUNS, busy))

    def test_first_episode_opened_after_a_quiet_spell_is_not_a_loop(self) -> None:
        self.assertIsNone(self.finale([], FINALE_HISTORY))

    def test_previous_episode_still_playing_rules_out_a_loop(self) -> None:
        still_on_11 = [*EARLIER_RUNS[:-1], sn9(11, 900, view_at=FINALE_AT - 600)]
        self.assertIsNone(self.finale(still_on_11, FINALE_HISTORY))


class BackfillTests(unittest.TestCase):
    def test_ledger_saved_before_quiet_time_was_kept_rereads_a_week(self) -> None:
        old = Ledger.from_json({"version": 1, "high_water": FINALE_AT})
        self.assertEqual(history_since(old), FINALE_AT - 7 * 86400)
        self.assertEqual(history_since(Ledger.from_json(old.to_json())), FINALE_AT - 3600)
