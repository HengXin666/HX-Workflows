from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bilibili_api.alert import Failure, error_from_log, push_text
from bilibili_api.watch import cli
from bilibili_api.watch.candidates import build_candidates
from bilibili_api.watch.config import load_config
from bilibili_api.watch.history import fetch_history
from bilibili_api.watch.matching import TIMEOUT, BgmClient, BgmProgress, BgmUnavailable, Catalog
from bilibili_api.watch.models import Ledger, WatchSample
from tests.watch.test_watch import KAKE, KAKE_10, KAKE_EP10, NIA, NIA_10, RECORD, FakeBgm, episodes, row

KAKE_SEARCH = {"data": [{"id": KAKE, "name": "賭株", "name_cn": "赌股求败"}]}


def bgm_api(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/v0/search/subjects":
        return httpx.Response(200, json=KAKE_SEARCH)
    if request.url.path == "/v0/episodes":
        return httpx.Response(200, json={"data": episodes(KAKE_EP10 - 10, 12, 1440), "total": 12})
    return httpx.Response(404)


def flaky(failure, times: int = 1):
    """Fails the first times calls with failure (an exception class or a status), then answers like bgm"""
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if len(calls) > times:
            return bgm_api(request)
        if isinstance(failure, int):
            return httpx.Response(failure, text="busy")
        raise failure("boom", request=request)

    return BgmClient(httpx.Client(transport=httpx.MockTransport(handler))), calls


def sync(catalog: Catalog, progress: BgmProgress, *rows):
    samples = [WatchSample.from_history(r) for r in rows]
    with redirect_stdout(io.StringIO()):
        return build_candidates(samples, catalog, load_config(), set(), progress)


@patch("time.sleep")
class BgmClientRetryTests(unittest.TestCase):
    def test_transient_failures_are_retried(self, _sleep) -> None:
        for failure in (httpx.ConnectError, httpx.ReadTimeout, 502, 503, 429):
            with self.subTest(failure=failure):
                bgm, calls = flaky(failure)
                self.assertEqual(bgm.search("赌股求败"), KAKE_SEARCH["data"])
                self.assertEqual(len(calls), 2)

    def test_gives_up_after_three_tries(self, _sleep) -> None:
        bgm, calls = flaky(httpx.ConnectError, times=99)
        with self.assertRaises(httpx.ConnectError):
            bgm.search("赌股求败")
        self.assertEqual(len(calls), 3)

    def test_backoff_is_two_then_four_seconds(self, sleep) -> None:
        bgm, _ = flaky(httpx.ReadTimeout, times=2)
        bgm.search("赌股求败")
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [2, 4])

    def test_after_three_requests_in_a_row_use_up_retries_bgm_is_down_for_the_rest_of_the_run(self, _sleep) -> None:
        bgm, calls = flaky(httpx.ReadTimeout, times=99)
        for sid in (KAKE, NIA, 1):
            with self.assertRaises(httpx.ReadTimeout):
                bgm.collection("heng_xin", sid)
        for lookup in (lambda: bgm.search("赌股求败"), lambda: bgm.episodes(KAKE), lambda: bgm.subject(KAKE)):
            with self.assertRaises(BgmUnavailable):
                lookup()
        self.assertEqual(len(calls), 9)
        self.assertIn("/v0/users/heng_xin/collections/", bgm.down)

    def test_one_slow_request_does_not_take_bgm_down(self, _sleep) -> None:
        bgm, _ = flaky(httpx.ReadTimeout, times=3)
        with self.assertRaises(httpx.ReadTimeout):
            bgm.collection("heng_xin", KAKE)
        self.assertIsNone(bgm.down)
        self.assertEqual(bgm.search("赌股求败"), KAKE_SEARCH["data"])

    def test_a_success_resets_the_count(self, _sleep) -> None:
        answers = iter([*[httpx.ReadTimeout] * 6, KAKE_SEARCH, *[httpx.ReadTimeout] * 6])

        def handler(request: httpx.Request) -> httpx.Response:
            item = next(answers)
            if isinstance(item, type):
                raise item("slow", request=request)
            return httpx.Response(200, json=item)

        bgm = BgmClient(httpx.Client(transport=httpx.MockTransport(handler)))
        for _ in range(2):
            with self.assertRaises(httpx.ReadTimeout):
                bgm.subject(KAKE)
        bgm.search("赌股求败")
        for _ in range(2):
            with self.assertRaises(httpx.ReadTimeout):
                bgm.subject(KAKE)
        self.assertIsNone(bgm.down)

    def test_run_budget_stops_bgm(self, _sleep) -> None:
        now = [0.0]
        bgm = BgmClient(httpx.Client(transport=httpx.MockTransport(bgm_api)), clock=lambda: now[0], budget=60)
        bgm.search("赌股求败")
        now[0] = 61
        with self.assertRaises(BgmUnavailable):
            bgm.search("赌股求败")
        self.assertIn("超过", bgm.down)

    def test_slow_collection_read_gets_sixty_seconds(self, _sleep) -> None:
        self.assertEqual((TIMEOUT.read, TIMEOUT.connect), (60, 10))

    def test_busy_answers_after_retries_also_mark_bgm_down(self, _sleep) -> None:
        bgm, calls = flaky(503, times=99)
        for _ in range(3):
            with self.assertRaises(httpx.HTTPStatusError):
                bgm.search("赌股求败")
        with self.assertRaises(BgmUnavailable):
            bgm.episodes(KAKE)
        self.assertEqual(len(calls), 9)

    def test_client_errors_are_not_retried(self, _sleep) -> None:
        bgm, calls = flaky(400)
        with self.assertRaises(httpx.HTTPStatusError):
            bgm.search("赌股求败")
        self.assertEqual(len(calls), 1)


