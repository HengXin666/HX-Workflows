"""Names a video carries besides its title (tags, season title, bracketed names in the description), fetched once per bvid"""

from __future__ import annotations

import re
from typing import Any

import httpx

from .models import WatchSample

VIEW_URL = "https://api.bilibili.com/x/web-interface/view"
TAGS_URL = "https://api.bilibili.com/x/tag/archive/tags"
BRACKETED = re.compile(r"【([^】]+)】|《([^》]+)》|〖([^〗]+)〗")
TAGS = re.compile(r"【[^】]*】|\[[^\]]*\]")


def video_names(view: dict[str, Any], tags: list[dict[str, Any]]) -> list[str]:
    season = TAGS.sub(" ", (view.get("ugc_season") or {}).get("title") or "").strip()
    quoted = [next(g for g in m.groups() if g) for m in BRACKETED.finditer(view.get("desc") or "")]
    names = [season, *quoted, *(t.get("tag_name") or "" for t in tags)]
    return list(dict.fromkeys(n.strip() for n in names if n.strip()))


class VideoNames:
    """cache is the ledger's per-bvid store, so each video is fetched once across runs"""

    def __init__(self, client: httpx.Client, cache: dict[str, list[str]]) -> None:
        self._client = client
        self._cache = cache

    def __call__(self, sample: WatchSample) -> list[str]:
        if sample.business != "archive" or not sample.bvid:
            return []
        if sample.bvid not in self._cache:
            view = self._client.get(VIEW_URL, params={"bvid": sample.bvid}).json()
            if view.get("code") != 0:
                return []  # not cached, so a transient failure is retried next run
            tags = self._client.get(TAGS_URL, params={"bvid": sample.bvid}).json()
            self._cache[sample.bvid] = video_names(
                view["data"], tags.get("data") or [] if tags.get("code") == 0 else []
            )
        return self._cache[sample.bvid]
