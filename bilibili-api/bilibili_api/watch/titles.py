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
SPLIT_MARKERS = re.compile(
    r"[(（]\s*\d+\s*/\s*\d+\s*[)）]|[(（【\[]\s*[上中下]\s*[)）】\]]|\s[上中下]$|\bPart\s*\d+\b", re.IGNORECASE
)
TAGS = re.compile(r"【[^】]*】|\[[^\]]*\]")
QUOTED = re.compile(r"《([^》]+)》")
EDGE = re.compile(r"^[\s\-_|｜:：·・/,，。!！~～]+|[\s\-_|｜:：·・/,，。!！~～]+$")
BARE_PART = re.compile(r"^\s*0*(\d{1,3})\s*$")


def _first_number(text: str) -> tuple[int, re.Match[str]] | None:
    for pattern in EPISODE_PATTERNS:
        if m := pattern.search(text):
            return int(m.group(1)), m
    return None


def _series_name(title: str, cut: list[str]) -> str:
    if quoted := QUOTED.search(title):
        return quoted.group(1).strip()
    name = TAGS.sub(" ", title)
    for piece in cut:
        name = name.replace(piece, " ")
    name = SPLIT_MARKERS.sub(" ", name)
    return EDGE.sub("", re.sub(r"\s+", " ", name))


def _parse_pgc(sample: WatchSample, config: WatchConfig) -> ParsedTitle | None:
    show = sample.show_title.strip()
    if not show or show.startswith(config.reject.pgc_clip_prefixes):
        return None
    found = _first_number(show)
    if found is None:
        return None
    return ParsedTitle(sample.title.strip(), found[0])


def _parse_archive(sample: WatchSample, config: WatchConfig) -> ParsedTitle | None:
    title = sample.title
    if span := RANGE.search(title):
        if sample.videos <= 1:
            return None
        part = BARE_PART.match(sample.part)
        in_part = _first_number(sample.part)
        number = int(part.group(1)) if part else in_part[0] if in_part else int(span.group(1)) + sample.page - 1
        return ParsedTitle(_series_name(title, [span.group(0)]), number)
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
    if config.reject.rejects(f"{sample.title} {sample.show_title}", sample.tag):
        return None
    parsed = _parse_pgc(sample, config) if sample.business == "pgc" else _parse_archive(sample, config)
    if parsed is None or not parsed.name or parsed.number <= 0:
        return None
    return parsed
