from __future__ import annotations

import sys
import unittest
from pathlib import Path
from typing import ClassVar

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bilibili_api.watch.candidates import build_candidates
from bilibili_api.watch.config import load_config
from bilibili_api.watch.history import collect
from bilibili_api.watch.issue import LABEL, parse_lines
from bilibili_api.watch.matching import BgmProgress, Catalog
from bilibili_api.watch.models import Ledger, WatchSample
from bilibili_api.watch.publish import ANIME_REPO, dismissed_keys, publish, read_archive
from bilibili_api.watch.titles import parse_episode
from tests.fake_github import FakeGitHub

NIA, NIA_EP9, NIA_EP10 = 624085, 1737860, 1737861
ANBU, ANBU_EP8, ANBU_EP9 = 537738, 1738566, 1738567
KAKE, KAKE_EP10 = 900001, 900110
AHO, AHO_EP12 = 208450, 700012
TENSHI, TENSHI_EP3 = 249637, 850086
WATCHING, WATCHED = 3, 2


# Agent Notes: B 站观看历史同步到 bgm 确认 issue
# .agents/notes/implemented/feature/2026-12-12-bilibili-watch-sync.md
def row(title, part="", progress=0, duration=0, *, bvid="BV1", cid=1, page=1, videos=1, author="晓月の诗", **extra):
    history = {"bvid": bvid, "cid": cid, "page": page, "part": part, "business": extra.pop("business", "archive")}
    history["epid"] = extra.pop("epid", 0)
    return {
        "title": title,
        "history": history,
        "videos": videos,
        "author_name": author,
        "progress": progress,
        "duration": duration,
        "view_at": 1_797_000_000,
        **extra,
    }


NIA_TITLE = "【4K超清/第{}话】乱世千金倪亚‧利斯顿转生为娇弱千金的弑神武人华丽无双录"
NIA_10 = row(NIA_TITLE.format(10), "10", 1439, 1868, bvid="BVnia10", cid=10)
NIA_9 = row(NIA_TITLE.format(9), "09", 1434, 1868, bvid="BVnia9", cid=9)
ANBU_8 = row("【4K超清】某暗部的少女共栖 第8话", "08", 1326, 1848, bvid="BVanbu8", cid=8)
KAKE_10 = row("【4K超清】赌股求败 1-10话", "10", 1329, 1810, bvid="BVkake", cid=110, page=10, videos=10)
AHO_12 = row(
    "笨女孩",
    "",
    592,
    751,
    bvid="",
    cid=12,
    author="",
    business="pgc",
    epid=113291,
    show_title="第12话 相遇…然后！笨蛋女孩",
)
RECAP = row("56分钟看完《我要招架一切》全集解说", "", 3360, 3360, bvid="BVrecap", cid=2, tag_name="动漫杂谈")
MUSIC = row("【音乐集】无职转生 歌曲全收录", "3", 240, 300, bvid="BVmusic", cid=3, page=3, videos=20)
SUPERCUT = row("谁能绷住1-10集超长合集", "", 5072, 5072, bvid="BVcut", cid=4, tag_name="搞笑")


def episodes(sid_base: int, count: int, seconds: int) -> list[dict]:
    return [
        {"id": sid_base + n, "sort": n, "ep": n, "duration_seconds": seconds, "type": 0} for n in range(1, count + 1)
    ]


RECORD = [
    {
        "anime_data": {
            "id": NIA,
            "name": "凶乱令嬢ニア・リストン",
            "name_cn": "乱世千金倪亚‧利斯顿转生为娇弱千金的弑神武人华丽无双录",
            "episodes": episodes(NIA_EP10 - 10, 12, 1440),
        },
        "user_status": {"watched_eps": 6},
    },
    {
        "anime_data": {
            "id": ANBU,
            "name": "とある暗部の少女共棲",
            "name_cn": "某暗部的少女共栖",
            "episodes": episodes(ANBU_EP8 - 8, 11, 1420),
        },
        "user_status": {"watched_eps": 5},
    },
]


