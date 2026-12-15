"""Group ledger samples by bgm episode and decide which ones to list and pre-check"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from .config import WatchConfig
from .matching import Catalog, SkippedLookup
from .models import Episode, EpisodeCandidate, EpisodeKey, Progress, SourceRef, Subject, Unmatched, Verdict, WatchSample
from .titles import parse_episode


@dataclass
class _Group:
    subject: Subject
    episode: Episode
    samples: list[WatchSample] = field(default_factory=list)


# official rows carry a badge; only these are anime, the rest are dramas, documentaries and shows
ANIME_BADGES = frozenset({"番剧", "国创"})


def episode_like(u: Unmatched, config: WatchConfig) -> bool:
    """Worth showing in the issue: full episode length, and an anime badge when it is an official row"""
    return u.seconds >= config.thresholds.unmatched_min_seconds and (not u.official or u.badge in ANIME_BADGES)


@dataclass(frozen=True)
class CandidateReport:
    candidates: list[EpisodeCandidate]
    unmatched: list[Unmatched]
    settled: frozenset[EpisodeKey]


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
    samples: Iterable[WatchSample],
    catalog: Catalog,
    config: WatchConfig,
    decided: set[EpisodeKey],
    progress: Callable[[int], Progress],
    video_names: Callable[[WatchSample], Iterable[str]] = lambda _: (),
) -> CandidateReport:
    """settled holds watched episodes that bgm or the archive already account for; video_names is asked only when the title does not match;
    History keeps one row per official season and autoplay moves it on, so episodes before the one an official row reached count as watched"""
    groups: dict[EpisodeKey, _Group] = {}
    settled: set[EpisodeKey] = set()
    reached: dict[int, tuple[Subject, int]] = {}
    unmatched: dict[tuple[str, int], Unmatched] = {}
    for sample in samples:
        parsed = parse_episode(sample, config)
        if parsed is None:
            continue
        try:
            subject = catalog.match(parsed.name) or catalog.match_any(video_names(sample))
            episode = catalog.episode(subject, parsed.number) if subject else None
        except SkippedLookup:
            continue
        if subject is None or episode is None:
            found = Unmatched(
                parsed.name,
                parsed.number,
                sample.title,
                sample.key[0],
                sample.page,
                sample.author,
                sample.duration,
                sample.business == "pgc",
                sample.badge,
            )
            unmatched.setdefault((parsed.name, parsed.number), found)
            continue
        if sample.business == "pgc" and sample.badge in ANIME_BADGES:
            reached[subject.id] = (subject, max(episode.sort, reached.get(subject.id, (subject, 0))[1]))
        key = (subject.id, episode.id)
        if key in decided or progress(subject.id).counts(episode.sort):
            settled.add(key)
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
    listed = {c.key for c in candidates}
    for subject, top in reached.values():
        for episode in catalog.episodes(subject):
            key = (subject.id, episode.id)
            if 0 < episode.sort < top and key not in listed | decided and not progress(subject.id).counts(episode.sort):
                seconds = episode.seconds or config.thresholds.fallback_episode_seconds
                candidates.append(
                    EpisodeCandidate(
                        key[0], key[1], subject.name, episode.sort, 0, seconds, 0.0, Verdict.CHECKED, (), reached=top
                    )
                )
    candidates.sort(key=lambda c: (c.subject_name, c.sort))
    unmatched_list = sorted(unmatched.values(), key=lambda u: (u.name, u.number))
    return CandidateReport(candidates, unmatched_list, frozenset(settled))
