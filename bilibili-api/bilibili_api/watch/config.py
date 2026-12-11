"""Load thresholds and reject rules from config.toml"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_PATH = Path(__file__).with_name("config.toml")


@dataclass(frozen=True)
class Thresholds:
    check: float
    list: float
    pgc_check: float
    fallback_episode_seconds: int
    min_sample_seconds: int
    unmatched_min_seconds: int


@dataclass(frozen=True)
class RejectRules:
    keywords: tuple[str, ...]
    single_video_keywords: tuple[str, ...]
    words: re.Pattern[str] | None
    tags: frozenset[str]
    pgc_clip_prefixes: tuple[str, ...]

    def rejects(self, text: str, tag: str = "", multi_part: bool = False) -> bool:
        lowered = text.lower()
        keywords = self.keywords if multi_part else self.keywords + self.single_video_keywords
        if tag in self.tags or any(k.lower() in lowered for k in keywords):
            return True
        return bool(self.words and self.words.search(text))


@dataclass(frozen=True)
class WatchConfig:
    thresholds: Thresholds
    reject: RejectRules
    bgm_username: str
    aliases: dict[str, int]


def load_config(path: Path = DEFAULT_PATH) -> WatchConfig:
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    r = raw["reject"]
    words = r.get("words", [])
    pattern = (
        re.compile(r"(?<![A-Za-z])(?:" + "|".join(map(re.escape, words)) + r")(?![A-Za-z])", re.IGNORECASE)
        if words
        else None
    )
    return WatchConfig(
        thresholds=Thresholds(**raw["thresholds"]),
        reject=RejectRules(
            keywords=tuple(r.get("keywords", [])),
            single_video_keywords=tuple(r.get("single_video_keywords", [])),
            words=pattern,
            tags=frozenset(r.get("tags", [])),
            pgc_clip_prefixes=tuple(r.get("pgc_clip_prefixes", [])),
        ),
        bgm_username=raw["bgm"]["username"],
        aliases={name: int(sid) for name, sid in raw.get("aliases", {}).items()},
    )
