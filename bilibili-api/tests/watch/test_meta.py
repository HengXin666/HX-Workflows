from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from bilibili_api.watch.meta import VideoNames
from bilibili_api.watch.models import WatchSample
from tests.watch.test_watch import row

RISK_PAGE = "<!DOCTYPE html><html><head><title>412</title></head></html>"


def sample(bvid: str) -> WatchSample:
    return WatchSample.from_history(row("〖某部改名番〗第5话", "", 1600, 1700, bvid=bvid, cid=5))


def client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


class VideoNamesTests(unittest.TestCase):
    def test_risk_control_page_skips_the_lookup_without_caching(self) -> None:
        calls = []

        def blocked(request: httpx.Request) -> httpx.Response:
            calls.append(request.url.path)
            return httpx.Response(412, text=RISK_PAGE, headers={"content-type": "text/html"})

        cache: dict[str, list[str]] = {}
        names = VideoNames(client(blocked), cache)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(list(names(sample("BVa"))), [])
            self.assertEqual(list(names(sample("BVb"))), [])
        self.assertEqual(cache, {})
        self.assertEqual(out.getvalue().count("⚠️"), 1)
        self.assertEqual(len(calls), 1)

    def test_non_json_ok_response_skips_the_lookup(self) -> None:
        cache: dict[str, list[str]] = {}
        names = VideoNames(client(lambda _: httpx.Response(200, text="")), cache)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(list(names(sample("BVa"))), [])
        self.assertEqual(cache, {})


if __name__ == "__main__":
    unittest.main()
