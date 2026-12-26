"""Data shapes shared by the watch-sync pipeline"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

SampleKey = tuple[str, int]
EpisodeKey = tuple[int, int]
# 2 added WatchSample.idle_before; older ledgers re-read a week of history once to fill it
LEDGER_VERSION = 2


@dataclass(frozen=True)
class WatchSample:
    """One history row: the furthest point watched in one video page"""

    bvid: str
    cid: int
    page: int
    part: str
    title: str
    author: str
    business: str
    progress: int
    duration: int
    videos: int
    view_at: int
    tag: str = ""
    epid: int = 0
    show_title: str = ""
    badge: str = ""
    # seconds from the newest other history row to the start of this row's current pass (view_at - progress); 0 when unread
    idle_before: int = 0

    @property
    def key(self) -> SampleKey:
        return (self.bvid or f"ep{self.epid}", self.cid)

    @classmethod
    def from_history(cls, item: dict[str, Any]) -> WatchSample | None:
        h = item.get("history") or {}
        business = h.get("business", "")
        if business not in ("archive", "pgc") or not h.get("cid"):
            return None
        duration = int(item.get("duration") or 0)
        progress = int(item.get("progress", 0) or 0)
        return cls(
            bvid=h.get("bvid") or "",
            cid=int(h["cid"]),
            page=int(h.get("page") or 1),
            part=h.get("part") or "",
            title=item.get("title") or "",
            author=item.get("author_name") or "",
            business=business,
            progress=duration if progress < 0 else min(progress, duration),
            duration=duration,
            videos=int(item.get("videos") or 1),
            view_at=int(item.get("view_at") or 0),
            tag=item.get("tag_name") or "",
            epid=int(h.get("epid") or 0),
            show_title=item.get("show_title") or "",
            badge=item.get("badge") or "",
        )


@dataclass
class Ledger:
    """Max progress per video page, kept across runs because history only shows the newest row per video"""

    high_water: int = 0
    samples: dict[SampleKey, WatchSample] = field(default_factory=dict)
    video_names: dict[str, list[str]] = field(default_factory=dict)
    version: int = LEDGER_VERSION
    # runs in a row in which bgm was down; a slow evening passes as a warning, a long outage fails the run so it alerts
    bgm_down_runs: int = 0

    def add(self, sample: WatchSample) -> None:
        self.high_water = max(self.high_water, sample.view_at)
        old = self.samples.get(sample.key)
        if old is None or (sample.progress, sample.idle_before) > (old.progress, old.idle_before):
            self.samples[sample.key] = sample

    def to_json(self) -> dict[str, Any]:
        rows = sorted(self.samples.values(), key=lambda s: s.view_at, reverse=True)
        return {
            "version": LEDGER_VERSION,
            "high_water": self.high_water,
            "samples": [asdict(s) for s in rows],
            "video_names": self.video_names,
            "bgm_down_runs": self.bgm_down_runs,
        }

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> Ledger:
        ledger = cls(
            high_water=int(raw.get("high_water", 0)),
            video_names=dict(raw.get("video_names", {})),
            version=int(raw.get("version", 1)),
            bgm_down_runs=int(raw.get("bgm_down_runs", 0)),
        )
        for row in raw.get("samples", []):
            sample = WatchSample(**row)
            ledger.samples[sample.key] = sample
        return ledger


@dataclass(frozen=True)
class ParsedTitle:
    name: str
    number: int


@dataclass(frozen=True)
class Unmatched:
    """An episode-like upload no bgm subject was found for; listed in the issue for the user to see, never written"""

    name: str
    number: int
    title: str
    video: str
    page: int
    author: str
    seconds: int
    official: bool = False
    badge: str = ""


@dataclass(frozen=True)
class Episode:
    id: int
    sort: int
    ep: int
    seconds: int


@dataclass(frozen=True)
class Subject:
    id: int
    name: str
    names: tuple[str, ...]


@dataclass(frozen=True)
class Progress:
    """How much of a subject bgm already counts as watched"""

    done: bool = False
    counted: int = 0

    def counts(self, sort: int) -> bool:
        return self.done or 0 < sort <= self.counted


@dataclass(frozen=True)
class SourceRef:
    bvid: str
    page: int
    author: str


class Verdict(Enum):
    CHECKED = "checked"
    UNCHECKED = "unchecked"


@dataclass(frozen=True)
class EpisodeCandidate:
    sid: int
    ep: int
    subject_name: str
    sort: int
    watched: int
    episode_seconds: int
    ratio: float
    verdict: Verdict
    sources: tuple[SourceRef, ...]
    # the official episode reached when this one is inferred from autoplay instead of its own progress
    reached: int = 0
    # the official episode played through and restarted by single-episode loop; watched is where the next pass stopped
    looped: bool = False

    @property
    def key(self) -> EpisodeKey:
        return (self.sid, self.ep)
