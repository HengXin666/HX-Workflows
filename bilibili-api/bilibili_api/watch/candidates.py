"""Group ledger samples by bgm episode and decide which ones to list and pre-check"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from .config import WatchConfig
from .matching import Catalog
from .models import Episode, EpisodeCandidate, EpisodeKey, SourceRef, Subject, Verdict, WatchSample
from .titles import parse_episode


@dataclass
class _Group:
    subject: Subject
    episode: Episode
    samples: list[WatchSample] = field(default_factory=list)


@dataclass(frozen=True)
class Unmatched:
    name: str
    number: int
    title: str


@dataclass(frozen=True)
class CandidateReport:
    candidates: list[EpisodeCandidate]
    unmatched: list[Unmatched]


def _verdict(group: _Group, config: WatchConfig) -> tuple[int, int, float, Verdict | None]:
    t = config.thresholds
    seconds = group.episode.seconds or t.fallback_episode_seconds
    watched = sum(s.progress for s in group.samples)
    ratio = watched / seconds
    pgc = [s.progress / s.duration for s in group.samples if s.business == "pgc" and s.duration]
    if ratio >= t.check or (pgc and max(pgc) >= t.pgc_check):
        return watched, seconds, ratio, Verdict.CHECKED
    if ratio >= t.list:
        return watched, seconds, ratio, Verdict.UNCHECKED
    return watched, seconds, ratio, None


# Agent Notes: B 站观看历史同步到 bgm 确认 issue
# .agents/notes/implemented/feature/2026-12-12-bilibili-watch-sync.md
def build_candidates(
    samples: Iterable[WatchSample], catalog: Catalog, config: WatchConfig, decided: set[EpisodeKey]
) -> CandidateReport:
    groups: dict[EpisodeKey, _Group] = {}
    unmatched: dict[tuple[str, int], Unmatched] = {}
    for sample in samples:
        parsed = parse_episode(sample, config)
        if parsed is None:
            continue
        subject = catalog.match(parsed.name)
        episode = catalog.episode(subject, parsed.number) if subject else None
        if subject is None or episode is None:
            unmatched.setdefault((parsed.name, parsed.number), Unmatched(parsed.name, parsed.number, sample.title))
            continue
        key = (subject.id, episode.id)
        if key in decided or 0 < episode.sort <= subject.watched_eps:
            continue
        groups.setdefault(key, _Group(subject, episode)).samples.append(sample)

    candidates = []
    for key, group in groups.items():
        watched, seconds, ratio, verdict = _verdict(group, config)
        if verdict is None:
            continue
        sources = tuple(dict.fromkeys(SourceRef(s.bvid or f"ep{s.epid}", s.page, s.author) for s in group.samples))
        candidates.append(
            EpisodeCandidate(
                key[0], key[1], group.subject.name, group.episode.sort, watched, seconds, ratio, verdict, sources
            )
        )
    candidates.sort(key=lambda c: (c.subject_name, c.sort))
    return CandidateReport(candidates, sorted(unmatched.values(), key=lambda u: (u.name, u.number)))
