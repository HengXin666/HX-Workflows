"""Resolve a parsed series name to a bgm subject and an episode number to a bgm episode"""

from __future__ import annotations

import re
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable
from typing import Any, Protocol, TypeVar

import httpx

from .._core import send_with_retry, where
from .models import Episode, EpisodeKey, Progress, Subject

BGM_API = "https://api.bgm.tv"
USER_AGENT = "HengXin666/HX-Workflows"
MIN_CONTAINED = 4
EXACT = 10_000
NON_WORD = re.compile(r"[\W_]+", re.UNICODE)
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
# bilibili names season 1 explicitly, bgm names it without a suffix
SEASON_ONE = frozenset({"第一季", "第1季", "第一期", "第1期", "第1部分"})
# bilibili writes the second cour as Part2, bgm as 第2部分 or 第2クール
COUR = re.compile(r"part\s*0*(\d+)|第\s*0*(\d+)\s*クール")
COLLECTION_WATCHED = 2
T = TypeVar("T")
TRIES = 3
BACKOFF_SECONDS = 2
# search and subjects answer in under a second, but the per-user collection GET takes 0.4 to 42 s to its first byte
# even after midnight (HX-Workflows#49), so a 30 s read timed out on its slow tail; 60 s covers it, connect stays short
TIMEOUT = httpx.Timeout(60, connect=10)
# bgm counts as down only after this many requests in a row used up their retries; one slow subject is not an outage
DOWN_AFTER = 3
# no bgm request starts after this long into the run; one in flight adds at most 3 x 60 s, inside the 20 minute limit
RUN_BUDGET_SECONDS = 10 * 60


def normalize(name: str) -> str:
    lowered = unicodedata.normalize("NFKC", name).lower()
    return NON_WORD.sub("", COUR.sub(lambda m: f"第{m.group(1) or m.group(2)}部分", lowered))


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

    def collection(self, username: str, subject_id: int) -> dict[str, Any] | None: ...

    def subject(self, subject_id: int) -> dict[str, Any]: ...


class SkippedLookup(Exception):
    """bgm could not be reached for this name or subject; the sample is left for the next run, not reported unmatched"""


class BgmUnavailable(httpx.TransportError):
    """bgm failed DOWN_AFTER requests in a row or the run's bgm budget is spent, so later requests fail at once
    instead of each waiting out the retries"""


class BgmClient:
    """Connection errors, timeouts, 429 and 5xx are retried a few times; the last failure is raised.
    bgm counts as down for the rest of the run (one client per run) after DOWN_AFTER requests in a row used up their
    retries, or once RUN_BUDGET_SECONDS went by; a request that gets through resets the count"""

    def __init__(
        self,
        client: httpx.Client | None = None,
        clock: Callable[[], float] = time.monotonic,
        budget: float = RUN_BUDGET_SECONDS,
    ) -> None:
        self._client = client or httpx.Client(timeout=TIMEOUT, headers={"User-Agent": USER_AGENT})
        self._clock = clock
        self._deadline = clock() + budget
        self._failed_in_row = 0
        self.down: str | None = None

    def _failed(self, reason: str) -> None:
        self._failed_in_row += 1
        if self._failed_in_row >= DOWN_AFTER:
            self.down = f"连续 {self._failed_in_row} 个请求都失败, 最后是 {reason}"

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        url = f"{BGM_API}{path}"
        if not self.down and self._clock() >= self._deadline:
            self.down = f"本次运行 bgm 查询已超过 {RUN_BUDGET_SECONDS // 60} 分钟"
        if self.down:
            raise BgmUnavailable(f"bgm 本次运行已判定不可用 ({self.down})", request=httpx.Request(method, url))
        try:
            resp = send_with_retry(self._client, method, url, TRIES, BACKOFF_SECONDS, **kwargs)
        except httpx.TransportError as e:
            self._failed(f"{where(e)} 连试 {TRIES} 次")
            raise
        if resp.status_code == 429 or resp.status_code >= 500:
            self._failed(f"HTTP {resp.status_code} {method} {path} 连试 {TRIES} 次")
        else:
            self._failed_in_row = 0
        return resp

    def search(self, keyword: str) -> list[dict[str, Any]]:
        body = {"keyword": keyword, "filter": {"type": [2]}}
        resp = self._request("POST", "/v0/search/subjects", params={"limit": 10}, json=body)
        resp.raise_for_status()
        return resp.json().get("data", [])

    def episodes(self, subject_id: int) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while True:
            params = {"subject_id": subject_id, "type": 0, "limit": 200, "offset": len(out)}
            resp = self._request("GET", "/v0/episodes", params=params)
            resp.raise_for_status()
            page = resp.json()
            out += page.get("data", [])
            if not page.get("data") or len(out) >= page.get("total", 0):
                return out

    def collection(self, username: str, subject_id: int) -> dict[str, Any] | None:
        resp = self._request("GET", f"/v0/users/{username}/collections/{subject_id}")
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.json()

    def subject(self, subject_id: int) -> dict[str, Any]:
        resp = self._request("GET", f"/v0/subjects/{subject_id}")
        resp.raise_for_status()
        return resp.json()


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


