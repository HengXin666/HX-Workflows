"""Render and merge the confirmation issue body defined by the HX-Workflows#18 contract"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .models import EpisodeCandidate, EpisodeKey, Unmatched, Verdict

LABEL = "flow:bili-watch"
CONFIRMED_LABEL = "state:待合入"
LINE = re.compile(r"^- \[(?P<mark>[ xX])\] <!-- bili-watch sid=(?P<sid>\d+) ep=(?P<ep>\d+) -->.*$", re.MULTILINE)
ROW = re.compile(LINE.pattern + r"(?:\n|\Z)", re.MULTILINE)
# ANiMe reads only LINE rows, so this section carries no machine fields and is rebuilt on every run
UNMATCHED_START = "<!-- bili-watch-unmatched:start -->"
UNMATCHED_END = "<!-- bili-watch-unmatched:end -->"
UNMATCHED_SECTION = re.compile(
    r"\n*" + re.escape(UNMATCHED_START) + r".*?" + re.escape(UNMATCHED_END) + r"\n*", re.DOTALL
)
UNMATCHED_LINE = re.compile(r"^- \[[ xX]\] 未匹配 · .* · (?P<video>\S+) P(?P<page>\d+)(?: .*)?$", re.MULTILINE)
UNMATCHED_HEAD = (
    "### 未匹配\n\n"
    "像正片但没找到 bgm 条目, 不会写入; 改了名的番可以在 HX-Workflows "
    "`bilibili-api/bilibili_api/watch/config.toml` 的 `[aliases]` 加一行\n"
)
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
    head = f"- [{'x' if checked else ' '}] <!-- bili-watch sid={c.sid} ep={c.ep} --> {c.subject_name} 第{c.sort}话"
    if c.reached:
        return f"{head} · B 站官方已看到第{c.reached}话 · 官方"
    if c.looped:
        return f"{head} · 播完后单集循环, B 站停在 {_clock(c.watched)} · 官方"
    sources = " + ".join(f"{s.bvid} P{s.page} {s.author}".rstrip() if s.author else f"{s.bvid} 官方" for s in c.sources)
    return f"{head} · 观看 {_clock(c.watched)} / 正片 {_clock(c.episode_seconds)} ({int(c.ratio * 100)}%) · {sources}"


def title(count: int, unmatched: int = 0) -> str:
    return f"B 站观看确认 ({count} 集" + (f", {unmatched} 个未匹配)" if unmatched else ")")


def render_unmatched(u: Unmatched) -> str:
    return f"- [ ] 未匹配 · {u.title} · 第{u.number}话 {_clock(u.seconds)} · {u.video} P{u.page} {u.author}".rstrip()


def parse_unmatched(body: str) -> set[tuple[str, int]]:
    return {(m["video"], int(m["page"])) for m in UNMATCHED_LINE.finditer(body or "")}


def merge_body(
    body: str | None,
    candidates: list[EpisodeCandidate],
    drop: set[EpisodeKey] | frozenset[EpisodeKey] = frozenset(),
    unmatched: list[Unmatched] | None = None,
) -> tuple[str, int]:
    """Rows already in the body get new numbers and keep the user's checkbox; rows in drop go away; other text is kept; new rows go last, then the unmatched section"""
    if body and UNMATCHED_START in body:
        body = UNMATCHED_SECTION.sub("\n", body).rstrip("\n") + "\n"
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
    if unmatched:
        rows = "\n".join(render_unmatched(u) for u in unmatched)
        merged = f"{merged.rstrip(chr(10))}\n\n{UNMATCHED_START}\n{UNMATCHED_HEAD}\n{rows}\n{UNMATCHED_END}\n"
    return merged, len(parse_lines(merged))
