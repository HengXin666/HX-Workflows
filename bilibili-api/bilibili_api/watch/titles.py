"""Turn a history row into (series name, episode number), or None when it is not one anime episode"""

from __future__ import annotations

import re

from .config import WatchConfig
from .models import ParsedTitle, WatchSample

# Tried in order on the whole title, bracket tags included, e.g. 【4K超清/第10话】
EPISODE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"第\s*(\d{1,4})\s*[话話集回]"),
    re.compile(r"(?<![A-Za-z])EP\s*\.?\s*(\d{1,4})(?!\d)", re.IGNORECASE),
    re.compile(r"#\s*(\d{1,4})(?!\d)"),
    re.compile(r"(?<![\d\-~～])(\d{1,4})\s*[话話](?!题)"),
)
RANGE = re.compile(r"第?\s*(\d{1,4})\s*[-~～]\s*(\d{1,4})\s*[话話集]")
# 全12话 is a whole season, read as the range 1-12
WHOLE = re.compile(r"全\s*(\d{1,4})\s*[话話集]")
SPLIT_MARKERS = re.compile(
    r"[(（]\s*\d+\s*/\s*\d+\s*[)）]|[(（【\[]\s*[上中下]\s*[)）】\]]|\s[上中下]$|\bPart\s*\d+\b", re.IGNORECASE
)
TAGS = re.compile(r"【[^】]*】|\[[^\]]*\]")
# 《》 and 〖〗 wrap the series name itself, unlike 【】 tags
QUOTED = re.compile(r"《([^》]+)》|〖([^〗]+)〗")
TRAILING_NOTE = re.compile(r"[(（][^()（）]*[)）]$")
EDGE = re.compile(r"^[\s\-_|｜:：·・/,，。!！~～]+|[\s\-_|｜:：·・/,，。!！~～]+$")
BARE_PART = re.compile(r"^\s*0*(\d{1,3})\s*$")


def _first_number(text: str) -> tuple[int, re.Match[str]] | None:
    for pattern in EPISODE_PATTERNS:
        if m := pattern.search(text):
            return int(m.group(1)), m
    return None


def _series_name(title: str, cut: list[str]) -> str:
    if quoted := QUOTED.search(title):
        return (quoted.group(1) or quoted.group(2)).strip()
    name = TAGS.sub(" ", title)
    for piece in cut:
        name = name.replace(piece, " ")
    name = SPLIT_MARKERS.sub(" ", name)
    name = TRAILING_NOTE.sub("", re.sub(r"\s+", " ", name).strip())
    return EDGE.sub("", name)


def _parse_pgc(sample: WatchSample, config: WatchConfig) -> ParsedTitle | None:
    show = sample.show_title.strip()
    if not show or show.startswith(config.reject.pgc_clip_prefixes):
        return None
    found = _first_number(show)
    if found is None:
        return None
    return ParsedTitle(sample.title.strip(), found[0])


def _span(title: str) -> tuple[int, str] | None:
    """First episode and matched text of a range like 1-10话 or 全12话"""
    if m := RANGE.search(title):
        return int(m.group(1)), m.group(0)
    if m := WHOLE.search(title):
        return 1, m.group(0)
    return None


def _parse_archive(sample: WatchSample, config: WatchConfig) -> ParsedTitle | None:
    title = sample.title
    if span := _span(title):
        if sample.videos <= 1:
            return None
        part = BARE_PART.match(sample.part)
        in_part = _first_number(sample.part)
        number = int(part.group(1)) if part else in_part[0] if in_part else span[0] + sample.page - 1
        return ParsedTitle(_series_name(title, [span[1], *config.reject.single_video_keywords]), number)
    if found := _first_number(title):
        return ParsedTitle(_series_name(title, [found[1].group(0)]), found[0])
    if part := BARE_PART.match(sample.part):
        return ParsedTitle(_series_name(title, []), int(part.group(1)))
    if sample.videos > 1 and (in_part := _first_number(sample.part)):
        return ParsedTitle(_series_name(title, []), in_part[0])
    return None


def parse_episode(sample: WatchSample, config: WatchConfig) -> ParsedTitle | None:
    if sample.duration < config.thresholds.min_sample_seconds:
        return None
    if config.reject.rejects(f"{sample.title} {sample.show_title}", sample.tag, sample.videos > 1):
        return None
    parsed = _parse_pgc(sample, config) if sample.business == "pgc" else _parse_archive(sample, config)
    if parsed is None or not parsed.name or parsed.number <= 0:
        return None
    return parsed