class FakeBgm:
    subjects: ClassVar[dict[str, dict]] = {
        "赌股求败": {"id": KAKE, "name": "賭株", "name_cn": "赌股求败"},
        "笨女孩": {"id": AHO, "name": "アホガール", "name_cn": "笨女孩"},
        "天使降临到了我身边": {"id": TENSHI, "name": "私に天使が舞い降りた！", "name_cn": "天使降临到了我身边！"},
        "我要招架一切": {"id": 3, "name": "x", "name_cn": "我要招架一切"},
        "无职转生": {"id": 4, "name": "y", "name_cn": "无职转生"},
        "碧蓝航线": {"id": 6, "name": "アズールレーン THE ANIMATION", "name_cn": "碧蓝航线 THE ANIMATION"},
        "魔法禁书目录": {"id": 7, "name": "とある魔術の禁書目録", "name_cn": "魔法禁书目录"},
        "憨豆先生": {"id": 5, "name": "Mr. Bean: The Animated Series", "name_cn": "憨豆先生动画版 第一季"},
    }
    episode_lists: ClassVar[dict[int, list[dict]]] = {
        6: episodes(6000, 12, 1440),
        7: episodes(7000, 24, 1440),
        KAKE: episodes(KAKE_EP10 - 10, 12, 1440),
        AHO: episodes(AHO_EP12 - 12, 12, 720),
        TENSHI: episodes(TENSHI_EP3 - 3, 12, 1420),
    }

    def __init__(self, collections: dict[int, dict] | None = None) -> None:
        self.collections = collections if collections is not None else dict(LIVE)

    def search(self, keyword: str) -> list[dict]:
        return [s for name, s in self.subjects.items() if name in keyword]

    def episodes(self, subject_id: int) -> list[dict]:
        return self.episode_lists.get(subject_id, [])

    def collection(self, username: str, subject_id: int) -> dict | None:
        assert username == "heng_xin"
        return self.collections.get(subject_id)

    def subject(self, subject_id: int) -> dict:
        return next(s for s in self.subjects.values() if s["id"] == subject_id)


# live bgm collections; the record above says NIA is at 6 but bgm is the source of truth
LIVE = {NIA: {"type": WATCHING, "ep_status": 6}, ANBU: {"type": WATCHING, "ep_status": 5}}


def report(rows, decided=frozenset(), live=None, confirmed=frozenset(), ledger=None):
    ledger = ledger or Ledger()
    for r in rows:
        ledger.add(WatchSample.from_history(r))
    bgm = FakeBgm(live)
    progress = BgmProgress(bgm, "heng_xin", set(confirmed))
    return build_candidates(ledger.samples.values(), Catalog(RECORD, bgm), load_config(), set(decided), progress)


def candidates(*rows, decided=frozenset(), live=None, confirmed=frozenset()):
    return {c.key: c for c in report(rows, decided, live, confirmed).candidates}


def published_lines(*rows, gh: FakeGitHub | None = None, live=None):
    gh = gh or FakeGitHub()
    r = report(rows, live=live)
    result = publish(gh.client(), r.candidates, dry_run=False, drop=r.settled)
    return result, parse_lines(result.body)


