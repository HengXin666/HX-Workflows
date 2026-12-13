"""Names a video carries besides its title (tags, season title, bracketed names in the description), fetched once per bvid"""

from __future__ import annotations

import re
import time
from typing import Any

import httpx

from .._core import BiliSigner
from .models import WatchSample

# the signed app endpoint answers from datacenter IPs, where the web view endpoint returns a 412 risk page
VIEW_URL = "https://app.bilibili.com/x/v2/view"
VIEW_PARAMS = {"build": "7380300", "mobi_app": "android", "platform": "android"}
TAGS_URL = "https://api.bilibili.com/x/tag/archive/tags"
TIMEOUT = 10
PAUSE = 0.3
BRACKETED = re.compile(r"【([^】]+)】|《([^》]+)》|〖([^〗]+)〗")
TAGS = re.compile(r"【[^】]*】|\[[^\]]*\]")


def video_names(view: dict[str, Any], tags: list[dict[str, Any]]) -> list[str]:
    season = TAGS.sub(" ", (view.get("ugc_season") or {}).get("title") or "").strip()
    quoted = [next(g for g in m.groups() if g) for m in BRACKETED.finditer(view.get("desc") or "")]
    names = [season, *quoted, *(t.get("tag_name") or "" for t in tags)]
    return list(dict.fromkeys(n.strip() for n in names if n.strip()))


def _reason(e: Exception) -> str:
    """httpx messages carry the signed url, so only the status or the type is shown"""
    return f"HTTP {e.response.status_code}" if isinstance(e, httpx.HTTPStatusError) else type(e).__name__


class VideoNames:
    """cache is the ledger's per-bvid store, so each video is fetched once across runs; a failed lookup is not cached
    and warns once per run, and a blocked or non-JSON answer turns off lookups for the rest of the run"""

    def __init__(self, client: httpx.Client, cache: dict[str, list[str]], access_key: str) -> None:
        self._client = client
        self._cache = cache
        self._access_key = access_key
        self._broken = False
        self._warned = False

    def _get(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        response = self._client.get(url, params=params, timeout=TIMEOUT)
        response.raise_for_status()
        return response.json()

    def _fetch(self, bvid: str) -> list[str] | None:
        """None when bilibili answers but has no view for the video, such as a removed upload"""
        signed = BiliSigner().sign({"bvid": bvid, "access_key": self._access_key, **VIEW_PARAMS})
        view = self._get(VIEW_URL, signed)
        if view.get("code") != 0:
            self._warn(f"{bvid} code {view.get('code')} {view.get('message')}")
            return None
        tags = self._get(TAGS_URL, {"bvid": bvid})
        time.sleep(PAUSE)
        return video_names(view["data"], tags.get("data") or [] if tags.get("code") == 0 else [])

    def _warn(self, reason: str) -> None:
        if not self._warned:
            print(f"⚠️ 读取视频元数据失败, 跳过元数据匹配: {reason}")
        self._warned = True

    def __call__(self, sample: WatchSample) -> list[str]:
        if sample.business != "archive" or not sample.bvid:
            return []
        if sample.bvid not in self._cache and not self._broken:
            try:
                names = self._fetch(sample.bvid)
            except (httpx.HTTPError, ValueError) as e:
                self._broken = True
                self._warn(f"{sample.bvid} {_reason(e)}, 本次运行不再查询")
                return []
            if names is not None:
                self._cache[sample.bvid] = names
        return self._cache.get(sample.bvid, [])
