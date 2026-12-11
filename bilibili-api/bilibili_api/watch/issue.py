"""Render and merge the confirmation issue body defined by the HX-Workflows#18 contract"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .models import EpisodeCandidate, EpisodeKey, Verdict

LABEL = "flow:bili-watch"
CONFIRMED_LABEL = "state:待合入"
LINE = re.compile(r"^- \[(?P<mark>[ xX])\] <!-- bili-watch sid=(?P<sid>\d+) ep=(?P<ep>\d+) -->.*$", re.MULTILINE)
ROW = re.compile(LINE.pattern + r"(?:\n|\Z)", re.MULTILINE)
HEADER = (
    "B 站观看记录匹配到的番剧集数, 勾选的会写入 bgm.tv 的收藏进度\n\n"
    "核对后取消误判的勾, 再打上 `state:待合入` 标签确认; 采集端只会追加新行和更新观看时长, 不改勾选\n"
)


@dataclass(frozen=True)
class IssueLine:
    key: EpisodeKey
    checked: bool
    text: str


def parse_lines(body: str) -> dict[EpisodeKey, IssueLine]:
    lines = {}
    for m in LINE.finditer(body or ""):
        key = (int(m["sid"]), int(m["ep"]))
        lines[key] = IssueLine(key, m["mark"] != " ", m.group(0))
    return lines


def _clock(seconds: int) -> str:
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def render_line(c: EpisodeCandidate, checked: bool) -> str:
    sources = " + ".join(f"{s.bvid} P{s.page} {s.author}".rstrip() if s.author else f"{s.bvid} 官方" for s in c.sources)
    return (
        f"- [{'x' if checked else ' '}] <!-- bili-watch sid={c.sid} ep={c.ep} --> "
        f"{c.subject_name} 第{c.sort}话 · 观看 {_clock(c.watched)} / 正片 {_clock(c.episode_seconds)} "
        f"({int(c.ratio * 100)}%) · {sources}"
    )


def title(count: int) -> str:
    return f"B 站观看确认 ({count} 集)"


def merge_body(
    body: str | None, candidates: list[EpisodeCandidate], drop: set[EpisodeKey] | frozenset[EpisodeKey] = frozenset()
) -> tuple[str, int]:
    """Rows already in the body get new numbers and keep the user's checkbox; rows in drop go away; other text is kept; new rows go last"""
    existing = parse_lines(body or "")
    fresh = {c.key: c for c in candidates}

    def patch(m: re.Match[str]) -> str:
        key = (int(m["sid"]), int(m["ep"]))
        if key in fresh:
            return render_line(fresh[key], m["mark"] != " ") + m.group(0)[len(m.group(0).rstrip("\n")) :]
        return "" if key in drop else m.group(0)

    merged = ROW.sub(patch, body) if body else HEADER + "\n"
    added = [render_line(c, c.verdict is Verdict.CHECKED) for key, c in fresh.items() if key not in existing]
    if added:
        base = merged.rstrip("\n") + "\n" if body else merged
        merged = base + "\n".join(added) + "\n"
    return merged, len(parse_lines(merged))