class CandidateTests(unittest.TestCase):
    def test_padded_upload_watched_to_episode_length_is_listed_checked(self) -> None:
        result, lines = published_lines(NIA_10)
        self.assertTrue(lines[(NIA, NIA_EP10)].checked)
        self.assertIn("第10话 · 观看 23:59 / 正片 24:00 (99%) · BVnia10 P1 晓月の诗", lines[(NIA, NIA_EP10)].text)
        self.assertEqual(result.title, "B 站观看确认 (1 集)")
        self.assertIn("不改勾选\n\n- [x]", result.body)

    def test_recap_music_and_supercut_are_not_listed(self) -> None:
        self.assertEqual(candidates(RECAP, MUSIC, SUPERCUT), {})

    def test_each_reject_rule_drops_an_otherwise_matching_episode(self) -> None:
        title = "【4K超清】某暗部的少女共栖 第8话"
        self.assertIn((ANBU, ANBU_EP8), candidates(row(title, "08", 1326, 1848, bvid="BVok", cid=80)))
        for name, sample in {
            "keyword": row(f"{title} 名场面", "08", 1326, 1848, bvid="BVk", cid=81),
            "word": row(f"【MAD】{title}", "08", 1326, 1848, bvid="BVw", cid=82),
            "lowercase word": row(f"{title} amv", "08", 1326, 1848, bvid="BVl", cid=83),
            "tag": row(title, "08", 1326, 1848, bvid="BVt", cid=84, tag_name="动漫杂谈"),
            "short": row(title, "08", 200, 240, bvid="BVs", cid=85),
            "single video range": row("某暗部的少女共栖 第1-8话", "", 1326, 1848, bvid="BVr", cid=86),
        }.items():
            with self.subTest(name):
                self.assertEqual(candidates(sample), {})

    def test_multi_part_upload_maps_part_or_page_to_episode(self) -> None:
        self.assertIn((KAKE, KAKE_EP10), candidates(KAKE_10))
        unnamed = row("【4K超清】赌股求败 1-10话", "", 1329, 1810, bvid="BVkake", cid=110, page=10, videos=10)
        self.assertIn((KAKE, KAKE_EP10), candidates(unnamed))

    def test_official_episode_matches_by_show_title(self) -> None:
        _, lines = published_lines(AHO_12)
        self.assertTrue(lines[(AHO, AHO_EP12)].checked)
        self.assertIn("笨女孩 第12话 · 观看 09:52 / 正片 12:00 (82%) · ep113291 官方", lines[(AHO, AHO_EP12)].text)

    def test_latin_decoration_around_the_name_still_matches(self) -> None:
        azur = row(
            "碧蓝航线", "", 1300, 1431, bvid="", cid=4, author="", business="pgc", epid=2, show_title="第4话 樱华"
        )
        self.assertIn((6, 6004), candidates(azur))

    def test_explicit_season_one_matches_the_base_subject(self) -> None:
        index = row(
            "魔法禁书目录 第一季",
            "",
            1300,
            1421,
            bvid="",
            cid=19,
            author="",
            business="pgc",
            epid=3,
            show_title="第19话",
        )
        sequel = row(
            "魔法禁书目录 第二季",
            "",
            1300,
            1421,
            bvid="",
            cid=20,
            author="",
            business="pgc",
            epid=4,
            show_title="第19话",
        )
        self.assertIn((7, 7019), candidates(index))
        self.assertEqual(candidates(sequel), {})

    def test_loose_name_overlap_is_not_a_match(self) -> None:
        bean = row("憨豆先生", "", 1173, 1513, bvid="", cid=9, author="", business="pgc", epid=1, show_title="第9集")
        self.assertEqual(candidates(bean), {})

    def test_split_uploads_add_up_to_one_episode(self) -> None:
        first = row("【4K超清】某暗部的少女共栖 第9话 (上)", "", 700, 760, bvid="BVa", cid=91)
        second = row("【4K超清】某暗部的少女共栖 第9话 (下)", "", 700, 760, bvid="BVb", cid=92)
        self.assertEqual(candidates(first)[(ANBU, ANBU_EP9)].verdict.value, "unchecked")
        self.assertEqual(candidates(first, second)[(ANBU, ANBU_EP9)].verdict.value, "checked")

    def test_partial_watch_is_unchecked_and_brief_watch_is_dropped(self) -> None:
        half = row("【4K超清】某暗部的少女共栖 第8话", "08", 800, 1848, bvid="BVanbu8", cid=8)
        brief = row("【4K超清】某暗部的少女共栖 第8话", "08", 400, 1848, bvid="BVanbu8", cid=8)
        self.assertEqual(candidates(half)[(ANBU, ANBU_EP8)].verdict.value, "unchecked")
        self.assertEqual(candidates(brief), {})

    def test_skipped_rows_still_move_the_history_cursor(self) -> None:
        ledger = Ledger()
        newest = {**SUPERCUT, "view_at": 1_797_100_000}
        collect(ledger, iter([newest, ANBU_8]), lambda s: parse_episode(s, load_config()) is not None)
        self.assertEqual(ledger.high_water, 1_797_100_000)
        self.assertEqual(len(ledger.samples), 1)

    def test_ledger_keeps_the_furthest_progress_of_a_page(self) -> None:
        early = row("【4K超清】某暗部的少女共栖 第8话", "08", 300, 1848, bvid="BVanbu8", cid=8)
        self.assertTrue(candidates(ANBU_8, early)[(ANBU, ANBU_EP8)].verdict.value == "checked")

    def test_episodes_already_marked_on_bgm_are_skipped(self) -> None:
        old = row(NIA_TITLE.format(6), "06", 1400, 1868, bvid="BVnia6", cid=6)
        self.assertEqual(candidates(old), {})

    def test_bgm_progress_is_read_live_not_from_the_record(self) -> None:
        live = {**LIVE, NIA: {"type": WATCHING, "ep_status": 9}}
        self.assertEqual(candidates(NIA_9, NIA_10, live=live).keys(), {(NIA, NIA_EP10)})

    def test_subject_marked_watched_on_bgm_lists_none_of_its_episodes(self) -> None:
        tenshi = row(
            "天使降临到了我身边！",
            "",
            1420,
            1420,
            bvid="",
            cid=3,
            author="",
            business="pgc",
            epid=259655,
            show_title="第3话",
        )
        self.assertIn((TENSHI, TENSHI_EP3), candidates(tenshi))
        watched = {**LIVE, TENSHI: {"type": WATCHED, "ep_status": 0}}
        self.assertEqual(candidates(tenshi, live=watched), {})

    def test_episodes_confirmed_out_of_order_do_not_hide_earlier_ones(self) -> None:
        nia_7 = row(NIA_TITLE.format(7), "07", 1434, 1868, bvid="BVnia7", cid=7)
        live = {**LIVE, NIA: {"type": WATCHING, "ep_status": 8}}
        confirmed = {(NIA, NIA_EP9), (NIA, NIA_EP10)}
        found = candidates(nia_7, NIA_9, live=live, confirmed=confirmed, decided=confirmed)
        self.assertEqual(found.keys(), {(NIA, NIA_EP10 - 3)})

    def test_overlapping_history_across_runs_does_not_add_progress(self) -> None:
        first = row("【4K超清】某暗部的少女共栖 第9话 (上)", "", 700, 760, bvid="BVa", cid=91)
        second = row("【4K超清】某暗部的少女共栖 第9话 (下)", "", 700, 760, bvid="BVb", cid=92)
        keep = lambda s: parse_episode(s, load_config()) is not None
        ledger = Ledger()
        collect(ledger, iter([first, first]), keep)
        ledger = Ledger.from_json(ledger.to_json())
        collect(ledger, iter([first, {**first, "progress": 300}]), keep)
        once = report([], ledger=ledger).candidates
        self.assertEqual([(c.watched, c.verdict.value) for c in once], [(700, "unchecked")])
        collect(ledger, iter([second, first]), keep)
        self.assertEqual(
            [(c.watched, c.verdict.value) for c in report([], ledger=ledger).candidates], [(1400, "checked")]
        )


