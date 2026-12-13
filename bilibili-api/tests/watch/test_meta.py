from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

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
        names = VideoNames(client(blocked), cache, "key")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(list(names(sample("BVa"))), [])
            self.assertEqual(list(names(sample("BVb"))), [])
        self.assertEqual(cache, {})
        self.assertEqual(out.getvalue().count("⚠️"), 1)
        self.assertEqual(len(calls), 1)

    def test_non_json_ok_response_skips_the_lookup(self) -> None:
        cache: dict[str, list[str]] = {}
        names = VideoNames(client(lambda _: httpx.Response(200, text="")), cache, "key")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(list(names(sample("BVa"))), [])
        self.assertEqual(cache, {})

    def test_a_removed_video_does_not_stop_lookups_for_the_next(self) -> None:
        def bili(request: httpx.Request) -> httpx.Response:
            if request.url.params.get("bvid") == "BVgone":
                return httpx.Response(200, json={"code": -404, "message": "啥都木有"})
            if request.url.host == "app.bilibili.com":
                return httpx.Response(200, json={"code": 0, "data": {"ugc_season": {"title": "桃源暗鬼 第二季"}}})
            return httpx.Response(200, json={"code": 0, "data": []})

        cache: dict[str, list[str]] = {}
        names = VideoNames(client(bili), cache, "key")
        with redirect_stdout(io.StringIO()), patch("bilibili_api.watch.meta.time.sleep"):
            self.assertEqual(names(sample("BVgone")), [])
            self.assertEqual(names(sample("BVa")), ["桃源暗鬼 第二季"])
        self.assertEqual(cache, {"BVa": ["桃源暗鬼 第二季"]})

    def test_signed_app_view_and_tags_give_the_names(self) -> None:
        seen = []

        def bili(request: httpx.Request) -> httpx.Response:
            seen.append(request.url)
            if request.url.host == "app.bilibili.com":
                view = {"ugc_season": {"title": "【10月新番】桃源暗鬼 第二季"}, "desc": "《别当欧尼酱了》"}
                return httpx.Response(200, json={"code": 0, "data": view})
            return httpx.Response(200, json={"code": 0, "data": [{"tag_name": "战斗"}]})

        cache: dict[str, list[str]] = {}
        with patch("bilibili_api.watch.meta.time.sleep"):
            names = VideoNames(client(bili), cache, "key")(sample("BVa"))
        self.assertEqual(names, ["桃源暗鬼 第二季", "别当欧尼酱了", "战斗"])
        self.assertEqual(cache, {"BVa": names})
        self.assertEqual(seen[0].params["access_key"], "key")
        self.assertIn("sign", seen[0].params)


if __name__ == "__main__":
    unittest.main()
