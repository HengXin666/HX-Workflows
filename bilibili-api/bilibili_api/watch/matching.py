"""Resolve a parsed series name to a bgm subject and an episode number to a bgm episode"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Protocol

import httpx

from .models import Episode, Subject

BGM_API = "https://api.bgm.tv"
USER_AGENT = "HengXin666/HX-Workflows"
MIN_CONTAINED = 4
EXACT = 10_000
NON_WORD = re.compile(r"[\W_]+", re.UNICODE)
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
# bilibili names season 1 explicitly, bgm names it without a suffix
SEASON_ONE = frozenset({"第一季", "第1季", "第一期", "第1期"})


def normalize(name: str) -> str:
    return NON_WORD.sub("", unicodedata.normalize("NFKC", name).lower())


def _best(query: str, subjects: list[Subject]) -> tuple[int, Subject | None]:
    scored = [(_score(query, s.names), s) for s in subjects]
    top = max(scored, key=lambda pair: pair[0], default=(0, None))
    return top if top[0] > 0 else (0, None)


def _covers(short: str, long: str) -> bool:
    """Extra words are fine when they are latin decoration like THE ANIMATION, not CJK like 动画版第一季 or 第二季"""
    extra = long.replace(short, "", 1)
    return extra in SEASON_ONE or not CJK.search(extra)


def _score(query: str, names: tuple[str, ...]) -> int:
    """0 = no match; equal names beat containment, closer lengths beat looser containment"""
    best = 0
    for name in names:
        if not name:
            continue
        if name == query:
            return EXACT
        short, long = sorted((name, query), key=len)
        if len(short) >= MIN_CONTAINED and short in long and _covers(short, long):
            best = max(best, 1_000 - (len(long) - len(short)))
    return best


class Bgm(Protocol):
    def search(self, keyword: str) -> list[dict[str, Any]]: ...

    def episodes(self, subject_id: int) -> list[dict[str, Any]]: ...


class BgmClient:
    def __init__(self, client: httpx.Client | None = None) -> None:
        self._client = client or httpx.Client(timeout=30, headers={"User-Agent": USER_AGENT})

    def search(self, keyword: str) -> list[dict[str, Any]]:
        body = {"keyword": keyword, "filter": {"type": [2]}}
        resp = self._client.post(f"{BGM_API}/v0/search/subjects", params={"limit": 10}, json=body)
        resp.raise_for_status()
        return resp.json().get("data", [])

    def episodes(self, subject_id: int) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while True:
            params = {"subject_id": subject_id, "type": 0, "limit": 200, "offset": len(out)}
            resp = self._client.get(f"{BGM_API}/v0/episodes", params=params)
            resp.raise_for_status()
            page = resp.json()
            out += page.get("data", [])
            if not page.get("data") or len(out) >= page.get("total", 0):
                return out


def _aliases(raw: dict[str, Any]) -> list[str]:
    out = []
    for item in raw.get("infobox") or []:
        if item.get("key") == "别名":
            values = item["value"] if isinstance(item["value"], list) else [{"v": item["value"]}]
            out += [v.get("v", "") for v in values if isinstance(v, dict)]
    return out


def _episodes(raw: list[dict[str, Any]]) -> tuple[Episode, ...]:
    return tuple(
        Episode(int(e["id"]), int(e.get("sort") or 0), int(e.get("ep") or 0), int(e.get("duration_seconds") or 0))
        for e in raw
        if e.get("type", 0) == 0 and float(e.get("sort") or 0).is_integer()
    )


class Catalog:
    """The user's own record first, bgm search second; results are cached per name and subject"""

    def __init__(self, record: list[dict[str, Any]], bgm: Bgm) -> None:
        self._bgm = bgm
        self._subjects: list[Subject] = []
        self._episodes: dict[int, tuple[Episode, ...]] = {}
        self._matches: dict[str, Subject | None] = {}
        for entry in record:
            anime = entry["anime_data"]
            names = tuple(normalize(n) for n in (anime.get("name_cn"), anime.get("name")) if n)
            status = entry.get("user_status") or {}
            subject = Subject(
                int(anime["id"]), anime.get("name_cn") or anime["name"], names, status.get("watched_eps", 0)
            )
            self._subjects.append(subject)
            if anime.get("episodes"):
                self._episodes[subject.id] = _episodes(anime["episodes"])

    def match(self, name: str) -> Subject | None:
        query = normalize(name)
        if query not in self._matches:
            self._matches[query] = self._resolve(name, query)
        return self._matches[query]

    def _resolve(self, name: str, query: str) -> Subject | None:
        score, subject = _best(query, self._subjects)
        if score == EXACT:
            return subject
        known = {s.id: s for s in self._subjects}
        found = []
        for raw in self._bgm.search(name):
            names = tuple(normalize(n) for n in (raw.get("name_cn"), raw.get("name"), *_aliases(raw)) if n)
            mine = known.get(int(raw["id"]))
            found.append(
                Subject(int(raw["id"]), raw.get("name_cn") or raw["name"], names, mine.watched_eps if mine else 0)
            )
        return _best(query, [*found, *self._subjects])[1]

    def episode(self, subject: Subject, number: int) -> Episode | None:
        if subject.id not in self._episodes:
            self._episodes[subject.id] = _episodes(self._bgm.episodes(subject.id))
        eps = self._episodes[subject.id]
        return next((e for e in eps if e.sort == number), None) or next((e for e in eps if e.ep == number), None)