@patch("time.sleep")
class SyncDuringBgmOutageTests(unittest.TestCase):
    def test_failed_search_skips_that_name_and_the_sync_goes_on(self, _sleep) -> None:
        bgm, _ = flaky(httpx.ConnectError, times=99)
        progress = BgmProgress(FakeBgm(), "heng_xin", set())
        report = sync(Catalog(RECORD, bgm), progress, NIA_10, KAKE_10)
        self.assertEqual([c.key[0] for c in report.candidates], [NIA])
        self.assertEqual(report.unmatched, [])

    def test_after_search_fails_other_names_are_not_searched_this_run(self, _sleep) -> None:
        bgm, calls = flaky(httpx.ReadTimeout, times=99)
        progress = BgmProgress(FakeBgm(), "heng_xin", set())
        other = row("【4K超清】外星小偷里贝 第3话", "03", 1400, 1440, bvid="BVriebe", cid=3)
        report = sync(Catalog(RECORD, bgm), progress, KAKE_10, other, NIA_10)
        self.assertEqual(len(calls), 3)
        self.assertEqual([c.key[0] for c in report.candidates], [NIA])
        self.assertEqual(report.unmatched, [])

    def test_skipped_name_matches_once_bgm_answers_again(self, _sleep) -> None:
        bgm, _ = flaky(httpx.ReadTimeout, times=3)
        progress = BgmProgress(FakeBgm(), "heng_xin", set())
        self.assertEqual(sync(Catalog(RECORD, bgm), progress, KAKE_10).candidates, [])
        next_run = BgmClient(bgm._client)
        later = sync(Catalog(RECORD, next_run), progress, KAKE_10)
        self.assertEqual([c.key[0] for c in later.candidates], [KAKE])

    def test_failed_episode_list_skips_that_subject(self, _sleep) -> None:
        def no_episodes(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/v0/episodes":
                return httpx.Response(503)
            return bgm_api(request)

        bgm = BgmClient(httpx.Client(transport=httpx.MockTransport(no_episodes)))
        progress = BgmProgress(FakeBgm(), "heng_xin", set())
        report = sync(Catalog(RECORD, bgm), progress, NIA_10, KAKE_10)
        self.assertEqual([c.key[0] for c in report.candidates], [NIA])
        self.assertEqual(report.unmatched, [])

    def test_unreadable_bgm_progress_skips_the_subject_instead_of_proposing_blindly(self, _sleep) -> None:
        for failure in (500, httpx.ReadTimeout):
            with self.subTest(failure=failure):
                bgm, calls = flaky(failure, times=99)
                progress = BgmProgress(bgm, "heng_xin", set())
                report = sync(Catalog(RECORD, FakeBgm()), progress, NIA_10, KAKE_10)
                self.assertEqual(report.candidates, [])
                self.assertEqual(report.settled, frozenset())
                self.assertEqual(report.skipped, 2)
                self.assertEqual(len(calls), 6)

    def test_progress_failure_on_one_subject_keeps_the_others(self, _sleep) -> None:
        class OneBroken(FakeBgm):
            def collection(self, username: str, subject_id: int):
                if subject_id == KAKE:
                    raise httpx.ReadTimeout("slow", request=httpx.Request("GET", "https://api.bgm.tv/x"))
                return super().collection(username, subject_id)

        bgm = OneBroken()
        report = sync(Catalog(RECORD, bgm), BgmProgress(bgm, "heng_xin", set()), NIA_10, KAKE_10)
        self.assertEqual([c.key[0] for c in report.candidates], [NIA])
        self.assertEqual(report.skipped, 1)

    def test_bgm_stall_costs_at_most_three_rounds_of_retries_not_one_per_subject(self, _sleep) -> None:
        bgm, calls = flaky(httpx.ReadTimeout, times=99)
        names = ("外星小偷里贝", "月下的旅人们", "白色的风车塔", "远方的灯塔岛", "雪国的邮差们")
        subjects = [row(f"【4K超清】{n} 第3话", "03", 1400, 1440, bvid=f"BVx{i}", cid=i + 50) for i, n in enumerate(names)]
        progress = BgmProgress(bgm, "heng_xin", set())
        report = sync(Catalog(RECORD, bgm), progress, KAKE_10, *subjects, NIA_10)
        self.assertLessEqual(len(calls), 9)
        self.assertEqual(report.candidates, [])


class RunLogTests(unittest.TestCase):
    def test_a_crash_ends_the_log_with_the_step_and_request_it_stalled_on(self) -> None:
        def stall(args, step):
            step("拉取 B 站观看历史")
            raise httpx.ReadTimeout(
                "The read operation timed out",
                request=httpx.Request("GET", "https://api.bilibili.com/x/web-interface/history/cursor?access_key=SECRET"),
            )

        out, err = io.StringIO(), io.StringIO()
        with patch.object(cli, "_sync", stall), redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(cli.main([]), 1)
        last = out.getvalue().splitlines()[-1]
        self.assertEqual(last, "❌ 卡在「拉取 B 站观看历史」: ReadTimeout GET api.bilibili.com/x/web-interface/history/cursor")
        self.assertIn("Traceback", err.getvalue())
        log = err.getvalue() + out.getvalue()
        self.assertEqual(error_from_log(log).splitlines()[-1], last)
        self.assertNotIn("SECRET", push_text(Failure("B 站观看同步失败", error_from_log(log), "u")))

    @patch("time.sleep")
    def test_history_pages_are_retried(self, _sleep) -> None:
        pages = []

        def handler(request: httpx.Request) -> httpx.Response:
            pages.append(request)
            if len(pages) == 1:
                raise httpx.ReadTimeout("slow", request=request)
            return httpx.Response(200, json={"code": 0, "data": {"list": [], "cursor": {}}})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        self.assertEqual(list(fetch_history(client, "key", 0)), [])
        self.assertEqual(len(pages), 2)



class BgmOutageAlertTests(unittest.TestCase):
    def test_bgm_up_or_briefly_down_does_not_fail_the_run(self) -> None:
        self.assertEqual(cli._bgm_verdict(None, 0), 0)
        self.assertEqual(cli._bgm_verdict("连续 3 个请求都失败", cli.BGM_DOWN_ALERT_RUNS - 1), 0)

    def test_down_for_six_runs_in_a_row_fails_with_the_reason(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(cli._bgm_verdict("连续 3 个请求都失败", cli.BGM_DOWN_ALERT_RUNS), 1)
        self.assertIn("bgm 已连续 6 次运行不可用", out.getvalue().splitlines()[-1])

    def test_ledger_keeps_the_count(self) -> None:
        self.assertEqual(Ledger.from_json(Ledger(bgm_down_runs=2).to_json()).bgm_down_runs, 2)
        self.assertEqual(Ledger.from_json({}).bgm_down_runs, 0)


if __name__ == "__main__":
    unittest.main()