def _reason(e: httpx.HTTPError) -> str:
    """bgm urls carry no secrets, so the method and path are shown to tell which lookup stalled"""
    return where(e)


class Catalog:
    """Aliases from config first, then the user's own record, then bgm search; results are cached per name and subject;
    A bgm lookup that fails raises SkippedLookup instead of caching no match; once search fails it is not tried again this run"""

    def __init__(self, record: list[dict[str, Any]], bgm: Bgm, aliases: dict[str, int] | None = None) -> None:
        self._bgm = bgm
        self._aliases = {normalize(name): sid for name, sid in (aliases or {}).items()}
        self._subjects: list[Subject] = []
        self._episodes: dict[int, tuple[Episode, ...]] = {}
        self._matches: dict[str, Subject | None] = {}
        self._failed: set[str] = set()
        for entry in record:
            anime = entry["anime_data"]
            names = tuple(normalize(n) for n in (anime.get("name_cn"), anime.get("name")) if n)
            subject = Subject(int(anime["id"]), anime.get("name_cn") or anime["name"], names)
            self._subjects.append(subject)
            if anime.get("episodes"):
                self._episodes[subject.id] = _episodes(anime["episodes"])

    def match(self, name: str) -> Subject | None:
        query = normalize(name)
        if query not in self._matches:
            self._matches[query] = self._resolve(name, query)
        return self._matches[query]

    def _ask(self, key: str, lookup: Callable[[], T]) -> T:
        """One warning per key; a key that failed is not asked again this run"""
        if key in self._failed:
            raise SkippedLookup(key)
        try:
            return lookup()
        except httpx.HTTPError as e:
            self._failed.add(key)
            print(f"⚠️ bgm {key} 失败 ({_reason(e)}), 本次运行跳过, 下次重试", flush=True)
            raise SkippedLookup(key) from e

    def match_any(self, names: Iterable[str]) -> Subject | None:
        """First of several loose names (video tags, season titles) that matches; short ones only through an alias"""
        for name in names:
            query = normalize(name)
            if (query in self._aliases or len(query) >= MIN_CONTAINED) and (subject := self.match(name)):
                return subject
        return None

    def _alias(self, sid: int) -> Subject:
        if known := next((s for s in self._subjects if s.id == sid), None):
            return known
        raw = self._ask(f"条目 {sid}", lambda: self._bgm.subject(sid))
        return Subject(sid, raw.get("name_cn") or raw["name"], ())

    def _resolve(self, name: str, query: str) -> Subject | None:
        if query in self._aliases:
            return self._alias(self._aliases[query])
        score, subject = _best(query, self._subjects)
        if score == EXACT:
            return subject
        found = []
        for raw in self._ask("搜索", lambda: self._bgm.search(name)):
            names = tuple(normalize(n) for n in (raw.get("name_cn"), raw.get("name"), *_aliases(raw)) if n)
            found.append(Subject(int(raw["id"]), raw.get("name_cn") or raw["name"], names))
        return _best(query, [*found, *self._subjects])[1]

    def episodes(self, subject: Subject) -> tuple[Episode, ...]:
        if subject.id not in self._episodes:
            raw = self._ask(f"集数 {subject.name}", lambda: self._bgm.episodes(subject.id))
            self._episodes[subject.id] = _episodes(raw)
        return self._episodes[subject.id]

    def episode(self, subject: Subject, number: int) -> Episode | None:
        eps = self.episodes(subject)
        return next((e for e in eps if e.sort == number), None) or next((e for e in eps if e.ep == number), None)


class BgmProgress:
    """Live collection state per subject; ep_status is a count, so episodes confirmed from the archive are taken out and the rest is read as episodes 1 to n;
    A subject whose state cannot be read raises SkippedLookup, so none of its episodes is proposed blindly this run"""

    def __init__(self, bgm: Bgm, username: str, confirmed: set[EpisodeKey]) -> None:
        self._bgm = bgm
        self._username = username
        self._confirmed = Counter(sid for sid, _ in confirmed)
        self._cache: dict[int, Progress] = {}
        self._failed: set[int] = set()

    def _read(self, subject_id: int) -> dict[str, Any] | None:
        if subject_id in self._failed:
            raise SkippedLookup(f"收藏 {subject_id}")
        try:
            return self._bgm.collection(self._username, subject_id)
        except httpx.HTTPError as e:
            self._failed.add(subject_id)
            print(f"⚠️ bgm 收藏 {subject_id} 读取失败 ({_reason(e)}), 这部番本次不提出, 下次重试", flush=True)
            raise SkippedLookup(f"收藏 {subject_id}") from e

    def __call__(self, subject_id: int) -> Progress:
        if subject_id not in self._cache:
            raw = self._read(subject_id)
            self._cache[subject_id] = (
                Progress()
                if raw is None
                else Progress(
                    raw.get("type") == COLLECTION_WATCHED,
                    int(raw.get("ep_status") or 0) - self._confirmed[subject_id],
                )
            )
        return self._cache[subject_id]
