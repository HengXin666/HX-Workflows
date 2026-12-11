from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bilibili_api.watch.candidates import build_candidates, episode_like
from bilibili_api.watch.config import load_config
from bilibili_api.watch.issue import parse_lines, parse_unmatched
from bilibili_api.watch.matching import BgmProgress, Catalog
from bilibili_api.watch.meta import video_names
from bilibili_api.watch.models import Ledger, Unmatched, WatchSample
from bilibili_api.watch.publish import ANIME_REPO, publish, seen_unmatched
from tests.fake_github import FakeGitHub
from tests.watch.test_watch import ANBU, ANBU_8, RECORD, FakeBgm, episodes, row

ONIMAI = 378862
TOUGEN = 500001
RAMUNE, RAMUNE_2 = 507634, 584847
ONIMAI_ROW = row("【4K超清】不是哥们儿 第3话", "", 1400, 1420, bvid="BVonimai", cid=3)
RENAMED_ROW = row("〖冰之城樯 第二季〗第11话", "", 1600, 1691, bvid="BVtougen", cid=11)


class RenamedBgm(FakeBgm):
    subjects: ClassVar[dict[str, dict]] = {
        **FakeBgm.subjects,
        "别当欧尼酱了": {"id": ONIMAI, "name": "お兄ちゃんはおしまい！", "name_cn": "别当欧尼酱了！"},
        "冰之城墙 第二季": {"id": TOUGEN, "name": "氷の城壁 第2期", "name_cn": "冰之城墙 第二季"},
        "战斗": {"id": 9, "name": "战斗", "name_cn": "战斗"},
        "弹珠汽水瓶里的千岁同学": {
            "id": RAMUNE,
            "name": "千歳くんはラムネ瓶のなか",
            "name_cn": "弹珠汽水瓶里的千岁同学",
        },
        "千岁同学": {
            "id": RAMUNE_2,
            "name": "千歳くんはラムネ瓶のなか 第2クール",
            "name_cn": "弹珠汽水瓶里的千岁同学 第2部分",
        },
    }
    episode_lists: ClassVar[dict[int, list[dict]]] = {
        **FakeBgm.episode_lists,
        ONIMAI: episodes(ONIMAI * 10, 12, 1420),
        TOUGEN: episodes(TOUGEN * 10, 12, 1420),
        9: episodes(90, 12, 1420),
        RAMUNE: episodes(RAMUNE * 10, 13, 1420),
        RAMUNE_2: episodes(RAMUNE_2 * 10, 11, 1420),
    }


def report(*rows, names=None):
    ledger = Ledger()
    for r in rows:
        ledger.add(WatchSample.from_history(r))
    config = load_config()
    catalog = Catalog(RECORD, RenamedBgm(), config.aliases)
    progress = BgmProgress(RenamedBgm(), "heng_xin", set())
    lookup = (lambda s: names.get(s.bvid, [])) if names else (lambda _: [])
    return build_candidates(ledger.samples.values(), catalog, config, set(), progress, lookup)