class IssueTests(unittest.TestCase):
    def test_existing_line_keeps_user_choice_and_gets_new_numbers(self) -> None:
        gh = FakeGitHub()
        published_lines(NIA_9, gh=gh)
        issue = gh.issues[ANIME_REPO][0]
        issue.body = issue.body.replace("- [x]", "- [ ]")
        more = row(NIA_TITLE.format(9), "09", 1500, 1868, bvid="BVnia9", cid=9)
        _, lines = published_lines(more, NIA_10, gh=gh)
        self.assertEqual(len(gh.issues[ANIME_REPO]), 1)
        self.assertFalse(lines[(NIA, NIA_EP9)].checked)
        self.assertIn("观看 25:00", lines[(NIA, NIA_EP9)].text)
        self.assertTrue(lines[(NIA, NIA_EP10)].checked)
        self.assertEqual(issue.title, "B 站观看确认 (2 集)")

    def test_confirmed_and_rejected_episodes_are_not_proposed_again(self) -> None:
        gh = FakeGitHub()
        gh.files[ANIME_REPO] = {
            "data/bili-watch/110.json": {
                "issue": 110,
                "confirmed": [{"sid": NIA, "ep": NIA_EP10}],
                "rejected": [{"sid": ANBU, "ep": ANBU_EP8}],
            },
        }
        decided = read_archive(gh.client()).keys
        self.assertEqual(candidates(NIA_10, ANBU_8, NIA_9, decided=decided).keys(), {(NIA, NIA_EP9)})

    def test_user_notes_in_the_issue_survive_updates(self) -> None:
        gh = FakeGitHub()
        published_lines(NIA_9, gh=gh)
        issue = gh.issues[ANIME_REPO][0]
        issue.body += "\n第 9 话是在电视上看的\n"
        published_lines(NIA_10, gh=gh)
        self.assertIn("第 9 话是在电视上看的", issue.body)
        self.assertEqual(set(parse_lines(issue.body)), {(NIA, NIA_EP9), (NIA, NIA_EP10)})

    def test_rows_of_a_closed_unconfirmed_issue_are_not_proposed_again(self) -> None:
        gh = FakeGitHub()
        published_lines(NIA_9, gh=gh)
        gh.issues[ANIME_REPO][0].state = "closed"
        decided = dismissed_keys(gh.client())
        self.assertEqual(candidates(NIA_9, NIA_10, decided=decided).keys(), {(NIA, NIA_EP10)})

    def test_rows_now_counted_on_bgm_or_archived_leave_the_issue(self) -> None:
        gh = FakeGitHub()
        published_lines(NIA_9, NIA_10, ANBU_8, gh=gh)
        issue = gh.issues[ANIME_REPO][0]
        issue.body = issue.body.replace("- [x] <!-- bili-watch sid=537738", "- [ ] <!-- bili-watch sid=537738")
        gh.files[ANIME_REPO] = {"data/bili-watch/1.json": {"issue": 1, "confirmed": [{"sid": NIA, "ep": NIA_EP10}]}}
        archive = read_archive(gh.client())
        live = {**LIVE, NIA: {"type": WATCHING, "ep_status": 10}}
        r = report([NIA_9, NIA_10, ANBU_8], decided=archive.keys, live=live, confirmed=archive.confirmed)
        publish(gh.client(), r.candidates, dry_run=False, drop=archive.keys | r.settled)
        lines = parse_lines(issue.body)
        self.assertEqual(lines.keys(), {(ANBU, ANBU_EP8)})
        self.assertFalse(lines[(ANBU, ANBU_EP8)].checked)
        self.assertEqual(issue.title, "B 站观看确认 (1 集)")
        self.assertNotIn("\n\n\n", issue.body)

    def test_issue_waiting_for_merge_is_left_alone(self) -> None:
        gh = FakeGitHub()
        gh.add_issue(ANIME_REPO, "B 站观看确认 (1 集)", "body", [LABEL, "state:待合入"])
        result = publish(gh.client(), list(candidates(NIA_10).values()), dry_run=False)
        self.assertEqual(result.action, "frozen")
        self.assertEqual(gh.issues[ANIME_REPO][0].body, "body")
        self.assertEqual(len(gh.issues[ANIME_REPO]), 1)

    def test_dry_run_writes_nothing(self) -> None:
        gh = FakeGitHub()
        result = publish(gh.client(), list(candidates(NIA_10).values()), dry_run=True)
        self.assertEqual(result.action, "dry-run create")
        self.assertEqual(gh.issues.get(ANIME_REPO, []), [])


if __name__ == "__main__":
    unittest.main()
