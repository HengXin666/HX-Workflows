from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bilibili_api.watch.candidates import build_candidates
from bilibili_api.watch.config import load_config
from bilibili_api.watch.matching import BgmClient, BgmProgress, Catalog
from bilibili_api.watch.models import WatchSample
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
        later = sync(Catalog(RECORD, bgm), progress, KAKE_10)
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

    def test_unreadable_bgm_progress_fails_the_run_instead_of_proposing_blindly(self, _sleep) -> None:
        bgm, _ = flaky(500, times=99)
        progress = BgmProgress(bgm, "heng_xin", set())
        with self.assertRaises(httpx.HTTPStatusError):
            sync(Catalog(RECORD, FakeBgm()), progress, NIA_10)


if __name__ == "__main__":
    unittest.main()
