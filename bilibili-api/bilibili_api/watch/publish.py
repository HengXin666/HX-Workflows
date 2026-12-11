"""Read decisions from HXLoLi-ANiMe and keep its single open confirmation issue up to date"""

from __future__ import annotations

from dataclasses import dataclass

from ..github import GitHub
from .issue import CONFIRMED_LABEL, LABEL, merge_body, parse_lines, parse_unmatched, title
from .models import EpisodeCandidate, EpisodeKey, Unmatched

ANIME_REPO = "HengXin666/HXLoLi-ANiMe"
DECISIONS_DIR = "data/bili-watch"


@dataclass(frozen=True)
class Archive:
    """Rows ANiMe already wrote to bgm (confirmed) or recorded as not watched (rejected)"""

    confirmed: frozenset[EpisodeKey]
    rejected: frozenset[EpisodeKey]

    @property
    def keys(self) -> frozenset[EpisodeKey]:
        return self.confirmed | self.rejected


def read_archive(gh: GitHub, repo: str = ANIME_REPO) -> Archive:
    found: dict[str, set[EpisodeKey]] = {"confirmed": set(), "rejected": set()}
    for path in gh.list_dir(repo, DECISIONS_DIR):
        if not path.endswith(".json"):
            continue
        raw = gh.read_json(repo, path)
        for kind, keys in found.items():
            keys.update((int(item["sid"]), int(item["ep"])) for item in raw.get(kind, []))
    return Archive(frozenset(found["confirmed"]), frozenset(found["rejected"]))


def dismissed_keys(gh: GitHub, repo: str = ANIME_REPO) -> set[EpisodeKey]:
    """Rows of closed confirmation issues; closing one without confirming dismisses its rows"""
    return {key for issue in gh.closed_issues(repo, LABEL) for key in parse_lines(issue.body)}


def seen_unmatched(gh: GitHub, repo: str = ANIME_REPO) -> set[tuple[str, int]]:
    """Unmatched uploads a closed issue already showed; they are not shown again"""
    return {key for issue in gh.closed_issues(repo, LABEL) for key in parse_unmatched(issue.body)}


@dataclass(frozen=True)
class PublishResult:
    action: str
    title: str
    body: str
    number: int | None = None


def publish(
    gh: GitHub,
    candidates: list[EpisodeCandidate],
    dry_run: bool,
    drop: frozenset[EpisodeKey] = frozenset(),
    repo: str = ANIME_REPO,
    unmatched: list[Unmatched] | None = None,
) -> PublishResult:
    """drop names rows to take out of the open issue because bgm or the archive already accounts for them"""
    open_issues = gh.open_issues(repo, LABEL)
    if any(CONFIRMED_LABEL in issue.labels for issue in open_issues):
        frozen = next(issue for issue in open_issues if CONFIRMED_LABEL in issue.labels)
        return PublishResult("frozen", frozen.title, frozen.body, frozen.number)
    issue = min(open_issues, key=lambda i: i.number, default=None)
    body, count = merge_body(issue.body if issue else None, candidates, drop, unmatched)
    new_title = title(count, len(unmatched or []))
    if count == 0 and not unmatched and issue is None:
        return PublishResult("empty", new_title, body)
    if issue and issue.body == body and issue.title == new_title:
        return PublishResult("unchanged", new_title, body, issue.number)
    action = "update" if issue else "create"
    if dry_run:
        return PublishResult(f"dry-run {action}", new_title, body, issue.number if issue else None)
    if issue:
        gh.update_issue(repo, issue.number, title=new_title, body=body)
        return PublishResult(action, new_title, body, issue.number)
    gh.ensure_label(repo, LABEL, "1d76db", "B 站观看记录待确认")
    created = gh.create_issue(repo, new_title, body, [LABEL])
    return PublishResult(action, new_title, body, created.number)