class RenamedTests(unittest.TestCase):
    def test_alias_in_config_maps_a_dodge_name_to_its_subject(self) -> None:
        found = report(ONIMAI_ROW).candidates
        self.assertEqual([(c.sid, c.subject_name, c.sort) for c in found], [(ONIMAI, "别当欧尼酱了！", 3)])

    def test_video_names_are_tried_when_the_title_does_not_match(self) -> None:
        self.assertEqual(report(RENAMED_ROW).candidates, [])
        names = {"BVtougen": ["战斗", "冰之城墙 第二季"]}
        found = report(RENAMED_ROW, names=names).candidates
        self.assertEqual([(c.sid, c.sort) for c in found], [(TOUGEN, 11)])

    def test_part_two_matches_the_second_cour_not_the_first(self) -> None:
        ramune = row("〖弹珠汽水瓶里的千岁同学 Part2〗第9话", "", 1600, 1719, bvid="BVramune", cid=9)
        self.assertEqual([c.sid for c in report(ramune).candidates], [RAMUNE_2])

    def test_short_generic_tags_do_not_match(self) -> None:
        self.assertEqual(report(RENAMED_ROW, names={"BVtougen": ["战斗"]}).candidates, [])

    def test_names_come_from_season_title_description_and_tags(self) -> None:
        view = {"ugc_season": {"title": "【10月新番】桃源暗鬼 第二季"}, "desc": "【别当欧尼酱了】统一连接"}
        tags = [{"tag_name": "战斗"}, {"tag_name": "桃源暗鬼 第二季"}]
        self.assertEqual(video_names(view, tags), ["桃源暗鬼 第二季", "别当欧尼酱了", "战斗"])

    def test_video_names_survive_the_ledger_round_trip(self) -> None:
        ledger = Ledger(video_names={"BVtougen": ["桃源暗鬼 第二季"]})
        self.assertEqual(Ledger.from_json(ledger.to_json()).video_names, {"BVtougen": ["桃源暗鬼 第二季"]})


LOST = Unmatched("某部改名番", 5, "〖某部改名番〗第5话", "BVlost", 1, "晓月の诗", 1700)


class UnmatchedIssueTests(unittest.TestCase):
    def test_unmatched_episode_is_shown_without_machine_fields(self) -> None:
        unmatched = report(RENAMED_ROW).unmatched
        self.assertEqual([(u.video, u.number, u.seconds) for u in unmatched], [("BVtougen", 11, 1691)])
        gh = FakeGitHub()
        result = publish(gh.client(), [], dry_run=False, unmatched=[LOST])
        self.assertEqual(result.title, "B 站观看确认 (0 集, 1 个未匹配)")
        self.assertIn("- [ ] 未匹配 · 〖某部改名番〗第5话 · 第5话 28:20 · BVlost P1 晓月の诗", result.body)
        self.assertEqual(parse_lines(result.body), {})
        self.assertEqual(parse_unmatched(result.body), {("BVlost", 1)})

    def test_only_episode_length_anime_rows_are_shown(self) -> None:
        config = load_config()
        drama = row("水浒传", "", 2808, 2808, bvid="", cid=23, author="", business="pgc", epid=1, show_title="第23集")
        anime = {**drama, "badge": "番剧", "history": {**drama["history"], "cid": 24}}
        short = row("〖某部改名番〗第5话", "", 600, 900, bvid="BVshort", cid=5)
        shown = {u.video: episode_like(u, config) for u in report(drama, short, RENAMED_ROW).unmatched}
        self.assertEqual(shown, {"ep1": False, "BVshort": False, "BVtougen": True})
        self.assertTrue(all(episode_like(u, config) for u in report(anime).unmatched))

    def test_unmatched_section_is_rebuilt_and_rows_stay_above_it(self) -> None:
        gh = FakeGitHub()
        publish(gh.client(), [], dry_run=False, unmatched=[LOST])
        r = report(ANBU_8)
        result = publish(gh.client(), r.candidates, dry_run=False)
        issue = gh.issues[ANIME_REPO][0]
        self.assertEqual(set(parse_lines(issue.body)), {(ANBU, 1738566)})
        self.assertNotIn("未匹配", issue.body)
        self.assertEqual(result.title, "B 站观看确认 (1 集)")
        publish(gh.client(), r.candidates, dry_run=False, unmatched=[LOST])
        self.assertLess(issue.body.index("bili-watch sid="), issue.body.index("未匹配 ·"))
        self.assertEqual(issue.body.count("### 未匹配"), 1)

    def test_unmatched_rows_of_closed_issues_are_not_shown_again(self) -> None:
        gh = FakeGitHub()
        publish(gh.client(), [], dry_run=False, unmatched=[LOST])
        gh.issues[ANIME_REPO][0].state = "closed"
        self.assertEqual(seen_unmatched(gh.client()), {("BVlost", 1)})


if __name__ == "__main__":
    unittest.main()
